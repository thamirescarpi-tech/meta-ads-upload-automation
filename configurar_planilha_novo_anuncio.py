"""
Prepara a planilha. Seguro para rodar mais de uma vez:

- Cria as abas 'categorias' (categoria -> conta, tema, tag) e 'formatos'
  (formato -> texto no nome, anúncio de referência) se ainda não existirem.
  Se já existirem, não mexe nos valores.
- Remove das abas 'novo_anuncio' e 'categorias' a coluna
  id_anuncio_referencia_otimizacoes (o anúncio de referência agora vem do
  formato escolhido em 'variacao').
- Acrescenta na aba 'novo_anuncio' as colunas que faltam (categoria, conta,
  id_conjunto_modelo, orcamento_diario, tema, peca, variacao) NA POSIÇÃO CERTA,
  inserindo colunas — nenhum dado existente é apagado ou desalinhado.
- Preenche 'conta' das linhas antigas com a conta interna.
- Cria os menus suspensos (categoria, formato, conta, Nova/Existente, CTA), formata
  as colunas de ID como texto e pinta de cinza o cabeçalho das colunas que
  o robô preenche sozinho.

Uso:
    python configurar_planilha_novo_anuncio.py
"""
from contas import CONTA_COOPERADA, CONTA_INTERNA, CONTAS
from planilha import (
    ABA,
    ABA_CATEGORIAS,
    ABA_FORMATOS,
    COLUNAS_ID,
    COLUNAS_REMOVIDAS,
    HEADER,
    HEADER_CATEGORIAS,
    HEADER_FORMATOS,
    abrir_planilha,
    letra_coluna,
    mapa_colunas,
)

OPCOES_CTA = [
    "LEARN_MORE", "GET_OFFER", "SHOP_NOW", "SIGN_UP", "CONTACT_US",
    "GET_QUOTE", "WHATSAPP_MESSAGE", "SEND_MESSAGE", "CALL_NOW",
    "APPLY_NOW", "DOWNLOAD", "SUBSCRIBE",
]
OPCOES_STATUS = ["Nova", "Existente"]
LINHAS_COM_VALIDACAO = 1000

# Colunas que o robô preenche sozinho (cabeçalho em cinza na planilha)
COLUNAS_AUTOMATICAS = ["nome_anuncio", "status", "resultado"]
# 'conta' não é mais só automática: vazia = conta padrão da categoria;
# preenchida = a conta escolhida vale (cabeçalho volta ao branco).
COLUNAS_ESCOLHA = ["conta"]

REF_PADRAO = "120000000000000001"  # anúncio de referência usado até hoje em todas as linhas

# Valores iniciais das abas de configuração (só usados quando a aba ainda não existe)
CATEGORIAS_INICIAIS = [
    ["Seminovos", CONTA_INTERNA, "", "SEMINOVOS"],
    ["Consórcio", CONTA_INTERNA, "", "CONSÓRCIO"],
    ["Assinatura", CONTA_INTERNA, "", "ASSINATURA"],
    ["LOCAÇÃO", CONTA_INTERNA, "", "LOCACAO"],
    ["0Km", CONTA_COOPERADA, "", "0KM"],
    ["Venda Direta", CONTA_COOPERADA, "Venda Direta", "DIRETA"],
    ["Pós-venda", CONTA_COOPERADA, "", "PÓS-VENDA"],
]
FORMATOS_INICIAIS = [
    ["Imagem única", "Estático", REF_PADRAO],
    ["Vídeo", "Vídeo", ""],
    ["Carrossel", "Carrossel", ""],
]


def _dropdown(sheet_id, coluna_index0, opcoes):
    return {
        "setDataValidation": {
            "range": {
                "sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": LINHAS_COM_VALIDACAO,
                "startColumnIndex": coluna_index0, "endColumnIndex": coluna_index0 + 1,
            },
            "rule": {
                "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": v} for v in opcoes]},
                "showCustomUi": True,
                "strict": True,
            },
        }
    }


