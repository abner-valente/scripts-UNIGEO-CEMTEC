# Guia de manutenção

Para quem vai mexer no código: o que existe, como as peças se encaixam e onde mexer para cada tipo de mudança. O [README](../README.md) descreve o projeto do ponto de vista de quem **usa**; este guia é para quem **mantém**.

Uma leitura de ponta a ponta leva uns 20 minutos. Depois, ele serve de consulta: as seções 6 (receitas) e 8 (armadilhas) são as que mais se volta a abrir.

**Sumário**

1. [O projeto em um minuto](#1-o-projeto-em-um-minuto)
2. [Seis ideias que atravessam tudo](#2-seis-ideias-que-atravessam-tudo)
3. [O caminho de um `python main.py`](#3-o-caminho-de-um-python-mainpy)
4. [O caminho do painel](#4-o-caminho-do-painel)
5. [Arquivo por arquivo](#5-arquivo-por-arquivo)
6. [Receitas: onde mexer para cada mudança](#6-receitas-onde-mexer-para-cada-mudança)
7. [Testes](#7-testes)
8. [Armadilhas conhecidas](#8-armadilhas-conhecidas)
9. [Versões, branches e publicação](#9-versões-branches-e-publicação)
10. [Onde está o porquê de cada coisa](#10-onde-está-o-porquê-de-cada-coisa)

---

## 1. O projeto em um minuto

São **três portas de entrada** sobre **uma base comum**:

- **`main.py`**, a linha de comando: gera os **produtos** (planilha Excel e mapas em PNG) que vão para o boletim. É o que a equipe mais usa.
- **`app/explorador.py`**, o painel em Streamlit: serve para **olhar** os dados (mapas navegáveis ou do boletim, gráficos, qualidade). Ele é só a entrada: as páginas ficam em `app/paginas/` e o que elas dividem, no `app/comum.py` (seção 4.2). O painel não grava nada em `saida/`.
- **`coletar.py`**, os coletores do banco da UNIGEO: rodam no servidor, pelo Agendador de Tarefas, e guardam o INMET, a previsão, o CEMADEN, as telemétricas da ANA e os raios do GLM.

As três usam o mesmo código de `modulos/`: a mesma API, as mesmas contas e o mesmo desenho de mapa. É por isso que a tela e o relatório não discordam.

```mermaid
flowchart TD
    main["main.py<br/>linha de comando"] --> rel["produtos/relatorio_inmet.py"]
    main --> fogo["produtos/risco_fogo.py"]
    coletar["coletar.py<br/>coletores"] --> coletores["coletor_inmet, coletor_previsao, coletor_cemaden,<br/>coletor_ana, coletor_glm, coletor_raios"]
    coletores --> base
    painel["app/explorador.py<br/>a entrada do painel"] --> paginas["app/paginas/*.py e app/comum.py<br/>as páginas e o que elas dividem"]
    paginas --> appmods["app/*.py<br/>variaveis, chuva, risco, dados, previsao, interativo, camadas,<br/>servicos, raios, rios, car, boletim, superficie, animacao, qualidade"]
    appmods -->|"a regra 30-30-30 é importada, não reescrita"| fogo
    rel --> base
    fogo --> base
    paginas --> base
    appmods --> base
    subgraph base["modulos/ — a base comum"]
        config["config.py<br/>Recorte, Periodo e as constantes"]
        fonte["fonte.py<br/>as APIs ou o banco"]
        inmet["inmet.py<br/>API do INMET"]
        banco["banco.py<br/>o único que fala SQL"]
        calculos["calculos.py<br/>janelas, extremos, IDW"]
        mapas["mapas.py<br/>todos os mapas"]
        excel["excel.py"]
        graficos["graficos.py"]
    end
```

A regra de dependência é uma só: **`modulos/` nunca importa nada de `app/`**. O painel conhece os produtos, mas os produtos não sabem que o painel existe. Mantida essa regra, o `main.py` roda sem Streamlit instalado.

E uma segunda, desde a v0.3.1: **os produtos e o painel pedem os dados ao `modulos/fonte.py`, e nunca direto ao `inmet.py`.** É o `fonte.py` que decide de onde vêm as leituras e a previsão, pela configuração `FONTE_DADOS`: `apis` (as APIs públicas, o padrão) ou `banco` (o `climageo`, desde a 0.4.1). A API de leitura chega numa próxima versão ([`plano_arquitetura.md`](plano_arquitetura.md)). Um teste (`test_produtos_e_painel_pedem_os_dados_a_fonte_e_nao_ao_inmet`) falha se alguém passar por fora.

Tamanho de cada parte, para ter noção do que se está mantendo:

| Parte | Linhas | O que tem |
|---|---|---|
| `modulos/` (base, produtos e coletores) | ~6.900 | `config`, `fonte`, `inmet`, `banco`, `openmeteo`, `cemaden`, `ana`, `glm`, `arcgis`, os seis coletores, `calculos`, `mapas`, `paletas`, `geotiff`, `gpkg`, `excel`, `graficos`, `retiradas` e os dois produtos |
| `app/explorador.py` | ~160 | a entrada do painel: o menu das páginas e o que vale para todas elas |
| `app/paginas/` e `app/comum.py` | ~8.600 | a tela do painel: as páginas do observado (com as dos raios e dos rios), da previsão e do CICOE, e o que elas dividem |
| `app/*.py` (os outros) | ~5.600 | as contas do painel, sem tela, por isso testáveis |
| `tests/` | ~13.800 | ~1.260 testes, que rodam em pouco mais de 1 min com os do banco |

---

## 2. Seis ideias que atravessam tudo

Entendidas estas seis, o resto do código se lê sozinho.

### 2.1 O `Recorte`: qual estado é

`config.Recorte` reúne tudo o que muda de um estado para outro: a sigla, o nome, os dois shapefiles, o **enquadramento** do mapa (`limites`) e o **fuso**. Ele é passado de função em função (`carregar_base(recorte)`, `estacoes_do_recorte(recorte)`…), e não lido de uma constante global. É isso que deixa duas pessoas olharem estados diferentes no mesmo painel, ao mesmo tempo.

- `config.recorte_de("SC")` monta o recorte de qualquer UF que tenha shapefile em `shp/`. O de MS é escrito à mão em `config.RECORTES`, com o enquadramento de sempre. O dos outros é derivado do contorno, mais uma margem de 0,35°.
- `config.ufs_disponiveis()` lista as UFs que têm shapefile, e é isso que aparece no seletor do painel e no `--uf`.
- Quem não passa recorte recebe o padrão, `config.RECORTE`, que é MS.

### 2.2 O `Periodo` e a regra de ouro das janelas

`config.Periodo` é a janela de uma consulta: `inicio`, `fim`, `modo` (`"dia"`, `"periodo"` ou `"tempo_real"`) e `fuso`. Ele é criado por `Periodo.de_datas(...)` ou `Periodo.tempo_real(...)`.

Duas convenções valem **no projeto inteiro**, e a maioria dos defeitos já corrigidos foi alguém escorregando numa delas:

1. **Toda janela é `(início, fim]`.** Cada leitura do INMET resume a hora que **termina** nela: a leitura das 15:00 cobre de 14:00 a 15:00. Por isso entra a leitura do fim e não a do início.
2. **A leitura das 00:00 fecha o dia anterior.** O dia 17/09 vai da leitura da 01:00 de 17/09 até a das 00:00 de 18/09. Quem agrupa por dia sem recuar essa hora transforma uma semana em oito dias, o último com uma leitura só. As funções que já fazem isso certo: `risco_fogo.dia_da_leitura`, `qualidade.dia_da_leitura`, `variaveis._fatias`, `chuva._comeco_do_mes`.

E o dia é o **do estado**: o fuso vem do recorte (MS e MT em GMT-04, PR e SC em GMT-03), e é ele que decide onde o dia começa.

### 2.3 Estações do estado e estações de apoio (as vizinhas)

Os mapas interpolados usam também as estações de **fora** do estado que podem estar entre as 8 mais próximas de alguma célula do mapa. São as **vizinhas**, ou **apoio**. Sem elas, na divisa o IDW só enxerga estações de um lado e extrapola.

A regra é rígida: **o apoio entra só na superfície**. Ele não vira ponto desenhado, linha de planilha, ranking, nem critério de qual hora ganha mapa no risco de fogo. E a escala de cores fica presa na faixa que o estado faria sozinho (`mapas.mapa_interpolado`).

- Quem escolhe as vizinhas é `inmet.estacoes_de_apoio`, chamada pelo `fonte.estacoes_de_apoio` (com a fonte "banco", a mesma escolha sai do cadastro do banco): elas precisam cair a até 1,5° do enquadramento e chegar às 16 mais próximas de alguma célula (`config.VIZINHOS_NA_PODA`, o dobro do que o IDW usa, por folga).
- Painel e produtos usam a **mesma** função, então a tela e o boletim saem das mesmas estações.
- Se a lista falhar, `inmet.baixar_apoio` avisa e devolve vazio, e o produto sai só com as do estado.

### 2.4 Unidades: o vento chega em m/s

A API manda velocidade e rajada em **m/s**. O projeto mostra tudo em **km/h**, e a conversão é feita **uma vez só**, em lugares conhecidos:

- no `relatorio_inmet`, dentro de `resumir_estacao` (`VEN_RAJ * 3.6`);
- no `risco_fogo`, em `leituras_validas` (coluna `rajada_kmh`);
- no painel, ao carregar, por `CONVERSOES` no topo do `app/comum.py`. Daí em diante, todo o painel já trabalha em km/h.

O perigo é converter duas vezes: `app/risco.py` recebe o dado do painel, que já está em km/h, e um teste trava isso (`test_a_rajada_nao_e_convertida_de_novo`). Converter de novo daria 130 km/h num dia calmo.

### 2.5 Um desenho de mapa, duas molduras

Todo mapa em PNG sai de `modulos/mapas.py`. O que muda entre o relatório e a tela é a **moldura**:

- **Sem `Tela`** (o caminho do `main.py`): título e subtítulo (o quê e quando, sem as instituições), logos, ranking das 5 estações, barra de cores vertical, grade de latitude e longitude e, no rodapé, o crédito ("Dados: INMET/SEMADESC", "INMET/SEMADESC/CEMADEN" quando há pluviômetro do CEMADEN, ou o do Open-Meteo ou o do MONAN na previsão).
- **Com `mapas.Tela(...)`** (o caminho do painel, na vista Boletim): só o desenho, para caber na tela.

O item "PNG do boletim (300 dpi)" do menu "Baixar" chama o caminho **sem** `Tela`, com as cores da tela. O texto da moldura vem de `app/boletim.py`.

A exceção é a **vista Navegável** do painel: ela é desenhada no navegador, pelo pydeck, com as camadas montadas em `app/interativo.py`. É um segundo desenho, mas a **conta** é a mesma: a superfície sai do mesmo IDW (ou da mesma bilinear, na previsão), na mesma grade dos produtos, e o GeoTIFF (`modulos/geotiff.py`) refaz a mesma conta em pixels de 0,01°.

O que vai num mapa é descrito por uma especificação: `EspecMapa` para valores contínuos (coluna, título, paleta, unidade, ranking, setas de vento) e `EspecClasses` para classes, como os níveis de risco.

### 2.6 No painel, a regra é da variável

`app/variaveis.py` é o **catálogo** do painel. Cada `Produto` ("Temperatura máxima", "Rajada na hora"…) diz de que colunas da API ele sai, em que modos existe (hora, dia, período), qual conta o define e a frase da regra, que vai impressa na tela. Ninguém escolhe "média" ou "máxima" na tela: a máxima do dia é **sempre** a maior das máximas horárias. O mapa e o gráfico usam a mesma regra, então não podem discordar.

O catálogo também decide a **escala de cores** (`variaveis.escala`): temperatura de 0 a 45 °C, umidade de 0 a 100%, vento de 0 a 130 km/h, e a chuva por classes que dependem da duração da janela.

---

## 3. O caminho de um `python main.py`

```bash
python main.py --produto relatorio_inmet --uf MS --dataini 29/09/2026
```

1. **`main.py` → `ler_consulta()`**: lê os argumentos, ou as variáveis no topo do arquivo quando eles faltam. Devolve três coisas: o **módulo do produto** (de `PRODUTOS`, que associa o `NOME` de cada produto ao seu módulo), o **`Periodo`** (com o fuso do recorte) e as **`opcoes`** (`{"recorte": ..., "hrtodas": ..., "retirar": ...}`, com as estações retiradas do `RETIRAR` ou do `--retirar`).
2. **`main.executar()`**: confere se o token está no `.env` e chama `produto.executar(periodo, opcoes)`. **Todo produto tem essa mesma assinatura**: é o contrato que o `main.py` conhece.
3. Dentro do produto, no `relatorio_inmet.executar`:
   1. `fonte.leituras_do_estado(...)` devolve uma lista de pares `(estação, leituras)` das estações operantes da UF (as em pane ficam de fora). Com a fonte `apis`, ele repassa ao `inmet.baixar_estacoes`, que baixa as leituras de cada estação, **uma por vez**, com até 3 tentativas por consulta, e imprime quem ficou de fora e por quê. Com a fonte `banco`, lê as mesmas colunas do `climageo`, numa consulta.
   2. `resumir_estacao` calcula, para cada estação, os extremos e os acumulados da janela, com `calculos.recortar`, `indice_extremo` e `acumulado_chuva`.
   3. `montar_tabelas` monta uma tabela por aba do Excel, ordenada.
   4. `excel.salvar_relatorio` grava a planilha.
   5. `mapas.carregar_base(recorte)` lê os shapefiles e monta a grade. `_tabelas_de_apoio` baixa as vizinhas e faz as mesmas tabelas para elas, e `_sem_as_retiradas` tira dos mapas as estações retiradas.
   6. `mapas.gerar_mapas(tabelas, especificacoes_mapas(...), ...)` desenha, para cada especificação, o mapa pontual e o interpolado.
4. O `risco_fogo.executar` segue o mesmo esqueleto, com a conta própria no meio:
   1. `leituras_validas` guarda só as horas com as três variáveis, já com a rajada em km/h.
   2. `analisar_horas` avalia cada hora: `estacoes_na_hora` dá o nível de cada estação naquela hora, e `grade_da_hora` interpola as **três variáveis separadas** e aplica a regra célula a célula.
   3. `resumir_estacao` e `montar_tabela` montam a planilha.
   4. `gerar_mapas` desenha os mapas de síntese e os horários, e `gerar_graficos` os gráficos, só no período.

Tudo vai para `saida/<produto>/<modo>/<identificador>/` (`Periodo.pasta_saida`), que fica fora do git.

---

## 4. O caminho do painel

### 4.1 Como o Streamlit roda

O Streamlit **executa o `explorador.py` inteiro, de cima a baixo, a cada clique**, e com ele a função da página aberta. Não há "eventos": mexer num filtro faz o script rodar de novo, e é o cache que impede que isso refaça tudo. Três mecanismos seguram o estado:

| Mecanismo | Onde | Para quê |
|---|---|---|
| `@st.cache_data` | `carregar_leituras`, `mapa_do_instante`, `risco_avaliado`… | Guarda o **resultado** pela combinação de argumentos, e devolve uma cópia. Argumentos com `_` na frente não entram na chave. |
| `@st.cache_resource` | `base_cartografica`, `malha_fina`, `guarda_da_previsao` | Guarda o **mesmo objeto**, sem copiar: os shapefiles, que são pesados, e a previsão guardada por rodada, que é uma só para todos. Tem `max_entries=3` porque esse cache é **do processo**, compartilhado por todo mundo na nuvem. Um teste exige o teto. |
| `st.session_state` | botões "Gerar GIF", "Carregar todas as estações"; os filtros da barra lateral | Lembra que um botão já foi apertado, entre uma execução e outra, e o que se escolheu nos filtros quando se troca de página (`lembrar_filtros`). |

Além disso, há o **cache em disco** de `app/dados.py`: um `cache/<código da estação>.pkl` por estação, fora do git. Alargar o período baixa só os dias que faltam. As horas recentes que chegaram sem medida são consultadas de novo, porque o INMET publica a linha da hora antes de preenchê-la.

### 4.2 Como o painel está organizado

Até a v0.5.5, as dez páginas moravam no `explorador.py`, em ~8.500 linhas. Na v0.6.0 elas saíram dele, uma família por arquivo, e não por arrumação: a cada clique o Streamlit relia o arquivo inteiro e refazia a chave de cada um dos 68 caches. O `@st.cache_data` monta a chave com o código da função, lido quando o decorador roda; no script principal ele roda a cada execução, e num módulo importado, uma vez por processo. O script da página Mapas, com o cache cheio, passou de ~25 ms para ~8 ms.

O `explorador.py` importa as páginas, e as páginas importam o `comum.py`. **Nenhuma página importa outra**:

| Arquivo | Linhas | O que tem |
|---|---|---|
| `app/explorador.py` | ~160 | a entrada: os filtros lembrados entre as páginas (`CHAVES_DOS_FILTROS`, `lembrar_filtros`), o brasão (`brasao_na_barra`), o zoom dos botões dos mapas (`zoom_dos_botoes`) e o `st.navigation` com os três grupos. A página Raios só entra quando `fonte.tem_raios()`, e a Rios, quando `fonte.tem_ana()`. Depois da página, ele desliga os plays que ficaram fora dela e vigia os pedidos dos raios à NOAA |
| `app/paginas/observado.py` | ~2.350 | o estado e o período (`filtros_de_estado_e_periodo`), a vista navegável do observado (`mapa_navegavel_da_variavel`, `mapa_navegavel_da_chuva`, o 3D), `pagina_mapas` (com as séries e a qualidade dos dados), `pagina_chuva` (com carga própria, porque os acumulados olham para trás do período), `pagina_risco` (o mesmo dado da página Mapas) e a localização das estações |
| `app/paginas/previsao.py` | ~2.100 | a busca e a guarda das rodadas (`guarda_da_previsao`), a vista navegável da previsão (por dia, hora a hora e por semana), a barra lateral (`barra_da_previsao`), o boletim hora a hora e o GIF, os gráficos da estação, e `pagina_mapas_previstos`, `pagina_chuva_prevista`, `pagina_risco_previsto` e `pagina_semanas` |
| `app/paginas/raios.py` | ~1.150 | o Agora (a linha do tempo de 24 h, num `st.fragment` que se refaz a cada minuto: `raios_agora`, `quadro_do_agora`), o Período (`periodo_de_raios`: os pontos de MS, a densidade, a quantidade por município e o boletim), o "Buscar na NOAA" (`busca_de_raios`, `vigia_dos_pedidos_de_raios`) e `pagina_raios` |
| `app/paginas/rios.py` | ~450 | o mapa pela tendência (`mapa_dos_rios`), as cotas de referência e o quadro "Nível dos rios", a tabela da situação, os gráficos de cota e vazão e `pagina_rios` |
| `app/paginas/camadas.py` | ~1.000 | o Mapa de camadas do CICOE: a linha do tempo (`PLAY_DAS_CAMADAS`, com as leituras de uma vez em `carga_das_camadas`), a chuva da janela (`chuva_das_camadas`, que guarda também as leituras para as variáveis da janela e para o risco de fogo), as cargas dos serviços de fora, com cache que não guarda a falha (`pontos_do_servico`, `nomes_dos_tipos`, `foto_do_ponto`), o tempo na hora da observação (`condicoes_no_ponto`), a ficha (`ficha_do_ponto`), o corpo da página num `st.fragment` que se refaz a cada minuto (`corpo_das_camadas`) e `pagina_camadas` |
| `app/comum.py` | ~1.550 | o que duas famílias ou mais usam: as constantes da tela (`CONVERSOES`, `DPI_MAPA`, `ESTADOS_NA_MEMORIA`…), as cargas em cache (`carregar_*`, `base_cartografica`, `malha_fina`, `risco_avaliado`), os gráficos (`grafico`), a gaveta das estações retiradas (`gaveta_das_retiradas`), o menu "Baixar" (`menu_de_baixar`, `botao_do_boletim`, `botao_do_geotiff`), o mapa navegável e o que vai nele (`mapa_interativo`, os limites servidos como arquivo em `limites_por_endereco`, a geolocalização em `imovel_da_barra`, o contorno do imóvel em `camadas_do_imovel`, a tabela de vários imóveis em `paineis_dos_imoveis`, a tela cheia), o mapa à esquerda e o painel à direita (`mapa_e_painel`, `filtros_do_mapa`, `cartao_do_painel`, `numeros_do_painel`) e a linha do tempo com play que os Raios, os Rios e o Mapa de camadas dividem (`Play`, `linha_do_tempo_com_play`). As peças de pydeck de cada camada vêm de `app/camadas.py` |

Dentro de cada arquivo, as seções continuam marcadas por um cabeçalho em maiúsculas (`# ===`), com os mesmos nomes do `explorador.py` antigo. Por isso uma seção pode aparecer em dois arquivos, como a **MAPAS INTERATIVOS**: no `comum.py`, o que todas as páginas usam, e no `observado.py`, o que só o observado usa.

**Onde vai uma função nova**: no arquivo da família que a usa. Quando uma segunda família passa a usá-la, ela desce para o `comum.py`, e não é importada de uma página para a outra.

Em cada página com mapa (menos a Semanas), `mapa_e_painel` divide a tela em duas colunas, de 65% e 35%. À esquerda vão os controles comuns, na linha de `filtros_do_mapa`: a agregação, a variável, o seletor "Mapa: Navegável | Boletim" e o menu "Opções". Embaixo deles vêm a linha do tempo e o mapa. À direita vai o painel, que rola sozinho. A vista escolhida chama a função dela (`mapa_navegavel_*` ou `boletim_*`/`painel_do_*`) com as mesmas escolhas. Trocar de vista não consulta de novo, porque a carga em cache é a mesma.

**As páginas.** O painel tem o grupo "Observado" (Mapas, Chuva, Risco de Fogo, Raios e Rios), o grupo "Previsão (MS)" (Mapas, Chuva, Risco de Fogo e Semanas) e o grupo "CICOE (em desenvolvimento)" (Mapa de camadas), trocadas no topo da barra lateral. O Streamlit apaga o valor de um widget que não aparece numa execução, e cada página aparece sozinha: sem cuidado, ir à previsão e voltar perderia as estações escolhidas. Um filtro novo da barra lateral que deva sobreviver à troca precisa de três coisas: uma `key`, entrar em `CHAVES_DOS_FILTROS` (no `explorador.py`), e receber o valor inicial com `st.session_state.setdefault` antes do widget, **e não** pelo parâmetro (`default=`, `index=`). Com o valor nos dois lugares, o widget volta vazio na tela enquanto o painel usa o valor guardado. O período é a exceção, explicada em `lembrar_filtros`.

A regra de organização: **conta vai para um módulo de `app/` sem Streamlit; tela fica em `app/paginas/` ou no `app/comum.py`**. `variaveis`, `chuva`, `risco`, `dados`, `previsao`, `interativo`, `camadas`, `servicos`, `raios`, `rios`, `car`, `referencia`, `boletim`, `animacao`, `superficie` e `qualidade` não importam `streamlit`, e é por isso que têm testes. As páginas não têm teste direto: são verificadas abrindo o painel.

---

## 5. Arquivo por arquivo

### `modulos/` — a base comum

| Arquivo | Para que serve | Você mexe aqui quando… |
|---|---|---|
| `config.py` | `Recorte`, `Periodo` e **todas as constantes**: limiares do 30-30-30, IDW, DPI, logos, URLs, tentativas, cores do risco | quer mudar um número que vale para o projeto todo |
| `fonte.py` | de onde vêm os dados: as funções que os produtos e o painel chamam (`estacoes`, `leituras_do_estado`, `leituras_de_apoio`, `previsao`, `semanas`…), e a escolha da fonte pela configuração `FONTE_DADOS`. Com `apis`, repassa ao `inmet.py` e ao `openmeteo.py`; com `banco`, lê do `climageo` com o usuário que só lê e devolve as mesmas colunas. O CEMADEN (`estacoes_cemaden`, `chuva_cemaden`), a ANA (`estacoes_ana`, `chuva_ana`, `rio_ana`, `ana_sem_pluviometro`, `tem_ana`) e os raios (`tem_raios`, `raios_*`, `pontos_de_raios` e os pedidos do "Buscar na NOAA", `pedidos_de_raios` e `pedir_raios`, este com a conexão de gravação) só vêm do banco: com `apis`, voltam vazios | uma fonte nova entra (a API de leitura), ou um dado novo passa a vir do banco |
| `inmet.py` | toda conversa com a API: lista de estações, dados horários (por estação e, para o coletor, de todas as estações numa hora: `baixar_hora`), tentativas, vizinhas, resumo de quem ficou de fora. O token sai das mensagens de erro (`_sem_token`). O INMET aceita **100 consultas por minuto por endereço de rede** e, passado o limite, responde 200 com um aviso no lugar do JSON: o `_consultar` reconhece o aviso e espera, dobrando a espera, sem gastar tentativa. | a API muda, ou a forma de baixar |
| `banco.py` | o banco da UNIGEO (PostgreSQL 16, schema `climageo`): a **única peça que fala SQL**. Conecta com o papel certo (`conectar("gravacao" / "leitura" / "teste")`, pelas variáveis `BANCO_*` do `.env`), cria o esquema (`criar_esquema`, pelo `banco/esquema.sql`), cria e apaga as partições (o banco não tem pg_partman nem pg_cron), grava em lote (`gravar_previsao`, `gravar_semanas`, `gravar_inmet`, `gravar_estacoes`) e lê de volta, nas colunas que o resto do projeto já usa. Guarda só as horas; o dia sai delas na leitura. | muda uma tabela, ou o jeito de gravar |
| `coletor_inmet.py` | o coletor do INMET, chamado pelo `coletar.py`: o cadastro pela lista do INMET, os últimos 3 dias de todas as estações (`coletar_ultimas`, `HORAS_REBUSCADAS`), a sensação térmica, a bateria e o processador por estação (`coletar_extras`) e o histórico (`carregar_historico`), que retoma de onde parou. No máximo uma consulta por segundo (`config.INTERVALO_DO_COLETOR`): 60 das 100 do minuto, e sobram 40 para a equipe. A radiação é gravada com uma casa, como na consulta por estação, para o banco devolver o mesmo número que a API. | muda o que se coleta, ou o ritmo |
| `cemaden.py` | toda conversa com a PED do CEMADEN: o login (o token vale 4 horas e é renovado aos 3,5; a PED o recusa às vezes antes disso, com HTTP 400 e "O Token informado é inválido!", e aí o cliente entra de novo e repete a consulta), o cadastro do estado (`cadastro`, `esta_parada`) e a chuva de um dia UTC do estado inteiro numa consulta (`chuva_do_dia`, `ler_chuva`). No máximo uma consulta a cada 6 s (`config.INTERVALO_CEMADEN`): a PED aceita 12 por minuto por conta. O token carrega o usuário e a senha dentro, então nunca vai para log nem para arquivo; as mensagens de erro saem sem a conta (`_sem_credenciais`). os termos da PED pedem a citação "DATA FROM THE CEMADEN/MCTIC OBSERVATIONAL NETWORK", e a equipe preferiu o crédito em português (`mapas.CREDITO_COM_CEMADEN`, "INMET/SEMADESC/CEMADEN"), que o `boletim.credito` escolhe quando o mapa tem estação do CEMADEN | a PED muda, ou a forma de consultar |
| `coletor_cemaden.py` | o coletor do CEMADEN, chamado pelo `coletar.py cemaden`: o cadastro a cada execução, os últimos 3 dias UTC (`coletar_ultimos`) e o histórico em lotes de 10 dias (`carregar_historico`), que pula os dias já guardados e busca sempre de novo os últimos 3. A estação que não está no cadastro da PED entra pelas leituras (`estacoes_das_leituras`). Depois de 4 dias seguidos sem resposta, a carga para, e o `coletar.py` espera 15 minutos e retoma | muda o que se coleta da PED |
| `ana.py` | toda conversa com o HidroWebService da ANA: o token (`ANA_IDENTIFICADOR` e `ANA_SENHA`, que saem das mensagens de erro), o inventário de um estado (`cadastro`), as leituras de até 10 estações e 30 dias (`leituras`) e as que a ANA atualizou nas últimas horas (`atualizadas`), cada consulta repetida até 5 vezes com espera crescente (`_com_paciencia`). A hora de Brasília vira UTC em `em_utc` | a ANA muda a API, os limites ou o formato |
| `coletor_ana.py` | o coletor da ANA, chamado pelo `coletar.py ana`: de hora em hora, o que a ANA gravou ou corrigiu desde a última leitura do banco (`coletar_ultimas`, `janela_das_ultimas`); uma vez por dia, o cadastro de MS e dos vizinhos a até `config.FAIXA_ANA_KM` da divisa (`atualizar_cadastro`, `faixa`); e o histórico em janelas de até 30 dias, do mais novo para o mais antigo, só os dias que faltam (`carregar_historico`). A conexão com o banco só abre para ler e gravar (`banco.Conectar`) | muda a faixa, a frequência ou o que se guarda |
| `coletor_previsao.py` | o coletor da previsão, chamado pelo `coletar.py previsao` de hora em hora: confere a rodada mais recente de cada modelo e guarda só as das 00Z e 12Z (as das 06Z e 18Z o Open-Meteo completa com a anterior), na grade de 0,25° (`GRADE_DO_COLETOR`) e nos pontos das estações; o EC46 por semana; recupera pela API das rodadas avulsas a rodada dos últimos 7 dias que passou (`rodadas_que_faltam`, `recuperacoes`), uma a cada 4 horas; e apaga as partições da grade com mais de 21 dias. A conferência que não acha rodada nova só lê os metadados, que não gastam cota. O MONAN entra pelo `monan.py`, depois dos modelos do Open-Meteo, com as mesmas regras e na grade de 0,1° dele (`MODELOS_HORARIOS`, `Pontos.de`): não espera o minuto da cota e não para quando ela acaba | muda um modelo, a grade ou quanto tempo se guarda |
| `coletor_raios.py` | o coletor dos raios, chamado pelo `coletar.py raios` de 10 em 10 minutos: lê no controle das tabelas do GLM (a `glm_rt`, que o `coletor_glm.py` alimenta, ou as de um colega, em `config.GLM_SCHEMA`, pela escolha de `config.FONTE_GLM`) os arquivos de 20 s que entraram desde a última vez, e reconta por hora e por célula de 0,1° (`raios_glm_hora`) só as horas que mudaram (`a_recontar`). A contagem roda no próprio servidor, numa consulta que apaga e grava a hora inteira: rodar de novo não duplica nada. Depois, copia os flashes de dentro de MS para a `raios_glm_pontos` (`copiar_pontos`; as horas antigas, `HORAS_DE_PONTOS_POR_EXECUCAO` por vez) e apaga da `glm_rt` os de mais de `config.DIAS_DOS_FLASHES_GLM` dias, só das horas já contadas (`limpar`; 0 desliga) | muda a célula, a caixa do estado ou o que se conta |
| `glm.py` | os arquivos do GLM (GOES-19) no bucket público da NOAA (`noaa-goes19`): a lista dos arquivos de 20 s de uma hora, o download e a leitura do netCDF (dependência: `netCDF4`). Conferido contra arquivos que o colega gravou: os mesmos flashes e os mesmos valores, até o microssegundo do horário | a NOAA muda o bucket ou o formato do arquivo |
| `coletor_glm.py` | o coletor do GLM, chamado pelo `coletar.py glm` a cada minuto: a hora corrente e a anterior (`coletar`), ou um dia inteiro, só o que falta, 8 downloads por vez (`coletar_dias`, pelo `--dia`), e os dias pedidos na página Raios, um por vez (`atender_pedidos`, pelo `--pedidos`, na fila `pedidos_glm`). Grava na `glm_rt` só os flashes a até `config.RAIO_DA_TABELA_GLM_KM` de Campo Grande, e no `controle_glm_rt` um registro por arquivo. O arquivo que não aparece no bucket `config.MINUTOS_PARA_DAR_O_ARQUIVO_POR_PERDIDO` minutos depois de a hora fechar vira "sem cena". Os ids do nosso controle começam em 1 bilhão, para não cruzar com os do colega | muda o raio, a frequência ou o que se guarda de cada flash |
| `retiradas.py` | as estações que a equipe tira dos mapas de uma variável (sensor com defeito à espera da correção do INMET): as variáveis que têm lista (`VARIAVEIS`, as grandezas do painel e o Risco de Fogo), a leitura do `--retirar` (`ler_pedidos`), o nome sem acento ou o código do INMET (`resolver`) e o corte da tabela (`retirar`). Sai só do mapa, do ranking e da interpolação; planilhas, tabelas e gráficos ficam com todas. No painel, as listas vivem no `st.session_state["retiradas"]` | uma variável nova ganha lista, ou muda o que a retirada alcança |
| `openmeteo.py` | a previsão do Open-Meteo: os pontos (grade com uma fileira além da divisa, e as estações), a rodada de cada modelo pelos metadados, os pedidos em lotes que cabem no limite de 600 por minuto, e o dia tirado das horas pela regra do projeto (`diario`), que conta as horas pelo passo de cada modelo (`config.PASSOS_DA_PREVISAO`: as 8 saídas de 3 horas do dia do MONAN valem 24). As semanas (`buscar_semanas`) vêm da API sazonal: as anomalias do EC46, na média dos membros, com a rodada pelos metadados do `ecmwf_ec46`. Os modelos, os 14 dias, os 46 das semanas e o espaçamento da grade ficam em `config.py`. | o Open-Meteo muda, ou muda um modelo, uma variável ou a grade |
| `monan.py` | o MONAN, o modelo do INPE, no servidor de dados do CPTEC: acha as rodadas das 00Z e das 12Z pela lista das pastas (`pronta`: a rodada está inteira quando o `.ctl` e todas as saídas que ele lista estão lá, há pelo menos 10 minutos) e lê de cada saída, um NetCDF4 de 5 GB da Terra inteira, só o recorte de MS, por faixas de bytes, com o `h5py` (`janela_do_estado`, `ler_rodada`). Devolve as colunas do `openmeteo.py`: a umidade e o ponto de orvalho saem da umidade específica e da pressão, a chuva de cada saída da diferença do acumulado, e a rajada fica vazia. As estações são a bilinear da grade, lida uma vez só para os dois conjuntos | o CPTEC muda a pasta, o nome dos arquivos ou a grade, ou entra uma variável do MONAN |
| `arcgis.py` | camadas de pontos de um ArcGIS Feature Service público (o PIN MS): os pontos com só os campos pedidos e em páginas (`pontos`), o nome por extenso de um campo de domínio (`dominio`) e a primeira foto anexada (`primeira_foto`). Recusa pedir um campo proibido, sem diferenciar maiúsculas, e descarta o campo que o servidor mande sem ter sido pedido. A falha do servidor vira `ErroArcgis`. Não sabe o que o ponto significa: isso é do `app/servicos.py` | o PIN MS muda a forma de consultar, ou entra um serviço que não é de pontos |
| `calculos.py` | contas puras: `recortar` (a janela `(início, fim]`), extremos, acumulado de chuva, `criar_grade`, `interpolar_idw` (distâncias em km), `apoio_que_entra` | quer mudar como se interpola ou se recorta no tempo |
| `paletas.py` | as paletas próprias do painel, registradas no matplotlib pelo nome: hoje a da chuva (`"chuva"`, do creme ao azul-marinho). Quem usa o nome importa o módulo, e o registro vem antes do primeiro desenho | muda a cor da chuva, ou entra uma paleta nova |
| `mapas.py` | todos os desenhos: `mapa_pontual`, `mapa_interpolado`, `mapa_de_grade`, os de classes, logos, ranking, setas de vento; `EspecMapa`, `EspecClasses`, `Tela`, `BaseCartografica`. O crédito do subtítulo é o `credito` da espec: "INMET/SEMADESC" por padrão, o do Open-Meteo ou o do MONAN na previsão. Classes de larguras desiguais (chuva, radiação, anomalias) são pintadas uma cor por classe, como a barra da tela; níveis iguais, como os do `main.py`, pela régua do valor. `ranking_absoluto` ranqueia pelo tamanho do desvio, nas anomalias | o **visual** de um mapa muda, nos dois lados |
| `geotiff.py` | o GeoTIFF dos mapas do painel, no padrão das camadas do PIN MS: SIRGAS 2000 (EPSG:4674), pixel de 0,01°, NoData fora do estado (`grade_do_estado`). O IDW é refeito em cada pixel (`idw`); o risco vai pelo vizinho mais próximo, com a paleta (`gravar_classes`). Gravado só com o Pillow, com as tags do GeoTIFF e do GDAL escritas à mão | muda a resolução, o sistema de referência ou o que o GeoTIFF leva |
| `gpkg.py` | o GeoPackage das estações de um mapa (`tabela_das_estacoes`, `gravar`), com o estilo do QGIS dentro, na tabela `layer_styles` (`ESTILO_QML`) | muda o que vai na camada ou o estilo |
| `excel.py` | grava as tabelas num `.xlsx`, uma aba por tabela | o formato da planilha muda |
| `graficos.py` | barras empilhadas, agrupadas e calendário, no estilo comum | um produto precisa de gráfico |
| `produtos/relatorio_inmet.py` | o relatório: o que se calcula por estação, quais abas e **quais mapas** (`especificacoes_mapas`, com títulos e paletas) | muda o conteúdo do boletim |
| `produtos/risco_fogo.py` | a regra 30-30-30 hora a hora, a planilha, os mapas (`espec_nivel_maximo`, `espec_da_hora`…) e os gráficos do período | muda o risco de fogo, no `main.py` **e** no painel |

### `app/` — o painel

| Arquivo | Para que serve |
|---|---|
| `explorador.py` | a entrada do painel (seção 4.2) |
| `paginas/*.py` | as páginas, uma família por arquivo (seção 4.2) |
| `comum.py` | o que duas famílias de páginas ou mais usam (seção 4.2) |
| `variaveis.py` | o catálogo de produtos do painel (`PRODUTOS`), as regras de agregação (`CALCULOS`), a escala de cores (`escala`) e o que já vem escolhido (`PADRAO_MAPA`) |
| `dados.py` | a coleta com cache em disco e download em paralelo (8 por vez), o CSV com as 29 colunas da API e o formato de todo CSV do painel (`csv`: separado por "|", vírgula decimal e no máximo 2 casas, menos as coordenadas; `arredondado`, que também arredonda os dados de todo gráfico, em `comum.grafico`) |
| `chuva.py` | as janelas dos acumulados (3 a 96 h, o mensal e o do período), `cobre` (o dado carregado alcança a janela?), as cascatas e a regra da chuva (`invalidas`: nas janelas de `JANELAS_VALIDADAS`, a estação com leitura em menos de 90% das horas entregues pela rede, ou com 0,0 mm enquanto pelo menos 2/3 das vizinhas a até 100 km mediram 1 mm ou mais, com o motivo de cada uma) |
| `risco.py` | traduz o dado do painel para o formato do `risco_fogo` e de volta. **Não** reimplementa a regra. |
| `boletim.py` | o texto da moldura do PNG do boletim: título, subtítulo, ranking, nome do arquivo |
| `animacao.py` | os GIFs: quais quadros entram e o carimbo de cada um |
| `superficie.py` | a superfície como imagem transparente, para o mapa navegável |
| `interativo.py` | o que vai em cada camada do mapa navegável (pydeck), sem tela: a grade invisível que dá o valor em qualquer ponto (`grade_do_ponto`, `celulas_da_grade`, `celulas_do_risco_na_grade`), o texto do balão (`texto_do_ponto`, com casas a mais perto de um limiar), os pontos das estações e do CEMADEN, os blocos do 3D (`relevo`, `relevo_de_classes`) e as séries do ponto clicado (`serie_do_ponto`, `serie_da_chuva_no_ponto`…). `ESTILO_SEM_FUNDO` é o estilo sem mapa de fundo, para quando a caixa "Mapa de fundo" está desligada |
| `camadas.py` | as peças de pydeck que os mapas navegáveis dividem (os limites, as estações e os pluviômetros, a imagem da superfície, os quadradinhos e os flashes dos raios, os rótulos, o `deck` com e sem o mapa de fundo, a legenda) e a lista do mapa de camadas: o catálogo das nossas camadas, cada uma com o grupo e o ícone da lista, e as que ficam sempre no mapa (`CATALOGO`, `disponiveis`), a lista por grupo (`por_grupo`), as camadas ligadas empilhadas de baixo para cima (`empilhadas`), a grade invisível do valor no ponto do mouse (`juntar_no_ponto`, `grade_do_mouse`), a montagem que só constrói o que está ligado (`montar`) e o fim da janela de tempo, agora ou na data e hora escolhidas (`fim_da_janela`) |
| `servicos.py` | os serviços de fora no mapa de camadas: cada um é um `Servico` (o endereço, o papel de cada campo, o ícone de cada tipo e os campos proibidos) na lista `SERVICOS`, hoje só o `CICOE`. Faz os pontos com a referência da janela de tempo (`pontos_do_servico`, `desde`), a camada de ícones (`camada`), a legenda, a foto sem os metadados (`foto_sem_metadados`), as contas do tempo na hora da observação (`no_local`, o IDW no ponto de cada medida de `MEDIDAS_DA_FICHA`, com o centro do recorte, que dá o número da cor do mapa; `hora_das_medidas`, a leitura mais recente que já chegou da maioria das estações; `mais_perto`, `pluviometros_candidatos`, com o limite de 50 km, `leitura_da_hora`, `chuva_ate`, `flashes_em_volta`) e o HTML da ficha (`ficha`) |
| `raios.py` | as contas da página Raios: a cor e a faixa de cada flash pela idade (`IDADES`), os quadros da linha do tempo do Agora (`quadros_do_agora`, `parada_da_linha_do_tempo`), o círculo (`agora_no_circulo`, `aneis`), as barras de 5 minutos, os pontos do Período pelo quarto da hora (`pontos_por_quarto`, `paradas_do_play`), a densidade por km² (`densidade`, `classe`), as horas e os dias que faltam no banco (`horas_que_faltam`, `dias_que_faltam`) e o andamento do "Buscar na NOAA" (`andamento_da_busca`) |
| `rios.py` | as contas da página Rios: a tendência da cota em 24 h (`tendencia`, `ESTAVEL_CM`, `RECENTE`), a situação de cada estação (`situacao`), as estações das usinas (`de_usina`), os pontos do mapa (`pontos`) e as séries dos gráficos (`serie`) |
| `car.py` | a geolocalização (o imóvel do CAR): reconhece o tipo de cada arquivo pelo conteúdo (`reconhecer`), lê shapefile, GeoJSON, GeoPackage, KML e KMZ, também dentro de .zip (`ler`), lê coordenadas em graus decimais ou em graus, minutos e segundos (`ler_coordenadas`), junta vários imóveis num só para o mapa, com cada um nas partes (`juntos`), e acha as células da grade que o imóvel toca (`celulas_do_imovel`, `resumo`, `resumo_curto`). Tudo na memória |
| `referencia.py` | a localização das estações: o município de cada uma (`tabela_de_referencia`, pelo começo do nome ou pelo ponto), o CEMADEN junto (`com_o_cemaden`) e a busca sem acento (`procurar`) |
| `qualidade.py` | as conferências da aba de qualidade: completude, valores impossíveis, sensores travados |
| `previsao.py` | as contas das páginas de previsão: a cópia guardada de cada modelo até a rodada seguinte (`Guarda`), o catálogo dos gráficos (`GRANDEZAS`) e as séries de cada estação; o catálogo dos mapas do dia (`MAPAS`) e da hora (`MAPAS_DA_HORA`), a escala (a do observado), o acumulado e a `superficie`, que leva a grade do modelo (0,5° na busca direta, 0,25° no banco) à do mapa por interpolação bilinear, e `vizinhos`/`no_ponto`, a mesma bilinear num ponto só; o catálogo das semanas (`MAPAS_SEMANAIS`), com as escalas divergentes, e quais semanas estão inteiras; e o risco de fogo previsto, com a regra do `risco_fogo` usada como está: o nível de cada hora (`risco_por_hora`), o pior nível e as horas em risco alto do dia (`diario_com_risco`), e a grade do dia, com a regra aplicada célula a célula, hora a hora (`risco_na_grade`). A busca é do `modulos/openmeteo.py` (a do MONAN, do `modulos/monan.py`). O MONAN sai de 3 em 3 horas e não dá a rajada: `passo`, `tem_rajada`, `do_modelo` (a "Chuva em 3 h") e `credito` dizem o que muda para ele. |
| `requirements.txt` | as dependências **do painel**. É o que se instala para rodar o painel; o da branch `streamlit` é o que o Streamlit Cloud instala. |

### O resto

| Caminho | Para que serve |
|---|---|
| `shp/` | dois shapefiles por UF, `<UF>_UF_2022` (contorno) e `<UF>_mun_simplificado` (municípios), e o `brasil_e_vizinhos.gpkg` dos mapas largos dos raios. **Precisam estar no git**: a nuvem clona o repositório e não baixa nada na hora. |
| `img/` | os logos dos mapas (PNG transparente). A posição deles fica em `config.LOGOS`. |
| `ferramentas/simplificar_municipios.py` | gera os shapefiles de uma UF a partir da malha 2022 do IBGE (`--uf GO`, `--refazer`) |
| `ferramentas/trava_glm.py` | liga e desliga (`parar`, `retomar`, `estado`) o gatilho que recusa a gravação na tabela de raios do colega (`relampagos_glm_rt`) enquanto ela não é recortada, sem renomeá-la: renomear pede trava exclusiva, que espera qualquer leitura longa (um pg_dump, o ArcGIS) e bloqueia as outras enquanto espera |
| `ferramentas/recorte_glm.py` | a tabela de raios do colega para a nossa: `estimar` (quanto fica e quanto sai, por amostra), `copiar` (os flashes a até 1.500 km para a `glm_rt`, sem o jsonb, com os mesmos ids; pode rodar de novo), `cortar` (apaga da tabela do colega o que passa disso; `--simular`, `--desde`) e `compactar` (o VACUUM FULL, com `--simular` e confirmação). Um dia por transação, pelo `id_cena` (a tabela dele não tem índice no horário), esperando no máximo 5 s por uma trava pesada antes de tentar de novo |
| `ferramentas/brasil_e_vizinhos.py` | gera o `shp/brasil_e_vizinhos.gpkg`: os estados do Brasil (dos contornos do IBGE em `shp/`) e os países em volta (do Natural Earth), simplificados |
| `coletar.py` | a linha de comando dos coletores do banco: `esquema` (cria as tabelas que faltam), `inmet` (de hora em hora), `inmet --extras` (uma vez por dia), `inmet --revisar 30` (uma vez por semana), `inmet --historico DATA`, `previsao` (de hora em hora), `cemaden` (de hora em hora), `cemaden --historico DATA`, `ana` (de hora em hora), `ana --cadastro` (uma vez por dia), `ana --historico DATA [--ate DATA]`, `glm` (a cada minuto), `glm --pedidos` (a cada minuto), `glm --dia DATA` e `raios` (de 10 em 10 minutos). Com `--teste`, grava no `climageo_teste`, com a conexão de teste. Sai com código 1 quando o banco ou alguma consulta falham, para o Agendador marcar. |
| `servidor/coletar.bat` | chama o `coletar.py` pelo Agendador de Tarefas, com a saída em `logs/coletor_<trabalho>.log` (`coletar.bat inmet` grava em `logs/coletor_inmet.log`, `coletar.bat inmet --extras` em `logs/coletor_inmet_extras.log`, e `coletar.bat cemaden` em `logs/coletor_cemaden.log`) |
| `servidor/criar_tarefas.ps1` | cria (ou recria) as dez tarefas dos coletores no Agendador: o INMET de hora em hora aos 50 minutos, os extras às 03:00, a revisão de 30 dias aos domingos à 01:05, a previsão de hora em hora aos 15 minutos, o CEMADEN de hora em hora aos 5 minutos, a ANA de hora em hora aos 35 minutos, o cadastro da ANA às 04:10, o GLM e os pedidos do GLM a cada minuto e os raios de 10 em 10 minutos. As tarefas rodam o código da pasta em que o script rodou, na branch que estiver nela |
| `banco/esquema.sql` | as tabelas do banco, sem o schema na frente: o `banco.py` aponta para o `climageo` (ou o `climageo_teste`) ao conectar. Pode rodar de novo. As tabelas têm de ser do usuário que grava, porque o coletor cria e apaga as partições. |
| `servidor/iniciar_painel.bat` | sobe o painel no servidor Windows da unidade, chamado pelo Agendador de Tarefas. A porta vem da variável `PORTA` (padrão 8501), a saída vai para `logs/painel.log`, fora do git, e o observador de arquivos fica **desligado**: depois de uma atualização, o painel só muda quando a tarefa é reiniciada, em vez de rodar metade código novo e metade velho |
| `.gitattributes` | obriga os `.bat` a ter quebra de linha do Windows (CRLF): com LF, o `cmd.exe` pode pular comandos |
| `legado/` | os scripts originais, só para comparação. Não são usados por nada. |
| `docs/` | este guia, o de migração, as decisões da meteorologia, o escopo da 0.2.2 e as imagens do README |
| `tests/` | seção 7 |
| `.github/workflows/testes.yml` | a CI: roda o pytest no Python 3.14 a cada push, em qualquer branch, e a cada PR para a `main`. Os testes do banco rodam num PostgreSQL 16 com PostGIS que sobe vazio só para eles, com uma senha que só existe ali |
| `requirements.txt` / `requirements-dev.txt` | dependências da linha de comando / mais as do painel (`app/requirements.txt`, porque há testes dos módulos de `app/`) e o pytest. É o que a CI instala |
| `.env` | o token do INMET, a fonte (`FONTE_DADOS`), as conexões do banco (`BANCO_*`), a conta da PED (`CEMADEN_*`) e a do HidroWebService (`ANA_*`). **Nunca vai para o git.** O modelo é o `.env.example`. |

---

## 6. Receitas: onde mexer para cada mudança

Depois de qualquer receita: `pytest`, e, se mexeu no painel, abrir o painel e olhar.

**Mudar um limiar do 30-30-30.** Use `config.LIMIAR_TEMP_MAX`, `LIMIAR_UMIDADE_MIN` e `LIMIAR_RAJADA`. Vale para o `main.py` e para o painel ao mesmo tempo, porque o painel importa a regra. As legendas se ajustam sozinhas (`risco_fogo.rotulos_condicoes`). Para mudar a partir de que nível uma hora ganha mapa horário: `config.NIVEL_MAPA_HORARIO`.

**Mudar a interpolação.** Use `config.IDW_VIZINHOS`, `IDW_POTENCIA`, `RESOLUCAO_GRADE` e `MIN_ESTACOES_INTERPOLACAO`. Muda todos os mapas, nos dois lados. Se mexer em `IDW_VIZINHOS`, o `VIZINHOS_NA_PODA` acompanha, porque é o dobro.

**Mudar o título, a paleta ou o ranking de um mapa do relatório.** Use `relatorio_inmet.especificacoes_mapas`: cada `EspecMapa` ali é um mapa. Para os do risco de fogo, use as funções `espec_*` do `risco_fogo.py`. Elas também alimentam o PNG do boletim do painel, então a mudança vale nos dois lugares.

**Acrescentar um mapa ao relatório.** A coluna precisa existir na tabela: primeiro acrescente-a em `resumir_estacao` e `montar_tabelas`, depois o `EspecMapa` em `especificacoes_mapas`.

**Trocar os logos ou a posição deles.** Os arquivos ficam em `img/`. A posição fica em `config.LOGOS`, como um retângulo em **fração** da moldura do mapa (`[x, y, largura, altura]`), e não em graus. Por isso o logo fica no mesmo lugar em qualquer estado.

**Criar um produto novo para a linha de comando.**
1. Crie um arquivo em `modulos/produtos/` com `NOME`, `TITULO` e `executar(periodo, opcoes) -> int`.
2. Registre-o em `PRODUTOS`, no `main.py`.
3. Escreva os testes com a API simulada.
4. Acrescente a seção dele no README.

O passo a passo está em [`como_migrar_um_script.md`](como_migrar_um_script.md).

**Acrescentar uma variável ao painel.** Acrescente um `Produto` em `variaveis.PRODUTOS`: nome, grandeza, modos, colunas da API, a chave da conta em `CALCULOS`, unidade, paleta e a frase da regra. A escala sai de `variaveis.escala`: uma grandeza nova sem escala fixa fica ajustada ao dado. Se ele deve vir já escolhido, acrescente-o em `PADRAO_MAPA`, e um teste confere que o nome existe.

**Mudar a escala de cores do painel.** As faixas ficam em `variaveis.FAIXAS_FIXAS` e as classes de chuva e radiação em `CLASSES_*`. As cores da chuva vêm da paleta `"chuva"`, em `modulos/paletas.py`; o `main.py` continua na Blues. A troca entre a escala curta e a longa da chuva é decidida por `HORAS_JANELA_CURTA`.

**Acrescentar um estado, ou atualizar um shapefile.**

```bash
python ferramentas/simplificar_municipios.py --uf GO
```

Depois, commite os arquivos novos de `shp/`. O nome e o fuso de cada UF já estão em `config.ESTADOS`. Para MS, a malha municipal é um arquivo da equipe (`shp/MS_mun.*`): se ela mudar, substitua o arquivo e rode com `--refazer`.

**Trocar o token do INMET.**
1. Na sua máquina: coloque o valor novo no `.env`.
2. No Streamlit Cloud: em **Settings → Secrets**, troque `TOKEN_INMET` e dê **Reboot**.

3. No servidor: no `.env` da pasta do projeto, e reiniciar a tarefa do painel (os coletores leem o `.env` a cada execução).

O valor não deve aparecer em nenhum arquivo versionado: o `.env` está no `.gitignore`, e antes de cada commit vale procurar o token nos arquivos que o git acompanha (`git ls-files`). O mesmo vale para as conexões do banco (`BANCO_*`), a conta da PED (`CEMADEN_*`) e a da ANA (`ANA_*`).

**Mudar o raio do agrupamento dos mapas de chuva.** Use `config.AGRUPAR_CHUVA_KM` (15 km, pedido da equipe em 13/11/2026). Ele vale para os mapas de chuva em PNG do painel, o da tela e o do boletim, e para o mapa navegável enquanto o estado inteiro está à vista (lá, os rótulos que não são o maior do grupo são medidos em metros e só aparecem quando se aproxima o mapa): das estações a até esse raio umas das outras, em cadeia (`calculos.grupos_de_vizinhas`), só a de maior valor vai ao desenho e ao ranking (`mapas.o_maior_de_cada_grupo`, pela `EspecMapa.agrupar_km`). A superfície continua com todas. Com 0, o agrupamento some. Os mapas do `main.py` não usam o agrupamento.

**Pôr outro serviço do PIN MS (ou de outro ArcGIS) no mapa de camadas.** Acrescente um `Servico` em `servicos.SERVICOS`, com o endereço da camada (`.../FeatureServer/0`), o campo do tipo (de domínio), o da descrição, o da data da observação, os da atualização, o ícone de cada código do tipo e os **campos proibidos**: tudo o que for dado pessoal (contato, quem criou e quem editou). Ele entra no quadro sozinho (`camadas_dos_servicos`), em cima das nossas camadas, com a ficha e o tempo na hora. Antes, confira no `.../FeatureServer/0?f=json` os nomes dos campos, o `maxRecordCount` e se a camada é pública.

**Pôr um produto nosso como camada.** Acrescente uma `Camada` em `camadas.CATALOGO`, na posição em que ela deve ficar no mapa (de cima para baixo), com a opacidade, se abre ligada, o grupo e o ícone dela na lista do botão "Camadas" (um nome dos Material Symbols), e o construtor dela no dicionário `construtores` de `corpo_das_camadas`: uma função que recebe a opacidade e devolve as camadas do pydeck, de preferência montadas com as peças de `camadas.py`. A carga do dado fica dentro do construtor, para a camada desligada não carregar nada. Se ela tiver legenda, guarde-a em `legendas`, com a chave da camada.

**Atualizar uma dependência.** Para a linha de comando, use o `requirements.txt`. Para o painel, o `app/requirements.txt` (na branch `streamlit`, é o que a nuvem instala). O teste `test_app_requisitos` importa o painel num processo à parte e falha se ele carregar algo que não está declarado ali.

---

## 7. Testes

```bash
pip install -r requirements-dev.txt
pytest
```

- **Um arquivo de teste por módulo**: `test_calculos.py` testa `calculos.py`, `test_app_chuva.py` testa `app/chuva.py`, e assim por diante. `test_main.py` cobre a linha de comando.
- **Nenhum teste usa a internet nem o token.** O `tests/conftest.py` tem três fixtures que fazem isso valer:
  - `api_simulada` substitui o INMET por estações e leituras sintéticas, inclusive duas vizinhas, para os produtos rodarem inteiros: planilha e mapas.
  - `sem_rede` (automática) faz qualquer tentativa de acesso à rede falhar na hora, com o endereço na mensagem. Se um teste novo falhar com "teste tentou acessar a rede", faltou simular algo.
  - `sem_esperas` (automática) zera as pausas entre tentativas, a espera no limite do INMET e o ritmo do coletor, para nenhum teste dormir.
- **Os testes do banco usam um PostgreSQL de verdade.** O `tests/test_banco.py`, o `tests/test_coletor_inmet.py` e parte do `tests/test_app_raios.py` conectam pelo `BANCO_TESTE` do `.env` e trabalham no schema `climageo_teste`, que as fixtures `conexao` e `limpa` (no `conftest.py`) apagam e recriam a cada módulo de testes (o `banco.recriar_schema_de_teste` recusa qualquer schema que não termine em `_teste`). Sem a conexão, os testes são pulados. Na CI, o GitHub Actions sobe um PostgreSQL 16 com PostGIS só para eles. A trava `sem_rede` não os alcança: ela fecha o `requests`, e o banco é outro caminho.
- **As páginas não têm teste de tela.** Por isso as contas moram fora delas. Os testes de `tests/test_app_requisitos.py` as vigiam de fora: um confere as dependências declaradas, outro percorre o código do `explorador.py`, do `comum.py` e de `app/paginas/` e exige `max_entries` em todo `cache_resource`. Um terceiro exige que nenhuma função tenha uma variável com o nome da função que ela chama, o que daria `UnboundLocalError` só na tela.
- Antes de corrigir um defeito, vale escrever o teste que o reproduz e ver o teste **falhar**. Muitos testes do projeto nasceram assim, e o nome deles diz qual defeito guardam.

---

## 8. Armadilhas conhecidas

**O Streamlit não recarrega `modulos/` nem os outros arquivos de `app/`, as páginas incluídas.** Ele só relê o script, o `explorador.py`, a cada execução; desde a v0.6.0, quase todo o painel está fora dele. Quem muda uma função em `app/chuva.py` ou em `modulos/mapas.py` e só recarrega a página continua rodando o código velho, ou leva um `AttributeError` com o código certo no disco.
- Na sua máquina: pare o servidor (Ctrl+C) e rode `streamlit run app/explorador.py` de novo.
- No Streamlit Cloud: **Manage app → ⋮ → Reboot app**, depois de todo push na branch `streamlit` que mexa fora do `explorador.py`.

**A API do INMET é instável.** Ela encerra conexões e às vezes devolve corpo vazio (`Expecting value: line 1 column 1`). Toda consulta passa por `inmet._consultar`, que tenta 3 vezes (2 s, depois 4 s). Se nem assim vier, a estação aparece no resumo como "falha na consulta", e vale rodar de novo mais tarde. Erro 4xx (token inválido, estação inexistente) falha de primeira, porque repetir não resolve.

**A estação em pane devolve linha sem medida.** Ela é tirada da lista pelo `CD_SITUACAO`. Se voltar a entrar, a chuva dela vira "0,0 mm" falso, e no mapa de chuva o 0 mm é desenhado como seca (decisão da equipe de 15/09).

**A hora das 00:00 e o fuso** (seção 2.2). Qualquer agrupamento por dia, ou por mês, que não recue a leitura das 00:00 está errado. Qualquer hora local que não venha do fuso do recorte está errada para os estados em GMT-03.

**A escala de cores é diferente nos dois lados.** No painel ela é fixa por grandeza; no `main.py` ela se estica ao dado do dia. Os dois estão certos, mas o mesmo dia sai com cores diferentes na tela e no relatório. O PNG do boletim do painel usa a escala da tela.

**A primeira consulta na nuvem é lenta.** O Streamlit Cloud apaga o `cache/` a cada publicação e quando o app acorda depois de um tempo parado. Quem abre logo depois paga a consulta inteira.

**A memória na nuvem é pouca.** O plano gratuito corta perto de 1 GB, e os caches são do processo, divididos por todos. Todo `cache_resource` tem teto (`max_entries`), e os GIFs têm poucos lugares no cache de propósito.

**A PED do CEMADEN tem os seus jeitos.** Conferidos contra a API em novembro de 2026:
- O limite de 12 consultas por minuto é **da conta**, e não da máquina: um script de teste rodando com a mesma conta durante a carga do histórico divide o limite com ela.
- O dia sem leitura nenhuma no estado vem com HTTP 202 e só o aviso "Nenhum resultado foi encontrado", e conta como dia vazio.
- A estação parada não manda nada: a hora sem leitura é hora sem dado, e não seca. Já a estação que mede e não chove manda o zero escrito, uma vez por hora.
- O `dh_inicio_inativo` do cadastro vem preenchido em toda estação: é o começo da última parada. Parada é a que não mandou nada depois dele (`cemaden.esta_parada`).
- O histórico tem leituras impossíveis, de 100 a 235 mm numa leitura de 10 minutos. Nada as filtra: elas entram nos mapas daqueles dias, e a estação sai pela gaveta "Estações retiradas".

**O HidroWebService da ANA tem os seus jeitos.** Conferidos contra a API em dezembro de 2026:
- A hora vem na de Brasília, com o horário de verão de antes de 2019; o banco guarda em UTC (`ana.em_utc`) e o painel mostra na hora de MS.
- Uma consulta leva até 10 estações e até 30 dias. O serviço oscila, com 503 e 504 seguidos: uma rodada longa passa dos 10 minutos em que o servidor do banco derruba a conexão parada, e por isso o coletor só abre a conexão para ler e gravar.
- Uma telemétrica pode ter dois códigos, o de pluviométrica e o de fluviométrica, e a série volta sempre com o de fluviométrica, com a chuva junto: quem pede não pode supor que volta o código que pediu.
- Cada medida tem a sua situação, o controle de qualidade da ANA (0 ok, 1 suspeito, 2 ruim). O painel usa só as boas.
- A régua do barramento de uma usina manda o campo da chuva zerado: a telemétrica que nunca passou de 0,0 mm em `config.ANA_SEM_PLUVIOMETRO_DIAS` dias de leitura fica fora da chuva (`fonte.ana_sem_pluviometro`).

**O pydeck tem os seus jeitos.** Conferidos no Streamlit 1.64:
- Todo texto (ou lista de textos) passado ao `pdk.Layer(...)` vira **expressão** ("@@=..."). Um texto literal, como a imagem de um `BitmapLayer` ou o `character_set` de um `TextLayer`, vai depois de criar a camada, por atribuição. Nos rótulos, o `camadas.rotulos` já faz isso com a fonte e com os textos de `TEXTOS_PUROS_DO_ROTULO` (`size_units`, `get_text_anchor`, `get_alignment_baseline`). O `size_units="meters"` passado no construtor chegou ao navegador como função, e os números escondidos da chuva saíram com os 12 px de sempre de 24 a 26/11/2026.
- A seleção do Streamlit (`on_select="rerun"`) apaga as camadas que ele conhece (PolygonLayer, ColumnLayer, Text, Scatter…) quando algo é escolhido, menos o `GridCellLayer`: é por isso que os blocos do 3D são `GridCellLayer`, com uma camada clicável por cima. O apagado é no preenchimento de cada objeto não escolhido, limitado a 102 de 255 (40%), e não na opacidade da camada: no mapa de camadas, com um relato escolhido, a opacidade de uma camada quase não muda os pontos e as células, e a imagem da chuva fica como está. A seleção continua marcada depois de fechar a ficha, e por isso a ficha só abre quando a seleção muda (`ponto_visto`). E dois tipos de camada diferentes com o mesmo `id` quebram o deck.gl.
- O clique devolve só o objeto escolhido (o índice e os dados dele), nunca a coordenada clicada. O valor "em qualquer ponto" sai de uma grade invisível de células clicáveis (`interativo.grade_do_ponto`).
- O `CollisionFilterExtension`, que esconderia os rótulos sobrepostos, está no pacote do Streamlit, mas esconde **todos** os rótulos. Para esconder rótulos até aproximar, o caminho é o tamanho em metros (`size_units="meters"`, com `size_min_pixels=0`).
- Sem `map_style`, o Streamlit põe o fundo do Carto; um estilo em dicionário é recusado. O "sem fundo" é uma URL `data:application/json,` sem fontes (`interativo.ESTILO_SEM_FUNDO`).

**Dois gráficos do Altair com o mesmo parâmetro de ponteiro não podem ficar um dentro do outro.** O Vega acusa "Duplicate signal name". Os gráficos abertos pelo clique compartilham o eixo e a régua por funções (`_eixo_do_tempo`, `_navegar_e_apontar`, `_regua_do_instante`), sem aninhar.

**Os coletores rodam a branch que estiver na pasta.** As tarefas do Agendador chamam o `coletar.py` da pasta onde o `criar_tarefas.ps1` rodou. Trocar a branch dessa pasta por uma sem o coletor de um dado faz a tarefa dele falhar, e o painel que roda dali passa a mostrar o código da outra branch depois de reiniciado.

**Uma biblioteca que falta derruba todos os coletores.** O `coletar.py` importa todos os coletores no topo, e o da previsão importa o `h5py`, que lê o MONAN. Sem ele na pasta das tarefas, o `coletar.py` nem abre, e param também o INMET, o CEMADEN, a ANA e os raios. Antes de trocar a branch dessa pasta por uma que traga biblioteca nova, rode `pip install -r requirements.txt` ali.

**O Windows e os emojis.** A saída redirecionada do Windows usa cp1252, que não escreve os emojis dos avisos. O `main.py` se protege disso com `_saida_em_utf8`, e o painel com as mesmas duas linhas no topo do `explorador.py`. Um script novo que imprima avisos precisa do mesmo cuidado.

---

## 9. Versões, branches e publicação

- **Cada versão é feita numa branch com `v`** (`v0.2.3`) e entra na `main` por PR. Ao fechar a versão, ela ganha uma **tag sem `v`** (`0.2.3`). Os nomes diferem de propósito: com o mesmo nome nos dois, o git avisa que o nome é ambíguo e escolhe sozinho.
- **`git describe --tags`** diz em que versão uma cópia está: `0.2.3`, ou `0.2.3-2-g1a2b3c4` para dois commits depois dela.
- **O `CHANGELOG.md` é para quem usa.** Cada versão abre com "Atenção ao atualizar", o que pode quebrar um comando ou mudar um resultado. Teste, CI e reorganização interna não entram nele.
- **As mensagens dos commits explicam o porquê**, e são longas de propósito. `git log --follow arquivo` e `git blame` levam da linha ao motivo.
- **São duas linhas, uma para cada instalação** (decisão de 25/11/2026), e o painel de uma é bem diferente do da outra:

  | Branch | Linha | Dados | Painel | Onde roda |
  |---|---|---|---|---|
  | `main` | 0.4.x em diante | o banco da UNIGEO (`FONTE_DADOS=banco`), com os coletores; também roda só com as APIs, na máquina de quem não alcança o banco | uma página por assunto, Navegável ou Boletim | o painel da equipe na rede da unidade, e o `main.py` |
  | `streamlit` | 0.3.x, parada na 0.3.9 | só as APIs | as abas antigas (Mapas Boletim, Chuva, Risco de Fogo…) | o Streamlit Cloud |

  O app do Streamlit Cloud publica da `streamlit` desde 25/11/2026 (de 07/10 a 25/11 publicava da `main`), com `app/explorador.py` como arquivo principal, o `app/requirements.txt` daquela branch, Python 3.14 e o `TOKEN_INMET` nos Secrets do app. **O merge de uma versão na `main` não muda o painel da nuvem.**
- **Uma linha não recebe a outra.** A `main` nunca é levada à `streamlit`, nem a `streamlit` à `main`: os painéis são diferentes demais para um merge. Uma correção para a nuvem, se precisar, sai de uma branch criada a partir da `streamlit`, entra nela por PR (com base na `streamlit`) e ganha a tag seguinte da linha 0.3 (`0.3.10`). Uma correção que valha para as duas linhas é feita duas vezes, uma em cada. Depois de cada push na `streamlit` que mexa fora do `explorador.py`, vem um Reboot (seção 8).
- **O Community Cloud não deixa trocar a branch de um app publicado.** Para mudar a branch, o caminho é apagar o app e publicar de novo, e antes copiar o conteúdo dos Secrets. O endereço `.streamlit.app` costuma poder ser reaproveitado; as estatísticas de acesso se perdem. Foi assim que o app passou da `main` para a `streamlit`.
- **Enquanto a VM não fica pronta, o painel da equipe e os coletores rodam numa estação de trabalho da unidade**, na pasta do projeto, lendo do banco. Ela fica numa branch de versão e só muda quando alguém atualiza a pasta e reinicia o painel.
- **O servidor definitivo roda uma tag**, e só muda quando alguém decide: `git fetch --tags`, `git checkout 0.3.2`, instalar o que faltar no ambiente virtual e reiniciar a tarefa do painel no Agendador de Tarefas do Windows. Voltar uma versão é o mesmo caminho, com a tag anterior. A VM da unidade é Windows e, por ora, roda sem Docker (passo 8 de [`plano_arquitetura.md`](plano_arquitetura.md)).
- **Dentro da `main`, o mesmo código para o servidor e para quem roda na própria máquina.** O que muda entre eles (de onde vêm os dados, senhas, chaves) vem da configuração, no `.env`, e não de código diferente.
- **A CI roda no GitHub a cada push, em qualquer branch, e a cada PR para a `main`**, no Python 3.14. O resultado aparece como ✓ ou ✗ ao lado do commit.
- **Antes de commitar, confira que o token, as conexões do banco e a conta da PED não estão em nenhum arquivo versionado.** O repositório é público.
- **A partir da 0.4.1, o painel da `main` depende do `psycopg`** (está no `app/requirements.txt`), mesmo com a fonte `apis`. A `streamlit` não o tem, nem precisa.

---

## 10. Onde está o porquê de cada coisa

| Pergunta | Onde procurar |
|---|---|
| Por que a regra é assim? (o dia de MS, a mínima de 24 h, o 0 mm no mapa, IDW em km, o 30-30-30 hora a hora, a cascata ser soma) | [`questoes_meteorologia.md`](questoes_meteorologia.md): as decisões da equipe, com data |
| Por que o estado virou parâmetro? Por que as vizinhas e a poda? | [`escopo_v0.2.2.md`](escopo_v0.2.2.md) |
| Por que a previsão é assim? Por que o Open-Meteo, a grade de 0,25°, as horas guardadas por rodada, a API de leitura? | [`escopo_v0.3.1.md`](escopo_v0.3.1.md) |
| Por que o MONAN vem de 3 em 3 horas, na grade de 0,1° e sem a rajada? | a entrada da 0.6.1 do [`../CHANGELOG.md`](../CHANGELOG.md) e a mensagem do commit dele |
| Em que ordem o projeto vai para o servidor da UNIGEO? | [`plano_arquitetura.md`](plano_arquitetura.md) |
| O que mudou de uma versão para outra? | [`../CHANGELOG.md`](../CHANGELOG.md) |
| Por que esta linha está assim? | o comentário em cima dela e a docstring do topo do arquivo; depois, `git blame` e a mensagem do commit |
| Como trazer um script antigo para o projeto? | [`como_migrar_um_script.md`](como_migrar_um_script.md) |
| Como usar cada produto e o painel? | [`../README.md`](../README.md) |

O código foi escrito para ser lido: a docstring do topo de cada arquivo e os comentários dizem **por que** uma coisa é como é, não só o que ela faz. As funções não têm docstring desde 14/10/2026: o porquê fica no comentário, quando há um. Quando algo parecer estranho (um recuo de uma hora, uma cópia que parece desnecessária, um teto de cache), a explicação costuma estar a duas linhas de distância.
