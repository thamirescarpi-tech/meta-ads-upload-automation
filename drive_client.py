"""
Acesso ao Google Drive, usando a mesma conta de serviço do Google Sheets
(só precisa habilitar a API do Drive pra ela e compartilhar as pastas).

Casamento de arquivo com anúncio:
- O nome do anúncio termina com um código (ex: "... - JKL1M23").
- O arquivo de imagem tem esse mesmo código como um "pedaço" separado por
  "_" no nome (ex: "post_renegade_JKL1M23_07_26.png").
- O primeiro pedaço do nome do arquivo (antes do primeiro "_") diz o
  formato: "post"/"square"/"quadrado"/"feed" = quadrado (1080x1080);
  "st"/"story"/"stories"/"reels" = story (1920x1080).
"""
import io
import os
import re

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from PIL import Image

SCOPES = ["https://www.googleapis.com/auth/drive"]

PREFIXOS_QUADRADO = {"post", "square", "quadrado", "feed"}
PREFIXOS_STORY = {"st", "story", "stories", "reels"}

EXTENSOES_VIDEO = {".mp4", ".mov", ".m4v"}

# Tolerância pra considerar a proporção "quadrada" (1:1) ou "story" (16:9 vertical/deitado,
# conforme o padrão desta conta: 1920x1080). Comparamos por proporção, não pixel exato,
# pra aceitar variações de resolução do mesmo formato (ex: 1200x1200 também é quadrado).
# Tolerância pra considerar a proporção "quadrada" (1:1) ou "story" (vertical,
# padrão desta conta: 1080 de largura x 1920 de altura). Comparamos por
# proporção, não pixel exato, pra aceitar variações de resolução do mesmo
# formato (ex: 1200x1200 também é quadrado).
TOLERANCIA_PROPORCAO = 0.08
PROPORCAO_QUADRADO = 1.0
PROPORCAO_STORY = 1080 / 1920  # vertical (9:16) — largura menor que altura


def _formato_por_proporcao(largura: int, altura: int) -> str | None:
    if not largura or not altura:
        return None
    proporcao = largura / altura
    if abs(proporcao - PROPORCAO_QUADRADO) <= TOLERANCIA_PROPORCAO:
        return "quadrado"
    if abs(proporcao - PROPORCAO_STORY) <= TOLERANCIA_PROPORCAO:
        return "story"
    return None


def _extensao(nome_arquivo: str) -> str:
    return os.path.splitext(nome_arquivo)[1].lower()


def _formato_por_dimensao(conteudo_bytes: bytes) -> str | None:
    """Abre a imagem e decide o formato pela proporção real largura/altura,
    em vez de confiar no nome do arquivo (que varia de designer pra designer)."""
    try:
        with Image.open(io.BytesIO(conteudo_bytes)) as img:
            largura, altura = img.size
    except Exception:
        return None
    return _formato_por_proporcao(largura, altura)


def get_drive_service():
    creds = Credentials.from_service_account_file(
        os.environ["GOOGLE_SHEETS_CREDENTIALS_FILE"], scopes=SCOPES
    )
    return build("drive", "v3", credentials=creds)


def extrair_codigo(nome_anuncio: str) -> str | None:
    """Pega o código no final do nome do anúncio, depois do último '-'.
    Ex: 'ADS133 [SEMINOVOS] Melhor negócio — Renegade - JKL1M23' -> 'JKL1M23'
    Devolve None se não achar esse padrão (ex: anúncios 0KM sem código)."""
    match = re.search(r"-\s*([A-Za-z0-9]+)\s*$", nome_anuncio.strip())
    return match.group(1) if match else None


def _formato_do_nome_arquivo(nome_arquivo: str) -> str | None:
    """Tenta pelo nome do arquivo primeiro (mais rápido, não precisa baixar nada)."""
    primeiro_token = nome_arquivo.split("_")[0].lower()
    if primeiro_token in PREFIXOS_QUADRADO:
        return "quadrado"
    if primeiro_token in PREFIXOS_STORY:
        return "story"
    return None


