"""
Extrator do histórico de atividades da Meta Ads para Google Sheets.

Lê TODAS as contas cadastradas em contas.py (interna e Mídia Cooperada) e
grava cada evento com o nome da conta na coluna 'conta'.

Credenciais:
- META_ACCESS_TOKEN (precisa ter acesso às contas)
- GOOGLE_SHEETS_CREDENTIALS_FILE
- GOOGLE_SHEET_ID

Opcional:
- META_HISTORY_SINCE=YYYY-MM-DD
- META_HISTORY_UNTIL=YYYY-MM-DD
- META_HISTORY_TAB=historico_meta

Uso:
    python meta_history.py

Se as datas não forem informadas, busca os últimos 3 dias
(incluindo ontem). O script é idempotente: gera uma chave por evento e
não grava novamente eventos que já existem na aba.
"""

import json
import os
import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import sys

import gspread
import requests
from google.oauth2.service_account import Credentials

# contas.py fica na raiz do repositório (uma pasta acima deste script)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from contas import CONTAS  # noqa: E402


META_GRAPH_VERSION = os.environ.get("META_GRAPH_VERSION", "v26.0")
ACCESS_TOKEN = os.environ["META_ACCESS_TOKEN"]


def _graph_url(account_id):
    return f"https://graph.facebook.com/{META_GRAPH_VERSION}/act_{account_id}/activities"

SHEET_ID = os.environ["GOOGLE_SHEET_ID"]
SHEET_TAB = os.environ.get("META_HISTORY_TAB", "historico_meta")
GOOGLE_CREDS_FILE = os.environ["GOOGLE_SHEETS_CREDENTIALS_FILE"]

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

HEADERS = [
    "event_key",
    "conta",
    "data",
    "hora",
    "usuario",
    "object_id",
    "object_name",
    "object_type",
    "event_type",
    "alteracao",
    "valor_anterior",
    "valor_novo",
    "campaign_id",
    "date_time_in_timezone",
    "event_time_utc",
    "extra_data",
]

FIELDS = ",".join([
    "actor_id",
    "actor_name",
    "object_id",
    "object_name",
    "object_type",
    "event_type",
    "event_time",
    "extra_data",
    "date_time_in_timezone",
])


def _default_dates():
    hoje = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    ontem = hoje - timedelta(days=1)
    inicio = ontem - timedelta(days=2)
    return inicio, ontem


def _dates_from_env():
    default_start, default_end = _default_dates()
    since = os.environ.get("META_HISTORY_SINCE")
    until = os.environ.get("META_HISTORY_UNTIL")

    start = datetime.strptime(since, "%Y-%m-%d").date() if since else default_start
    end = datetime.strptime(until, "%Y-%m-%d").date() if until else default_end

    if start > end:
        raise ValueError("META_HISTORY_SINCE não pode ser posterior a META_HISTORY_UNTIL.")

    return start, end


import time


def _request(url, params, retries=4):
    last_error = None

    for attempt in range(1, retries + 1):
        try:
            response = requests.get(
                url,
                params=params,
                timeout=90
            )

            if response.ok:
                return response.json()

            try:
                detail = response.json()
            except Exception:
                detail = response.text

            last_error = RuntimeError(
                f"Meta API {response.status_code}: {detail}"
            )

            print(
                f"    ⚠️ Erro Meta API "
                f"(tentativa {attempt}/{retries}): "
                f"{last_error}"
            )

        except requests.RequestException as exc:
            last_error = exc

            print(
                f"    ⚠️ Erro de conexão "
                f"(tentativa {attempt}/{retries}): {exc}"
            )

        if attempt < retries:
            wait = attempt * 5
            print(f"    Aguardando {wait}s antes de tentar novamente...")
            time.sleep(wait)

    raise last_error


def fetch_activities_period(account_id, since, until):
    """Busca todas as páginas de um período menor."""
    params = {
        "access_token": ACCESS_TOKEN,
        "fields": FIELDS,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "limit": 500,
    }

    activities = []
    url = _graph_url(account_id)

    while url:
        data = _request(url, params)
        batch = data.get("data", [])

        activities.extend(batch)

        print(
            f"    {since} → {until}: "
            f"{len(activities)} atividades acumuladas"
        )

        paging = data.get("paging") or {}
        url = paging.get("next")

        # A URL "next" já contém seus próprios parâmetros.
        params = {}

    return activities


def fetch_activities(account_id, since, until):
    """
    Divide períodos grandes em blocos de 7 dias para evitar
    erros do endpoint /activities durante paginações muito extensas.
    """
    activities = []

    current = since

    while current <= until:
        period_end = min(
            current + timedelta(days=6),
            until
        )

        print(
            f"\nBuscando período: "
            f"{current} até {period_end}"
        )

        period_activities = fetch_activities_period(
            account_id,
            current,
            period_end
        )

        activities.extend(period_activities)

        print(
            f"Período concluído: "
            f"{len(period_activities)} atividades"
        )

        current = period_end + timedelta(days=1)

    return activities


