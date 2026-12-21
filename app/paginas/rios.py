"""A página Rios: a cota e a vazão das fluviométricas telemétricas da ANA, no mapa, no quadro da situação e
nos gráficos das estações escolhidas.

O que ela divide com as outras páginas (a carga dos rios, a legenda das tendências da cota, a linha do
tempo com play) vem do app/comum.py; as contas dos rios ficam no app/rios.py.
"""
from dataclasses import dataclass, fields
from datetime import date, datetime, timedelta

import pandas as pd
import pydeck as pdk
import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from app import camadas
from app import dados as coleta
from app import rios
from app import variaveis
from app.comum import (ACIMA_DA_TELA_CHEIA, CAIXA_NA_TELA_CHEIA, LINHA_NA_TELA_CHEIA, MODOS_GRAFICO, NAVEGAR_NO_GRAFICO,
                       Play, RITMOS_DE_HORA, _em_utc, carregar_rios, cartao_do_painel, contornos_interativos, desenhar,
                       dica_do_painel, escala_no_mapa, filtros_do_mapa, fluviometricas, inteiro_br, legenda_dos_rios,
                       linha_do_tempo_com_play, mapa_e_painel, mascara_das_datas, numero_br, numeros_do_painel,
                       texto_do_periodo, visao_inicial)
from modulos import config, fonte


# =====================================================
# OS RIOS (ANA)
# =====================================================
# A cota e a vazão das fluviométricas telemétricas da ANA (app/rios.py), as de MS e as dos vizinhos a
# até 100 km da divisa (pedido de 02/12/2026): o mapa com a tendência de cada estação, a tabela da
# situação e os gráficos das escolhidas. Só do banco, como os raios. Desde 16/12/2026, com a linha do
# tempo do Mapa de camadas (as datas início e fim, o passo e o play) no lugar do "Agora" e do "No fim do
# período", e com a janela da variação, de 1 h a 7 dias, no lugar das 24 h fixas

# Parado, o mapa se refaz sozinho a cada 10 minutos, como o cache das leituras: o coletor da ANA grava
# de hora em hora
ATUALIZACAO_DOS_RIOS = 600     # segundos
# A linha do tempo com play, como a do Mapa de camadas (pedido de 16/12/2026): da data início à data
# fim, ou os 30 dias até agora (camadas.linha_do_tempo_escolhida, quadros_da_linha_do_tempo). Cada
# quadro mostra a situação das estações no fim dele, com a variação na janela escolhida. Um quadro dos
# rios é leve (a situação das ~190 estações): o ritmo é o das horas dos Raios
PLAY_DOS_RIOS = Play(
    tocando="rios_tocando", quando="quando_rios", mostrado="rios_mostrado", passo="passo_rios", ritmo="ritmo_rios",
    botao="play_rios", passos={f"{horas} h": horas * 60 for horas in camadas.PASSOS_DA_LINHA_DO_TEMPO},
    ritmos={f"{horas} h": RITMOS_DE_HORA for horas in camadas.PASSOS_DA_LINHA_DO_TEMPO}, padrao="24 h",
    ajuda_do_passo="De quanto a linha do tempo anda de um quadro para o outro. Cada quadro mostra a situação das "
                   "estações no fim dele, com a variação na janela escolhida: com a janela de 24 h e o passo de 6 h, "
                   "a situação às 00:00, às 06:00, às 12:00... O último quadro é o do fim da data fim ou, sem ela, o "
                   "de agora.",
    pelo_fim=True)
# Nos gráficos, no máximo estas estações juntas: mais que isso, as linhas viram um novelo
ESTACOES_NOS_RIOS = 8
# Com os símbolos das estações de cota de referência no mapa, os pontos das outras ficam apagados, e o
# número do símbolo vai acima dele (o símbolo grande tem 34 px)
OPACIDADE_SEM_REFERENCIA = 0.45
LADO_DOS_SIMBOLOS = [0, -26]
# O quadro "Nível dos rios": as colunas estreitas, para caber sem rolar para o lado na tela de 1440 px
# (a tabela tem 976 px), e "Sem leitura" no lugar de "Sem leitura recente". A da variação tem o nome
# da janela, até "Em 7 dias". No painel à direita (de 17/12/2026) ele rola para o lado, com a estação
# presa à esquerda; na tela cheia do mapa, cabe inteiro
LARGURA_DOS_NUMEROS_DO_QUADRO = 50
LARGURA_DA_VARIACAO_NO_QUADRO = 66
LARGURAS_DO_QUADRO = {"Rio": 140, "Estação": 118, "Estiagem": 60, "Alerta": 52, "Emergência": 72, "Última": 52,
                      "Situação": 112}
