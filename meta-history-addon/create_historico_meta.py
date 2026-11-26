"""
Cria/configura a aba de histórico da Meta Ads no Google Sheets.

Seguro para rodar sempre (o workflow roda antes de cada coleta):
- Aba nova: cria com o cabeçalho completo.
- Aba antiga sem a coluna 'conta': INSERE a coluna logo depois de
  'event_key' (os dados existentes andam junto, nada desalinha) e marca as
  linhas antigas com a conta interna — era a única conta lida até agora.

Uso:
    python create_historico_meta.py
"""

import os
import sys

import gspread
from google.oauth2.service_account import Credentials

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from contas import CONTA_INTERNA  # noqa: E402

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
SHEET_ID = os.environ["GOOGLE_SHEET_ID"]
GOOGLE_CREDS_FILE = os.environ["GOOGLE_SHEETS_CREDENTIALS_FILE"]
TAB_NAME = os.environ.get("META_HISTORY_TAB", "historico_meta")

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
HEADERS_ANTIGOS = [h for h in HEADERS if h != "conta"]


def main():
    creds = Credentials.from_service_account_file(GOOGLE_CREDS_FILE, scopes=SCOPES)
    spreadsheet = gspread.authorize(creds).open_by_key(SHEET_ID)

    try:
        ws = spreadsheet.worksheet(TAB_NAME)
        print(f"Aba '{TAB_NAME}' já existe.")
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=TAB_NAME, rows=1000, cols=len(HEADERS))
        print(f"Aba '{TAB_NAME}' criada.")

    atual = ws.row_values(1)

    if atual[:len(HEADERS)] == HEADERS:
        print("Cabeçalho já está atualizado (com a coluna 'conta').")

    elif atual[:len(HEADERS_ANTIGOS)] == HEADERS_ANTIGOS:
        # Migração: inserir a coluna B 'conta' e preencher as linhas antigas
        spreadsheet.batch_update({"requests": [{
            "insertDimension": {
                "range": {"sheetId": ws.id, "dimension": "COLUMNS", "startIndex": 1, "endIndex": 2},
                "inheritFromBefore": True,
            }
        }]})
        ultima_linha = len(ws.col_values(1))
        ws.update(range_name="B1", values=[["conta"]], value_input_option="RAW")
        if ultima_linha >= 2:
            ws.update(
                range_name=f"B2:B{ultima_linha}",
                values=[[CONTA_INTERNA]] * (ultima_linha - 1),
                value_input_option="RAW",
            )
        print(f"Coluna 'conta' inserida; {max(ultima_linha - 1, 0)} evento(s) antigo(s) marcados como '{CONTA_INTERNA}'.")

    elif not any(c.strip() for c in atual):
        ws.update(range_name="A1", values=[HEADERS])
        print("Cabeçalho configurado.")

    else:
        raise SystemExit(
            f"Cabeçalho inesperado na aba '{TAB_NAME}': {atual}. Não alterei nada para não "
            "desalinhar os dados — confira a aba manualmente."
        )

    ws.freeze(rows=1)


if __name__ == "__main__":
    main()
