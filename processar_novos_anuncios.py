"""
Lê a aba 'novo_anuncio' da planilha e cria, no Meta, cada linha pendente —
sempre em modo PAUSADO. A 'categoria' da linha define a conta (aba
'categorias'); o nome do anúncio é gerado sozinho se ficar em branco.

- Campanha/conjunto 'Nova': criados uma única vez por rodada, mesmo que
  várias linhas tenham o mesmo nome (ex.: 3 anúncios na mesma campanha nova).
- O ID de cada campanha/conjunto criado é gravado na própria linha na hora;
  se o anúncio falhar depois, basta apagar o 'erro' da coluna status e rodar
  de novo — a campanha/conjunto não é criada outra vez.
- Link vazio: o robô copia o link do último anúncio com a mesma placa. Se
  não houver, a linha fica com status 'falta link' (nada é criado); preencha
  o link e rode de novo — linhas 'falta link' são tentadas novamente.
- Linhas com status 'processado' ou 'erro' são puladas. Para reprocessar uma
  linha com erro, apague o conteúdo da coluna 'status' dela.

Uso:
    python processar_novos_anuncios.py
"""
import re
import time
import traceback

from gspread.exceptions import APIError

from criar_anuncio_meta import criar_anuncio_meta
from drive_client import extrair_codigo
from nomenclatura import eh_placa
from planilha import ABA, abrir_planilha, colunas_faltando, ler_categorias, ler_formatos, letra_coluna, mapa_colunas

STATUS_FALTA_LINK = "falta link"  # não é erro: a linha é tentada de novo na próxima rodada


def _descrever_erro(e: Exception) -> str:
    """Gera uma descrição de erro que nunca fica em branco.
    - KeyError('hash') viraria só "'hash'" — aqui inclui o tipo do erro.
    - FacebookRequestError inclui o corpo da resposta da API do Meta.
    """
    partes = [f"{type(e).__name__}: {e}"]

    # Erros da API do Meta trazem detalhes no corpo da resposta
    body = getattr(e, "body", None)
    if callable(body):
        try:
            detalhe = body()
            if detalhe:
                partes.append(f"Detalhe da API Meta: {detalhe}")
        except Exception:
            pass

    api_error_message = getattr(e, "api_error_message", None)
    if callable(api_error_message):
        try:
            msg = api_error_message()
            if msg:
                partes.append(f"Mensagem da API: {msg}")
        except Exception:
            pass

    texto = " | ".join(str(p) for p in partes if p)
    # Remove blocos longos tipo base64 (imagens), que escondem a causa real do erro
    texto = re.sub(r"[A-Za-z0-9+/]{150,}={0,2}", "[dados de imagem omitidos]", texto)
    # Google Sheets limita células a 50.000 caracteres
    return texto[:5000] if texto.strip() else f"Erro sem mensagem ({type(e).__name__})"


def _gravar_linha(ws, linha: int, valores: dict, tentativas: int = 6) -> None:
    """Grava várias células da mesma linha numa única requisição, como texto
    puro (RAW: IDs longos não viram número). O Google limita as gravações por
    minuto; se bater no limite (erro 429), espera e tenta de novo."""
    if not valores:
        return
    dados = [
        {"range": f"{letra_coluna(coluna)}{linha}", "values": [[str(valor)]]}
        for coluna, valor in valores.items()
    ]
    for tentativa in range(1, tentativas + 1):
        try:
            ws.batch_update(dados, value_input_option="RAW")
            return
        except APIError as e:
            limite = "429" in str(e) or "Quota exceeded" in str(e)
            if not limite or tentativa == tentativas:
                raise
            espera = 20 * tentativa
            print(f"  Limite de gravação do Google Sheets atingido; aguardando {espera}s...")
            time.sleep(espera)


def placa_da_linha(linha: dict) -> str | None:
    """Placa da linha: coluna 'peca' ou, nas linhas antigas, o fim do nome do anúncio."""
    for candidato in (linha.get("peca"), extrair_codigo(str(linha.get("nome_anuncio") or ""))):
        if candidato and eh_placa(candidato):
            return str(candidato).strip().upper()
    return None


def indice_de_links(registros: list[dict]) -> dict[str, str]:
    """{placa: link mais recente} com base em todas as linhas da aba que têm link."""
    links = {}
    for linha in registros:  # de cima pra baixo: a linha mais nova sobrescreve
        placa, url = placa_da_linha(linha), str(linha.get("url_destino") or "").strip()
        if placa and url:
            links[placa] = url
    return links