SOBRE_OS_RIOS = (f"A cota (cm) e a vazão (m³/s) das estações fluviométricas telemétricas da ANA, em {config.NOME_UF} e "
                 f"a até {config.FAIXA_ANA_KM} km da divisa, só as leituras que a ANA dá como boas. A cota é a da régua "
                 "de cada estação: não é profundidade, e a de uma estação não se compara com a de outra. O que se "
                 "compara é quanto ela mudou.")
AJUDA_DAS_USINAS = ("As estações das usinas hidrelétricas (PCH, UHE e CGH), quatro de cada cinco. Ali o rio sobe "
                    "e desce com a operação da usina, e a régua do barramento mede o reservatório.")
# A tela cheia do mapa dos rios (pedido de 15/12/2026), como a do Mapa de camadas: com o mapa em tela
# cheia, a linha do tempo (de 16/12/2026) e as caixas das situações, embaixo dela, vão para o alto, a
# legenda para o canto de baixo à direita e o quadro "Nível dos rios", no expansor que o recolhe, para
# o canto de baixo à esquerda, deixando a legenda livre. Aberto, o quadro tem a largura da tabela, sem
# a explicação embaixo dela, para tomar menos do mapa; recolhido, só a do título. O sinal é o botão de
# sair da tela cheia dentro do próprio mapa: a tela cheia do quadro não traz nada junto. Desde 17/12/2026
# as caixas das situações ficam no painel à direita (veja mapa_e_painel); a cópia delas embaixo da linha
# do tempo só aparece na tela cheia
RIOS_NA_TELA_CHEIA = "body:has(.st-key-mapa_rios button[aria-label='Close fullscreen'])"
LARGURA_DO_QUADRO_NA_TELA_CHEIA = 1010
# O que fica acima do corpo do quadro aberto: a linha do tempo, as caixas, o título dele e o pé do
# mapa. Na tela de 1366 x 768, só as caixas iam até 258 px do alto (15/12/2026); com menos, o quadro
# as cobria
ACIMA_DO_QUADRO_NA_TELA_CHEIA = 470
ESTILO_DA_TELA_CHEIA_DOS_RIOS = f"""<style>
.st-key-faixa_no_topo_dos_rios {{display: none}}
{RIOS_NA_TELA_CHEIA} .st-key-faixa_no_topo_dos_rios {{display: flex}}
{RIOS_NA_TELA_CHEIA} .st-key-topo_dos_rios {{{LINHA_NA_TELA_CHEIA}}}
{RIOS_NA_TELA_CHEIA} .st-key-escala_rios {{z-index: {ACIMA_DA_TELA_CHEIA}}}
{RIOS_NA_TELA_CHEIA} .st-key-escala_rios [data-testid='stElementContainer'] {{position: fixed; right: 16px; bottom: 48px}}
{RIOS_NA_TELA_CHEIA} .st-key-nivel_dos_rios {{
    position: fixed; left: 16px; bottom: 40px;
    width: min({LARGURA_DO_QUADRO_NA_TELA_CHEIA}px, calc(100vw - 280px)) !important; {CAIXA_NA_TELA_CHEIA}; padding: 0}}
{RIOS_NA_TELA_CHEIA} .st-key-nivel_dos_rios:has(details:not([open])) {{width: auto !important}}
{RIOS_NA_TELA_CHEIA} .st-key-nivel_dos_rios details {{border: none}}
{RIOS_NA_TELA_CHEIA} .st-key-nivel_dos_rios [data-testid='stCaptionContainer'] {{display: none}}
{RIOS_NA_TELA_CHEIA} .st-key-nivel_dos_rios [data-testid='stExpanderDetails'] {{
    max-height: calc(100vh - {ACIMA_DO_QUADRO_NA_TELA_CHEIA}px); overflow-y: auto; padding: 4px 12px 10px}}
</style>"""


def carga_da_pagina_dos_rios(inicio_da_linha: pd.Timestamp, fim_da_linha: pd.Timestamp) -> tuple[datetime, datetime]:
    # As leituras da linha do tempo inteira da página Rios, de uma vez, como as do mapa de camadas
    # (carga_dos_rios): para trás do começo dela, o que a janela maior e os três dias do quadro "Nível
    # dos rios" precisam, qualquer que seja a janela escolhida (trocar de janela não lê de novo), até a
    # hora cheia depois do fim. A chave muda de hora em hora
    comeco = rios.inicio_das_leituras(inicio_da_linha.floor("h"), rios.MAIOR_JANELA)
    return _em_utc(comeco), _em_utc(fim_da_linha.ceil("h"))


