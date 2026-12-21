# Changelog

O que mudou em cada versão, do ponto de vista de quem usa: quem roda `python main.py` e quem abre o painel. A versão mais nova fica no topo; o detalhe técnico de cada mudança está nas mensagens dos commits.

Cada versão separa as mudanças em até quatro grupos:

- **Atenção ao atualizar** — o que pode quebrar um comando anotado ou mudar um resultado já conhecido. Vale ler antes de tudo.
- **Novo**, **Mudou** e **Corrigido**.

Para atualizar a sua cópia, veja [Como atualizar](README.md#como-atualizar).

## [0.6.1] — 21/12/2026

A previsão ganha um quarto modelo, o **MONAN**, o modelo do INPE, ao lado do ECMWF, do GFS e do ICON. Ele vem do servidor de dados do CPTEC, e não do Open-Meteo, e só aparece no painel que lê do banco. O Streamlit Cloud continua na 0.3.9.

### Atenção ao atualizar

- **Os coletores precisam do `h5py`**, a biblioteca que lê os arquivos do MONAN. Instale antes de pôr a 0.6.1 na pasta das tarefas, com o ambiente virtual ativo: `pip install -r requirements.txt`. Sem ele, o `coletar.py` não abre, e **todos** os coletores param, e não só o da previsão.
- **O banco cresce uns 2 GB**: a grade do MONAN, de 0,1° e de 3 em 3 horas, ocupa uns 93 MB por dia (as rodadas das 00Z e das 12Z), e fica guardada 21 dias, como a dos outros modelos. Não há tabela nova: o MONAN vai nas tabelas da previsão, com o modelo `monan`, e o `coletar.py esquema` não precisa rodar.
- **Na primeira semana**, o coletor recupera as rodadas do MONAN dos últimos 7 dias, uma a cada 4 horas, como faz com os outros modelos.
- **O painel precisa ser reiniciado**: Ctrl+C e `streamlit run app/explorador.py`, ou, no servidor, a tarefa do painel.

### Novo: o MONAN

- **Na previsão (MS)**, o MONAN entra no seletor de modelo da Mapas e da Chuva e nos gráficos das estações, ao lado dos outros três. O clique num ponto compara os quatro.
- **Como ele vem**:
  - de 3 em 3 horas, como sai do modelo, sem interpolar;
  - na grade de 0,1° do modelo (~11 km, 3.375 pontos em MS), mais fina que a de 0,25° dos outros;
  - **sem a rajada**, que o modelo não dá. Por isso ele não entra no **Risco de Fogo**, nem nos mapas nem no calendário da estação, e os mapas da rajada avisam que ela falta.
- **As rodadas**: a das 00Z vai até o dia 10 e chega por volta das 06:30 UTC (às vezes só às 09:30); a das 12Z vai até o dia 5 e chega por volta das 18:00 UTC. Como nos outros modelos, a página mostra a mais recente: entre as 18:00 UTC e a chegada da 00Z, o MONAN tem só uns 4 dias inteiros.
- **O dia do MONAN** são as 8 saídas das 02:00 às 23:00 de MS. A máxima e a mínima saem desses 8 valores, e não de 24, e podem ficar um pouco aquém das do dia. A chuva do dia vai das 23:00 da véspera às 23:00.
- **Na Chuva hora a hora**, o mapa do MONAN é a **"Chuva em 3 h"**: a chuva das 3 horas que terminam em cada saída. O deslizante anda de 3 em 3 horas, e o GIF tem um quadro a cada 3 horas.
- **O crédito** é "MONAN (INPE/CPTEC)/SEMADESC", na página e no PNG do boletim.
- **No coletor** (`python coletar.py previsao`, o mesmo de hora em hora): o MONAN é buscado depois dos três modelos do Open-Meteo, com as mesmas regras (as rodadas das 00Z e das 12Z, a rodada só quando está inteira no servidor e a recuperação dos últimos 7 dias). De cada arquivo de 5 GB, ele lê só o pedaço que cobre MS, uns 400 KB por saída: a rodada das 00Z leva cerca de um minuto. O MONAN não gasta a cota do Open-Meteo, e o fim da cota não o impede.
- **Na busca direta** (`FONTE_DADOS=apis`), nada muda: continuam os três modelos do Open-Meteo.

## [0.6.0] — 21/12/2026

O painel por dentro: o `app/explorador.py`, que tinha as dez páginas em 8.465 linhas, foi dividido em arquivos, um por família de páginas. Na tela nada muda, e cada clique fica cerca de três vezes mais rápido no servidor. O Streamlit Cloud continua na 0.3.9.

### Atenção ao atualizar

- **Para quem mexe no código do painel**: as páginas saíram do `app/explorador.py`.
  - Elas ficam em `app/paginas/`, uma família por arquivo: `observado.py` (Mapas, Chuva e Risco de Fogo), `previsao.py` (as quatro da previsão), `raios.py`, `rios.py` e `camadas.py` (o Mapa de camadas).
  - O que duas ou mais famílias usam fica no `app/comum.py`: as cargas das leituras, os mapas navegáveis, o painel ao lado do mapa, as gavetas das retiradas, o menu Baixar e a linha do tempo com play.
  - O `explorador.py` virou só a entrada, com 158 linhas: o menu, os filtros lembrados entre as páginas, o brasão e o zoom dos mapas. O comando para abrir o painel não muda.
  - A [seção 4.2 do guia de manutenção](docs/guia_de_manutencao.md#42-como-o-painel-está-organizado) diz onde fica cada coisa.
  - Uma cópia local com mudanças no `explorador.py` antigo não se junta sozinha: refaça a mudança no arquivo novo.
- **O painel precisa ser reiniciado**: Ctrl+C e `streamlit run app/explorador.py`, ou, no servidor, a tarefa do painel.

### Mudou

- **Cada interação fica cerca de três vezes mais rápida no servidor**: na página Mapas, com o cache cheio, o script da página passou de ~25 ms para ~8 ms. A cada clique o Streamlit roda o `explorador.py` de cima a baixo, e com as páginas dentro dele refazia a chave de cada um dos 68 caches; num módulo importado, ela é feita uma vez só. Num clique ninguém sente a diferença, mas com muita gente no painel sobra processador.

## [0.5.5] — 18/12/2026

O painel ganha o layout do painel de clima da Aprosoja/MS: **o mapa à esquerda e um painel de informações à direita**, em todas as páginas com mapa, menos a Semanas. A página **Rios** ganha a **linha do tempo com datas e play**, e o clique num município da **quantidade de raios** mostra os flashes dele hora a hora. O Streamlit Cloud continua na 0.3.9.

### Atenção ao atualizar

- **As páginas mudaram de forma** (veja Novo):
  - o título sai da página e vira o cartão do alto do painel;
  - a **Qualidade dos dados**, que era uma aba da página Mapas, vira um expansor no painel;
  - as **gavetas das retiradas** ficam paradas no painel, e não mais flutuando por cima do mapa.
- **A página Rios não usa mais o período da barra lateral**: as datas ficam na linha do tempo, acima do mapa.
- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py`).

### Novo: o mapa à esquerda e o painel à direita

Primeiro no Mapa de camadas (16/12), depois nos Raios, nos Rios e na Chuva (17/12), e por fim no Risco de Fogo, nos Mapas e na Mapas, Chuva e Risco de Fogo da previsão (18/12):

- **À esquerda**, numa linha:
  - os filtros: a agregação, a variável ou o método e o seletor "Mapa: Navegável | Boletim";
  - um menu **"Opções"** com o desenho: os valores das estações, a escala ajustada ao dado, o relevo 3D.

  Embaixo deles vai a linha do tempo, e o mapa ocupa a altura que sobra da tela: no mínimo 380 px, ou 260 px no boletim, que leva a régua de cores dentro da própria caixa.
- **À direita**, um painel que rola sozinho:
  - **o cartão do alto**: "ao vivo", com o ponto verde, ou o instante mostrado;
  - **os números em cartões**: a maior, a menor e a média das estações; na chuva, a maior chuva e as estações com chuva; no risco, quantas estações em cada nível;
  - **a legenda e o "Baixar"**;
  - **o que se clicou no mapa**;
  - **a gaveta das retiradas**;
  - **o que não é mapa**: as séries, as cascatas, os gráficos do risco e a qualidade dos dados.
- **Na Localização das estações**, a busca vai na linha dos filtros e a lista no painel.
- **A Semanas da previsão** continua como era.

### Novo

- **Rios: a linha do tempo**, como a do Mapa de camadas:
  - **data início, data fim, passo e play** em looping, acima do mapa;
  - **sem datas**, os 30 dias até agora, que se atualizam a cada 10 minutos;
  - **a janela da variação**, de 1 h, 6 h, 12 h, 24 h, 48 h, 72 h ou 7 dias, no lugar das 24 h fixas. Ela vale para a cor e o número no mapa e para o quadro "Nível dos rios": a coluna "Em ..." e a média, a máxima e a mínima;
  - **os gráficos** seguem as datas da linha do tempo;
  - **na tela cheia do mapa**, a linha do tempo vai junto.
- **Raios por município: o clique no município** (no navegável da quantidade por município) abre no painel:
  - os números dele: os flashes, a posição no ranking e os flashes por km²;
  - um histograma dos flashes por hora, com uma barra de duas alças que escolhe as horas do gráfico, como o "Horas de Gráfico" da REDEMET;
  - as 5 horas de pico do período inteiro.

## [0.5.4] — 15/12/2026

A chuva ganha **três gavetas de retiradas**, uma por rede, com a devolução ao mapa, e o **método UTC**. O período passa a abrir nos **7 dias até hoje**, e a página Raios ganha a **quantidade de flashes por município**. Nos Raios e no Mapa de camadas, o **play** passa a rodar **em looping**, e a **tela cheia** leva junto a linha do tempo e as legendas. Todas as páginas ganham o **brasão** do estado na barra lateral, e todos os mapas, o **zoom em passos menores**. O Mapa de camadas ganha **data início e data fim** e um play mais leve. O Streamlit Cloud continua na 0.3.9.

### Atenção ao atualizar

- **O painel precisa subir da raiz do projeto**:
  - o novo `.streamlit/config.toml` liga o `server.enableStaticServing`, e o Streamlit lê esse arquivo da pasta de onde sobe (o `servidor\iniciar_painel.bat` já entra nela);
  - com ele, os limites do estado e dos municípios vão ao navegador como arquivo, em `app/static/` (fora do Git), baixados uma vez;
  - sem ele, os limites voltam a ir dentro do mapa, a cada passo do play.
- **O período da barra lateral abre nos 7 dias até hoje**, e não mais até ontem, no Mapas, na Chuva, no Risco de Fogo e nos Rios. Quem não mexe nele continua acompanhando o dia, com o painel aberto de um dia para o outro.
- **O Mapa de camadas troca a "data e hora" por "data início" e "data fim"** (veja Novo).
- **O `.devcontainer` saiu**: o Streamlit Cloud o criou em 22/09 para um Codespace que ninguém usa, e ele ficou parado no Python 3.11. A branch `streamlit` continua com o dela.
- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py`).

### Novo

- **Chuva: as retiradas em três gavetas**, uma embaixo da outra: a do INMET/SEMADESC, a do CEMADEN e a da ANA.
  - A lista manual de cada gaveta só mexe nas estações da rede dela.
  - A estação que a regra da chuva tirou ganha uma caixa que a **devolve** ao mapa, ao ranking e à interpolação, só na sessão. A devolvida continua na lista, com o motivo, para sair de novo, e a nota embaixo do mapa a cita.
  - O Mapa de camadas tem as mesmas três gavetas. Os Mapas e o Risco de Fogo continuam com uma gaveta só.
- **Chuva: o método UTC**, um quarto botão no Método do observado. O dia é o da OMM, de 00 a 24 UTC, mas a janela fecha em qualquer hora, como no método MS, com a barra e os textos em UTC e a hora de MS ao lado. A Chuva da previsão fica com os três métodos de antes, porque nela o UTC seria a OMM repetida.
- **Raios: a quantidade de flashes por município**, no Período, com o mapa em Densidade ou Boletim:
  - o seletor **"Mostrar"** troca a densidade pela contagem de cada município, com o número e a cor da classe em cada um, no navegável ou no PNG do boletim;
  - abaixo vêm o ranking dos 20 com mais flashes e a tabela de todos, com a área e os flashes por km², que se baixa em CSV;
  - os dias sem os pontos no banco ficam de fora, com um aviso.
- **O play em looping**, nos Raios (Agora e Período) e no Mapa de camadas: do último quadro, ele volta ao primeiro, até alguém apertar o pause.
- **A tela cheia leva junto o que o mapa precisa**: o botão de tela cheia do Streamlit só prendia o mapa, e o resto ficava atrás dele.
  - **Raios**, nos cinco mapas navegáveis: a linha do tempo, com o play, o Passo e a Velocidade, vai para o alto, e a legenda para o canto de baixo.
  - **Mapa de camadas**: a linha do tempo, as legendas e a ficha do ponto clicado, cada uma numa caixa que recolhe e rola por dentro.
  - **Rios**: os cartões das situações vão para o alto, a legenda para o canto de baixo à direita e o quadro "Nível dos rios" para o canto de baixo à esquerda.
- **O brasão do estado**, com o nome, no topo da barra lateral, acima do menu das páginas, num cartão branco. É o lado direito da logo da SEMADESC dos boletins (`img/brasao_ms.png`). Com a barra recolhida, o canto da página mostra só o brasão.
- **O zoom em passos menores**, em todos os mapas navegáveis:
  - a roda do mouse anda ~0,32 nível por clique, deslizando (antes, 0,55, de uma vez);
  - os botões + e − e as teclas + e − andam meio nível (antes, um nível inteiro).
- **Mapa de camadas: data início e data fim** no lugar da data e hora. A linha do tempo vai de uma à outra, em dias inteiros, para tocar em looping só os dias de um evento.
  - Sem a data fim, ou com ela hoje, ela vai até agora e anda no tempo real.
  - Sem a data início, ela volta 30 dias.
  - Um intervalo de mais de 30 dias fica nos 30 a partir do início, com aviso.
- **Mapa de camadas: a camada "Rios sem as usinas"**, logo abaixo da de todos os rios: a mesma camada, sem as estações de PCH, UHE e CGH, que enchiam o mapa de números.
- **Mapa de camadas: as legendas num expansor**, que recolhe para liberar o mapa.

### Mudou

- **O play do Mapa de camadas, mais fluido**:
  - os limites vão como arquivo (veja Atenção);
  - tocando, o valor no ponto e o balão dos flashes ficam de fora;
  - o quadro seguinte se monta enquanto o atual está na tela.

  No ritmo Normal, cada quadro caiu de 2,2–5,1 MB para 0,06–1,3 MB, e as travadas do mapa, de 133–284 ms para 50–67 ms.
- **Chuva, janela "Período"**: o começo deixa de ficar preso no primeiro dia da barra lateral. Os dois marcadores andam livres dentro do período, e o acumulado é a chuva entre eles. Outro período na barra lateral volta o começo ao dele.
- **As linhas do tempo do Mapas e do Risco de Fogo**, hora a hora e por dia, abrem no último registro, e quem está na última parada acompanha a hora nova que chega.
- **O INMET manda as horas de hoje que ainda não passaram, sem valor**: as paradas do Mapas e as da Chuva hora a hora e por dia param no último registro, e as cascatas e a série do ponto da Chuva também.
- **Qualidade dos dados**: só a linha com alguma medida conta como hora com dado, e as horas que ainda não passaram não contam como falta.

### Corrigido

- **Mapa de camadas: a ficha pulava para outra estação ou outro relato** quando os dados mudavam (no play, ou na atualização de cada minuto). O Streamlit trocava o ponto marcado pelo que ficava na mesma posição, sem clique. Agora o clique é reconhecido pela posição marcada em cada camada.
- **As caixas por cima do mapa na tela cheia** (Raios e Mapa de camadas) tinham fundo sempre escuro, e no tema claro as letras escuras ficavam sobre ele. Agora o fundo segue o tema.

## [0.5.3] — 08/12/2026

O **método do dia da chuva** (MS, INMET e OMM), as **cotas de estiagem, alerta e emergência** na página Rios, com o quadro **"Nível dos rios"**, os **rios no Mapa de camadas** e o **balão escuro** dos mapas, que no risco de fogo diz quais condições valeram. O Streamlit Cloud continua na 0.3.9.

### Atenção ao atualizar

- **O banco ganha uma tabela, a `ana_cota_referencia`**: rode `python coletar.py esquema` antes de reiniciar o painel.
  - O comando a cria e, se ela estiver vazia, a carrega com a planilha "Nível dos rios" da equipe, recebida em 07/12/2026.
  - A equipe mantém a tabela: uma linha nova põe outro rio no quadro.
- **O balão dos mapas navegáveis mudou de estilo**: fundo escuro e uma faixa à esquerda, na cor do nível no risco de fogo e neutra nos outros mapas (o estilo C escolhido pela equipe).
- **A telemétrica da ANA na UHE Jupiá** (63007080, Castilho/SP), na barragem em frente a Três Lagoas, **entra nos mapas de chuva como estação de MS**: com o ponto roxo, o valor, as barras e a gaveta, e não mais só segurando a borda. Perto de Três Lagoas, os números e o ranking mudam.
- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py`).

### Novo

- **Chuva: o método do dia e das janelas**, um seletor **"Método"** ao lado da Agregação, no observado e na previsão. Na agregação hora a hora nada muda.
  - **MS**: o dia de 00:00 a 24:00 no horário do estado, e as janelas terminam em qualquer hora, como antes.
  - **INMET**: o dia de 12 a 12 UTC, com a data do fim.
  - **OMM**: o dia de 00 a 24 UTC.

  No INMET e na OMM as janelas fecham em horários fixos, em UTC. As de 3, 6 e 12 h fecham nos múltiplos delas. As de 24 h ou mais, o mensal e o do período fecham na virada do dia do método. As horas aparecem em UTC, com a hora de MS ao lado. Na previsão, os dias de cada modelo seguem o método escolhido.
- **Rios: as cotas de estiagem, alerta e emergência** das estações que a equipe acompanha (a tabela `ana_cota_referencia`):
  - uma faixa com as situações acima do mapa;
  - um símbolo na estação que chega a uma das cotas, com as outras estações mais apagadas;
  - o quadro **"Nível dos rios"**, no formato da planilha da equipe: a cota máxima de cada um dos três dias inteiros antes de hoje (de 00:00 a 24:00 de MS) e a média, a máxima e a mínima das últimas 24 h.
- **Mapa de camadas: os rios da ANA**, na camada "Rios (cota em 24 h)", em Referência e desligada ao abrir. As fluviométricas aparecem na cor da tendência da cota, como na página Rios. O clique numa delas abre a ficha ao lado do mapa: o rio e o município, a tendência, a cota, a variação em 24 h, a vazão, a última leitura e o aviso nas estações de usina. Embaixo da ficha, a cota e a vazão hora a hora dos 7 dias até o quadro mostrado.
- **Risco de fogo: as condições no balão do Por dia**, no observado e no previsto. O balão da célula e o da estação trazem a pior hora do dia, com as três medidas e o ✔ ou ✘ de cada condição. No previsto, as estações mostram as condições também no hora a hora.

### Mudou

- **Chuva: a barra "Acumulado até"** mostra a janela inteira, com dois marcadores que andam juntos, sempre do tamanho da janela.
  - No mensal e no do período, o começo fica preso no dia 1º e no começo do período.
  - A barra vai até o último registro do INMET, e não mais até o fim do último dia, com horas que ainda não aconteceram, e abre na janela que termina nele.
  - A janela que está no último registro anda com ele quando chega a hora nova.
- **Chuva: com o período chegando a ontem ou a hoje, o acumulado vai até o último registro de hoje**. Antes, a barra parava à meia-noite. Um período mais antigo fica como está.
- **Chuva: a cascata das estações escolhidas** traz também os pluviômetros do CEMADEN e as telemétricas da ANA do mapa, depois das estações do INMET.

## [0.5.2] — 07/12/2026

As **telemétricas da ANA**: a chuva delas nos mapas e uma página nova, **Rios**, com a cota e a vazão. A página **Raios** passa a ter **Agora** e **Período**, com os flashes de MS guardados para sempre e os dias que faltam pedidos pela própria página. O Agora, o Período e o **Mapa de camadas** ganham a **linha do tempo com play**, e a chuva ganha uma **escala nova**. O Streamlit Cloud continua na 0.3.9.

### Atenção ao atualizar

- **O banco ganha quatro tabelas**: `python coletar.py esquema` cria as da ANA (`ana_estacao` e `ana_telemetria`), a dos flashes de MS (`raios_glm_pontos`) e a fila dos dias pedidos na página Raios (`pedidos_glm`). Rode antes de reiniciar o painel e os coletores.
- **Três tarefas novas**: rode de novo o `servidor\criar_tarefas.ps1`, que agora cria dez. As novas são os pedidos do GLM (a cada minuto), a ANA (de hora em hora, aos 35 minutos) e o cadastro da ANA (todo dia, às 04:10).
- **A conta do HidroWebService da ANA** (`ANA_IDENTIFICADOR` e `ANA_SENHA`, pedida à ANA) vai no `.env` só da máquina do coletor. Sem ela o coletor da ANA não roda, e o painel continua, sem a ANA.
- **A `glm_rt` passa a guardar só 30 dias de flashes**: depois de contar, o `coletar.py raios` apaga os mais velhos, até um dia por execução, e só das horas já contadas. Ficam para sempre a contagem por hora e por célula (`raios_glm_hora`), que é o que o painel lê para qualquer período, e os flashes de dentro de MS (`raios_glm_pontos`). `DIAS_DOS_FLASHES_GLM = 0`, em `modulos/config.py`, desliga a limpeza.
- **O botão "Buscar na NOAA" da página Raios grava o pedido com a conexão de gravação** (`BANCO_GRAVACAO`): o painel precisa dela no `.env`. No servidor, o painel e os coletores usam o mesmo `.env`.
- **A escala da chuva mudou**: no lugar da Blues, uma paleta do creme ao azul-marinho, passando pelo verde e pelo verde-azulado. As classes são as mesmas, e o seco continua branco, mas um mapa novo não tem as cores de um PNG antigo. Vale para o painel; os mapas do `python main.py` continuam na Blues.
- **Os mapas de chuva do painel que lê do banco ganham as telemétricas da ANA**: os números, o ranking e a superfície mudam onde há estação da ANA, e o crédito passa a "Dados: INMET/SEMADESC/CEMADEN/ANA".
- **A página Raios mudou de forma**: Agora e Período, no lugar de Agora e Densidade. Ela é só de MS, e o estado e o período saem da barra lateral (o período fica dentro do Período). O seletor dos últimos 15, 30 ou 60 minutos do Agora virou o passo da linha do tempo.
- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py`): o Streamlit não carrega módulos novos sozinho.

