"""
Cria um anúncio no Meta a partir de uma linha da aba 'novo_anuncio':

0. A 'categoria' da linha define, pela aba 'categorias': tema e tag do nome,
   pasta do Drive e a conta de anúncio PADRÃO. Se a coluna 'conta' da linha
   estiver preenchida, essa conta tem prioridade (a mesma categoria pode
   subir em contas diferentes).
1. Campanha: usa a existente (id_campanha) ou cria uma nova copiando as
   configurações da campanha do conjunto modelo.
2. Conjunto: usa o existente (id_conjunto) ou cria um novo copiando o
   conjunto modelo. Se o conjunto já tiver 49 anúncios, usa/cria o próximo
   da sequência ('... SUV' -> '... SUV 02'), copiado dele.
3. Nome automático (se 'nome_anuncio' estiver vazio):
   ADS{nnn} [TAG] {tema} — {carro} - {placa/variação}, com nnn = maior ADS
   do conjunto + 1 e tema da linha (ou, se vazio, da aba 'categorias').
   Ver nomenclatura.py.
4. Busca o feed e o story no Drive pela 'peca' (placa ou modelo), sobe e
   monta o criativo (quadrado no feed, story no Stories/Reels).
5. Copia as otimizações automáticas do anúncio de referência do formato
   (coluna 'variacao' -> aba 'formatos').
6. Cria tudo PAUSADO e move os arquivos usados pra 'Publicados'.
"""
import base64
import json
import os
from collections.abc import Mapping

from facebook_business.adobjects.ad import Ad
from facebook_business.adobjects.adaccount import AdAccount
from facebook_business.adobjects.adcreative import AdCreative
from facebook_business.adobjects.adimage import AdImage
from facebook_business.adobjects.adset import AdSet
from facebook_business.adobjects.campaign import Campaign

from contas import PASTA_RAIZ_CRIATIVOS, normalizar, resolver_conta
from drive_client import (
    baixar_arquivo,
    localizar_criativos,
    localizar_por_peca,
    mover_para_publicados,
    resolver_pastas,
)
from planilha import FORMATO_PADRAO
from nomenclatura import (
    eh_placa,
    inferir_carro,
    maior_numero_ads,
    montar_nome,
    proximo_nome_conjunto,
    tag_do_conjunto,
)
from meta_ads_client import init_api

# Maior inteiro que a planilha guarda sem arredondar. IDs do Meta têm 15-18
# dígitos: se a célula virar número, os últimos dígitos se perdem.
_MAIOR_INTEIRO_SEGURO = 2 ** 53


def ler_id(valor, coluna: str) -> str:
    """Lê um ID da planilha como texto. Recusa IDs que a planilha já
    converteu em número (e portanto arredondou)."""
    if valor in (None, ""):
        return ""
    if isinstance(valor, float) or (isinstance(valor, int) and abs(valor) > _MAIOR_INTEIRO_SEGURO):
        if isinstance(valor, float) and valor.is_integer() and abs(valor) < _MAIOR_INTEIRO_SEGURO:
            return str(int(valor))
        raise ValueError(
            f"O ID na coluna '{coluna}' virou número na planilha ({valor!r}) e perdeu dígitos. "
            "Formate a coluna como Texto sem formatação e cole o ID de novo."
        )
    texto = str(valor).strip()
    if texto.endswith(".0"):
        texto = texto[:-2]
    if not texto.isdigit():
        raise ValueError(f"Valor inválido na coluna '{coluna}': {valor!r} (esperava só números).")
    return texto


def ler_orcamento(valor) -> int | None:
    """Converte 'R$ 30,00' / '30' / 30.5 em centavos (o Meta trabalha em centavos)."""
    if valor in (None, ""):
        return None
    if isinstance(valor, (int, float)):
        reais = float(valor)
    else:
        texto = str(valor).replace("R$", "").replace(" ", "").strip()
        if "," in texto:  # formato brasileiro: 1.234,56
            texto = texto.replace(".", "").replace(",", ".")
        try:
            reais = float(texto)
        except ValueError:
            raise ValueError(f"orcamento_diario inválido: {valor!r}. Use só o número, ex.: 30 ou 30,50.")
    if reais <= 0:
        raise ValueError(f"orcamento_diario precisa ser maior que zero (veio {valor!r}).")
    return int(round(reais * 100))


