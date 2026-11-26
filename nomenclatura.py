"""
Regras de nomenclatura dos anúncios (funções puras, sem chamar API).

Padrão:  ADS{nnn} [TAG] {tema} — {carro} - {placa/variação}
Ex.:     ADS131 [SEMINOVOS] Feirão de Seminovos — Hatch - DEF4G56
         ADS013 [0KM] Ofertas de Verão — Institucional - Estático
         ADS001 [ASSINATURA] SUV Compacto            (sem tema e sem complemento)

- nnn: sequência por CONJUNTO (maior ADS do conjunto + 1, 3 dígitos).
- TAG: texto entre colchetes do nome do conjunto ("CJ00 [PCD] ..." -> PCD);
  se o conjunto não tiver colchetes, usa a tag padrão da categoria.
- tema: sazonal (ex.: 'Feirão de Seminovos', 'Mega Feirão'). Coluna 'tema' da linha;
  se vazia, o tema atual da categoria na aba 'categorias'.
- carro/placa: vêm da coluna 'peca'. Se for uma placa, o carro é lido do
  nome do arquivo no Drive (ex.: 'hatch_ABC1D23_10_26.png' -> 'Hatch').
"""
import os
import re

# Placa antiga (ABC1234) ou Mercosul (ABC1D23)
REGEX_PLACA = re.compile(r"^[A-Z]{3}\d[A-Z0-9]\d{2}$", re.IGNORECASE)
REGEX_ADS = re.compile(r"\bADS\s*0*(\d+)", re.IGNORECASE)
PREFIXOS_FORMATO = {"post", "square", "quadrado", "feed", "st", "story", "stories", "reels"}


def eh_placa(texto) -> bool:
    return bool(REGEX_PLACA.match(str(texto or "").strip()))


def tag_do_conjunto(nome_conjunto) -> str | None:
    """'CJ00 [SEMINOVOS] Cidades atendidas - SUV' -> 'SEMINOVOS'."""
    m = re.search(r"\[(.*?)\]", str(nome_conjunto or ""))
    return m.group(1).strip() if m and m.group(1).strip() else None


def maior_numero_ads(nomes) -> int:
    """Maior número 'ADSnnn' entre os nomes de anúncios (0 se nenhum)."""
    numeros = [int(m.group(1)) for n in nomes for m in [REGEX_ADS.search(str(n or ""))] if m]
    return max(numeros, default=0)


def _formatar_palavra(palavra: str) -> str:
    if any(c.isdigit() for c in palavra):
        return palavra.upper()          # hb20 -> HB20, x1 -> X1
    return palavra[:1].upper() + palavra[1:].lower()


def inferir_carro(nome_arquivo: str, placa: str) -> str | None:
    """Pega as palavras do nome do arquivo que vêm antes da placa, sem o
    prefixo de formato. 'st_suv_compacto_GHI7J89_09_26.png' -> 'Suv Compacto'."""
    base = os.path.splitext(str(nome_arquivo or ""))[0]
    tokens = [t for t in re.split(r"[_\s]+", base) if t]
    posicao = next((i for i, t in enumerate(tokens) if t.lower() == str(placa).lower()), None)
    if posicao is None:
        return None
    antes = [t for t in tokens[:posicao] if t.lower() not in PREFIXOS_FORMATO and not t.isdigit()]
    if not antes:
        return None
    return " ".join(_formatar_palavra(p) for p in antes)


def montar_nome(numero: int, tag: str, tema: str, carro: str, complementos=()) -> str:
    corpo = f"{tema.strip()} — {carro.strip()}" if str(tema or "").strip() else carro.strip()
    extra = " - ".join(str(c).strip() for c in complementos if str(c or "").strip())
    nome = f"ADS{int(numero):03d} [{tag.strip()}] {corpo}"
    return f"{nome} - {extra}" if extra else nome


def proximo_nome_conjunto(nome: str) -> str:
    """'... - SUV' -> '... - SUV 02';  '... - SUV 02' -> '... - SUV 03';  'SUV 2' -> 'SUV 3'."""
    nome = str(nome).rstrip()
    m = re.search(r"^(.*\s)(\d+)$", nome)
    if m:
        prefixo, numero = m.group(1), m.group(2)
        return f"{prefixo}{int(numero) + 1:0{len(numero)}d}"
    return f"{nome} 02"