def buscar_criativos(pasta_id: str, codigo: str) -> dict:
    """Procura na pasta do Drive por arquivos cujo nome contenha o código
    como um token separado por '_' ou '.'. Devolve
    {'quadrado': {'id':..., 'name':...} | None, 'story': {...} | None}.

    Primeiro tenta identificar o formato pelo nome do arquivo (mais rápido).
    Se o nome não der pista nenhuma, baixa o arquivo e decide pela
    proporção real da imagem (largura/altura) — cobre os casos em que
    designers diferentes não seguem o mesmo padrão de nomenclatura."""
    service = get_drive_service()
    query = f"'{pasta_id}' in parents and trashed = false"
    resultado = service.files().list(q=query, fields="files(id, name)", pageSize=1000).execute()

    encontrados = {"quadrado": None, "story": None}
    for arquivo in resultado.get("files", []):
        nome = arquivo["name"]
        tokens = re.split(r"[_.\s-]", nome)
        if not any(t.lower() == codigo.lower() for t in tokens):
            continue

        if _extensao(nome) in EXTENSOES_VIDEO:
            # Vídeo: um arquivo só serve pra feed e reels — não precisa de par
            encontrados["quadrado"] = encontrados["quadrado"] or arquivo
            encontrados["story"] = encontrados["story"] or arquivo
            continue

        formato = _formato_do_nome_arquivo(nome)
        if not formato:
            conteudo = baixar_arquivo(arquivo["id"])
            formato = _formato_por_dimensao(conteudo)
        if formato:
            encontrados[formato] = arquivo

    return encontrados


# ---------------------------------------------------------------------------
# Correspondência sem código (0KM, LOCAÇÃO, institucionais): agrupa os arquivos
# da pasta pelo "nome base" (sem dimensão/formato) e escolhe o grupo com mais
# palavras em comum com o nome do anúncio.
# ---------------------------------------------------------------------------

PALAVRAS_VIDEO = {"video", "vídeo", "filme"}
REGEX_DIMENSAO = re.compile(r"\d{3,4}\s*[xX]\s*\d{3,4}")


def _sem_acento(texto: str) -> str:
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def _tokenizar(texto: str) -> set:
    texto = _sem_acento(texto).lower()
    texto = REGEX_DIMENSAO.sub(" ", texto)
    texto = re.sub(r"[\[\]_+.,]", " ", texto).replace("-", " ")
    tokens = [t for t in texto.split() if t and not t.isdigit()]
    return {t for t in tokens if t not in PREFIXOS_QUADRADO | PREFIXOS_STORY}


def _base_limpa_do_arquivo(nome_arquivo: str) -> str:
    """Nome do arquivo sem extensão, dimensão e palavra de formato — usado
    pra agrupar o par quadrado/story (ou o vídeo) que pertence ao mesmo criativo."""
    nome = os.path.splitext(nome_arquivo)[0]
    nome = _sem_acento(nome).lower()
    nome = REGEX_DIMENSAO.sub("", nome)
    tokens = re.split(r"[_\-+.\s]", nome)
    tokens = [t for t in tokens if t and t not in (PREFIXOS_QUADRADO | PREFIXOS_STORY) and not t.isdigit()]
    return " ".join(sorted(tokens))


def _extrair_produto(nome_anuncio: str) -> str:
    """Pega o texto depois do último separador ('-' ou '—'). Serve de dica
    extra pro fallback por nome (o código, quando existe, já foi tratado
    separadamente por extrair_codigo)."""
    partes = re.split(r"[-—]", nome_anuncio.strip())
    return partes[-1].strip() if partes else nome_anuncio


