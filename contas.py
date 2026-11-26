"""
Configuração central: contas de anúncio, categorias e pastas do Drive.

Só precisa mudar quando surgir uma conta de anúncio nova ou trocar a pasta
raiz dos criativos no Drive. Na planilha, as contas aparecem só pelo NOME;
o ID vem daqui.
"""
import re
import unicodedata

# Nome da conta (exatamente como aparece no menu da planilha) -> ID da conta
CONTAS = {
    "CA - Cliente interna": "111111111111111",
    "CA - Cliente (Mídia Cooperada)": "2222222222222222",
}

CONTA_INTERNA = "CA - Cliente interna"
CONTA_COOPERADA = "CA - Cliente (Mídia Cooperada)"

# A conta de cada categoria (0Km, Seminovos...) fica na aba "categorias" da
# planilha, escolhida pelo NOME da conta.

# Pasta do Drive que contém uma subpasta por campanha
# (0Km, Venda direta, Seminovos, LOCAÇÃO, Assinatura...). Cada subpasta tem
# dentro uma pasta "Publicados".
PASTA_RAIZ_CRIATIVOS = "ID_DA_PASTA_RAIZ_NO_DRIVE"


def normalizar(texto) -> str:
    """'PÓS-VENDA' -> 'pos venda'; '0Km' -> '0km'; 'Venda  Direta' -> 'venda direta'."""
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c)).lower()
    texto = re.sub(r"[-_/]+", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


def resolver_conta(nome_conta) -> tuple[str, str]:
    """Recebe o nome escolhido na planilha e devolve (nome, id).
    Falha com mensagem clara se estiver vazio ou com nome desconhecido."""
    nome = str(nome_conta or "").strip()
    if not nome:
        raise ValueError(
            "Coluna 'conta' vazia. Escolha a conta no menu da planilha "
            f"({' ou '.join(CONTAS)})."
        )
    for nome_cadastrado, conta_id in CONTAS.items():
        if normalizar(nome_cadastrado) == normalizar(nome):
            return nome_cadastrado, conta_id
    raise ValueError(
        f"Conta '{nome}' não está cadastrada em contas.py. "
        f"Opções válidas: {', '.join(CONTAS)}."
    )