# Campos do creative_features_spec descontinuados pela Marketing API v22+ (jan/2025).
# O bundle 'standard_enhancements' foi substituído por opt-ins individuais e,
# se enviado, gera o erro 3858504 ("O criativo não deve incluir aprimoramentos padrão").
CAMPOS_DESCONTINUADOS_CREATIVE_FEATURES = {"standard_enhancements"}


def _para_dict_puro(obj):
    """Converte objetos do SDK (AdCreativeDegreesOfFreedomSpec, AdCreativeFeaturesSpec
    etc.) em dicts puros do Python, recursivamente.

    IMPORTANTE: o SDK devolve objetos tipados que NÃO passam em isinstance(x, dict),
    o que fazia a sanitização anterior ser pulada silenciosamente."""
    if hasattr(obj, "export_all_data"):
        return _para_dict_puro(obj.export_all_data())
    if isinstance(obj, Mapping):
        return {k: _para_dict_puro(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_para_dict_puro(v) for v in obj]
    return obj


def _sanitizar_degrees_of_freedom(spec):
    """Remove do spec copiado os campos que a API não aceita mais na criação.
    Os recursos individuais (image_touchups, text_optimizations etc.) são mantidos —
    eles são exatamente os 'recursos individuais' que a API pede no lugar do bundle."""
    if not spec:
        return None
    spec = _para_dict_puro(spec)  # dict puro, sem objetos do SDK
    features = spec.get("creative_features_spec")
    if features:
        features = {
            k: v for k, v in features.items()
            if k not in CAMPOS_DESCONTINUADOS_CREATIVE_FEATURES
        }
        spec["creative_features_spec"] = features
    # Verificação final de segurança: o campo NÃO pode estar no payload
    if "standard_enhancements" in json.dumps(spec):
        raise RuntimeError(
            "Sanitização falhou: 'standard_enhancements' ainda presente no "
            f"degrees_of_freedom_spec: {spec}"
        )
    print(f"[sanitização] degrees_of_freedom_spec final (sem standard_enhancements): {json.dumps(spec, ensure_ascii=False)}")
    return spec


def _buscar_otimizacoes_referencia(id_anuncio_referencia: str):
    dados = Ad(id_anuncio_referencia).api_get(fields=["creative"])
    creative_id = dados["creative"]["id"]
    creative_ref = AdCreative(creative_id).api_get(fields=["degrees_of_freedom_spec"])
    return _sanitizar_degrees_of_freedom(creative_ref.get("degrees_of_freedom_spec"))


def _montar_parametro_url(linha: dict) -> str:
    """Monta o UTM usando o primeiro nome disponível: conjunto -> campanha -> anúncio.
    (Quando a linha usa conjunto/campanha existentes, esses nomes podem vir vazios.)"""
    nome = (
        str(linha.get("nome_conjunto") or "").strip()
        or str(linha.get("nome_campanha") or "").strip()
        or str(linha.get("nome_anuncio") or "").strip()
    )
    campanha_param = nome.replace(" ", "_")
    return f"utm_source=meta&utm_medium=cpc&utm_campaign={campanha_param}"


def _obter_instagram_user_id(page_id: str):
    """Descobre a conta do Instagram que representa a empresa nos anúncios.

    Necessário porque os posicionamentos incluem Instagram (erro 1772103 sem isso).
    Ordem de tentativa:
    1. Secret/variável de ambiente META_INSTAGRAM_ACCOUNT_ID (se definida);
    2. Conta IG business conectada à Página (GET /<page_id>?fields=instagram_business_account);
    3. Conta 'page-backed' (sombra) da Página (GET /<page_id>/page_backed_instagram_accounts).
    """
    ig_env = os.environ.get("META_INSTAGRAM_ACCOUNT_ID", "").strip()
    if ig_env:
        print(f"[instagram] Usando META_INSTAGRAM_ACCOUNT_ID do ambiente: {ig_env}")
        return ig_env

    from facebook_business.adobjects.page import Page

    try:
        pagina = Page(page_id).api_get(fields=["instagram_business_account"])
        conta = pagina.get("instagram_business_account")
        if conta and conta.get("id"):
            print(f"[instagram] Conta IG business conectada à Página: {conta['id']}")
            return conta["id"]
    except Exception as e:
        print(f"[instagram] Não consegui ler instagram_business_account da Página: {e}")

    try:
        contas = Page(page_id).get_page_backed_instagram_accounts(fields=["id"])
        for conta in contas:
            if conta.get("id"):
                print(f"[instagram] Usando conta page-backed da Página: {conta['id']}")
                return conta["id"]
    except Exception as e:
        print(f"[instagram] Não consegui obter page_backed_instagram_accounts: {e}")

    return None


def _extrair_hash(imagem) -> str:
    """Extrai o hash da imagem de forma resiliente, cobrindo os dois formatos
    de resposta possíveis do endpoint /adimages:
    1. Objeto AdImage já parseado pelo SDK (campo 'hash' direto).
    2. Dicionário bruto no formato {'images': {'bytes': {'hash': ...}}}.
    """
    # Caso 1: objeto AdImage parseado (comportamento do SDK atual)
    try:
        h = imagem[AdImage.Field.hash]
        if h:
            return h
    except (KeyError, TypeError):
        pass

    # Caso 2: resposta bruta com estrutura {'images': {...}}
    try:
        data = imagem["images"] if "images" in imagem else imagem
        if isinstance(data, dict):
            primeiro = next(iter(data.values()))
            if isinstance(primeiro, dict) and "hash" in primeiro:
                return primeiro["hash"]
    except (KeyError, TypeError, StopIteration):
        pass

    raise RuntimeError(
        f"Não consegui extrair o hash da imagem enviada ao Meta. "
        f"Resposta recebida: {getattr(imagem, '_data', imagem)}"
    )


def _subir_imagem(account, conteudo_bytes: bytes) -> str:
    imagem = account.create_ad_image(params={
        "bytes": base64.b64encode(conteudo_bytes).decode("utf-8")
    })
    return _extrair_hash(imagem)


# ---------------------------------------------------------------------------
# Campanha e conjunto
# ---------------------------------------------------------------------------

CAMPOS_CONJUNTO_MODELO = [
    "account_id", "campaign_id", "name", "targeting", "optimization_goal",
    "billing_event", "bid_strategy", "bid_amount", "promoted_object",
    "destination_type", "attribution_spec", "daily_budget", "lifetime_budget",
]
CAMPOS_CAMPANHA = [
    "account_id", "name", "objective", "buying_type", "bid_strategy",
    "special_ad_categories", "special_ad_category_country",
    "daily_budget", "lifetime_budget",
]


def _mesmo_id_de_conta(a, b) -> bool:
    return str(a or "").replace("act_", "") == str(b or "").replace("act_", "")


def _tem_orcamento(obj) -> bool:
    return bool(obj.get("daily_budget") or obj.get("lifetime_budget"))


def _ler_modelo(modelo_id: str, conta_id: str, conta_nome: str, cache: dict) -> tuple[dict, dict]:
    """Lê um conjunto (e a campanha dele) para servir de modelo. Exige que
    esteja na mesma conta (públicos personalizados e pixel não atravessam contas)."""
    chave = ("modelo", modelo_id)
    if chave not in cache:
        modelo = AdSet(modelo_id).api_get(fields=CAMPOS_CONJUNTO_MODELO)
        if not _mesmo_id_de_conta(modelo.get("account_id"), conta_id):
            raise ValueError(
                f"O conjunto modelo {modelo_id} ('{modelo.get('name')}') é da conta "
                f"act_{modelo.get('account_id')}, mas a linha está na conta '{conta_nome}'. "
                "Use um conjunto modelo da mesma conta."
            )
        campanha_modelo = Campaign(modelo["campaign_id"]).api_get(fields=CAMPOS_CAMPANHA)
        cache[chave] = (_para_dict_puro(modelo), _para_dict_puro(campanha_modelo))
    return cache[chave]


def _buscar_conjunto_modelo(linha: dict, conta_id: str, conta_nome: str, cache: dict) -> tuple[dict, dict]:
    modelo_id = ler_id(linha.get("id_conjunto_modelo"), "id_conjunto_modelo")
    if not modelo_id:
        raise ValueError(
            "Para criar campanha ou conjunto novo, preencha 'id_conjunto_modelo' com o ID de um "
            "conjunto já existente nessa conta. Dele são copiados segmentação (cidades, idade, "
            "públicos), otimização e evento de conversão."
        )
    return _ler_modelo(modelo_id, conta_id, conta_nome, cache)


def _criar_campanha(account, linha, conta_id, conta_nome, cache) -> str:
    nome = str(linha.get("nome_campanha") or "").strip()
    if not nome:
        raise ValueError("status_campanha = Nova, mas 'nome_campanha' está vazio.")

    chave = ("campanha", conta_id, normalizar(nome))
    if chave in cache:  # outra linha desta mesma rodada já criou essa campanha
        return cache[chave]

    _, campanha_modelo = _buscar_conjunto_modelo(linha, conta_id, conta_nome, cache)
    orcamento = ler_orcamento(linha.get("orcamento_diario"))
    cbo = _tem_orcamento(campanha_modelo)

    params = {
        "name": nome,
        "objective": campanha_modelo["objective"],
        "status": "PAUSED",
        "special_ad_categories": campanha_modelo.get("special_ad_categories") or [],
    }
    if campanha_modelo.get("special_ad_category_country"):
        params["special_ad_category_country"] = campanha_modelo["special_ad_category_country"]
    if campanha_modelo.get("buying_type"):
        params["buying_type"] = campanha_modelo["buying_type"]

    if cbo:  # orçamento na campanha (Advantage+ / CBO), igual à campanha do modelo
        if campanha_modelo.get("bid_strategy"):
            params["bid_strategy"] = campanha_modelo["bid_strategy"]
        if orcamento:
            params["daily_budget"] = orcamento
        elif campanha_modelo.get("daily_budget"):
            params["daily_budget"] = int(campanha_modelo["daily_budget"])
        else:
            raise ValueError(
                "A campanha do conjunto modelo usa orçamento vitalício. Preencha "
                "'orcamento_diario' para a campanha nova usar orçamento diário."
            )
    else:  # orçamento nos conjuntos
        params["is_adset_budget_sharing_enabled"] = False

    campanha = account.create_campaign(params=params)
    cache[chave] = campanha["id"]
    print(f"[campanha] Criada '{nome}' ({campanha['id']}) — pausada.")
    return campanha["id"]


def _criar_conjunto(account, linha, campanha_id, conta_id, conta_nome, cache) -> str:
    """Conjunto 'Nova' da planilha: copia o conjunto modelo da linha."""
    nome = str(linha.get("nome_conjunto") or "").strip()
    if not nome:
        raise ValueError("status_conjunto = Nova, mas 'nome_conjunto' está vazio.")
    chave = ("conjunto", campanha_id, normalizar(nome))
    if chave in cache:
        return cache[chave]
    modelo_id = ler_id(linha.get("id_conjunto_modelo"), "id_conjunto_modelo")
    if not modelo_id:
        _buscar_conjunto_modelo(linha, conta_id, conta_nome, cache)  # mensagem de erro padrão
    return _criar_conjunto_de_modelo(
        account, nome, campanha_id, modelo_id, ler_orcamento(linha.get("orcamento_diario")),
        conta_id, conta_nome, cache,
    )


def _criar_conjunto_de_modelo(account, nome, campanha_id, modelo_id, orcamento, conta_id, conta_nome, cache) -> str:
    """Cria um conjunto pausado copiando o conjunto `modelo_id`."""
    chave = ("conjunto", campanha_id, normalizar(nome))
    if chave in cache:
        return cache[chave]

    modelo, campanha_modelo = _ler_modelo(modelo_id, conta_id, conta_nome, cache)
    campanha = Campaign(campanha_id).api_get(fields=["objective", "daily_budget", "lifetime_budget"])
    if campanha.get("objective") != campanha_modelo.get("objective"):
        raise ValueError(
            f"O conjunto modelo é de uma campanha com objetivo {campanha_modelo.get('objective')}, "
            f"mas a campanha de destino tem objetivo {campanha.get('objective')}. "
            "Escolha um conjunto modelo de uma campanha com o mesmo objetivo."
        )

    params = {
        "name": nome,
        "campaign_id": campanha_id,
        "status": "PAUSED",
        "targeting": modelo["targeting"],
        "optimization_goal": modelo["optimization_goal"],
        "billing_event": modelo["billing_event"],
    }
    for campo in ("promoted_object", "destination_type", "attribution_spec"):
        if modelo.get(campo):
            params[campo] = modelo[campo]

    campanha_tem_orcamento = _tem_orcamento(campanha)
    if campanha_tem_orcamento:
        # Orçamento e estratégia de lance ficam na campanha; só o teto de lance
        # (bid_amount) é do conjunto, e só faz sentido se o modelo também era assim.
        if modelo.get("bid_amount") and _tem_orcamento(campanha_modelo):
            params["bid_amount"] = modelo["bid_amount"]
    else:
        if orcamento:
            params["daily_budget"] = orcamento
        elif modelo.get("daily_budget"):
            params["daily_budget"] = int(modelo["daily_budget"])
        else:
            raise ValueError(
                "A campanha de destino não tem orçamento próprio, então o conjunto precisa de "
                "orçamento. Preencha 'orcamento_diario' (em reais)."
            )
        if modelo.get("bid_strategy"):
            params["bid_strategy"] = modelo["bid_strategy"]
        if modelo.get("bid_amount"):
            params["bid_amount"] = modelo["bid_amount"]

    conjunto = account.create_ad_set(params=params)
    cache[chave] = conjunto["id"]
    print(f"[conjunto] Criado '{nome}' ({conjunto['id']}) — pausado.")
    return conjunto["id"]


def _conferir_existente(objeto_cls, objeto_id: str, tipo: str, conta_id: str, conta_nome: str, cache: dict):
    """Confere se a campanha/conjunto existente é mesmo da conta escolhida."""
    chave = ("existente", tipo, objeto_id)
    if chave not in cache:
        try:
            dados = objeto_cls(objeto_id).api_get(fields=["account_id", "name"] + (["campaign_id"] if tipo == "conjunto" else []))
        except Exception as e:
            if "does not exist" in str(e):
                raise ValueError(
                    f"{'A' if tipo == 'campanha' else 'O'} {tipo} {objeto_id} não existe no Meta (ou o token não "
                    "tem acesso). Atenção: arrastar a célula do ID para baixo faz o Sheets somar 1 em "
                    "cada linha — copie (Ctrl+C) e cole (Ctrl+V) o ID em vez de arrastar."
                ) from e
            raise
        cache[chave] = _para_dict_puro(dados)
    dados = cache[chave]
    if not _mesmo_id_de_conta(dados.get("account_id"), conta_id):
        raise ValueError(
            f"{'A' if tipo == 'campanha' else 'O'} {tipo} {objeto_id} ('{dados.get('name')}') é da conta act_{dados.get('account_id')}, "
            f"não da '{conta_nome}'. Confira a coluna 'conta' ou o ID."
        )
    return dados


# ---------------------------------------------------------------------------
# Limite de anúncios por conjunto e numeração
# ---------------------------------------------------------------------------

# O Meta aceita no máximo 50 anúncios por conjunto. Quando o conjunto já tem
# esse número, o anúncio vai para o próximo conjunto da sequência
# ('... SUV' -> '... SUV 02' -> '... SUV 03'), criado a partir dele se não existir.
LIMITE_ANUNCIOS_POR_CONJUNTO = 49

# Formatos que o robô já sabe montar (normalizados). Vídeo e carrossel ainda não.
FORMATOS_SUPORTADOS = {"imagem unica"}


def _anuncios_do_conjunto(conjunto_id: str, cache: dict) -> dict:
    """{'quantidade': n, 'maior_ads': m} do conjunto (lido do Meta uma vez por rodada;
    depois atualizado conforme a rodada cria anúncios nele)."""
    chave = ("anuncios", conjunto_id)
    if chave not in cache:
        nomes = [a.get("name", "") for a in AdSet(conjunto_id).get_ads(fields=["name"], params={"limit": 200})]
        cache[chave] = {"quantidade": len(nomes), "maior_ads": maior_numero_ads(nomes)}
    return cache[chave]


def _conjuntos_da_campanha(campanha_id: str, cache: dict) -> dict:
    """{nome normalizado: {'id', 'name'}} dos conjuntos da campanha."""
    chave = ("conjuntos", campanha_id)
    if chave not in cache:
        cache[chave] = {
            normalizar(c["name"]): {"id": c["id"], "name": c["name"]}
            for c in Campaign(campanha_id).get_ad_sets(fields=["name"], params={"limit": 200})
        }
    return cache[chave]


def _conjunto_com_espaco(account, conjunto_id, nome_conjunto, campanha_id, conta_id, conta_nome, cache):
    """Devolve (id, nome) de um conjunto com menos de LIMITE anúncios,
    seguindo/criando a sequência de conjuntos a partir do informado."""
    atual_id, atual_nome = conjunto_id, nome_conjunto
    for _ in range(50):  # trava de segurança
        if _anuncios_do_conjunto(atual_id, cache)["quantidade"] < LIMITE_ANUNCIOS_POR_CONJUNTO:
            return atual_id, atual_nome
        proximo_nome = proximo_nome_conjunto(atual_nome)
        existente = _conjuntos_da_campanha(campanha_id, cache).get(normalizar(proximo_nome))
        if existente:
            print(f"[limite] '{atual_nome}' está cheio; usando '{existente['name']}'.")
            atual_id, atual_nome = existente["id"], existente["name"]
            continue
        print(f"[limite] '{atual_nome}' está cheio; criando '{proximo_nome}' a partir dele.")
        novo_id = _criar_conjunto_de_modelo(
            account, proximo_nome, campanha_id, atual_id, None, conta_id, conta_nome, cache,
        )
        cache[("anuncios", novo_id)] = {"quantidade": 0, "maior_ads": 0}
        _conjuntos_da_campanha(campanha_id, cache)[normalizar(proximo_nome)] = {"id": novo_id, "name": proximo_nome}
        return novo_id, proximo_nome
    raise RuntimeError(f"Não achei conjunto com espaço a partir de '{nome_conjunto}'.")


# ---------------------------------------------------------------------------
# Fluxo principal
# ---------------------------------------------------------------------------

def criar_anuncio_meta(linha: dict, categorias: dict | None = None, cache: dict | None = None,
                       registrar=None, formatos: dict | None = None) -> dict:
    """`categorias`: aba 'categorias' (categoria -> conta, tema, tag_padrao).
    `formatos`: aba 'formatos' (formato -> nome_no_anuncio, anúncio de referência).
    `cache`: compartilhado entre as linhas da mesma rodada (evita criar a mesma
    campanha/conjunto duas vezes e mantém a numeração ADS em sequência).
    `registrar(coluna, valor)`: grava na planilha, na hora, o que o robô
    preencheu (conta, IDs criados, conjunto usado, nome do anúncio) — assim,
    se algo falhar depois, ao reprocessar a linha nada é duplicado."""
    cache = {} if cache is None else cache
    categorias = categorias or {}
    formatos = formatos or {}
    registrar = registrar or (lambda coluna, valor: None)

    init_api()
    page_id = os.environ["META_PAGE_ID"]
    nome_anuncio = str(linha.get("nome_anuncio") or "").strip()

    # 0. Categoria -> conta, tema, tag (aba 'categorias')
    nome_categoria = str(linha.get("categoria") or "").strip()
    if not nome_categoria:
        raise ValueError("Escolha a 'categoria' da linha (menu). É ela que define conta, pasta do Drive e nome.")
    config = categorias.get(normalizar(nome_categoria))
    if not config:
        raise ValueError(
            f"Categoria '{nome_categoria}' não está na aba 'categorias'. "
            f"Cadastradas: {', '.join(c['categoria'] for c in categorias.values()) or '(nenhuma)'}."
        )
    # Conta: a escolhida na coluna 'conta' da linha tem prioridade (ex.: Pós-venda
    # também na conta interna). Se a célula estiver vazia, usa a conta padrão da
    # categoria (aba 'categorias') e grava esse nome na linha.
    conta_linha = str(linha.get("conta") or "").strip()
    if conta_linha:
        conta_nome, conta_id = resolver_conta(conta_linha)
        if config.get("conta") and normalizar(config["conta"]) != normalizar(conta_nome):
            print(f"[conta] Categoria '{nome_categoria}' na conta escolhida na linha: '{conta_nome}' "
                  f"(padrão da categoria: '{config['conta']}').")
    else:
        conta_nome, conta_id = resolver_conta(config.get("conta"))
        registrar("conta", conta_nome)
    account = AdAccount(f"act_{conta_id}")

    # 0b. Formato (coluna 'variacao'): define o anúncio de referência
    nome_formato = str(linha.get("variacao") or "").strip() or FORMATO_PADRAO
    cfg_formato = formatos.get(normalizar(nome_formato))
    if not cfg_formato:
        raise ValueError(
            f"Formato '{nome_formato}' não está na aba 'formatos'. "
            f"Use: {', '.join(f['formato'] for f in formatos.values()) or FORMATO_PADRAO}."
        )
    if normalizar(nome_formato) not in FORMATOS_SUPORTADOS:
        raise ValueError(
            f"A subida automática de '{cfg_formato['formato']}' ainda não está pronta (hoje só "
            f"{FORMATO_PADRAO}: feed + story). Nada foi criado; suba este manualmente por enquanto."
        )

    pastas = resolver_pastas(nome_categoria, os.environ.get("DRIVE_PASTA_RAIZ_ID") or PASTA_RAIZ_CRIATIVOS)

    # 1. Campanha (nova ou existente). Se a linha já tem o ID gravado de uma
    #    tentativa anterior, reaproveita em vez de criar outra.
    campanha_id = ler_id(linha.get("id_campanha"), "id_campanha")
    status_campanha = normalizar(linha.get("status_campanha"))
    if campanha_id:
        _conferir_existente(Campaign, campanha_id, "campanha", conta_id, conta_nome, cache)
    elif status_campanha == "nova":
        campanha_id = _criar_campanha(account, linha, conta_id, conta_nome, cache)
        registrar("id_campanha", campanha_id)
    else:
        raise ValueError("Campanha 'Existente' sem 'id_campanha'. Preencha o ID ou marque 'Nova'.")

    # 2. Conjunto (novo ou existente)
    conjunto_id = ler_id(linha.get("id_conjunto"), "id_conjunto")
    status_conjunto = normalizar(linha.get("status_conjunto"))
    if conjunto_id:
        dados_conjunto = _conferir_existente(AdSet, conjunto_id, "conjunto", conta_id, conta_nome, cache)
        if str(dados_conjunto.get("campaign_id")) != campanha_id:
            raise ValueError(
                f"O conjunto {conjunto_id} ('{dados_conjunto.get('name')}') pertence à campanha "
                f"{dados_conjunto.get('campaign_id')}, não à {campanha_id} informada na linha."
            )
        nome_conjunto = dados_conjunto.get("name", "")
    elif status_conjunto == "nova":
        conjunto_id = _criar_conjunto(account, linha, campanha_id, conta_id, conta_nome, cache)
        cache.setdefault(("anuncios", conjunto_id), {"quantidade": 0, "maior_ads": 0})
        nome_conjunto = str(linha.get("nome_conjunto") or "").strip()
        registrar("id_conjunto", conjunto_id)
    else:
        raise ValueError("Conjunto 'Existente' sem 'id_conjunto'. Preencha o ID ou marque 'Nova'.")

    # 2b. Limite de 49 anúncios: se o conjunto estiver cheio, vai para o próximo
    usado_id, usado_nome = _conjunto_com_espaco(
        account, conjunto_id, nome_conjunto, campanha_id, conta_id, conta_nome, cache,
    )
    if usado_id != conjunto_id:
        conjunto_id, nome_conjunto = usado_id, usado_nome
        registrar("id_conjunto", conjunto_id)
        registrar("nome_conjunto", nome_conjunto)
        registrar("status_conjunto", "Existente")

    # 3. Criativos no Drive + nome do anúncio
    peca = str(linha.get("peca") or "").strip()
    variacao = cfg_formato.get("nome_no_anuncio", "")  # texto do formato no nome (ex.: 'Estático')
    # Com 'peca' preenchida o nome é SEMPRE gerado de novo (a numeração depende
    # do que já existe no conjunto agora). Nome digitado à mão só vale sem 'peca'.
    if nome_anuncio and not peca:  # nome digitado à mão: comportamento antigo
        arquivos, identificador = localizar_criativos(pastas["origem"], nome_anuncio)
    else:
        if not peca:
            raise ValueError(
                "Preencha 'peca' (placa do seminovo, ou o modelo/assunto, ex.: 'SUV Premium', "
                "'Pneus') — ou digite o nome_anuncio inteiro."
            )
        busca_extra = variacao if normalizar(nome_formato) != normalizar(FORMATO_PADRAO) else ""
        arquivos, identificador = localizar_por_peca(pastas["origem"], peca, busca_extra)
        if eh_placa(peca):
            carro = inferir_carro(arquivos["quadrado"]["name"], peca) or inferir_carro(arquivos["story"]["name"], peca)
            if not carro:
                raise ValueError(
                    f"Achei os arquivos da placa {peca}, mas o nome deles não traz o modelo "
                    f"({arquivos['quadrado']['name']}). Renomeie como 'modelo_{peca}_...' ou digite o nome_anuncio."
                )
            complementos = [peca.upper()]  # seminovo: a placa já identifica a peça
        else:
            carro, complementos = peca, [variacao]
        tag = tag_do_conjunto(nome_conjunto) or config.get("tag_padrao") or nome_categoria.upper()
        info = _anuncios_do_conjunto(conjunto_id, cache)
        # Tema sazonal: o da linha tem prioridade; senão, o tema atual da aba 'categorias'
        tema = str(linha.get("tema") or "").strip() or config.get("tema", "")
        nome_anuncio = montar_nome(info["maior_ads"] + 1, tag, tema, carro, complementos)
        # Reserva o número já agora: a próxima linha do mesmo conjunto nesta rodada
        # pega o seguinte, mesmo que esta linha falhe depois.
        info["maior_ads"] += 1
        # O nome NÃO é gravado na planilha aqui: só quando o anúncio for criado
        # (processar_novos_anuncios grava o nome do resultado). Assim, se a linha
        # falhar, na próxima rodada o número é recalculado em vez de ficar "preso".
    linha["nome_anuncio"] = nome_anuncio

    hashes = {}
    for formato, arquivo in arquivos.items():
        conteudo = baixar_arquivo(arquivo["id"])
        hashes[formato] = _subir_imagem(account, conteudo)

    # 4. CTA + URL com parâmetro
    utm = _montar_parametro_url(linha)

    # 5. Otimizações copiadas do anúncio de referência (se indicado)
    degrees_of_freedom_spec = None
    ref = ler_id(cfg_formato.get("id_anuncio_referencia_otimizacoes"), "id_anuncio_referencia_otimizacoes (aba formatos)")
    if ref:
        chave_ref = ("referencia", ref)  # o mesmo anúncio de referência é lido uma vez por rodada
        if chave_ref not in cache:
            cache[chave_ref] = _buscar_otimizacoes_referencia(ref)
        degrees_of_freedom_spec = cache[chave_ref]

    # 6. Montar o criativo: quadrado no feed, story no Stories/Reels
    # A API exige exatamente UM formato em 'ad_formats' (erro 1885374 se ausente)
    # e 'call_to_action_types' (lista de strings) em vez de 'call_to_actions'.
    asset_feed_spec = {
        "ad_formats": ["SINGLE_IMAGE"],
        "optimization_type": "PLACEMENT",
        "images": [
            {"hash": hashes["quadrado"], "adlabels": [{"name": "img_quadrado"}]},
            {"hash": hashes["story"], "adlabels": [{"name": "img_story"}]},
        ],
        "bodies": [{"text": linha["legenda_anuncio"]}],
        "call_to_action_types": [linha["cta"]],
        "link_urls": [{"website_url": linha["url_destino"]}],
        "asset_customization_rules": [
            {
                "customization_spec": {
                    "publisher_platforms": ["facebook", "instagram"],
                    "facebook_positions": ["story", "facebook_reels"],
                    "instagram_positions": ["story", "reels"],
                },
                "image_label": {"name": "img_story"},
                "priority": 1,
            },
            {
                "customization_spec": {},
                "image_label": {"name": "img_quadrado"},
                "priority": 2,
            },
        ],
    }

    # A regra de story inclui posicionamentos do Instagram, então o criativo
    # precisa de uma identidade do Instagram (erro 1772103 sem isso).
    object_story_spec = {"page_id": page_id}
    instagram_user_id = _obter_instagram_user_id(page_id)
    if instagram_user_id:
        object_story_spec["instagram_user_id"] = instagram_user_id
    else:
        raise RuntimeError(
            "Não encontrei nenhuma conta do Instagram vinculada à Página "
            f"{page_id} e a variável META_INSTAGRAM_ACCOUNT_ID não está definida. "
            "Como os anúncios usam posicionamentos do Instagram (Stories/Reels), "
            "é preciso: conectar a conta IG à Página no Business Manager, OU "
            "adicionar o secret META_INSTAGRAM_ACCOUNT_ID no GitHub com o ID da conta IG."
        )

    criativo_params = {
        "name": f"Criativo - {nome_anuncio}",
        "object_story_spec": object_story_spec,
        "asset_feed_spec": asset_feed_spec,
    }
    if degrees_of_freedom_spec:
        criativo_params["degrees_of_freedom_spec"] = degrees_of_freedom_spec

    criativo = account.create_ad_creative(params=criativo_params)

    anuncio = account.create_ad(params={
        "name": nome_anuncio,
        "adset_id": conjunto_id,
        "creative": {"creative_id": criativo["id"]},
        "status": "PAUSED",
        "url_tags": utm,
    })

    info = _anuncios_do_conjunto(conjunto_id, cache)
    info["quantidade"] += 1
    info["maior_ads"] = max(info["maior_ads"], maior_numero_ads([nome_anuncio]))

    # 7. Mover os arquivos usados pra 'Publicados' (vídeo = 1 arquivo só)
    for arquivo in {a["id"]: a for a in arquivos.values()}.values():
        mover_para_publicados(arquivo["id"], pastas["origem"], pastas["publicados"])

    return {
        "conta": conta_nome,
        "nome_anuncio": nome_anuncio,
        "campanha_id": campanha_id,
        "conjunto_id": conjunto_id,
        "anuncio_id": anuncio["id"],
        "conjunto": nome_conjunto,
        "codigo_encontrado": identificador,
        "utm_aplicado": utm,
    }