def main():
    sheet = abrir_planilha()
    ws = sheet.worksheet(ABA)
    cabecalho = ws.row_values(1)
    faltando = colunas_faltando(cabecalho)
    if faltando:
        raise SystemExit(
            f"A aba '{ABA}' não tem as colunas {faltando}. Rode antes o workflow "
            "'Configurar aba novo_anuncio' (ele acrescenta as colunas sem apagar nada)."
        )
    col = mapa_colunas(cabecalho)
    # numericise_ignore=["all"]: sem isso o gspread converte o texto
    # "120000000000000002" em número, e o ID passa a parecer arredondado.
    registros = ws.get_all_records(
        value_render_option="UNFORMATTED_VALUE",
        expected_headers=list(col),
        numericise_ignore=["all"],
    )

    categorias = ler_categorias(sheet)
    formatos = ler_formatos(sheet)
    links = indice_de_links(registros)
    cache = {}  # compartilhado entre as linhas: evita criar campanha/conjunto repetido
    processados = erros = sem_link = 0
    nao_gravados = []  # anúncios criados cuja linha não pôde ser atualizada
    for i, linha in enumerate(registros, start=2):  # linha 1 é o cabeçalho
        status_atual = str(linha.get("status", "")).strip().lower()
        if status_atual in ("processado", "erro"):
            continue
        # Linha vazia: sem peça e sem nome de anúncio
        if not str(linha.get("nome_anuncio", "")).strip() and not str(linha.get("peca", "")).strip():
            continue

        # Tudo o que a linha precisa gravar é juntado aqui e gravado de uma vez
        # no fim da linha (uma requisição por linha, em vez de uma por célula).
        pendentes = {}

        def registrar(coluna, valor, _pendentes=pendentes):
            _pendentes[col[coluna]] = valor

        criado = None
        try:
            # Link: se estiver vazio, reaproveita o de um anúncio anterior da mesma placa.
            # Sem link anterior, a linha fica 'falta link' (nada é criado) até você preencher.
            if not str(linha.get("url_destino") or "").strip():
                placa = placa_da_linha(linha)
                if placa and placa in links:
                    linha["url_destino"] = links[placa]
                    registrar("url_destino", links[placa])
                    print(f"Linha {i}: link reaproveitado da placa {placa}.")
                else:
                    motivo = (f"Placa {placa} ainda não tem link em nenhuma linha anterior." if placa
                              else "Peça sem placa: o link não pode ser reaproveitado.")
                    registrar("resultado", f"{motivo} Preencha 'url_destino' e rode de novo.")
                    registrar("status", STATUS_FALTA_LINK)
                    sem_link += 1
                    print(f"Linha {i}: falta link — {motivo}")
                    continue

            try:
                criado = criar_anuncio_meta(
                    linha, categorias=categorias, cache=cache, registrar=registrar, formatos=formatos,
                )
                print(f"Linha {i}: criado — {criado}")  # no log antes de gravar, por segurança
                placa = placa_da_linha(linha)
                if placa:
                    links[placa] = linha["url_destino"]  # vale para as próximas linhas desta rodada
                registrar("nome_anuncio", criado["nome_anuncio"])  # nome só é gravado com o anúncio criado
                registrar("resultado", criado)
                registrar("status", "processado")
                processados += 1
            except Exception as e:
                erros += 1
                descricao = _descrever_erro(e)
                print(f"Linha {i}: ERRO - {descricao}")
                print(f"Traceback completo da linha {i}:\n{traceback.format_exc()}")
                registrar("resultado", descricao)
                registrar("status", "erro")
        finally:
            try:
                _gravar_linha(ws, i, pendentes)
            except Exception as e_sheet:
                # Não interrompe a rodada. Se o anúncio foi criado, avisa bem alto:
                # a linha precisa ser marcada como 'processado' à mão para não duplicar.
                print(f"Linha {i}: NÃO consegui gravar na planilha: {e_sheet}")
                if criado:
                    nao_gravados.append((i, criado))

    print(f"\n{processados} anúncio(s) criado(s), {erros} com erro, {sem_link} aguardando link.")
    if nao_gravados:
        print("\nATENÇÃO: anúncios CRIADOS no Meta cuja linha não foi atualizada na planilha.")
        print("Marque essas linhas como 'processado' à mão (senão serão criados de novo):")
        for linha, criado in nao_gravados:
            print(f"  Linha {linha}: {criado}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