### Novo: as telemétricas da ANA

- **O coletor** (`python coletar.py ana`), que lê o HidroWebService da ANA:
  - de hora em hora, o que a ANA gravou ou corrigiu desde a última leitura do banco, com duas horas de folga;
  - com `--cadastro`, uma vez por dia, o inventário de MS e dos cinco vizinhos (~45 MB), com as telemétricas a até 100 km da divisa (510 em 02/12/2026: 239 de MS e 271 dos vizinhos);
  - com `--historico DATA` (e `--ate DATA`, as duas pontas em qualquer ordem), a carga do histórico, do dia mais novo para o mais antigo, em janelas de até 30 dias. Pode ser interrompida e retomada: busca só os dias que faltam.

  A ANA dá a hora de Brasília, com o horário de verão de antes de 2019, e o banco guarda em UTC. O serviço oscila (503 e 504 seguidos), e cada consulta é repetida até 5 vezes, com espera crescente. A conexão com o banco só abre para ler e gravar: uma rodada longa não perde mais o que buscou.
- **A chuva nos mapas da página Chuva**: as telemétricas de MS entram como as estações do INMET e os pluviômetros do CEMADEN, em roxo no navegável, no ranking, nas barras e na superfície, com o nome "ANA · Município (Nome)". As dos vizinhos seguram a borda, com as vizinhas do INMET. Só entra a leitura que a ANA dá como boa, na hora que termina na hora cheia seguinte.
- **As réguas sem pluviômetro ficam fora da chuva**: a telemétrica que nunca passou de 0,0 mm, com 30 dias ou mais de leitura, quase sempre no barramento de uma usina, que manda o campo da chuva zerado. A gaveta das retiradas diz quais são (15 a 18 no começo de dezembro).
- **A telemétrica ao lado de uma estação do INMET ou do CEMADEN entra também** (pedido da equipe, 02/12/2026): em Porto Murtinho, a do INMET está parada, e a da ANA, a 0,8 km, mede. Com o estado inteiro à vista, o agrupamento de 15 km mostra o maior valor; aproximando, cada uma mostra o seu.
- **A regra da chuva e a gaveta das retiradas** contam com a ANA, numa rede própria em cada estado.
- **No Mapa de camadas**, a chuva tem a ANA como na página Chuva: em roxo, na legenda e na superfície. A chuva interpolada na ficha dos relatos também a usa.

