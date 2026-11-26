"""
Conexão com a Marketing API do Meta (Facebook/Instagram).

O token (META_ACCESS_TOKEN) precisa ter acesso às DUAS contas de anúncio
cadastradas em contas.py. A conta usada em cada anúncio vem da planilha.

Limite de chamadas: o Meta limita quantas chamadas cada conta de anúncio
aceita num período ("User request limit reached", código 17). Quando isso
acontece, a chamada é recusada sem executar nada — então é seguro esperar e
repetir. Toda chamada passa por aqui e faz isso sozinha.
"""
import os
import time

from facebook_business.api import FacebookAdsApi
from facebook_business.exceptions import FacebookRequestError

# Códigos de erro de limite de chamadas do Meta (a chamada NÃO foi executada)
CODIGOS_LIMITE = {4, 17, 32, 613} | set(range(80000, 80015))
ESPERAS_SEGUNDOS = [60, 120, 180, 300, 300, 300]  # ~21 min no total antes de desistir

_api = None


def _eh_limite(erro: FacebookRequestError) -> bool:
    try:
        return erro.api_error_code() in CODIGOS_LIMITE
    except Exception:
        return False


def _com_espera_no_limite(chamada_original):
    def chamada(*args, **kwargs):
        for tentativa, espera in enumerate(ESPERAS_SEGUNDOS + [None], start=1):
            try:
                return chamada_original(*args, **kwargs)
            except FacebookRequestError as e:
                if espera is None or not _eh_limite(e):
                    raise
                print(f"  [meta] Limite de chamadas da conta atingido (código {e.api_error_code()}); "
                      f"aguardando {espera}s e tentando de novo (tentativa {tentativa})...")
                time.sleep(espera)
    return chamada


def init_api() -> None:
    """Inicializa a API uma vez por execução, com espera automática no limite."""
    global _api
    if _api is not None:
        return
    _api = FacebookAdsApi.init(
        app_id=os.environ["META_APP_ID"],
        app_secret=os.environ["META_APP_SECRET"],
        access_token=os.environ["META_ACCESS_TOKEN"],
    )
    _api.call = _com_espera_no_limite(_api.call)