def _formato_texto(sheet_id, coluna_index0):
    return {
        "repeatCell": {
            "range": {
                "sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": LINHAS_COM_VALIDACAO,
                "startColumnIndex": coluna_index0, "endColumnIndex": coluna_index0 + 1,
            },
            "cell": {"userEnteredFormat": {"numberFormat": {"type": "TEXT"}}},
            "fields": "userEnteredFormat.numberFormat",
        }
    }


def _dropdown_intervalo(sheet_id, coluna_index0, intervalo):
    regra = _dropdown(sheet_id, coluna_index0, [])
    regra["setDataValidation"]["rule"]["condition"] = {
        "type": "ONE_OF_RANGE", "values": [{"userEnteredValue": f"={intervalo}"}],
    }
    return regra


def _cabecalho_cinza(sheet_id, coluna_index0, cor=None):
    cor = cor or {"red": 0.85, "green": 0.85, "blue": 0.85}
    return {
        "repeatCell": {
            "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1,
                      "startColumnIndex": coluna_index0, "endColumnIndex": coluna_index0 + 1},
            "cell": {"userEnteredFormat": {"backgroundColor": cor}},
            "fields": "userEnteredFormat.backgroundColor",
        }
    }


def _criar_aba_config(sheet, aba, cabecalho, linhas_iniciais, colunas_texto=()):
    """Cria a aba de configuração com os valores iniciais, se ainda não existir."""
    try:
        ws = sheet.worksheet(aba)
        print(f"Aba '{aba}' já existe — mantida como está.")
    except Exception:
        ws = sheet.add_worksheet(title=aba, rows=50, cols=len(cabecalho))
        ws.update(range_name="A1", values=[cabecalho] + linhas_iniciais, value_input_option="RAW")
        ws.freeze(rows=1)
        print(f"Aba '{aba}' criada com {len(linhas_iniciais)} linha(s).")
    col = mapa_colunas(ws.row_values(1))
    requests = [_formato_texto(ws.id, col[c] - 1) for c in colunas_texto if c in col]
    if "conta" in col:
        requests.append(_dropdown(ws.id, col["conta"] - 1, list(CONTAS)))
    if requests:
        sheet.batch_update({"requests": requests})


def configurar_abas_de_config(sheet):
    _criar_aba_config(sheet, ABA_CATEGORIAS, HEADER_CATEGORIAS, CATEGORIAS_INICIAIS)
    remover_colunas_antigas(sheet, sheet.worksheet(ABA_CATEGORIAS))
    _criar_aba_config(sheet, ABA_FORMATOS, HEADER_FORMATOS, FORMATOS_INICIAIS,
                      colunas_texto=["id_anuncio_referencia_otimizacoes"])


def remover_colunas_antigas(sheet, ws, nomes=COLUNAS_REMOVIDAS):
    """Apaga da aba as colunas que saíram (o anúncio de referência agora vem
    do formato, na aba 'formatos'). Não faz nada se a coluna já não existir."""
    for nome in nomes:
        cabecalho = [str(c).strip() for c in ws.row_values(1)]
        if nome in cabecalho:
            indice = cabecalho.index(nome)
            sheet.batch_update({"requests": [{"deleteDimension": {"range": {
                "sheetId": ws.id, "dimension": "COLUMNS", "startIndex": indice, "endIndex": indice + 1,
            }}}]})
            print(f"Coluna '{nome}' removida da aba '{ws.title}' (agora vem da aba '{ABA_FORMATOS}').")


def planejar_insercoes(atual: list[str]) -> list[tuple[int, str]]:
    """Calcula onde inserir cada coluna nova (índice começando em 0), logo
    depois da coluna que vem antes dela em HEADER. Devolve [(posição, nome)]
    na ordem em que as inserções devem ser feitas."""
    atual = [str(c).strip() for c in atual]
    insercoes = []
    for i, nome in enumerate(HEADER):
        if nome in atual:
            continue
        anterior = next((HEADER[j] for j in range(i - 1, -1, -1) if HEADER[j] in atual), None)
        posicao = atual.index(anterior) + 1 if anterior else 0
        atual.insert(posicao, nome)
        insercoes.append((posicao, nome))
    return insercoes