### Novo: a página Rios

No grupo Observado, só no painel que lê do banco (`…/rios`): a **cota** e a **vazão** das estações fluviométricas telemétricas da ANA, em MS e a até 100 km da divisa.

- **O mapa**: cada estação na cor da tendência da cota em 24 horas: subindo (vermelho), estável (variação de até 2 cm), descendo (verde-azulado), sem a leitura de 24 h antes ou sem leitura recente (mais de 6 horas). Ao lado de cada estação vai a variação, a cota ou a vazão, à escolha, e tudo vai no balão. A situação é a de **agora** ou a do **fim do período** da barra lateral.
- **A tabela da situação**, com o CSV no formato da equipe.
- **Os gráficos de cota e vazão** das estações clicadas no mapa ou escolhidas na lista (até 8 juntas), hora a hora ou por dia, com as leituras para baixar.
- **As estações das usinas** (PCH, UHE e CGH), quatro de cada cinco: ali o rio sobe e desce com a operação da usina, e a régua do barramento mede o reservatório. A caixa "Estações das usinas", na barra lateral, as tira.
- **A cota é a da régua de cada estação**: não é profundidade, e a de uma estação não se compara com a de outra. O que se compara é quanto ela mudou. Os piezômetros, cuja cota é a da água no subsolo, ficam de fora.

### Novo: a página Raios em Agora e Período

- **O Agora numa linha do tempo de 24 horas**, até o último arquivo do GLM no banco: um quadro a cada 5, 15, 30 ou 60 minutos (o **Passo**), pelo relógio, e o último é o dos últimos tantos minutos, como antes. Cada flash tem a cor da idade até o fim do quadro. No fim, a linha do tempo acompanha o tempo real; arrastada para trás, fica onde está. O gráfico das barras cobre as mesmas 24 horas.
- **O play** (▶), no mapa navegável, com a **Velocidade**: nos passos de 5 e 15 minutos, de 1 s a 0,6 s por quadro; nos de 30 e 60, de 3 s a 1 s. O boletim tem só a linha do tempo de arrastar.
- **O Período**, com o período dentro dele, e três mapas:
  - **Pontos**: os flashes de dentro de MS, um a um, numa linha do tempo hora a hora, com a cor do quarto da hora em que caíram (amarelo de hh:00 a hh:15, laranja até hh:30, vermelho até hh:45, roxo até o fim da hora). O play anda de 1 hora ou de 10 minutos por quadro (no de 10 minutos, só os flashes daqueles 10 minutos);
  - **Densidade**: os flashes do período por km², como antes;
  - **Boletim**: o mapa da densidade na moldura do relatório.
- **Os flashes de MS ficam para sempre**: o coletor dos raios os copia para a `raios_glm_pontos` junto com a contagem. As horas contadas antes desta versão ganham os pontos aos poucos, 48 por execução.
- **O dia que falta na contagem pode ser pedido pela página**: os dias do período com hora fora da contagem, ou sem os 180 arquivos de 20 s, ganham o botão **"Buscar na NOAA"**, que põe até 7 dias na fila, do mais novo para o mais velho. Uma caixa mostra o andamento, com uma barra do dia que está sendo buscado e outra do pedido inteiro, e se atualiza sozinha. Quando um dia fica pronto, um aviso aparece em qualquer página e o mapa recarrega. Cada dia leva uns 3 minutos. Só desde 15/01/2025, quando o GOES-19 começa no bucket da NOAA. Quem busca é a tarefa nova, `python coletar.py glm --pedidos`, um dia por vez.

### Novo: a linha do tempo do Mapa de camadas

- **Os 30 dias até a data e hora escolhidas, ou até agora**, logo acima do mapa. Cada quadro mostra a **janela de tempo inteira terminando nele**: a chuva, as variáveis, o risco de fogo, a densidade, os raios e os relatos. Com a janela de 24 h e o passo de 6 h, são as 24 h até as 00:00, até as 06:00, até as 12:00...
- **O passo** é de 1, 3, 6 ou 24 horas, pelo relógio de MS, e o último quadro é o agora, que acompanha o tempo real, ou o da data e hora escolhidas.
- **O play**, com 3, 2 ou 1,5 s por quadro. As leituras dos 30 dias vêm de uma vez, no mesmo tempo de antes, e cada quadro só recorta, interpola e desenha. O play para quando se sai da página.

### Mudou: a geolocalização (o imóvel do CAR)

Pedido da equipe (02/12/2026), em todas as páginas com mapa navegável:

- **"Imóvel do CAR" virou "Geolocalização"**, na barra lateral, com as mesmas opções: nenhum, coordenadas ou arquivos.
- **No mapa, só o contorno do imóvel** (ou o ponto). As células em magenta, que mostravam onde a interpolação é lida, saíram: confundiam quem não é da área. A conta não mudou: a média e a faixa continuam vindo das células que o imóvel toca. No 3D, o contorno fica por cima dos blocos.
- **Vários imóveis de uma vez**: num arquivo com vários, a lista aceita mais de um. O mapa mostra todos e se enquadra neles; embaixo dele vai uma tabela com o município, a área e o valor de cada um no mapa (a média e a faixa; no risco, o pior nível), e o gráfico do imóvel escolhido na lista. Com um só, fica como era.

### Mudou

- **A escala da chuva**: do creme ao azul-marinho quase preto, passando pelo verde e pelo verde-azulado, com as 14 cores da legenda de referência da equipe. Vale para os mapas da página Chuva (navegável, boletim e barra de cores), os produtos de chuva do Mapas e a chuva prevista. A anomalia da chuva das Semanas continua do marrom ao verde.
- **A regra da chuva também na janela "Período"** da página Chuva (pedido da equipe, 02/12/2026), como nas de 96 h e mensal. Nas outras janelas, a gaveta das retiradas avisa que a regra não roda.
- **Os mapas navegáveis mais leves**: os contornos do estado e dos municípios vão com 4 casas decimais (~11 m), e o do estado simplificado a ~30 m. O mapa vai ao navegador sem os espaços que o pydeck punha no texto. Cada quadro do play do Mapa de camadas caiu de ~12 MB para 2,4 a 5,8 MB, e o navegador deixou de pular quadros. O desenho não muda.

### Corrigido

- **O GeoJSON sem o campo "name" não abria na geolocalização**: o painel procurava no arquivo uma camada com um nome que ele não tinha. Agora abre com ou sem o "name".
- **O coletor do GLM podia cair ao buscar um dia inteiro** (`coletar.py glm --dia` e os pedidos do "Buscar na NOAA"): as 8 threads dos downloads liam os arquivos ao mesmo tempo, e a biblioteca do netCDF não aguenta duas leituras juntas. A leitura vai uma por vez, em poucos milissegundos; os downloads continuam em paralelo.

## [0.5.1] — 01/12/2026

O **mapa de camadas**, um pedido do CICOE: os produtos do painel empilhados como num SIG, com os relatos que chegam pelo formulário do CICOE no PIN MS por cima. Fica num grupo novo do menu, **CICOE (em desenvolvimento)**, no painel da `main`: a página vai seguir mudando. O Streamlit Cloud continua na 0.3.9.

### Atenção ao atualizar

- **Os CSV do painel mudaram de formato**: o separador é o **"|"** (barra vertical), as casas decimais vão com **vírgula** e os números têm no máximo **2 casas** (as coordenadas ficam como vieram). Vale para os botões "Baixar CSV" (as leituras, a tabela do risco de fogo, a previsão diária e o novo, ao lado da chuva por estação). Uma planilha ou um processo que lia o CSV com vírgula precisa trocar o separador.
- **O menu ganhou o grupo CICOE (em desenvolvimento)**, com a página **Mapa de camadas** (`…/cicoe-camadas`). As outras páginas não mudaram de lugar.
- **A página consulta o PIN MS** (`www.pinms.ms.gov.br`), o portal de mapas do estado, para os relatos do CICOE, no máximo a cada 10 minutos. Sem acesso a ele, o mapa sai sem os relatos, com um aviso, e o resto da página funciona.
- **Os raios do painel vêm agora da nossa tabela, a `glm_rt`**, que o nosso coletor do GLM alimenta (abaixo). No servidor: `python coletar.py esquema` (cria a `glm_rt` e o `controle_glm_rt`), uma vez `python ferramentas/recorte_glm.py copiar` (traz da tabela do colega o que cai a até 1.500 km de Campo Grande) e de novo o `servidor\criar_tarefas.ps1`, que agora cria sete tarefas. Para voltar a ler a tabela do colega, `FONTE_GLM=colega` no `.env`.
- **Uma dependência nova, o `netCDF4`**, para o coletor dos raios (`python coletar.py glm`): rode `pip install -r requirements.txt` antes de reiniciar. Quem roda o painel na própria máquina precisa reiniciá-lo (Ctrl+C e `streamlit run app/explorador.py`): o Streamlit não carrega módulos novos sozinho.
- **Na chuva de 96 h e na mensal, algumas estações saem sozinhas do mapa** (a regra da chuva, abaixo). A gaveta "Estações retiradas" ganha o ⚠️ quando isso acontece.

### Novo: o mapa de camadas

- **As camadas**: os relatos do CICOE, os raios da última hora, a densidade de raios, as estações com a chuva, com a temperatura máxima, com a umidade mínima e com a rajada máxima, o valor no ponto do mouse e a chuva acumulada. Os limites do estado e dos municípios ficam sempre no mapa. Lendo das APIs, as duas dos raios saem da lista, porque os raios só vêm do banco.
- **As estações de cada variável**: o valor da janela escrito ao lado de cada estação, a chuva em cima (só onde choveu), a temperatura embaixo, a umidade à esquerda e a rajada à direita, com a unidade, para não se cobrirem quando várias estão ligadas.
- **O valor no ponto**: passando o mouse em qualquer ponto do estado, um balão mostra o município, o valor interpolado de cada variável ligada, pela mesma conta e pelas mesmas estações da superfície, e a estação mais próxima. O clique num ponto vazio não apaga as outras camadas, e no mapa o cursor é a seta, que vira a mão só com o botão apertado, arrastando.
- **A temperatura máxima, a umidade mínima, a rajada máxima e o risco de fogo**, que abrem desligados, acima da chuva:
  - as três variáveis com a regra "do período" da página Mapas, aplicada à janela de tempo (a maior das máximas horárias, a menor das mínimas, a maior rajada), cada uma com a sua superfície (as estações com o valor ficam em Referência);
  - o risco de fogo com a regra 30-30-30 hora a hora, como na página Risco de Fogo, e o **pior nível da janela** em cada célula e em cada estação. Em 30 dias são 720 horas: a avaliação leva perto de um minuto, com uma barra de progresso, e se refaz a cada hora cheia, quando a janela anda.
