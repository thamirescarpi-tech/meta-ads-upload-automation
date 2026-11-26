# Subida automática de anúncios no Meta Ads

> Projeto de portfólio. É a versão pública de uma automação usada em produção
> por uma concessionária de veículos. Nomes, IDs de contas, pastas, anúncios e
> placas foram trocados por exemplos fictícios.

**Stack:** Python · Meta Marketing API · Google Sheets API · Google Drive API · GitHub Actions

Cria anúncios no Meta Ads a partir da aba `novo_anuncio` da planilha
**Dados - Cliente**, com os criativos do Drive. Também cria a campanha e o
conjunto quando eles são novos. Tudo sobe **pausado**.

## Categorias e contas (aba `categorias`)

Cada linha da aba `categorias` define, para uma categoria de campanha:

| Coluna | Para quê |
|---|---|
| categoria | Nome que aparece no menu da aba `novo_anuncio` (e nome da pasta no Drive) |
| conta | Conta de anúncio **padrão** da categoria, pelo nome (menu) |
| tema | Tema sazonal em vigor (ex.: `Feirão de Seminovos`, `Mega Feirão`). Troque quando o tema mudar. A coluna `tema` da linha tem prioridade |
| tag_padrao | Tag entre colchetes, usada se o nome do conjunto não tiver uma |

Os IDs das contas ficam em `contas.py`; na planilha só aparecem os nomes.

## Formatos (aba `formatos`)

A coluna `variacao` da `novo_anuncio` só aceita os formatos desta aba. Cada formato
tem o seu anúncio de referência (de onde as otimizações automáticas são copiadas).

| Coluna | Para quê |
|---|---|
| formato | `Imagem única`, `Vídeo`, `Carrossel` |
| nome_no_anuncio | Texto que entra no fim do nome quando a peça não é placa (ex.: `Estático`) |
| id_anuncio_referencia_otimizacoes | Anúncio modelo do formato |

Hoje o robô só monta **Imagem única** (feed + story). Linhas de Vídeo ou Carrossel
param com uma mensagem clara, sem criar nada.

## Colunas da aba `novo_anuncio`

Cabeçalho em cinza = preenchido pelo robô.

| Coluna | O que preencher |
|---|---|
| categoria | Menu (Seminovos, 0Km, Venda Direta...) |
| conta | Menu. **Vazio** = conta padrão da categoria (aba `categorias`). **Preenchido** = sobe nessa conta, mesmo que a categoria seja de outra (ex.: Pós-venda na conta interna) |
| status_campanha / nome_campanha / id_campanha | `Existente` + ID, ou `Nova` + nome |
| status_conjunto / nome_conjunto / id_conjunto | `Existente` + ID, ou `Nova` + nome |
| id_conjunto_modelo | Só para campanha/conjunto **novo**: conjunto da mesma conta para copiar segmentação, otimização e orçamento |
| orcamento_diario | Opcional, em reais. Vazio = copia do modelo |
| tema | Opcional: tema sazonal só desta linha. Vazio = tema da categoria na aba `categorias` |
| peca | **Placa** do seminovo (ex.: `ABC1D23`) ou o **modelo/assunto** (ex.: `SUV Premium`, `Pneus`, `Institucional`) |
| variacao | Formato (menu): `Imagem única` (padrão se vazio), `Vídeo`, `Carrossel` |
| nome_anuncio | Automático (deixe em branco). Se digitar um nome, ele é usado como está |
| legenda_anuncio, cta | Texto e menu de CTA |
| url_destino | Pode ficar em branco para placas que já rodaram: o robô copia o link do último anúncio com a mesma placa |
| status / resultado | Automático |

### Nome automático

`ADS{nnn} [TAG] {tema} — {carro} - {placa ou variação}`

- **nnn**: maior ADS já existente no conjunto + 1 (conjunto novo começa no 001).
- **TAG**: o texto entre colchetes do nome do conjunto (`CJ00 [PCD] ...` → `PCD`).
- **tema**: coluna `tema` da linha; se vazia, o tema da categoria na aba `categorias`.
  Se os dois estiverem vazios, o nome sai sem tema (ex.: `ADS001 [ASSINATURA] SUV Compacto`).
- **carro**: se `peca` for uma placa, vem do nome do arquivo no Drive
  (`hatch_ABC1D23_10_26.png` → `Hatch`) e o nome termina na placa; senão, é o
  próprio texto de `peca` e o nome termina no texto do formato (`Estático`...).

Exemplos: `ADS131 [SEMINOVOS] Feirão de Seminovos — Hatch - DEF4G56`,
`ADS013 [0KM] Ofertas de Verão — Institucional - Estático`.

### Limite de 49 anúncios por conjunto

Se o conjunto já tiver 49 anúncios, o anúncio vai para o próximo conjunto da
sequência (`... SUV` → `... SUV 02` → `... SUV 03`). Se ele não existir, é
criado pausado, copiando o conjunto cheio. A linha é atualizada com o
conjunto usado.

### Link automático

Se `url_destino` estiver vazio e a peça for uma placa que já apareceu na aba (com
link), o robô copia o link mais recente dessa placa. Se não achar, a linha fica
com status `falta link` e nada é criado: preencha o link e rode de novo.

Várias linhas com a mesma campanha/conjunto **Nova** criam um só. Para
reprocessar uma linha com erro, apague o conteúdo da coluna `status` dela.

## Criativos no Drive

Pasta raiz: uma subpasta por categoria (0Km, Venda direta, Seminovos, LOCAÇÃO,
Assinatura...). Para uma categoria nova (ex.: Pós-Venda, Consórcio), basta
criar a subpasta com esse nome; a pasta `Publicados` dentro dela é criada
automaticamente. A conta de serviço precisa ter acesso de Editor à pasta raiz.

## Workflows (GitHub Actions)

- **Configurar aba novo_anuncio**: rodar depois de atualizar o código (cria as abas
  `categorias` e `formatos`, acrescenta colunas novas sem apagar nada, cria os menus e formata IDs como texto).
- **Criar novos anúncios (Meta)**: processa as linhas pendentes.
- **Histórico Meta Ads**: diário, grava o log de alterações das duas contas na aba
  `historico_meta`, com a coluna `conta` identificando cada uma.

## Secrets usados

`META_APP_ID`, `META_APP_SECRET`, `META_ACCESS_TOKEN` (precisa ter acesso às duas
contas), `META_PAGE_ID`, `META_INSTAGRAM_ACCOUNT_ID` (opcional),
`GOOGLE_SHEETS_CREDENTIALS_JSON`, `GOOGLE_SHEET_ID`. `META_AD_ACCOUNT_ID` não é
mais usado (as contas ficam em `contas.py`).