# As cotas de estiagem, alerta e emergência que a equipe mantém no banco (a tabela ana_cota_referencia):
# com o cache de dez minutos, como as leituras, a cota que ela mudar aparece logo
@st.cache_data(ttl=600, show_spinner=False)
def cotas_de_referencia() -> pd.DataFrame:
    try:
        return fonte.cotas_de_referencia()
    except fonte.ErroFonte:
        return pd.DataFrame(columns=fonte.COLUNAS_COTAS_DE_REFERENCIA)


def legenda_dos_simbolos(contagem: dict[str, int]) -> str:
    # Embaixo da legenda das cores, os símbolos das estações com cota de referência, como no mapa
    itens = "".join(f'<span style="display:flex;align-items:center;margin-top:0.25rem">'
                    f'<img src="{rios.icone_do_simbolo(nome)}" style="width:1.1rem;height:1.1rem;margin-right:0.35rem">'
                    f'{nome} ({quantas})</span>' for nome, quantas in contagem.items() if quantas)
    return f'<div style="font-size:0.8rem;color:#e0e0e0;margin-top:0.5rem"><b>A cota de referência</b>{itens}</div>'


def mapa_dos_rios(pontos: pd.DataFrame, uf: str, recorte: config.Recorte, simbolos: pd.DataFrame | None = None
                  ) -> pdk.Deck:
    # Com as estações de cota de referência, os símbolos delas vão por cima, e os pontos das outras
    # ficam mais apagados (a alternativa B do protótipo, escolhida em 07/12/2026)
    com_simbolos = simbolos is not None and not simbolos.empty
    pilha = [*camadas.limites(*contornos_interativos(uf)),
             camadas.estacoes(pontos, opacidade=OPACIDADE_SEM_REFERENCIA if com_simbolos else None),
             *camadas.rotulos_dos_valores(pontos)]
    if com_simbolos:
        pilha += [camadas.simbolos(simbolos, "simbolos_dos_rios"),
                  *camadas.rotulos_dos_valores(simbolos, deslocamento=LADO_DOS_SIMBOLOS)]
    return camadas.deck(pilha, pdk.ViewState(**visao_inicial(recorte)), st.session_state.get("fundo_interativo", True))


def estacao_clicada_nos_rios(evento) -> None:
    # A estação clicada no mapa entra na lista dos gráficos, uma vez por clique: a seleção do mapa fica
    # de uma execução para a outra, e sem guardar o último clique a estação tirada da lista voltaria. O
    # clique se vê pela posição marcada no mapa, e não pela estação: quando os dados mudam (o play, a
    # volta dos 10 minutos), o Streamlit troca a estação marcada pela que ficou na mesma posição, sem
    # clique nenhum (como no Mapa de camadas). Os gráficos ficam fora do trecho que o play refaz: com a
    # lista mudada, a página inteira se refaz
    selecao = evento.selection if evento is not None else {}
    marcado = sorted((camada, tuple(posicoes)) for camada, posicoes in selecao.get("indices", {}).items())
    if marcado == st.session_state.get("rios_marcado"):
        return
    st.session_state["rios_marcado"] = marcado
    objetos = selecao.get("objects", {})
    clicados = objetos.get("estacoes") or objetos.get("simbolos_dos_rios")
    if not clicados:
        return
    clicada = clicados[0]["Estação"]
    antes = st.session_state.get("rios_estacoes", [])
    escolhidas = [*(nome for nome in antes if nome != clicada), clicada][-ESTACOES_NOS_RIOS:]
    if escolhidas != antes:
        st.session_state["rios_estacoes"] = escolhidas
        st.rerun()


@dataclass(frozen=True)
class PainelDosRios:
    # Os lugares do painel à direita que o corpo da página (um fragmento) preenche, de cima para baixo;
    # os gráficos, entre os números e o quadro, são da página inteira. O Streamlit 1.64 deixa o fragmento
    # escrever num bloco de fora dele se o fez na execução inteira da página: `tomados` os pega logo no
    # começo do corpo, antes de qualquer saída (veja quadro_do_agora)
    cartao: DeltaGenerator
    faixa: DeltaGenerator
    numeros: DeltaGenerator
    niveis: DeltaGenerator
    situacao: DeltaGenerator
    resumo: DeltaGenerator

    def tomados(self) -> "PainelDosRios":
        return PainelDosRios(*(getattr(self, campo.name).container() for campo in fields(self)))