- **O botão "Camadas"**, na linha dos filtros acima do mapa: diz quantas camadas estão ligadas e abre a lista, com uma chave por camada, em três grupos (ocorrências e raios, referência e variáveis). Os relatos, os raios e as estações ficam por cima das variáveis; entre as variáveis, a de cima na lista fica por cima no mapa, como no painel de camadas do QGIS. Abrem ligados os relatos do CICOE, os raios da última hora, as estações da chuva, o valor no ponto e a chuva acumulada (a seleção da equipe). Uma camada desligada nem é carregada.
- **A janela de tempo**, de 3 a 96 horas e os **últimos 30 dias** (720 horas para trás, e não o mês do calendário, como o "Mensal" da página Chuva). Ela vale para:
  - a chuva e a densidade de raios, que terminam na última hora que o INMET mandou;
  - os relatos do CICOE, contados a partir de agora pela data e horário da observação. O relato sem essa data vale pela data do registro.
- **A data e hora, para pesquisar um evento**: com elas escolhidas, a janela de tempo, os relatos e os raios terminam nelas, e não agora (20/11 15:00 com 6 h mostra de 09:00 a 15:00). Vazio, o campo mostra a data de hoje em cinza e é o agora; o "x" dele volta ao agora. Uma data antes do começo dos raios no banco avisa que as camadas deles saem vazias.
- **Os raios**: os flashes dos 15, 30 ou 60 minutos até agora ou até a data e hora escolhidas, um a um, na cor do tempo desde o flash, como no Agora da página Raios: até 50 mil na janela; acima disso, os mais velhos vão em quadradinhos, e a frase embaixo do mapa diz quantos.
- **A página se atualiza sozinha a cada minuto**, sem perder as camadas ligadas, a lista aberta nem a posição do mapa.
- **O mapa** ocupa 82% da largura, com 1.008 px de altura. Embaixo dele ficam as legendas das camadas ligadas, lado a lado, e uma frase com o que cada camada mostra: quantos relatos entraram (e quantos o serviço tem), a janela da chuva e de quantas estações ela veio.
- **A chuva é a da página Chuva**: as mesmas estações, as vizinhas na borda, os pluviômetros do CEMADEN e o agrupamento de 15 km dos números. Aqui, o número só aparece onde choveu.
- **O botão "Estações retiradas"**, o mesmo das outras páginas, com uma lista para a chuva, a temperatura, a umidade, o vento e o risco de fogo, que valem também nas outras páginas.
- **O imóvel do CAR**, o mesmo das outras páginas, na barra lateral: o mapa abre no imóvel, com o contorno e as células que ele toca por cima das camadas, e embaixo do mapa vai a chuva da janela no imóvel (a média e a faixa das células).

### Novo: os relatos do CICOE

- **Os relatos do formulário do CICOE (Survey123) no PIN MS**, com um ícone por tipo de ocorrência: alagamento ou inundação, ponte danificada, rodovia interditada, queda de árvores, vendaval ou granizo, deslizamento de terra, incêndio e outra. Os nomes dos tipos vêm do próprio serviço.
- **O clique num ícone abre a ficha da ocorrência**, ao lado do mapa: em cima, a **foto anexada**, reduzida e sem os dados da câmera (como a posição de GPS); embaixo, o tipo, a descrição, a data e horário da observação e a última atualização no serviço. A ficha fica aberta até outro clique num ícone ou o botão "Fechar a ficha".
- **O tempo na hora da observação**, na ficha:
  - as medidas **no local do relato**, interpoladas pelo mesmo IDW do mapa: a temperatura, a umidade e a rajada da leitura mais recente até a hora da observação que já chegou da maioria das estações (as do INMET e as vizinhas), e a chuva na hora e nas 24 horas antes (com os pluviômetros do CEMADEN). Cada medida pula as estações da lista dela na gaveta;
  - a leitura do INMET que cobre aquele horário, na estação mais próxima: temperatura, umidade, rajada, chuva na hora e nas 24 horas antes;
  - o pluviômetro do CEMADEN mais próximo que tenha leitura, a até 50 km: chuva na hora e nas 24 horas antes. Sem nenhum nessa distância, a ficha diz isso;
  - os flashes do GLM a até 20 km, nas 3 horas antes.

  As estações retiradas ficam de fora: a ficha vai à seguinte.
- **O contato de quem respondeu o formulário e quem criou ou editou o registro nunca são pedidos ao servidor**, nem aparecem no painel.

### Novo: a trava da gravação dos raios (servidor)

- **O `ferramentas/trava_glm.py`** liga e desliga uma trava que recusa a gravação na tabela de raios do colega (`relampagos_glm_rt`), enquanto ela não é recortada (o `recorte_glm.py`, abaixo): o script dele grava o disco inteiro do GOES-19, uns 7 GB por dia com a carga do histórico. Para o script dele, é como se o banco recusasse a gravação; o painel e o nosso coletor de raios continuam lendo a tabela. Quem roda é quem administra o banco, com a conexão de gravação: `python ferramentas/trava_glm.py estado`, `parar` ou `retomar`.

### Novo: o nosso coletor dos raios (servidor)

O tempo real do colega parou em 26/11/2026 (os arquivos estão no bucket da NOAA, mas o script dele deixou de achá-los), e o painel ficou sem raios. Desde 27/11, a tabela dos raios é alimentada por nós:

- **`python coletar.py glm`**, a cada minuto: busca no bucket público da NOAA os arquivos de 20 s do GLM (GOES-19) da hora corrente e da anterior e grava na `glm_rt` os flashes a até 1.500 km de Campo Grande, o círculo do Agora. O arquivo que não aparece no bucket 15 minutos depois de a hora fechar vira "sem cena", como no controle do colega.
- **`python coletar.py glm --dia DATA`** (pode repetir o `--dia`): um dia inteiro que ficou para trás, quando a máquina ou a rede ficam fora por mais de uma hora. Busca só o que falta, 8 arquivos por vez, em uns 10 minutos.
- **O painel e o `coletar.py raios` leem a `glm_rt`** (`FONTE_GLM`, "nossa" por padrão, ou "colega").
- **O `ferramentas/recorte_glm.py`**, para a tabela do colega, que guardava o disco inteiro do GOES-19 (em dois meses, 104 milhões de flashes e 69 GB): `estimar` (quanto fica e quanto sai), `copiar` (leva para a `glm_rt` os flashes a até 1.500 km, sem a coluna jsonb que repete as outras), `cortar` (apaga da tabela do colega os de além disso; com `--simular`, só conta) e `compactar` (o VACUUM FULL que devolve ao disco o espaço do corte; trava a tabela por dezenas de minutos, melhor de noite). Em 27/11/2026 foram copiados 44 milhões de flashes (10 GB) e apagados 60 milhões.
- **A sétima tarefa agendada**, "UNIGEO - coletor GLM", a cada minuto, que para em 10 minutos.

### Novo: a regra da chuva

Pedido da equipe (27/11/2026): algumas estações mandam chuva errada, como 0,0 mm, e o CICOE é para o público, que não tira estação na mão. Nas janelas de **96 h e mensal** da página **Chuva**, e de **96 h e 30 dias** do **Mapa de camadas**, sai sozinha do mapa e da interpolação da chuva a estação (do estado, vizinha ou do CEMADEN) que:

- mandou leitura em **menos de 90% das horas** da janela. O zero conta como leitura, porque é a hora sem chuva; só contam as horas que pelo menos metade da rede já mandou, para a hora que ainda está chegando e um buraco da rede inteira não tirarem ninguém;
- ou **somou 0,0 mm enquanto pelo menos 2/3 das vizinhas a até 100 km mediram 1 mm ou mais** (com pelo menos duas vizinhas): o sensor parado em zero. A primeira versão (a mediana das vizinhas a até 50 km com 10 mm ou mais) deixava passar a estação sem vizinha a 50 km e os dois pluviômetros vizinhos que zeram juntos; a equipe escolheu esta em 30/11/2026.

As que saem vão para o botão **"Estações retiradas"**, numa seção "Pela regra da chuva" com o motivo de cada uma, separadas por estado (MS primeiro) e, dentro de cada estado, por rede (INMET e CEMADEN) ("leitura em 85% das horas", "0,0 mm, e 4 de 5 vizinhas a até 100 km choveram"), e o botão ganha o **⚠️**. A nota embaixo do mapa as lista. Na página Chuva elas continuam nas barras e nos gráficos, como as retiradas à mão; no Mapa de camadas, a chuva da ficha dos relatos também as pula. Com os dados de 20 a 27/11/2026, saíam ~30 estações em 96 h e 16 no mensal.

### Mudou: os raios um a um na página Raios

- **No Agora, os flashes de MS vão um a um até 50 mil na janela** (antes, 5 mil; acima disso o estado inteiro virava quadradinhos). No alcance MS, todos os flashes do mapa vão um a um. Acima do limite, só os mais velhos vão em quadradinhos, e nenhum flash some. Cada faixa de tempo vai numa camada com a sua cor, e o mapa que o navegador recebe a cada minuto pesa um terço a menos por flash.

### Mudou: os CSV

- **O formato dos processos internos da equipe** (pedido de 26/11/2026): separado por "|", com a vírgula nas casas decimais, no máximo 2 casas e com BOM, para o Excel abrir os acentos certos. As coordenadas mantêm todas as casas: com 2, uma estação andaria até 1 km.
- **A chuva por estação**, embaixo da página Chuva, ganha o seu "Baixar CSV": todas as estações com registro na janela, da que mais choveu à que menos choveu.
- **O "Download as CSV" que o próprio Streamlit põe nas tabelas e no "Show data" dos gráficos** continua separado por vírgula: o Streamlit não deixa trocar. Ali, as tabelas e os dados dos gráficos passam a ir com no máximo 2 casas, sem rabichos como 66.60000000000001.

### Corrigido

- **Na chuva do mapa navegável, os números escondidos do agrupamento de 15 km saíam inteiros** desde a 0.4.1, embolados atrás do maior do grupo. Com o estado inteiro à vista, eles voltam a ficar pequenos, e crescem ao aproximar o mapa.

## [0.4.1] — 25/11/2026

A maior versão até aqui, com duas frentes:

- **O banco da UNIGEO** (fase 2 de `docs/plano_arquitetura.md`). Os coletores guardam nele as leituras do INMET, a previsão, os pluviômetros do CEMADEN e a contagem dos raios do GOES. O painel e o `main.py` podem ler dele.
- **O painel**, reorganizado numa página por assunto, cada uma com o mapa navegável ou o do boletim.

É a versão da `main` e do painel da equipe na rede da unidade. O Streamlit Cloud fica na 0.3.9, pela branch `streamlit`, só com as APIs e com o painel antigo (veja abaixo).

### Atenção ao atualizar