def main():
    sheet = abrir_planilha()
    configurar_abas_de_config(sheet)
    try:
        ws = sheet.worksheet(ABA)
    except Exception:
        ws = sheet.add_worksheet(title=ABA, rows=LINHAS_COM_VALIDACAO, cols=len(HEADER))
        ws.update(range_name="A1", values=[HEADER])

    remover_colunas_antigas(sheet, ws)
    cabecalho = ws.row_values(1)
    linhas_existentes = len(ws.col_values(1))  # inclui cabeçalho

    # 1. Inserir colunas que faltam, uma por vez, na posição certa
    for posicao, nome in planejar_insercoes(cabecalho):
        sheet.batch_update({"requests": [{
            "insertDimension": {
                "range": {"sheetId": ws.id, "dimension": "COLUMNS", "startIndex": posicao, "endIndex": posicao + 1},
                "inheritFromBefore": posicao > 0,
            }
        }]})
        ws.update(range_name=f"{letra_coluna(posicao + 1)}1", values=[[nome]], value_input_option="RAW")
        print(f"Coluna '{nome}' inserida na posição {letra_coluna(posicao + 1)}.")

    cabecalho = ws.row_values(1)
    col = mapa_colunas(cabecalho)

    # 2. Linhas antigas sem conta -> conta interna (a única usada até agora)
    valores_conta = ws.col_values(col["conta"])
    valores_anuncio = ws.col_values(col["nome_anuncio"])
    total = max(len(valores_anuncio), linhas_existentes)
    preencher = []
    for linha in range(2, total + 1):
        conta = valores_conta[linha - 1] if linha - 1 < len(valores_conta) else ""
        anuncio = valores_anuncio[linha - 1] if linha - 1 < len(valores_anuncio) else ""
        if anuncio.strip() and not conta.strip():
            preencher.append(linha)
    if preencher:
        letra = letra_coluna(col["conta"])
        ws.batch_update(
            [{"range": f"{letra}{l}", "values": [[CONTA_INTERNA]]} for l in preencher],
            value_input_option="RAW",
        )
        print(f"{len(preencher)} linha(s) antiga(s) marcadas com a conta '{CONTA_INTERNA}'.")

    # 3. Menus suspensos e formato texto nas colunas de ID
    requests = [
        _dropdown_intervalo(ws.id, col["categoria"] - 1, f"{ABA_CATEGORIAS}!$A$2:$A$50"),
        _dropdown_intervalo(ws.id, col["variacao"] - 1, f"{ABA_FORMATOS}!$A$2:$A$20"),
        _dropdown(ws.id, col["conta"] - 1, list(CONTAS)),
        _dropdown(ws.id, col["status_campanha"] - 1, OPCOES_STATUS),
        _dropdown(ws.id, col["status_conjunto"] - 1, OPCOES_STATUS),
        _dropdown(ws.id, col["cta"] - 1, OPCOES_CTA),
    ]
    requests += [_formato_texto(ws.id, col[c] - 1) for c in COLUNAS_ID]
    requests += [_cabecalho_cinza(ws.id, col[c] - 1) for c in COLUNAS_AUTOMATICAS]
    branco = {"red": 1, "green": 1, "blue": 1}
    requests += [_cabecalho_cinza(ws.id, col[c] - 1, branco) for c in COLUNAS_ESCOLHA if c in col]
    sheet.batch_update({"requests": requests})
    print("Aba 'novo_anuncio' pronta: colunas, menus (categoria, formato, conta, status, CTA) e IDs como texto.")


if __name__ == "__main__":
    main()