def _stringify(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _parse_extra_data(raw):
    """Extrai old_value/new_value/campaign_id/type de extra_data."""
    if not raw:
        return {}

    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        return {"raw": str(raw)}

    result = {
        "old_value": data.get("old_value"),
        "new_value": data.get("new_value"),
        "campaign_id": data.get("campaign_id"),
        "type": data.get("type"),
    }

    # Alguns eventos usam estruturas aninhadas de mutation_input/new.
    if result["new_value"] is None and isinstance(data.get("new"), dict):
        result["new_value"] = data["new"]

    return result


def _format_change(event_type, parsed):
    old = parsed.get("old_value")
    new = parsed.get("new_value")

    if old is not None or new is not None:
        return f"{_stringify(old)} → {_stringify(new)}"

    # Eventos de criação costumam não ter old/new.
    if event_type.startswith("create_"):
        return "Criado"

    if event_type in ("add_images", "edit_images"):
        return "Imagens alteradas"

    return ""


def _event_key(item):
    canonical = json.dumps(
        {
            "actor_id": item.get("actor_id"),
            "object_id": item.get("object_id"),
            "event_type": item.get("event_type"),
            "event_time": item.get("event_time"),
            "extra_data": item.get("extra_data"),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _to_row(item, nome_conta):
    parsed = _parse_extra_data(item.get("extra_data"))
    event_time = item.get("event_time", "")

    try:
        dt = datetime.fromisoformat(event_time.replace("Z", "+00:00"))
        data = dt.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y")
        hora = dt.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%H:%M:%S")
    except ValueError:
        data = ""
        hora = ""

    return [
        _event_key(item),
        nome_conta,
        data,
        hora,
        item.get("actor_name", ""),
        item.get("object_id", ""),
        item.get("object_name", ""),
        item.get("object_type", ""),
        item.get("event_type", ""),
        _format_change(item.get("event_type", ""), parsed),
        _stringify(parsed.get("old_value")),
        _stringify(parsed.get("new_value")),
        _stringify(parsed.get("campaign_id")),
        item.get("date_time_in_timezone", ""),
        event_time,
        item.get("extra_data", ""),
    ]


def _get_worksheet():
    creds = Credentials.from_service_account_file(
        GOOGLE_CREDS_FILE,
        scopes=SCOPES,
    )
    gc = gspread.authorize(creds)
    spreadsheet = gc.open_by_key(SHEET_ID)

    try:
        ws = spreadsheet.worksheet(SHEET_TAB)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(
            title=SHEET_TAB,
            rows=1000,
            cols=len(HEADERS),
        )
        ws.append_row(HEADERS, value_input_option="USER_ENTERED")
        return ws

    if ws.row_values(1)[:len(HEADERS)] != HEADERS:
        # Não sobrescreve o cabeçalho: isso desalinharia os dados antigos.
        raise SystemExit(
            f"O cabeçalho da aba '{SHEET_TAB}' não está no formato esperado ({HEADERS}). "
            "Rode create_historico_meta.py (ele insere a coluna 'conta' sem desalinhar nada)."
        )

    return ws


def _existing_keys(ws):
    values = ws.col_values(1)
    return set(values[1:]) if len(values) > 1 else set()


def write_rows(rows):
    ws = _get_worksheet()
    existing = _existing_keys(ws)

    new_rows = [row for row in rows if row[0] not in existing]

    if not new_rows:
        print("Nenhum evento novo para gravar.")
        return 0

    for i in range(0, len(new_rows), 500):
        ws.append_rows(
            new_rows[i:i + 500],
            value_input_option="USER_ENTERED",
        )

    print(f"{len(new_rows)} novos eventos gravados na aba '{SHEET_TAB}'.")
    return len(new_rows)


def main():
    since, until = _dates_from_env()

    rows, falhas = [], []
    for nome_conta, account_id in CONTAS.items():
        print(f"\n=== {nome_conta} (act_{account_id}): {since} até {until}")
        try:
            activities = fetch_activities(account_id, since, until)
        except Exception as e:
            # Uma conta com problema não impede a outra de ser gravada.
            print(f"  ERRO na conta {nome_conta}: {e}")
            falhas.append(nome_conta)
            continue
        print(f"Total retornado pela API: {len(activities)}")
        rows.extend(_to_row(item, nome_conta) for item in activities)

    # Ordena por data (dd/mm/aaaa -> aaaa-mm-dd) e hora
    rows.sort(key=lambda row: ("/".join(reversed(row[2].split("/"))), row[3], row[0]))
    write_rows(rows)

    if falhas:
        raise SystemExit(f"Histórico não lido para: {', '.join(falhas)}")


if __name__ == "__main__":
    main()