- **O Streamlit Cloud publica da branch `streamlit`, e não mais da `main`** (desde 25/11/2026), e ali fica a 0.3.9, só com as APIs. A 0.4.1 não vai para a nuvem: os dois painéis seguem em linhas separadas, como explica o [guia de manutenção](docs/guia_de_manutencao.md#9-versões-branches-e-publicação).
- **As páginas do painel mudaram de lugar.** O menu tem dois grupos:
  - **Observado**: Mapas, Chuva, Risco de Fogo e, no painel que lê do banco, Raios;
  - **Previsão (MS)**: Mapas, Chuva, Risco de Fogo e Semanas.

  Onde foi parar o que existia:
  - as abas **Mapas Boletim**, **Chuva** e **Risco de Fogo** do Painel viraram as páginas de mesmo nome, na vista **Boletim**. Os **Mapas interativos** e o **Mapa Navegação** viraram a vista **Navegável** dessas páginas;
  - os gráficos das estações ficam embaixo do mapa, na página **Mapas**, e é ali que se escolhem as estações e as grandezas, que saíram da barra lateral. A **Qualidade dos dados** é a segunda aba dessa página;
  - a **Localização Estações** é a última opção de "Variável" na página **Mapas**;
  - a página **Estações** da previsão se dividiu: os gráficos de cada assunto ficam embaixo do mapa da página dele. As grandezas e a tabela diária estão em Mapas, a chuva em Chuva e o calendário do risco em Risco de Fogo.

  Os endereços guardados das páginas antigas (`…/previsao`, `…/previsao-interativos` e os do observado) abrem a primeira página, **Observado › Mapas**.
- **Um mapa por vez.** A aba Mapas Boletim mostrava até três variáveis lado a lado. Agora a página mostra uma, maior. A exceção é **Semanas**, na vista Boletim, com **"Todas as semanas"**: a anomalia escolhida de cada semana, lado a lado.
- **Os downloads de cada mapa estão num menu "Baixar"**, ao lado do mapa.
- **O painel ganhou uma dependência**, o `psycopg` (~4 MB), que lê o banco.
  - Quem roda o painel na própria máquina: `pip install -r app/requirements.txt` e reiniciar (Ctrl+C e `streamlit run app/explorador.py`).
  - Quem só roda o `main.py`: `pip install -r requirements.txt`.
- **O mapa navegável busca o fundo na internet**, no Carto: países, cidades, estradas e rios. Sem rede, ou com a caixa **"Mapa de fundo"** da barra lateral desligada, ficam só os limites do estado e dos municípios.
- **`main.py`:** os produtos não mudam. Com `FONTE_DADOS=banco` no `.env`, as leituras vêm do banco, e não da API do INMET.

### Novo: o banco e os coletores

- **O esquema do banco** (`banco/esquema.sql`, no schema `climageo` do PostgreSQL 16 da UNIGEO) e o `modulos/banco.py`, a única peça que fala SQL. O banco guarda só as horas, do INMET e da previsão; o dia, a semana e o mês saem delas na leitura. O EC46 fica por semana, como chega.
- **O `.env.example` ganhou as conexões do banco** (`BANCO_GRAVACAO`, `BANCO_LEITURA` e `BANCO_TESTE`). Por enquanto, só quem programa usa a de teste.
- **O coletor do INMET** (`python coletar.py inmet`), que grava no banco as leituras horárias de todas as estações automáticas do Brasil. De hora em hora, ele rebusca os últimos 3 dias, com uma consulta por hora que traz todas as estações, e o banco só reescreve o que o INMET mudou. Uma vez por dia (`--extras`), busca por estação a sensação térmica, a bateria e a temperatura do processador, que a consulta por hora não traz. A carga do histórico (`--historico 2018-01-01`) roda uma vez só: pode ser interrompida com Ctrl+C e retomada com o mesmo comando, e se a conexão com o banco cair no meio, reconecta e retoma sozinha. Uma vez por semana (`--revisar 30`), rebusca os últimos 30 dias, para o banco receber o que o INMET corrigiu depois. No servidor, o Agendador de Tarefas o chama pelo `servidor\coletar.bat`.
- **O coletor da previsão** (`python coletar.py previsao`), que guarda as rodadas das 00Z e das 12Z do ECMWF, do GFS e do ICON (numa grade de 0,25° sobre MS e no ponto de cada estação) e o EC46, por semana. Ele confere de hora em hora se saiu rodada nova; a conferência que não acha nada não gasta cota do Open-Meteo. A rodada dos modelos que passar sem ser guardada é recuperada depois, até 7 dias para trás; a do EC46, não. A grade fica guardada por 21 dias.
- **O coletor dos raios** (`python coletar.py raios`), de 10 em 10 minutos. Ele conta os flashes do GLM do GOES-19 por hora e por célula de 0,1°, a partir das tabelas que o script de um colega da unidade grava no mesmo banco. Não consulta API nenhuma.
- **A fonte "banco"** (`FONTE_DADOS=banco` no `.env`). O painel e o `main.py` leem do banco as estações, as leituras do INMET e a previsão, com o usuário que só lê, e as contas, os mapas e as planilhas saem iguais. Com ela, a grade da previsão é a do coletor, de 0,25°, e não a de 0,5° da busca direta no Open-Meteo. O padrão continua sendo `apis`, que é o que o Streamlit Cloud usa.
- **O `servidor\criar_tarefas.ps1`**, que cria no Agendador de Tarefas do Windows as seis tarefas dos coletores:
  - o INMET de hora em hora, aos 50 minutos;
  - os extras do INMET às 03:00;
  - a revisão de 30 dias aos domingos, à 01:05;
  - a previsão de hora em hora, aos 15 minutos;
  - o CEMADEN de hora em hora, aos 5 minutos;
  - os raios de 10 em 10 minutos.

  Elas rodam com o usuário conectado ou não, e a saída de cada uma vai para `logs\coletor_*.log`.

### Novo: o painel numa página por assunto

- **Cada página tem os controles em cima** (a agregação, a variável e o instante) **e o seletor "Mapa: Navegável | Boletim"**. Trocar de vista não muda a escolha nem consulta de novo. O que não é mapa fica embaixo, rolando a página: as séries, as cascatas, os gráficos do risco e os gráficos da previsão na estação.
- **A vista Navegável** é um mapa de 900 px de altura, que se aproxima e arrasta:
  - **o valor em qualquer ponto**: o balão traz o valor interpolado onde está o mouse, com a mesma conta da cor do mapa (o IDW das estações no observado, a bilinear da grade do modelo na previsão), mais o município e a estação mais próxima;
  - **o clique** num ponto ou numa estação abre embaixo do mapa a série daquele lugar. Na previsão, ele mostra os três modelos lado a lado;
  - **o relevo 3D**, nas páginas de Chuva e de Risco de Fogo (caixa "Relevo 3D"): a altura de cada célula é o valor, ou o nível do risco;
  - **o imóvel do CAR**, escolhido na barra lateral, por coordenadas ou por arquivo (shapefile, GeoJSON, GeoPackage, KML ou KMZ, soltos ou num .zip). O mapa se centra no imóvel, destaca as células que ele toca e dá a média e a faixa delas, ou o pior nível, no risco. O arquivo fica na memória e não é gravado no servidor;
  - **os rótulos** das estações numa caixa branca, que se lê sobre qualquer fundo;
  - **na chuva, com o estado inteiro à vista, as estações a até 15 km umas das outras mostram só o maior valor**, como no boletim. Aproximando o mapa, cada uma mostra o seu.
- **A vista Boletim** é o mapa do relatório, o mesmo da antiga aba Mapas Boletim, agora um por vez e no meio da tela.
- **O menu "Baixar"** de cada mapa reúne, onde houver: o PNG da tela, o PNG do boletim (300 dpi), o GeoTIFF, as estações em GeoPackage e o GIF.
  - **O GeoTIFF** é o mapa para o QGIS, o ArcGIS ou o PIN MS: o valor de cada pixel de 0,01° (~1 km), em SIRGAS 2000 (EPSG:4674), recortado pelo estado, com a mesma conta da tela. O do risco de fogo já vem com as cores do painel.
  - **O GeoPackage** traz os pontos das estações que fizeram o mapa, com o valor de cada uma, para pôr sobre o GeoTIFF. No QGIS, a camada abre com o estilo dos mapas do painel.
- **Na previsão, os mapas hora a hora**: temperatura, umidade, chuva na hora, rajada, vento e risco de fogo da hora. Eles vêm com o PNG do boletim da hora e o GIF das horas do modelo. Embaixo de cada página ficam os gráficos da estação escolhida, com os modelos lado a lado.

### Novo: os raios (GOES-19)

A página **Observado › Raios** aparece só no painel que lê do banco. Ela mostra os flashes do GLM, o sensor de raios do satélite GOES-19, que vê os raios dentro da nuvem e os que chegam ao solo, sem separar uns dos outros, com resolução de ~8 a 10 km.

- **Agora**: os flashes dos últimos 15, 30 ou 60 minutos, cada um na cor do tempo que passou.
  - O alcance é de até 1.500 km de Campo Grande, ou só MS. No primeiro, os anéis de distância e os municípios de MS podem ser desligados.
  - A página se atualiza sozinha a cada minuto, e as barras mostram os flashes em MS de 5 em 5 minutos.
  - O PNG do boletim sai nos dois alcances.
- **Densidade**: os flashes de um período por km², em células de 0,1° (~10 km), no mapa navegável ou no do boletim, com o PNG e o GeoTIFF. O histórico chega aos poucos, de trás para frente, até 2018, e a página avisa quando faltam horas no período.

### Novo: os pluviômetros do CEMADEN

A rede de pluviômetros automáticos do CEMADEN em MS (29 estações, quatro só em Campo Grande) entra no banco e nos mapas de chuva do painel, ao lado das estações do INMET. Os dados vêm da PED, a plataforma de dados do CEMADEN. No painel, isso só vale quando ele lê do banco (`FONTE_DADOS=banco`, o painel do servidor); no Streamlit Cloud, que lê das APIs, nada muda.

- **O coletor do CEMADEN** (`python coletar.py cemaden`). De hora em hora, ele atualiza o cadastro das estações e busca de novo os últimos 3 dias (UTC), e o banco só reescreve a leitura que a PED corrigiu. A carga do histórico (`--historico 2015-03-01`, desde a primeira estação de MS) roda uma vez só, em umas 8 horas, pula os dias que já estão no banco e busca sempre de novo os últimos 3 dias. Ela pode ser interrompida com Ctrl+C e retomada com o mesmo comando. Se a PED parar de responder, espera 15 minutos e tenta de novo, por até 2 horas.
- **As tabelas `cemaden_estacao` e `cemaden_chuva`**, no `banco/esquema.sql`. A chuva fica uma linha por leitura, como a PED manda: sem chuva, uma por hora, com o zero escrito; chovendo, de 10 em 10 minutos. A estação que sumiu do cadastro da PED entra no banco pelas próprias leituras.
- **No painel, todo pluviômetro do CEMADEN com dado entra nos mapas de chuva como uma estação do INMET.** Na página **Chuva**, nas duas vistas, ele entra na interpolação, nas barras dos acumulados, nos mapas (acumulados, hora a hora e por dia) e no ranking do PNG do boletim.
  - O nome é "CEMADEN · Município (Nome)", porque o nome sozinho não diz onde a estação fica.
  - Cada leitura entra na hora que termina na hora cheia seguinte: a das 13:40 conta na hora das 14:00, como a leitura do INMET das 14:00 é a chuva das 13:00 às 14:00. A hora sem leitura fica sem dado, e não seca.
  - No mapa navegável, os pluviômetros aparecem em laranja, menores que as estações do INMET, e o clique abre a chuva da estação.
  - Com pluviômetro do CEMADEN no mapa, o crédito do rodapé do PNG do boletim passa a "Dados: INMET/SEMADESC/CEMADEN", e as legendas da tela também o trazem. Os termos da PED pedem a citação em inglês ("DATA FROM THE CEMADEN/MCTIC OBSERVATIONAL NETWORK"), e a equipe preferiu o crédito em português, junto com as outras instituições (16/11/2026).
  - No ranking das 5 maiores do PNG do boletim, o nome do pluviômetro sai sem o "CEMADEN · ", que alargava o quadro por cima do mapa.
  - O pluviômetro que mandar dado errado sai pela gaveta **"Estações retiradas"**, como uma estação do INMET.
  - Na **Localização das estações** (página Mapas), os pluviômetros em operação entram em laranja no mapa, na lista (com a coluna "Rede") e no PNG de referência, com o crédito "Dados: INMET/SEMADESC/CEMADEN".
- **Nos mapas de chuva do painel, as estações a até 15 km umas das outras mostram só o maior valor**: o ponto, o número e o ranking. Isso vale no PNG da tela, no do boletim e no mapa navegável enquanto o estado inteiro está à vista. A superfície continua com todas. O rodapé do boletim avisa quando o agrupamento tirou estações do desenho. Hoje nenhuma dupla do INMET fica a menos de 15 km (as mais próximas, Dourados e Itaporã, estão a 16,1 km): quem se junta são as estações de uma mesma cidade, com o CEMADEN. Os mapas do `main.py` e os das outras variáveis não mudam.

### Atenção ao atualizar o servidor

- **O `.env` do servidor leva a fonte e as conexões do banco**: `FONTE_DADOS=banco` e `BANCO_LEITURA` (o painel), `BANCO_GRAVACAO` (os coletores) e a conta da PED (`CEMADEN_EMAIL` e `CEMADEN_SENHA`). O modelo está no `.env.example`. Sem a conta da PED, `coletar.py cemaden` para com uma mensagem, e o resto segue igual.
- **Rode `python coletar.py esquema`**, que cria as tabelas que faltam: as do CEMADEN e a contagem dos raios. Depois, uma vez, rode **`python coletar.py cemaden --historico 2015-03-01`** e **`python coletar.py raios`**. A primeira contagem dos raios leva uns 20 minutos, e é melhor rodá-la à mão.
- **Rode de novo o `servidor\criar_tarefas.ps1`**, que agora cria as seis tarefas dos coletores, com o CEMADEN e os raios.
- **As tarefas rodam o código da pasta onde o script rodou, na branch que estiver nela.** Antes desta versão, a `main` não tinha o `coletar.py`. A partir de agora, a pasta do servidor pode ficar na `main`.
- **A PED aceita 12 consultas por minuto por conta**, e o coletor faz no máximo 10. Não rode outra coisa contra a PED com a mesma conta enquanto a carga do histórico estiver rodando.
- **Os mapas de chuva do painel do servidor mudam**: entram os pluviômetros do CEMADEN. No histórico há 7 leituras impossíveis, de 100 a 235 mm em 10 minutos (Rochedo em 01/12/2016, Mundo Novo em 07/10/2021 e 04/05/2023, Rio Verde de Mato Grosso em 25/10/2021, Aquidauana em 02/02/2024, Corguinho em 29/12/2018 e Corumbá em 22/10/2018), que entram nos mapas desses dias. Se aparecerem, retire a estação pela gaveta.

## [0.3.9] — 18/11/2026

Um pedido da equipe de meteorologia: a chuva acumulada de um período qualquer, como de 17/10 a 03/11.

### Atenção ao atualizar

- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py` de novo), porque o Streamlit não relê o `app/chuva.py` sozinho. No Streamlit Cloud, é o Reboot. As dependências não mudaram.

### Novo

- **Painel, aba Chuva: o acumulado do período.** A lista de janelas dos acumulados ganha a opção **Período**, que soma a chuva do primeiro dia escolhido na barra lateral até o instante do "Acumulados até". Com o instante no fim do período, que é o padrão, é a chuva do período inteiro. Até aqui só havia as janelas fixas (3 a 96 h) e o mensal, que começa no dia 1º, e nenhuma alcançava um período de mais de quatro dias que atravessasse a virada do mês.
  - Vem com tudo o que as outras janelas têm: as barras por estação, o mapa, as estações retiradas e o PNG do boletim, com o título "Chuva acumulada no período" e as datas no subtítulo.
  - A escala de cores segue a duração: até 96 h, as classes curtas; acima disso, as do mensal (até 300 mm).
  - Quando o período começa antes da carga do mês, a aba busca só as horas que faltam, e só quando a opção é escolhida.

## [0.3.8] — 16/11/2026

Um pedido da equipe de meteorologia: as instituições saem do título dos mapas e vão para o rodapé.

### Atenção ao atualizar

- **Os mapas mudam de cara**: o subtítulo deixa de terminar com " — INMET/SEMADESC". Quem tiver modelo de boletim ou rotina que dependa do texto antigo precisa ajustá-los.
- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py` de novo), porque o Streamlit não relê o `modulos/mapas.py` sozinho. No Streamlit Cloud, é o Reboot. As dependências não mudaram.