def buscar_criativos_por_nome(pasta_id: str, nome_anuncio: str) -> dict:
    """Fallback pra anúncios sem código de placa (0KM, LOCAÇÃO, institucionais)."""
    service = get_drive_service()
    query = f"'{pasta_id}' in parents and trashed = false"
    resultado = service.files().list(q=query, fields="files(id, name)", pageSize=1000).execute()
    arquivos = resultado.get("files", [])

    produto = _extrair_produto(nome_anuncio)
    tokens_anuncio = _tokenizar(nome_anuncio) | _tokenizar(produto)

    familias = {}
    for arquivo in arquivos:
        base = _base_limpa_do_arquivo(arquivo["name"])
        familias.setdefault(base, []).append(arquivo)

    # Caso especial: anúncio de vídeo institucional/campanha (sem produto específico)
    if _sem_acento(produto).lower().strip() in PALAVRAS_VIDEO:
        for base, arquivos_familia in familias.items():
            if not any(_extensao(a["name"]) in EXTENSOES_VIDEO for a in arquivos_familia):
                continue
            tokens_familia = _tokenizar(base)
            if tokens_anuncio & tokens_familia:  # pelo menos 1 palavra de contexto em comum
                arquivo_video = next(a for a in arquivos_familia if _extensao(a["name"]) in EXTENSOES_VIDEO)
                return {"quadrado": arquivo_video, "story": arquivo_video}
        raise RuntimeError(
            f"Anúncio '{nome_anuncio}' parece ser de vídeo, mas não achei nenhum arquivo de "
            "vídeo na pasta com alguma palavra em comum (categoria/mês) com o nome do anúncio."
        )

    melhor_base, melhor_score, empate = None, 0.0, False
    for base, arquivos_familia in familias.items():
        tokens_familia = _tokenizar(base)
        if not tokens_familia:
            continue
        uniao = tokens_anuncio | tokens_familia
        score = len(tokens_anuncio & tokens_familia) / len(uniao) if uniao else 0
        if score > melhor_score:
            melhor_base, melhor_score, empate = base, score, False
        elif score == melhor_score and score > 0:
            empate = True

    if not melhor_base or melhor_score < 0.3:
        raise RuntimeError(
            f"Não achei um criativo com confiança pro anúncio '{nome_anuncio}' "
            f"(produto identificado: '{produto}'). Melhor tentativa: '{melhor_base}' "
            f"(confiança {melhor_score:.0%}). Confira o nome dos arquivos na pasta."
        )
    if empate:
        raise RuntimeError(
            f"Mais de um grupo de arquivos bateu igualmente com o anúncio '{nome_anuncio}'. "
            "Não vou arriscar escolher errado — deixe o nome do arquivo mais específico."
        )

    arquivos_familia = familias[melhor_base]
    encontrados = {"quadrado": None, "story": None}
    for arquivo in arquivos_familia:
        nome = arquivo["name"]
        if _extensao(nome) in EXTENSOES_VIDEO:
            encontrados["quadrado"] = encontrados["quadrado"] or arquivo
            encontrados["story"] = encontrados["story"] or arquivo
            continue

        formato = _formato_do_nome_arquivo(nome)
        if not formato:
            m = REGEX_DIMENSAO.search(nome)
            if m:
                largura, altura = re.split(r"[xX]", m.group().replace(" ", ""))
                formato = _formato_por_proporcao(int(largura), int(altura))
        if not formato:
            conteudo = baixar_arquivo(arquivo["id"])
            formato = _formato_por_dimensao(conteudo)
        if formato:
            encontrados[formato] = arquivo

    faltando = [k for k, v in encontrados.items() if not v]
    if faltando:
        raise RuntimeError(
            f"Achei o grupo certo ('{melhor_base}') mas faltou identificar o formato de "
            f"{faltando}. Arquivos do grupo: {[a['name'] for a in arquivos_familia]}"
        )
    return encontrados


# ---------------------------------------------------------------------------
# Pastas por categoria
# ---------------------------------------------------------------------------

# Pastas já conhecidas (IDs fixos, não dependem de listar a pasta raiz).
# Chave = categoria normalizada (ver contas.normalizar). Opcional: categorias
# fora daqui são encontradas listando as subpastas da pasta raiz.
# Exemplo:
#   "seminovos": {"origem": "<ID_DA_PASTA>", "publicados": "<ID_DA_PASTA>"},
PASTAS_CONHECIDAS: dict[str, dict[str, str]] = {}

MIME_PASTA = "application/vnd.google-apps.folder"


def _listar_subpastas(service, pasta_id: str) -> list[dict]:
    query = f"'{pasta_id}' in parents and mimeType = '{MIME_PASTA}' and trashed = false"
    resultado = service.files().list(
        q=query, fields="files(id, name)", pageSize=1000,
        supportsAllDrives=True, includeItemsFromAllDrives=True,
    ).execute()
    return resultado.get("files", [])


def _categoria_bate_com_pasta(categoria: str, nome_pasta: str) -> bool:
    """'assinatura' bate com 'Assinatura'; 'pos venda' bate com 'Pós-Venda';
    '0km' bate com '0Km'. Compara palavra inteira, nunca pedaço de palavra."""
    from contas import normalizar
    cat, pasta = normalizar(categoria), normalizar(nome_pasta)
    return cat == pasta or pasta.startswith(cat + " ") or cat.startswith(pasta + " ")


