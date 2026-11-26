"""
Estrutura da aba 'novo_anuncio' (compartilhada pelo processamento e pela
configuração da planilha). O código localiza cada coluna pelo NOME do
cabeçalho, nunca pela posição — então dá pra reordenar colunas sem quebrar.
"""
import os

import gspread
from google.oauth2.service_account import Credentials

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
ABA = "novo_anuncio"

HEADER = [
    "categoria", "conta",
    "status_campanha", "nome_campanha", "id_campanha",
    "status_conjunto", "nome_conjunto", "id_conjunto",
    "id_conjunto_modelo", "orcamento_diario",
    "tema", "peca", "variacao",
    "nome_anuncio", "legenda_anuncio", "cta", "url_destino",
    "status", "resultado",
]

# Aba de configuração: uma linha por categoria de campanha.
ABA_CATEGORIAS = "categorias"
HEADER_CATEGORIAS = ["categoria", "conta", "tema", "tag_padrao"]

# Aba de formatos: a coluna 'variacao' da novo_anuncio só aceita estes formatos;
# cada um tem seu anúncio de referência (otimizações automáticas copiadas dele).
ABA_FORMATOS = "formatos"
HEADER_FORMATOS = ["formato", "nome_no_anuncio", "id_anuncio_referencia_otimizacoes"]
FORMATO_PADRAO = "Imagem única"
COLUNAS_REMOVIDAS = ["id_anuncio_referencia_otimizacoes"]  # agora vem da aba 'formatos'

# Colunas de ID: precisam ficar como TEXTO na planilha (IDs do Meta têm
# 15 a 18 dígitos e o Sheets arredonda números com mais de 15).
COLUNAS_ID = ["id_campanha", "id_conjunto", "id_conjunto_modelo"]


def abrir_planilha():
    creds = Credentials.from_service_account_file(
        os.environ["GOOGLE_SHEETS_CREDENTIALS_FILE"], scopes=SCOPES
    )
    return gspread.authorize(creds).open_by_key(os.environ["GOOGLE_SHEET_ID"])


def mapa_colunas(cabecalho: list[str]) -> dict[str, int]:
    """{'conta': 1, 'status_campanha': 2, ...} — índice de coluna começando em 1."""
    return {str(nome).strip(): i for i, nome in enumerate(cabecalho, start=1) if str(nome).strip()}


def colunas_faltando(cabecalho: list[str]) -> list[str]:
    presentes = set(mapa_colunas(cabecalho))
    return [c for c in HEADER if c not in presentes]


def letra_coluna(indice: int) -> str:
    """1 -> A, 27 -> AA."""
    letras = ""
    while indice:
        indice, resto = divmod(indice - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def _ler_aba_config(sheet, aba: str, chave: str) -> dict[str, dict]:
    from contas import normalizar
    try:
        ws = sheet.worksheet(aba)
    except gspread.WorksheetNotFound:
        raise SystemExit(f"Aba '{aba}' não encontrada. Rode o workflow 'Configurar aba novo_anuncio'.")
    registros = ws.get_all_records(value_render_option="UNFORMATTED_VALUE", numericise_ignore=["all"])
    return {
        normalizar(r[chave]): {k: str(v).strip() for k, v in r.items()}
        for r in registros if str(r.get(chave, "")).strip()
    }


def ler_categorias(sheet) -> dict[str, dict]:
    """Aba 'categorias' -> {categoria normalizada: {categoria, conta, tema, tag_padrao}}."""
    return _ler_aba_config(sheet, ABA_CATEGORIAS, "categoria")


def ler_formatos(sheet) -> dict[str, dict]:
    """Aba 'formatos' -> {formato normalizado: {formato, nome_no_anuncio, id_anuncio_referencia_otimizacoes}}."""
    return _ler_aba_config(sheet, ABA_FORMATOS, "formato")