def numeros_dos_rios(tabela: pd.DataFrame, janela: pd.Timedelta) -> list[tuple[str, str, str]]:
    # Os cartões do painel: quantas estações sobem, ficam e descem na janela, e a que mais subiu
    contagem, na_janela = rios.contagem(tabela), rios.na_janela(janela)
    limite = f"{rios.ESTAVEL_CM:.0f} cm"
    numeros = [("Subindo", inteiro_br(contagem[rios.SUBINDO]), f"mais de {limite} {na_janela}"),
               ("Estáveis", inteiro_br(contagem[rios.ESTAVEL]), f"até {limite}, para cima ou para baixo"),
               ("Descendo", inteiro_br(contagem[rios.DESCENDO]), f"mais de {limite} {na_janela}")]
    variacao = pd.to_numeric(tabela["Variação (cm)"], errors="coerce").dropna()
    if not variacao.empty and variacao.max() > rios.ESTAVEL_CM:
        maior = variacao.idxmax()
        numeros.append(("Maior subida", f"{numero_br(variacao[maior], 0, com_sinal=True)} <small>cm</small>",
                        str(tabela.loc[maior, "Estação"])))
    return numeros


def corpo_dos_rios(cadastro: pd.DataFrame, inicio_escolhido: date | None, fim_escolhido: date | None,
                   janela: pd.Timedelta, valor: str, recorte: config.Recorte, passo: str, tocando: bool,
                   ritmo: str, lugares: PainelDosRios) -> None:
    # Um fragmento feito na hora, em pagina_rios: a linha do tempo e o mapa, à esquerda, e o cartão, as
    # caixas das situações, os números, o quadro "Nível dos rios" e a tabela, no painel à direita, se
    # refazem sozinhos a cada 10 minutos, ou a cada passo do play, sem os gráficos. O agora é contado
    # aqui dentro: o fragmento que se refaz sozinho recebe os mesmos argumentos da última vez que a
    # página inteira rodou
    painel = lugares.tomados()
    agora = pd.Timestamp.now(tz=recorte.fuso)
    linha = camadas.linha_do_tempo_escolhida(inicio_escolhido, fim_escolhido, agora)
    # O último quadro é o do fim da data fim, ou o agora, sem os segundos (para a linha não mudar a
    # cada passo do play); os de antes são horas cheias
    fim_da_linha, inicio_da_linha = linha.fim.floor("min"), linha.inicio.floor("min")
    quadros = camadas.quadros_da_linha_do_tempo(fim_da_linha, PLAY_DOS_RIOS.passos[passo] // 60, inicio_da_linha)
    with st.spinner("Consultando os rios"):
        leituras = carregar_rios(*carga_da_pagina_dos_rios(inicio_da_linha, fim_da_linha))
    referencias = cotas_de_referencia()
    st.html(ESTILO_DA_TELA_CHEIA_DOS_RIOS)
    # A linha do tempo e, só na tela cheia do mapa, as caixas das situações embaixo dela: ali as duas vão
    # para o alto do mapa numa caixa só; fora dela, as caixas ficam no painel
    with st.container(key="topo_dos_rios"):
        quadro = linha_do_tempo_com_play(quadros, passo, tocando, ritmo, PLAY_DOS_RIOS,
                                         rotulo=lambda fim: f"{fim - janela:%d/%m %H:%M} a {fim:%d/%m %H:%M}")
        ate = linha.fim if quadro == quadros[-1] else quadro
        # O recorte é sempre o da janela maior: trocar de janela muda as cores e os números, mas não tira
        # nem põe estações (a parada há três dias fica no mapa, sem leitura recente, em qualquer janela)
        recortadas = rios.recortadas(leituras, ate, rios.MAIOR_JANELA)
        tabela = rios.situacao(recortadas[recortadas["Estação"].isin(cadastro["Estação"])], cadastro, ate, janela)
        com_referencia = rios.com_referencia(tabela, referencias)
        faixa = (rios.faixa(com_referencia, referencias, fluviometricas())
                 if not tabela.empty and not rios.com_marca(referencias).empty else "")
        if faixa:
            with st.container(key="faixa_no_topo_dos_rios"):
                st.html(faixa)
    ao_vivo = linha.tempo_real and quadro == quadros[-1]
    painel.cartao.html(cartao_do_painel(
        f"ANA · {config.NOME_UF}", "Rios",
        "Ao vivo · atualiza sozinho a cada 10 minutos" if ao_vivo else f"Quadro da linha do tempo · {ate:%d/%m/%Y %H:%M}",
        ao_vivo, f"A cota {rios.na_janela(janela)}, até a última leitura de cada estação"))
    if faixa:
        painel.faixa.html(faixa)
    if tabela.empty:
        painel.numeros.info(f"Nenhuma fluviométrica da ANA com leitura nas "
                            f"{rios.para_tras(janela).total_seconds() / 3600:.0f} h antes de {ate:%d/%m/%Y %H:%M}.")
        return
    painel.numeros.html(numeros_do_painel(numeros_dos_rios(tabela, janela), "Neste quadro"))
    situacao_dos_rios(tabela, com_referencia, referencias, leituras, valor, janela, recorte, ate, painel)


def situacao_dos_rios(tabela: pd.DataFrame, com_referencia: pd.DataFrame, referencias: pd.DataFrame,
                      leituras: pd.DataFrame, valor: str, janela: pd.Timedelta, recorte: config.Recorte,
                      ate: pd.Timestamp, painel: PainelDosRios) -> None:
    # O mapa vai onde a função é chamada (o lado do mapa); o quadro, a tabela e a explicação, no painel
    sem_simbolo = (com_referencia["Situação"] == "").to_numpy()
    simbolos = rios.simbolos(com_referencia, valor, janela)
    with st.container(key="caixa_do_mapa_rios"):
        evento = st.pydeck_chart(mapa_dos_rios(rios.pontos(tabela[sem_simbolo], valor, janela), config.UF, recorte,
                                               simbolos),
                                 on_select="rerun", selection_mode="single-object", key="mapa_rios", height="stretch")
        legenda = legenda_dos_rios(rios.contagem(tabela[sem_simbolo]), f"A cota em {rios.rotulo_da_janela(janela)}",
                                   janela=janela)
        if not simbolos.empty:
            legenda += legenda_dos_simbolos(rios.contagem_das_situacoes(com_referencia))
        escala_no_mapa("escala_rios", legenda)
    estacao_clicada_nos_rios(evento)
    if not rios.com_marca(referencias).empty:
        with painel.niveis:
            niveis_dos_rios(com_referencia, referencias, leituras, janela, ate)
    mostrada = (tabela.assign(**{"Última leitura": tabela["Última leitura"].dt.tz_convert(recorte.fuso)
                                 .dt.tz_localize(None),
                                 "Tendência": tabela["Tendência"].map(lambda nome: rios.nome_da_tendencia(nome, janela))})
                .rename(columns={"Variação (cm)": rios.coluna_da_variacao(janela)}))
    with painel.situacao.expander("Situação das estações", icon=":material/table_rows:",
                                  key="expansor_situacao_dos_rios"):
        st.caption(f"As {len(mostrada)} fluviométricas em {ate:%d/%m/%Y %H:%M}: a última leitura de cada uma, a cota, "
                   f"a variação {rios.na_janela(janela)} e a vazão.")
        st.dataframe(coleta.arredondado(mostrada.drop(columns=["CD_ESTACAO", "Latitude", "Longitude"])),
                     width="stretch", height=400, hide_index=True,
                     column_config={"Última leitura": st.column_config.DatetimeColumn(format="DD/MM HH:mm")})
        st.download_button("Baixar CSV", coleta.csv(mostrada.rename(columns={"CD_ESTACAO": "Código"})),
                           file_name=f"rios_{ate:%Y%m%d_%H%M}.csv", mime="text/csv", key="csv_rios")
    with painel.resumo.expander("O que está no mapa", icon=":material/info:", key="expansor_resumo_dos_rios"):
        st.caption(f"A cor é quanto a cota mudou {rios.na_janela(janela)} até a última leitura de cada estação: até "
                   f"{rios.ESTAVEL_CM:.0f} cm, para cima ou para baixo, é estável. Em branco, a estação sem leitura nas "
                   f"{rios.RECENTE.total_seconds() / 3600:.0f} h antes de {ate:%d/%m %H:%M}."
                   + (" Nas estações com cota de referência, o símbolo é a situação da cota: na de emergência ou acima, "
                      "emergência; na de alerta ou acima, alerta; na de estiagem ou abaixo, estiagem."
                      if not simbolos.empty else "")
                   + " Role para aproximar, arraste para deslocar, passe o mouse numa estação para ver a cota e a vazão, "
                   "e **clique** para ver a linha do tempo dela nos gráficos, no painel. Dados: ANA.")


def niveis_dos_rios(com_referencia: pd.DataFrame, referencias: pd.DataFrame, leituras: pd.DataFrame,
                    janela: pd.Timedelta, ate: pd.Timestamp) -> None:
    # O quadro "Nível dos rios", como a planilha que a equipe preenchia à mão (pedidos de 07 e 08/12/2026):
    # a cota máxima dos três dias antes de hoje, a última, e a média, a máxima e a mínima da janela até
    # ela (de 16/12/2026; antes, as 24 h), com as células na cor da marca alcançada. Num expansor, aberto
    # de início, para ir junto na tela cheia do mapa e ali recolher e liberar o mapa (pedido de 15/12/2026)
    with st.container(key="nivel_dos_rios"):
        with st.expander("Nível dos rios", expanded=True, icon=":material/table_chart:", key="expansor_nivel_dos_rios"):
            quadro_dos_niveis(com_referencia, referencias, leituras, janela, ate)


def quadro_dos_niveis(com_referencia: pd.DataFrame, referencias: pd.DataFrame, leituras: pd.DataFrame,
                      janela: pd.Timedelta, ate: pd.Timestamp) -> None:
    # As leituras são as da linha do tempo inteira (carga_da_pagina_dos_rios): daqui, só as das estações
    # com marca, no trecho que o quadro em `ate` usa
    cadastro = fluviometricas()
    nomes = cadastro.loc[cadastro["CD_ESTACAO"].isin(rios.com_marca(referencias)["CD_ESTACAO"]), "Estação"]
    delas = leituras[leituras["Estação"].isin(nomes) & (leituras["dt_local"] > rios.inicio_das_leituras(ate, janela))
                     & (leituras["dt_local"] <= ate)]
    quadro = rios.quadro(delas, com_referencia, referencias, cadastro, ate, janela)
    numericas = [coluna for coluna in quadro.columns if pd.api.types.is_numeric_dtype(quadro[coluna])]
    # Os números já em texto: no Styler, o Streamlit escreve "None" no vazio
    escrito = quadro.assign(**{coluna: quadro[coluna].map(lambda numero: rios._numero(numero, 0))
                               for coluna in numericas},
                            **{"Situação": quadro["Situação"].replace(rios.SEM_LEITURA, "Sem leitura")})
    estilos = rios.estilos_do_quadro(quadro)
    larguras = {coluna: st.column_config.TextColumn(width=LARGURAS_DO_QUADRO.get(coluna, LARGURA_DOS_NUMEROS_DO_QUADRO),
                                                    alignment="right" if coluna in numericas else None,
                                                    pinned=coluna == "Estação")
                for coluna in quadro.columns}
    for coluna in quadro.columns:
        if coluna[:2].isdigit():
            larguras[coluna] = st.column_config.TextColumn(width=LARGURA_DOS_NUMEROS_DO_QUADRO, alignment="right",
                                                           help=f"A cota máxima de {coluna}, de 00:00 a 24:00 de MS")
    larguras["Última"] = st.column_config.TextColumn(width=LARGURAS_DO_QUADRO["Última"], alignment="right",
                                                     help="A cota da última leitura até o quadro da linha do tempo")
    na_janela, em_quanto = rios.na_janela(janela), rios.coluna_do_quadro(janela)
    larguras[em_quanto] = st.column_config.TextColumn(
        width=LARGURA_DA_VARIACAO_NO_QUADRO,
        help=f"Quanto a cota mudou {na_janela} até a última leitura, com a seta da tendência")
    for coluna in rios.NA_JANELA:
        larguras[coluna] = st.column_config.TextColumn(width=LARGURA_DOS_NUMEROS_DO_QUADRO, alignment="right",
                                                       help=f"{na_janela.capitalize()} até a última leitura, as mesmas "
                                                            f"do {em_quanto}")
    st.dataframe(escrito.style.apply(lambda _: estilos, axis=None), hide_index=True, width="stretch",
                 height=38 + 35 * len(quadro), column_config=larguras)
    st.caption("Como a planilha da equipe: a cota máxima (cm) de cada um dos três dias antes do dia do quadro (de "
               f"00:00 a 24:00 de MS), a da última leitura e a variação dela {na_janela} (a janela, acima do mapa), e "
               f"a média, a máxima e a mínima {'desses mesmos' if na_janela.startswith('nos') else 'dessas mesmas'} "
               f"{rios.rotulo_da_janela(janela)}, até a última leitura. Em amarelo, no alerta ou acima; em vermelho, "
               "na emergência ou acima; em marrom, na estiagem ou abaixo. As cotas de referência ficam no banco (a "
               "tabela ana_cota_referencia), onde a equipe as muda e põe outros rios. Dados: ANA.")
    st.download_button("Baixar CSV", coleta.csv(quadro), file_name=f"nivel_dos_rios_{ate:%Y%m%d_%H%M}.csv",
                       mime="text/csv", key="csv_niveis_dos_rios")


def graficos_dos_rios(leituras: pd.DataFrame, cadastro: pd.DataFrame, intervalo: tuple, uf: str) -> None:
    st.subheader(f"Cota e vazão: {texto_do_periodo(intervalo)}")
    modo = MODOS_GRAFICO[st.radio("Agregação", list(MODOS_GRAFICO), horizontal=True, key="rios_modo")]
    rio_de = dict(zip(cadastro["Estação"], cadastro["RIO"]))
    opcoes = list(cadastro["Estação"])
    # A estação que saiu da lista (as usinas desligadas) sai também da escolha
    st.session_state["rios_estacoes"] = [nome for nome in st.session_state.get("rios_estacoes", []) if nome in rio_de]
    nomes = st.multiselect("Estações", opcoes, key="rios_estacoes", max_selections=ESTACOES_NOS_RIOS,
                           format_func=lambda nome: f"{nome} · {rio_de[nome]}" if isinstance(rio_de[nome], str) else nome,
                           placeholder="Clique numa estação no mapa, ou escolha aqui")
    if not nomes:
        st.html(dica_do_painel("Clique numa estação no mapa, ou escolha na lista, para ver a cota e a vazão dela no "
                               "período."))
        return
    for medida, zero_na_base, casas in ((rios.COTA, False, 0), (rios.VAZAO, True, 1)):
        longo = rios.serie(leituras, nomes, medida, modo)
        if longo.empty:
            st.caption(f"Sem {rios.SERIES[medida].split(' (')[0].lower()} das estações escolhidas no período.")
            continue
        st.altair_chart(desenhar(longo, rios.SERIES[medida], zero_na_base, modo, casas), width="stretch")
    st.caption(("Por dia, a média das leituras do dia" if modo == variaveis.DIA else
                "Hora a hora, a média das leituras de cada hora (a das 13:15 à das 14:00 vão para as 14:00)")
               + ". Nem toda estação mede a vazão." + NAVEGAR_NO_GRAFICO + " Dados: ANA.")
    with st.expander("Ver e baixar as leituras"):
        delas = leituras[leituras["Estação"].isin(nomes)].sort_values(["Estação", "dt_utc"])
        planilha = (delas.assign(**{"Código": delas["Estação"].map(dict(zip(cadastro["Estação"], cadastro["CD_ESTACAO"]))),
                                    f"{coleta.DATA_LOCAL} ({uf})": delas["dt_local"].dt.tz_localize(None)})
                    .rename(columns=rios.SERIES)
                    [["Estação", "Código", f"{coleta.DATA_LOCAL} ({uf})", *rios.SERIES.values()]])
        st.dataframe(coleta.arredondado(planilha), width="stretch", height=300, hide_index=True)
        st.download_button("Baixar CSV", coleta.csv(planilha), mime="text/csv", key="csv_leituras_rios",
                           file_name=f"rios_leituras_{intervalo[0]:%Y%m%d}_a_{intervalo[1]:%Y%m%d}.csv")


def pagina_rios() -> None:
    # Sem o estado e o período na barra lateral (de 16/12/2026): os rios são os do coletor da ANA de MS, e
    # as datas ficam na linha do tempo, acima do mapa, que vale também para os gráficos. Desde 17/12/2026,
    # com o mapa à esquerda e o painel à direita (mapa_e_painel), como o Mapa de camadas e os Raios: o
    # título e a explicação ficam no painel, no cartão do alto e em "Sobre os rios", e os gráficos das
    # estações clicadas logo abaixo dos números
    with st.sidebar:
        st.header("Filtros")
        st.checkbox("Mapa de fundo", value=True, key="fundo_interativo",
                    help="Países, cidades, estradas e rios, da internet. Desligado, ficam só os limites do estado e "
                         "dos municípios.")
        usinas = st.checkbox("Estações das usinas", value=True, key="rios_usinas", help=AJUDA_DAS_USINAS)
    uf, recorte = config.UF, config.recorte_de(config.UF)
    cadastro = fluviometricas()
    if not usinas:
        cadastro = cadastro[~cadastro["Estação"].map(rios.de_usina)].reset_index(drop=True)
    lado, painel = mapa_e_painel("rios")
    filtros = filtros_do_mapa(lado, "rios")
    cartao, faixa, numeros, lugar_dos_graficos, niveis, situacao, resumo = (painel.container() for _ in range(7))
    # As datas início e fim, os extremos da linha do tempo, como no Mapa de camadas: vazias, são os 30
    # dias até agora, e mostram as datas desses extremos em cinza (mascara_das_datas)
    agora = pd.Timestamp.now(tz=recorte.fuso)
    hoje = agora.date()
    inicio_escolhido = filtros.date_input(
        "Data início", value=None, max_value=hoje, format="DD/MM/YYYY", key="inicio_rios", width=140,
        help="O começo da linha do tempo e dos gráficos, à meia-noite. Vazia, eles começam 30 dias antes do fim. A "
             "linha do tempo vai até 30 dias.")
    fim_escolhido = filtros.date_input(
        "Data fim", value=None, max_value=hoje, format="DD/MM/YYYY", key="fim_rios", width=140,
        help="O fim da linha do tempo e dos gráficos, com o dia inteiro. Vazia ou hoje, eles vão até agora, e o mapa "
             "se atualiza sozinho a cada 10 minutos.")
    nome_da_janela = filtros.selectbox(
        "Janela", list(rios.JANELAS), index=list(rios.JANELAS).index("24 h"), key="janela_rios", width=140,
        help="Em quanto tempo a cota mudou: a cor das estações (subindo, estável, descendo), o número no mapa e, no "
             "quadro \"Nível dos rios\", a variação e a média, a máxima e a mínima. A conta é a da última leitura de "
             f"cada estação contra a do começo da janela. Até {rios.ESTAVEL_CM:.0f} cm, para cima ou para baixo, é "
             "estável, em qualquer janela.")
    valor = filtros.segmented_control("Número no mapa", list(rios.VALORES_NO_MAPA),
                                      default=list(rios.VALORES_NO_MAPA)[0], key="rios_valor",
                                      width="content") or list(rios.VALORES_NO_MAPA)[0]
    linha = camadas.linha_do_tempo_escolhida(inicio_escolhido, fim_escolhido, agora)
    # A data fim que vale sem ela é o último dia inteiro da linha do tempo: hoje, no tempo real
    ultimo_dia = hoje if linha.tempo_real else (linha.fim - timedelta(minutes=1)).date()
    lado.html(mascara_das_datas(None if inicio_escolhido else linha.inicio, None if fim_escolhido else ultimo_dia,
                                ("inicio_rios", "fim_rios")))
    if linha.aviso:
        lado.warning(linha.aviso, icon=":material/date_range:")
    # Tocando, o corpo se refaz no ritmo do play; parado, a cada 10 minutos (veja linha_do_tempo_com_play)
    estado = st.session_state
    passo = estado.get(PLAY_DOS_RIOS.passo) or PLAY_DOS_RIOS.padrao
    tocando = bool(estado.get(PLAY_DOS_RIOS.tocando))
    ritmo = estado.get(PLAY_DOS_RIOS.ritmo) or "Normal"
    corpo = st.fragment(corpo_dos_rios, run_every=PLAY_DOS_RIOS.ritmos[passo][ritmo] if tocando else ATUALIZACAO_DOS_RIOS)
    with lado:
        corpo(cadastro, inicio_escolhido, fim_escolhido, rios.JANELAS[nome_da_janela], valor, recorte, passo, tocando,
              ritmo, PainelDosRios(cartao, faixa, numeros, niveis, situacao, resumo))
    # Os gráficos, da data início à data fim, com as mesmas leituras do corpo (a mesma chave do cache)
    inicio_da_linha, fim_da_linha = linha.inicio.floor("min"), linha.fim.floor("min")
    leituras = carregar_rios(*carga_da_pagina_dos_rios(inicio_da_linha, fim_da_linha))
    da_linha = leituras[(leituras["dt_local"] > linha.inicio) & (leituras["dt_local"] <= linha.fim)
                        & leituras["Estação"].isin(cadastro["Estação"])]
    with lugar_dos_graficos:
        graficos_dos_rios(da_linha, cadastro, (linha.inicio.date(), ultimo_dia), uf)
    with painel.expander("Sobre os rios", icon=":material/info:", key="expansor_sobre_os_rios"):
        st.caption(SOBRE_OS_RIOS + " A linha do tempo, logo acima do mapa, vai da data início à data fim, até 30 dias; "
                   "sem elas, são os 30 dias até agora, e o mapa se atualiza sozinho a cada 10 minutos. Cada quadro "
                   "mostra a situação das estações no fim dele, com a variação na janela escolhida, e o ▶ anda de passo "
                   "em passo, em looping, até você pausar.")