### Mudou

- **Mapas: o crédito das instituições fica só no rodapé.** O título e o subtítulo dizem só o quê e quando ("Temperatura máxima em MS", "03/09/2026"), e o crédito vai numa linha miúda embaixo do mapa, à direita: "Dados: INMET/SEMADESC". Vale para todos os mapas com moldura de relatório:
  - os do `main.py` (o `relatorio_inmet` e o `risco_fogo`);
  - o PNG do boletim que o painel deixa baixar, nas abas Mapas Boletim, Chuva e Risco de Fogo;
  - o mapa de referência das estações.

  Os mapas da previsão já punham o crédito do Open-Meteo no rodapé, e seguem assim. Os mapas da tela, sem moldura, continuam sem crédito.

## [0.3.7] — 13/11/2026

Uma correção no painel: em alguns casos, a chuva somada saía menor do que a medida.

### Atenção ao atualizar

- **Os mapas e os acumulados do painel podem mudar para mais**, nos períodos em que o cache estava furado (veja abaixo). O número novo é o certo. Não é preciso limpar o cache: o buraco se fecha na primeira consulta depois de atualizar.
- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py` de novo), porque o Streamlit não relê o módulo do cache sozinho. No Streamlit Cloud, é o Reboot. As dependências não mudaram.

### Corrigido

- **Painel: o cache local não deixa mais um buraco no meio do período.** O painel guarda as leituras de cada estação na pasta `cache/` e, numa consulta nova, busca só o que falta. Ele olhava apenas antes da primeira hora guardada e as últimas 48 horas. Assim, quando o painel ficava dias sem consultar uma estação, as horas do meio nunca eram buscadas, e a chuva desses dias ficava de fora dos acumulados, das barras e dos mapas, sem aviso. Em 13/11/2026, a chuva do mês em Fátima do Sul saiu com 112,6 mm, e o certo era 164,4. Agora o painel busca toda hora do período que não está guardada, e também as horas vazias logo antes dela, que o INMET ainda não tinha preenchido quando foram guardadas. A hora que a estação não mandou volta a ser pedida a cada consulta, mas só esse trecho, e não o período inteiro.

## [0.3.6] — 03/11/2026

Um pedido da equipe de meteorologia: tirar dos mapas a estação que manda dado errado enquanto a correção do INMET não chega.

### Atenção ao atualizar

- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py` de novo) depois de atualizar: há um módulo novo (`modulos/retiradas.py`) que o Streamlit não relê sozinho. As dependências não mudaram. No Streamlit Cloud, é o Reboot.

### Novo

- **Painel: estações retiradas dos mapas, uma lista por variável.** Quando um sensor falha (o pluviômetro entupido, o abrigo ao sol), a equipe pede a correção ao INMET, que leva até dois dias, e o boletim não pode esperar. Nas abas **Mapas Boletim**, **Chuva** e **Risco de Fogo**, o botão **"Estações retiradas"** no canto de cima, à direita, abre uma barra lateral por cima dos mapas, com uma lista para cada variável na tela:
  - a estação escolhida sai do **ponto**, do **ranking** e da **interpolação** dos mapas daquela variável, e continua nos gráficos e nas tabelas, que é onde se vê o erro;
  - a lista é da variável, e não da estação: um pluviômetro entupido não estraga a temperatura da mesma estação. Escolhida numa aba, vale nos mapas da variável em todas as abas, inclusive no Mapa Navegação, enquanto a página estiver aberta;
  - as estações de fora do estado que seguram a borda da interpolação também podem sair, marcadas como "(vizinha)";
  - no risco de fogo, a estação sai das três medidas da regra, e a tabela e os gráficos continuam com todas;
  - fechada, a barra mostra quantas estações estão fora ("Estações retiradas (2)"), para ninguém esquecer delas, e abre e fecha sem refazer os mapas;
  - o PNG do boletim e o GIF saem sem as estações retiradas, como o mapa da tela, e sem nota sobre elas (decisão da equipe).
- **`main.py`: a mesma retirada nos dois produtos**, pela linha de comando ou pelo bloco de configuração:
  - `--retirar "Chuva: Campo Grande; A702"`, com as estações pelo nome (sem ligar para acento e maiúscula) ou pelo código do INMET; repita a opção para outra variável;
  - `RETIRAR = {"Chuva": ["Campo Grande"], "Temperatura": ["A702"]}` no topo do `main.py`; o `--retirar`, quando vier, vale no lugar dela;
  - as variáveis são Temperatura, Umidade, Vento e Chuva no `relatorio_inmet`, e Risco de Fogo no `risco_fogo`;
  - o terminal diz quem saiu de cada mapa e avisa a estação que não se achou. A planilha continua com todas as estações.

## [0.3.5] — 22/10/2026

Ajustes pedidos pela equipe depois de uma rodada de uso do painel, pensando em quem não é meteorologista.

### Atenção ao atualizar

- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py` de novo) depois de atualizar: há um módulo novo e mudaram arquivos que o Streamlit não relê sozinho. As dependências não mudaram. No Streamlit Cloud, é o Reboot.
- **O subtítulo dos PNG da previsão mudou** (veja Mudou): quem guardava os mapas pelo texto do subtítulo passa a achar o modelo e a rodada no nome do arquivo.

### Novo

- **Painel: a página "Localização Estações"**, no menu, logo abaixo do Observado. Os mapas mostram números em pontos, e para quem não lida com as estações todo dia não é óbvio de quem é cada ponto. A página traz as 60 estações automáticas do INMET em operação em MS:
  - um mapa navegável, com o fundo da Carto, cada estação com o nome escrito ao lado e, ao passar o mouse, o município, o código, a altitude e desde quando ela opera;
  - a lista ao lado, com uma busca pelo nome, pelo município ou pelo código, que ignora acento e maiúscula; as estações achadas ficam em vermelho no mapa;
  - o botão **"Baixar o mapa de referência (PNG)"**: as estações numeradas no mapa e a lista dos nomes ao lado, no padrão do boletim (título e logos), em 300 dpi, para boletins, relatórios e apresentações.

  O município não vem na lista do INMET. Vale o do começo do nome da estação, quando ele é um município do estado; senão (Nhumirim, por exemplo), o do ponto dela no mapa. Pelas coordenadas, a estação de Dourados cai do lado de Itaporã e a de Miranda do lado de Bodoquena.
- **Mapas: "Rajada s/ direção"**, a rajada sem a seta e sem os graus da direção, para um mapa mais limpo para o público. Está no Painel (na hora, por dia e no período) e nos Mapas da previsão. O número é o mesmo da rajada; no PNG do boletim o título continua "Rajada máxima em MS" e "Rajada máxima prevista". Os mapas com a seta continuam.

### Mudou

- **Previsão, PNG do boletim: o subtítulo fica só com a data.** Era "Previsão para 22/10/2026 · ECMWF, rodada de 22/10 00 UTC — Open-Meteo (CC BY 4.0)/SEMADESC" e passa a "Previsão para 22/10/2026": para o público geral o modelo e a rodada não dizem nada. Vale para os três modelos, os acumulados, o risco de fogo e as semanas do EC46 ("Semana de 26/10 a 01/11/2026"). O modelo e a rodada continuam no nome do arquivo. A licença do Open-Meteo obriga o crédito, que foi para uma linha miúda embaixo do mapa, à direita. Os mapas do INMET não mudaram.

### Corrigido

- **"Laguna Carapã"**, e não "Laguna Caarapã", nos shapefiles de municípios de MS (o completo e o simplificado).

## [0.3.4] — 16/10/2026

Ajustes de leitura nos gráficos do painel, pedidos pela equipe.

### Mudou

- **Painel: os números dos gráficos têm um tamanho só.** Em todos os gráficos, do observado e da previsão, os números dos eixos passam a 15 px e os escritos sobre as barras e as linhas a 12 px. Antes cada gráfico tinha o seu tamanho, de 9 a 14 px, e na previsão eles saíam pequenos demais. Vale para as séries temporais, a cascata e as barras da chuva, os gráficos do risco de fogo e da qualidade, e os da previsão por estação e por semana.
- **Painel, Previsão por estação: o valor da chuva vai escrito em cima de cada barra** (no modo "Por dia"), só onde choveu, como na cascata do observado.

## [0.3.3] — 16/10/2026

Duas mudanças na chuva: a correção de um número errado e um ajuste pedido pela equipe no painel.

### Atenção ao atualizar

- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py` de novo) depois de atualizar: mudaram arquivos que o Streamlit não relê sozinho. As dependências não mudaram. No Streamlit Cloud, é o Reboot.
- **A aba Chuva do produto `relatorio_inmet` e os mapas de chuva podem mudar para um período já gerado:** a estação que não mediu chuva nenhuma na janela deixa de aparecer com 0,0 mm.