def resolver_pastas(categoria: str, pasta_raiz_id: str) -> dict:
    """Devolve {'origem': id, 'publicados': id} da categoria.

    1. Usa os IDs fixos de PASTAS_CONHECIDAS, se a categoria estiver lá.
    2. Senão, procura na pasta raiz uma subpasta com o nome da categoria
       (ex.: criar a pasta 'Pós-Venda' já basta) e, dentro dela, a pasta
       'Publicados' — que é criada automaticamente se não existir."""
    from contas import normalizar
    chave = normalizar(categoria)
    if chave in PASTAS_CONHECIDAS:
        return PASTAS_CONHECIDAS[chave]

    service = get_drive_service()
    try:
        subpastas = _listar_subpastas(service, pasta_raiz_id)
    except Exception as e:
        raise RuntimeError(
            f"Não consegui listar a pasta raiz dos criativos ({pasta_raiz_id}) para achar a "
            f"pasta da categoria '{categoria}'. Compartilhe a pasta raiz com o e-mail da conta "
            f"de serviço (Editor). Detalhe: {e}"
        ) from e

    candidatas = [p for p in subpastas if _categoria_bate_com_pasta(categoria, p["name"])]
    if not candidatas:
        nomes = ", ".join(sorted(p["name"] for p in subpastas)) or "(nenhuma visível)"
        raise ValueError(
            f"Não achei pasta no Drive para a categoria '{categoria}'. Crie uma subpasta com "
            f"esse nome dentro da pasta raiz dos criativos. Pastas encontradas: {nomes}."
        )
    if len(candidatas) > 1:
        raise ValueError(
            f"Mais de uma pasta bate com a categoria '{categoria}': "
            f"{[p['name'] for p in candidatas]}. Deixe só uma ou renomeie."
        )

    origem = candidatas[0]
    publicados = next(
        (p for p in _listar_subpastas(service, origem["id"]) if normalizar(p["name"]) == "publicados"),
        None,
    )
    if not publicados:
        publicados = service.files().create(
            body={"name": "Publicados", "mimeType": MIME_PASTA, "parents": [origem["id"]]},
            fields="id, name", supportsAllDrives=True,
        ).execute()
        print(f"[drive] Pasta 'Publicados' criada dentro de '{origem['name']}'.")

    return {"origem": origem["id"], "publicados": publicados["id"]}


def localizar_criativos(pasta_id: str, nome_anuncio: str) -> tuple[dict, str]:
    """Acha o par quadrado/story (ou o vídeo) do anúncio.
    - Com código no final do nome (placa, ex.: '- JKL1M23'): busca pelo código;
      se não achar nada pelo código, tenta pelo nome do anúncio.
    - Sem código (0KM, Assinatura, institucionais): busca pelo nome.
    Devolve (arquivos, como_foi_encontrado)."""
    codigo = extrair_codigo(nome_anuncio)
    if codigo:
        arquivos = buscar_criativos(pasta_id, codigo)
        if all(arquivos.values()):
            return arquivos, codigo
        faltando_codigo = [k for k, v in arquivos.items() if not v]
        try:
            arquivos = buscar_criativos_por_nome(pasta_id, nome_anuncio)
            return arquivos, f"(código '{codigo}' sem arquivos — casado por nome)"
        except RuntimeError as e:
            raise RuntimeError(
                f"Pelo código '{codigo}' faltou {faltando_codigo}; pelo nome também não deu: {e}"
            ) from e
    return buscar_criativos_por_nome(pasta_id, nome_anuncio), "(sem código — casado por nome)"


def localizar_por_peca(pasta_id: str, peca: str, variacao: str = "") -> tuple[dict, str]:
    """Acha os arquivos a partir da coluna 'peca' (nomes automáticos).
    - Placa (ex.: ABC1D23): procura o par feed/story com a placa no nome.
    - Outro texto (ex.: 'SUV Premium', 'Pneus'): procura pelo nome, junto
      com a variação, se houver (ex.: 'Institucional - Vídeo')."""
    from nomenclatura import eh_placa
    peca = str(peca or "").strip()
    if eh_placa(peca):
        arquivos = buscar_criativos(pasta_id, peca)
        faltando = [k for k, v in arquivos.items() if not v]
        if faltando:
            raise RuntimeError(f"Não achei o(s) arquivo(s) {faltando} com a placa '{peca}' na pasta do Drive.")
        return arquivos, peca.upper()
    texto = f"{peca} - {variacao}" if str(variacao or "").strip() else peca
    return buscar_criativos_por_nome(pasta_id, texto), "(casado por nome)"


def baixar_arquivo(file_id: str) -> bytes:
    service = get_drive_service()
    request = service.files().get_media(fileId=file_id)
    buffer = io.BytesIO()
    downloader = MediaIoBaseDownload(buffer, request)
    concluido = False
    while not concluido:
        _, concluido = downloader.next_chunk()
    return buffer.getvalue()


def mover_para_publicados(file_id: str, pasta_origem_id: str, pasta_publicados_id: str) -> None:
    service = get_drive_service()
    service.files().update(
        fileId=file_id,
        addParents=pasta_publicados_id,
        removeParents=pasta_origem_id,
        fields="id, parents",
    ).execute()