### Mudou

- **Painel, aba Chuva: a cascata das estações escolhidas virou um gráfico por estação.** Era um gráfico só, com um painel para cada estação, e o botão de tela cheia ampliava todas juntas. Agora cada estação tem o seu, com o nome no título e o próprio botão de tela cheia. Continuam dois por linha, com a mesma escala vertical, para comparar lado a lado como antes.

### Corrigido

- **A estação sem nenhuma leitura de chuva não sai mais com 0,0 mm.** A soma tratava a hora sem leitura como zero, e a estação que só mandou bateria e processador, ou que ficou sem transmitir, entrava com 0,0 mm na aba Chuva do `relatorio_inmet`, nos mapas de chuva (pontual e interpolado) e nos acumulados e na cascata do painel. Agora ela fica de fora, como nas outras variáveis. A estação que mediu só algumas horas continua somando as que mediu, e a que mediu 0 mm continua com 0,0. Em 12/10/2026, por exemplo, Juti e Itaquiraí saíam com 0,0 mm.

## [0.3.2] — 13/10/2026

Levada à `main` em 13/10/2026. Ajustes pedidos pela unidade depois da apresentação do projeto, e uma correção que veio da 0.4.

### Atenção ao atualizar

- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py` de novo) depois de atualizar: mudaram arquivos que o Streamlit não relê sozinho. As dependências não mudaram. No Streamlit Cloud, é o Reboot.
- **O calendário do produto `risco_fogo` pode mudar para um período já gerado:** o dia em que uma estação ficou sem dado, que saía cinza ("Sem condição"), agora sai em branco ("Sem dado"). Os números da planilha e os mapas não mudam.

### Mudou

- **Painel: o deslizante "Quando" das abas Mapas Boletim e Risco de Fogo virou uma linha do tempo.** O trilho vinha pintado do começo do período até o ponto escolhido, e a equipe lia isso como acumulado, o que não é: cada mapa dessas abas é de uma hora ou de um dia. Agora o trilho fica sem cor, com um risco em cada virada de dia, e as datas do começo e do fim ficam sempre à mostra. Vale também para os deslizantes "Dia" do Risco de Fogo e para o "Quando" do Mapa Navegação. Os da aba Chuva, que mostra acumulados de verdade, continuam como eram.
- **Painel, Risco de Fogo: a caixa "Mostrar o nível e as condições de cada estação" vem ligada.** Desligue para ler só as cores.
- **Painel, Risco de Fogo: os níveis vão do alto para o baixo.** No gráfico "Horas em cada nível", cada barra começa pelo vermelho (risco alto), depois o laranja e o amarelo; as legendas das barras e do calendário seguem a mesma ordem.
- **Painel, Risco de Fogo: o calendário explica o dia vazio.** É o dia em que a estação não teve nenhuma hora com as três medidas (temperatura máxima, umidade mínima e rajada): ficou sem transmitir, ou um dos sensores ficou sem dado. É diferente do cinza, em que ela mediu e nenhuma condição valeu.
- **Produto `risco_fogo`: o gráfico de horas em cada nível também vai do alto para o baixo**, como no painel: cada barra começa pelo vermelho, e a legenda segue a mesma ordem. A legenda do calendário também passou a começar pelo risco alto.

### Corrigido

- **Produto `risco_fogo`: no calendário, o dia sem dado não sai mais como "Sem condição".** O dia em que a estação não teve nenhuma hora com as três medidas virava zero e saía cinza, como se ela tivesse medido e nenhuma condição tivesse valido. Agora ele fica em branco, e a legenda ganha "Sem dado" quando há dia assim. Na semana de 06 a 12/10/2026, por exemplo, Nova Andradina (06 e 07/10) e Bataguassu (11/10) saíam cinza.
- **Quando o INMET recusa por excesso de consultas, o painel e o `main.py` esperam, em vez de perder a estação.** O INMET aceita 100 consultas por minuto de cada endereço de rede, contando todas as consultas que saem dele (medido em 09/10/2026), e uma carga do painel ou do `main.py` com as estações vizinhas faz umas 100. A recusa vinha contando como falha: três seguidas, em 6 segundos, deixavam a estação de fora, como "Falha na consulta", e o mapa saía sem ela. Rodando o `relatorio_inmet` e logo depois o `risco_fogo`, por exemplo, o segundo perdia as primeiras estações de MS. Agora se espera o minuto virar, com a espera dobrando a cada recusa (até uns 2 minutos).

## [0.3.1] — 08/10/2026

Levada à `main` em 08/10/2026. As decisões desta versão estão em `docs/escopo_v0.3.1.md`, e o plano até o servidor da unidade, em `docs/plano_arquitetura.md`.

### Atenção ao atualizar

- **Quem roda o painel na própria máquina precisa reiniciá-lo** (Ctrl+C e `streamlit run app/explorador.py` de novo) depois de atualizar: mudaram arquivos que o Streamlit não relê sozinho. As dependências não mudaram. No Streamlit Cloud, é o Reboot.
- **A previsão é buscada no Open-Meteo quando alguém abre as páginas**, e guardada por rodada para todos que usam o mesmo painel. Ainda não há banco nem histórico das rodadas: isso vem na 0.4.

### Novo

- **Painel: previsão do tempo para MS**, do Open-Meteo, com os modelos ECMWF, GFS e ICON, até 14 dias (o ICON vai até o dia 7). Fica num grupo "Previsão (MS)" no topo da barra lateral, com duas páginas, ao lado do painel de sempre, que passa a se chamar "Observado (INMET)".
  - **Estações**: os gráficos de uma estação, com os três modelos lado a lado, por hora ou por dia. A tabela diária baixa em CSV.
  - **Mapas**: os mapas dos dias, um modelo por vez. Temperatura máxima, mínima e média, umidade mínima, chuva do dia, chuva acumulada de hoje até o dia escolhido, rajada e vento máximos com a direção. As cores e as escalas são as dos mapas do observado, e cada mapa tem o botão do PNG do boletim, com o crédito do Open-Meteo no lugar do INMET.
  - **Semanas**: a anomalia semanal do EC46, a previsão estendida do ECMWF: quanto cada uma das próximas semanas deve ficar acima ou abaixo do normal, na temperatura média, na máxima e na mínima de 6 em 6 horas e na chuva. Os números são desvios do normal, com sinal, e não temperaturas. No topo da página, os gráficos de uma estação mostram a previsão de cada semana contra a normal da época, para a temperatura média e a chuva: a distância entre as duas linhas é a anomalia dos mapas. Uma semana com vários mapas, ou um mapa com todas as semanas lado a lado. Branco é o normal; azul e vermelho, mais frio e mais quente; marrom e verde, menos e mais chuva.
  - **Risco de fogo previsto**, pela regra 30-30-30 do produto, aplicada a cada hora prevista. Nos Mapas, o pior nível do dia e as horas em risco alto, com as cores e o PNG do boletim do produto; nas Estações, um calendário com o pior nível de cada dia em cada modelo. O modelo dá o valor da hora cheia, e a estação mede os extremos dentro da hora: o risco previsto tende a sair um pouco abaixo do medido.
  - As páginas dizem de que rodada é cada modelo.
  - O que se escolhe na barra lateral de cada página (estado, período, estações, grandezas, modelo, mapas) continua lá quando se volta a ela.

### Corrigido

- **Painel: nos mapas de chuva e de radiação, as cores do mapa não batiam com a barra de cores embaixo dele.** O mapa pintava pela régua do valor, e a barra, uma cor por classe: as classes de 1 a 50 mm saíam quase brancas no mapa e em azuis bem mais fortes na barra, e quem lia o valor pela barra subestimava a chuva. Agora o mapa também pinta uma cor por classe, como a barra e o mapa navegável, e as chuvas baixas ganham cor. O PNG do boletim desses mapas muda junto. Os mapas do `main.py` não mudam (conferido pixel a pixel).
- **Painel: quando o INMET não devolve a lista de estações, aparece um aviso em vez do erro do Python.** O INMET às vezes responde vazio por alguns minutos. Antes, quem abria o painel via um traceback ("ErroINMET: Expecting value…") e não sabia se o problema era com ele. Agora aparece "O INMET não respondeu à lista de estações agora", com um botão para tentar de novo.
- **Painel: sem a lista das estações vizinhas, os mapas saem só com as do estado**, com um aviso. Antes, o painel caía nas abas de mapas. É o mesmo que os produtos já faziam.

## [0.2.3] — 05/10/2026

Fechada na branch `v0.2.2`, que é a do painel publicado no Streamlit Cloud, e levada à `main` em 07/10.

### Atenção ao atualizar

- **O painel pede o Streamlit 1.52 ou mais novo.** Quem roda o painel na própria máquina atualiza com `pip install -r app/requirements.txt`. A linha de comando não muda.

### Novo

- **Painel: botão "Baixar PNG do boletim"** em cada mapa das abas Mapas Boletim, Chuva e Risco de Fogo, a pedido da equipe. O mapa sai na moldura do relatório, como o `main.py` grava: título, subtítulo com a janela e o fuso, crédito INMET/SEMADESC, logos do CEMTEC e da SEMADESC, ranking das cinco estações e barra de cores, em 300 dpi.
  - **As cores e a escala são as da tela**, e não as do `main.py`: o que se baixa é o que se vê.
  - Os mapas de risco saem com os títulos e os nomes de arquivo do `risco_fogo`. O mapa horário traz o nível e as condições de cada estação, como o do produto, mesmo com a caixa de detalhes desligada na tela.
  - O botão "Baixar PNG" de antes continua, com o desenho da tela.
- `CHANGELOG.md`, e as versões viram tags (`0.1.1` a `0.2.2`): `git describe --tags` diz em que versão a cópia está.

### Corrigido

- **Painel, aba Risco de Fogo: "Por dia" e "Período inteiro" caíam com erro** (`KeyError`) quando a caixa "Mostrar o nível e as condições de cada estação" estava ligada. Vinha desde a 0.2.1. Agora esses dois mapas mostram só o nível de cada estação, e os pontos das condições ficam no hora a hora, como no produto: o dia e o período juntam horas diferentes, e as condições de uma hora não representam o dia.
- **Painel, aba Chuva: o acumulado mensal saía zerado no dia 1º às 00:00.** É o que acontece com um período que termina no último dia do mês: "Acumulados até 01/10 00:00" montava uma janela vazia, de 01/10 00:00 a 01/10 00:00. Como a leitura das 00:00 fecha o dia anterior, esse instante é o fim de 30/09, e o mensal agora é setembro inteiro. Uma hora depois, às 01:00, já é outubro.

## [0.2.2] — 01/10/2026

De "só MS" para "qualquer estado com estação". Entrou na `main` junto com a 0.2.1.

### Atenção ao atualizar

- **Python 3.14 ou superior.** Antes o mínimo declarado era o 3.10.
- **Os mapas interpolados mudam na borda do estado**, porque as estações vizinhas passaram a entrar na conta (abaixo). Em MS, num dia comum (29/09), mudam de 1,5% a 4% dos pixels, todos na borda. Planilhas e mapas pontuais saem iguais.
- **A linha de comando ficou mais lenta**: ela baixa também as vizinhas, ainda uma estação por vez. Em MS são 98 consultas em vez de 59.
- **A aba Chuva do `relatorio_inmet` tem 59 estações em MS, e não mais 62** (ver Corrigido).

### Novo

- **Qualquer um dos 25 estados com estação automática operante**: `--uf` na linha de comando e seletor no alto da barra lateral do painel. MS continua o padrão, e sem `--uf` os comandos de sempre funcionam igual. RR e SE ficam de fora porque todas as estações deles estão em pane.
  - Com o estado vêm junto as estações, os shapefiles e a sigla nos títulos, nos nomes de arquivo e nas colunas de horário: "Data/Hora (SC)", "Primeiro Horário em Risco Alto (SC)".
  - Vem junto também o **fuso**, que decide onde o dia começa: MS e MT ficam em GMT-04, SC e PR em GMT-03. `--hrini` e `--hrfim` passam a valer no horário do estado escolhido.
  - Os logos dos mapas continuam os de MS em todos os estados, porque quem produz o mapa é o CEMTEC. Em estados mais largos que MS, como SC, o bloco de logos cobre parte do mapa nos produtos; onde ele deve ficar ainda está em aberto.
- **Estações vizinhas na interpolação**, no painel e nos dois produtos. Entram as de fora do estado que podem estar entre as 8 mais próximas de alguma célula do mapa: em MS são 39, de MT, GO, PR, SP e MG. Sem elas, a superfície na divisa extrapolava como se não houvesse medição do outro lado.
  - Elas só entram na superfície interpolada. Planilha, ranking e mapa pontual continuam só com as estações do estado.
  - No `risco_fogo`, o mapa horário continua saindo só quando uma estação **do estado** chega ao risco alto: uma estação do Paraná em risco alto não gera mapa horário de MS.
  - Se a lista das vizinhas falhar, o produto avisa e sai como antes, só com as do estado.
- **Painel, aba Chuva:**
  - a cascata das estações escolhidas, que ficava em Séries Temporais, agora abre a aba, com o valor escrito nas barras em que choveu;
  - nova cascata do **estado inteiro**, que aparece sempre e acompanha o deslizante "Acumulados até". Ela soma os milímetros de todas as estações: serve para ver *quando* choveu e quanto do total veio de cada dia, e não quanto choveu num lugar.
- `ferramentas/simplificar_municipios.py --uf XX` baixa do IBGE a malha 2022 de um estado e grava os shapefiles que os mapas usam.

### Mudou

- **A escala de cores dos mapas interpolados dos produtos fica presa na faixa do estado.** Sem isso, uma vizinha mais fria que todo o estado esticava a régua, e o mapa inteiro mudava de cor sem o miolo ter mudado. A borda que passar da faixa fica com a cor da ponta.
- O painel abre com a caixa **"Mostrar o valor de cada estação" ligada**, nas quatro abas que a têm.
- A aba Mapas Boletim abre com mapas já escolhidos:
  - hora a hora: temperatura da hora cheia, umidade mínima e rajada;
  - por dia: temperatura média, umidade mínima e rajada máxima;
  - período: os mesmos do dia, com a compensada no lugar da temperatura média.
- O painel guarda na memória os mapas-base de até 3 estados. Ao trocar para um quarto, o primeiro mapa espera de 1 a 3 s para reler os shapefiles; os dados já baixados continuam no cache.

### Corrigido

- **Estações em pane deixam de ser consultadas.** Elas devolvem horas sem medida nenhuma, e a aba Chuva do `relatorio_inmet` somava isso como 0,0 mm. Como estação com 0 mm entra no mapa de chuva (decisão de 15/09), o mapa mostrava seca falsa em volta delas. Em MS, eram Coxim, Itaquiraí e Ribas do Rio Pardo.
- **Painel: os mapas da tarde podiam ficar em branco para sempre.** O INMET publica a linha da hora antes das medidas, e o cache guardava essa linha vazia como resposta final. Agora a hora sem medida é consultada de novo, e um cache que já estava assim se corrige sozinho.

## [0.2.1] — 01/10/2026

O Painel Meteorológico, em Streamlit. Desenvolvida de 22 a 28/09/2026 e publicada no Streamlit Cloud a partir da própria branch; chegou à `main` junto com a 0.2.2.

### Atenção ao atualizar

- **Nada muda no que `python main.py` produz.** O painel é uma ferramenta de análise, à parte: as entregas continuam saindo pelo `main.py`.
- O painel tem dependências próprias. Quem só gera os produtos não precisa instalar nada; quem quer o painel roda uma vez `pip install -r app/requirements.txt`.

### Novo

- **Painel Meteorológico** (`streamlit run app/explorador.py`), com seis abas:
  - **Estações: Séries Temporais** — um gráfico por grandeza, com máxima, mínima e média da hora (no diário, as do dia mais a compensada do INMET). O cursor em qualquer ponto mostra todas as estações daquela hora, e clicar na legenda isola uma série. Vento em km/h, direção em pontos e rosa dos ventos por estação.
  - **Mapas Boletim** — os mesmos mapas dos produtos (mesma interpolação, mesmo recorte, mesmas cores), hora a hora, por dia ou do período, com a regra de cada um escrita embaixo. Cada mapa tem um botão que monta o GIF do período.
  - **Chuva** — acumulados de 3 a 96 h e do mês, contados para trás a partir do instante escolhido. Barras com as 15 estações que mais choveram e mapas opcionais. Nesta versão, a cascata do acumulado ficava em Séries Temporais.
  - **Risco de Fogo** — a regra 30-30-30 do produto, importada e não reescrita, para a tela e o relatório nunca discordarem. Hora a hora, por dia e no período, com os três gráficos do produto.
  - **Mapa Navegação** — a mesma superfície sobre um mapa base que se aproxima e arrasta. Fica **em avaliação** até a equipe decidir se vai usá-la.
  - **Qualidade dos dados** — completude por dia e por variável, valores impossíveis, sensores travados e tensão da bateria.
- **A regra de cada variável é fixa e vem escrita na tela.** A máxima do dia é a maior das máximas horárias, nunca a média delas; a chuva é soma; e assim por diante, como a equipe definiu.
- **A escala de cores do painel é da grandeza, e não do dado do momento:** temperatura de 0 a 45 °C, umidade de 0 a 100%, vento de 0 a 130 km/h e chuva por classes. Assim a mesma cor quer dizer a mesma coisa em qualquer mapa. A pressão fica ajustada ao dado, por decisão da equipe.
- O CSV traz as 29 colunas que a API devolve, com os códigos do INMET.
- O que já foi baixado fica em `cache/`, e as estações são baixadas 8 de cada vez: uma semana de MS, que levava cerca de 50 s, sai em cerca de 4 s. Os produtos continuam baixando direto da API, sem cache, para nunca trabalharem com dado velho.

## [0.1.3] — 22/09/2026

### Atenção ao atualizar

- **`--inicio` e `--fim` passam a se chamar `--dataini` e `--datafim`**, na mesma família de `--hrini` e `--hrfim`. Os nomes antigos deixam de funcionar, então comandos anotados precisam ser atualizados.
- Os títulos dos mapas do `relatorio_inmet` mudaram (ver Mudou).

### Novo

- **Produto `risco_fogo`**, pela regra 30-30-30: temperatura máxima ≥ 30 °C, umidade relativa mínima ≤ 30% e rajada ≥ 30 km/h. O resultado é um nível de 0 (nenhuma condição) a 3 (todas).
  - A regra é avaliada **hora a hora**, porque os extremos de um dia acontecem em horários diferentes, e calor, seca e vento precisam acontecer juntos.
  - No mapa interpolado, as três variáveis são interpoladas separadamente e a regra é aplicada em cada célula.
  - Saem mapas de nível máximo e de horas em risco alto, pontuais e interpolados, e um mapa horário para cada hora em que alguma estação chegou ao risco alto. `--hrtodas` gera o mapa de todas as horas.
  - Nos mapas horários, cada estação ganha um ponto por condição atendida: roxo para temperatura, azul para umidade e verde para rajada. Cada condição fica sempre na mesma posição, para quem não distingue as cores.
  - A planilha traz o primeiro horário em risco médio e em risco alto.
  - Aceita data específica, tempo real e período. No período, a planilha ganha as colunas "Dias com Risco Alto" e "Dias com Risco Médio", e saem três gráficos: as horas em cada nível por estação, um calendário estação × dia e as condições atendidas em cada dia.
- **As consultas ao INMET se repetem sozinhas**, até 3 vezes, quando a falha é passageira (conexão encerrada ou erro do servidor). Antes, a estação afetada sumia do relatório.
- **Resumo das estações que ficaram de fora**, separado por motivo: "sem leituras no período" ou "falha na consulta". As do segundo grupo podem ter dado, e vale repetir mais tarde. Se nenhuma estação devolver dado, o produto para com erro, em vez de gerar planilha e mapas vazios.
- README organizado por produto, com mapas de exemplo, e a seção "Como atualizar".

### Mudou

- **Títulos dos mapas do `relatorio_inmet` na forma curta**, como os do `risco_fogo`: "Temperatura Mín. em MS", "Umidade Rel. Mín. em MS", "Chuva Acumulada em 24 h em MS", "Rajadas de Vento em MS".
- **Mesmo subtítulo nos dois produtos**: só as datas quando a janela cobre dias inteiros, e horário com fuso (GMT-04) quando ela começa ou termina no meio do dia.
- O crédito no título dos mapas passa a ser "INMET/SEMADESC".

## [0.1.2] — 15/09/2026

### Novo

- **`--hrini` e `--hrfim`** (ou `HORA_INICIAL` e `HORA_FINAL` no `main.py`): hora de início e de fim da consulta, em horas cheias de 0 a 24 no horário de MS. Servem, por exemplo, para consultar das 08 h de um dia às 08 h do seguinte. Não valem com `--tempo-real`.
  - Com horário, a pasta de saída leva as horas no nome, a chuva sai como "Acumulado Período" e o título do mapa traz a duração em horas.
- **O tempo real ganha o mapa de chuva de 72 h**, pontual e interpolado.

### Corrigido

- As mensagens de erro da linha de comando saem em UTF-8, com os acentos legíveis.

## [0.1.1] — 15/09/2026

Primeira versão estável, já com as decisões da equipe de meteorologia de 15/09.

### Atenção ao atualizar

- **O dia passa a ser o de MS, da 00 h às 24 h**, e não mais o dia em UTC. Uma consulta de data específica ou de período passa a pegar horas diferentes das de antes.
- **Os resultados mudam de pasta**: ficam em `saida/<produto>/<modo>/<datas>/`, e não mais em `saida/<modo>/<datas>/`.

### Novo

- `--produto` (ou `PRODUTO` no `main.py`), preparando a chegada de novos produtos. O relatório passa a se chamar `relatorio_inmet`, e os scripts originais ficam em `legado/`, para comparação.

### Mudou

- **Tempo real**: a temperatura mínima passa a ser das últimas 24 h, como as outras variáveis (antes contava desde as 00 UTC, 20 h da véspera em MS). "Chuva Hoje" conta desde a 00 h de MS, e títulos e pastas saem no horário de MS.
- **Os mapas de chuva incluem as estações com 0 mm**, no pontual e no interpolado. Um dia sem chuva em nenhuma estação continua gerando os mapas.
- **A interpolação mede distância em quilômetros**, e não em graus.
- Mapas mais rápidos: os limites municipais foram simplificados sem diferença visível, e os 11 mapas de um dia caíram de 11,6 s para 7,3 s.

### Corrigido

- **Os mapas interpolados vão até a divisa do estado.** A superfície deixava falhas em degrau junto às bordas: 448 das 5.282 células que tocam MS ficavam sem cor.
- Os logos dos mapas saem com fundo transparente e na mesma posição e proporção nos mapas pontuais e interpolados.

## Antes da 0.1.1

14/09/2026: os scripts do relatório, que eram arquivos soltos, viraram um programa só, com o `main.py` e a pasta `modulos/`.
