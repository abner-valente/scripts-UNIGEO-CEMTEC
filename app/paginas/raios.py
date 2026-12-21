"""A página Raios: os flashes do GOES-19 GLM que o nosso coletor grava na glm_rt, no Agora (o círculo em
volta do centro dos raios, em tempo real) e no Período (o estado hora a hora, a densidade e os municípios),
com a busca dos dias que faltam no banco e o aviso de quando eles chegam.

O que ela divide com as outras páginas (as cargas dos raios, o mapa e o painel, a linha do tempo com play)
vem do app/comum.py; as contas dos raios ficam no app/raios.py.
"""
import io
import math
from datetime import date, datetime, timedelta

import altair as alt
import geopandas as gpd
import pandas as pd
import pydeck as pdk
import streamlit as st
from streamlit.delta_generator import DeltaGenerator
from matplotlib.figure import Figure

from app import camadas
from app import dados as coleta
from app import interativo
from app import raios
from app.comum import (ATRASO_ACEITO_DOS_RAIOS, ATUALIZACAO_DOS_RAIOS, DPI_MAPA, ESTADOS_NA_MEMORIA,
                       ESTILO_DA_TELA_CHEIA, FONTE_DOS_EIXOS, FONTE_DOS_ROTULOS, Play, RITMOS_DE_HORA,
                       RITMOS_DE_MINUTOS, base_cartografica, botao_do_boletim, botao_do_geotiff,
                       carregar_alcance_dos_raios, carregar_raios_do_periodo, carregar_raios_do_quadro,
                       carregar_raios_recentes, cartao_do_painel, contornos_interativos, dica_do_painel, escala_no_mapa,
                       filtros_do_mapa, grade_do_geotiff, grafico, inteiro_br, janela_do_periodo,
                       linha_do_tempo_com_play, mapa_e_painel, menu_de_baixar, nome_do_geotiff, numeros_do_painel,
                       visao_inicial)
from modulos import calculos, config, fonte, geotiff, mapas


# =====================================================
# RAIOS (GOES-19 GLM)
# =====================================================
# Os flashes do GLM que o nosso coletor (`python coletar.py glm`, a cada minuto) grava na glm_rt. O
# Agora lê direto dali (o arquivo de 20 s chega com ~1 a 1,5 min de atraso) e se atualiza sozinho a
# cada minuto; o Período (até 04/12/2026, a Densidade) lê o que o coletor dos raios (`python
# coletar.py raios`) guarda: os flashes de MS um a um, para sempre, e a contagem por hora e célula,
# porque um mês de flashes do círculo levaria minutos. Prioridades da equipe (23/11/2026): o
# monitoramento, depois a densidade de um período, com todos os flashes, de qualquer qualidade,
# espalhados pelo estado (sem a conta por estação)

# A altura para que o zoom do círculo dos raios o faça caber no mapa: a do mapa num notebook de 768 px,
# embaixo dos filtros e da linha do tempo; numa tela maior, sobra borda
ALTURA_DO_MAPA_AO_LADO = 560
# O tempo real do GLM perde uns 8 dos 4.320 arquivos de 20 s por dia (0,2%, visto em 24/11/2026):
# abaixo de 1% faltando o mapa não muda, e o aviso só apareceria sempre
FALTA_QUE_AVISA = 0.01
# O dia que falta na contagem pode ser pedido pelo Período (pedido de 03/12/2026): o clique põe na
# fila (fonte.pedir_raios) e o coletar.py glm --pedidos, na máquina dos coletores, busca um por vez
# no bucket da NOAA. A caixa do andamento se atualiza sozinha
ATUALIZACAO_DOS_PEDIDOS = 20  # segundos
# Os dias que esta sessão pediu na NOAA, ou viu na fila: quando um termina, aparece um aviso
# flutuante, em qualquer página (pedido de 04/12/2026). Os avisos guardados esperam a página
# recarregar inteira (st.rerun), que apagaria o aviso dado antes dele
PEDIDOS_DA_SESSAO = "raios_pedidos_da_sessao"
AVISOS_DOS_RAIOS = "raios_avisos"
# A caixa do andamento da busca: o azul do st.info, que não aceita a barra dentro dele
ESTILO_DA_BUSCA = ("<style>.st-key-andamento_dos_raios {background-color: rgba(45, 145, 235, 0.16); "
                   "border-radius: 0.5rem; padding: 1rem 1.1rem;}</style>")
ARQUIVOS_GLM_POR_DIA = 24 * config.ARQUIVOS_GLM_POR_HORA
# Agora e Período (pedido de 04/12/2026): o Agora como era; o Período, com o período dentro dele (e
# não na barra lateral), os pontos de MS hora a hora, a densidade do período e o PNG dela
VISTAS_DOS_RAIOS = ("Agora", "Período")
# O alto do cartão do painel da página (veja cartao_do_painel)
SOBRE_DO_CARTAO_DOS_RAIOS = f"GOES-19 (GLM) · {config.NOME_UF}"
MAPAS_DO_PERIODO = ("Pontos", "Densidade", "Boletim")
# Na Densidade e no Boletim, o que o mapa mostra (pedido de 10/12/2026): a densidade nas células de
# 0,1°, ou quantos flashes caíram em cada município, com o ranking embaixo
MEDIDAS_DO_PERIODO = ("Densidade", "Quantidade p/ município")
# O PNG dos municípios na tela, numa coluna de 3/5 da página: os números maiores que os das estações,
# para se lerem sem abrir o boletim
TELA_DOS_MUNICIPIOS = mapas.Tela(barra_de_cores=True, escala_rotulos=2.0)
VISTAS_DO_AGORA = ("Navegável", "Boletim")
# O Agora mostra o círculo de config.RAIO_DOS_RAIOS_KM em volta de Campo Grande (pedido da equipe,
# 24/11/2026) ou só MS e ~1° em volta, como era: lá, todos os flashes vão um a um
ALCANCES_DO_AGORA = (f"Até {raios.em_km(config.RAIO_DOS_RAIOS_KM)}", config.UF)
# Os estados do Brasil e os países em volta vão ao navegador a cada minuto, com o resto do mapa, e só
# sem o mapa de fundo (que já tem as fronteiras): simplificados a ~5 km e com 3 casas, ficam leves
SIMPLIFICACAO_DA_REGIAO = 0.05
PRECISAO_DA_REGIAO = 0.001
SOBRE_O_GLM = ("O GLM é o sensor de raios do satélite GOES-19: vê os raios dentro da nuvem e os que chegam ao solo, "
               "sem separar uns dos outros, com ~8 a 10 km de resolução, e não pega todos. Cada flash marca onde "
               "houve atividade elétrica, e não o lugar exato de uma descarga.")
METODO_DOS_RAIOS = ("Flashes do GLM (GOES-19) contados por célula de 0,1° e divididos pela área da célula; cada pixel "
                    "de 0,01° tem o valor da célula em que cai. Todos os flashes, de qualquer qualidade")


# cache_data, e não cache_resource: cada chamada recebe a sua cópia. O contains_xy prepara a
# geometria nela mesma, e duas sessões fazendo isso no mesmo objeto ao mesmo tempo derrubavam o
# Python dentro do GEOS (o painel caiu assim ao reiniciar, em 24/11/2026)
@st.cache_data(show_spinner=False, max_entries=ESTADOS_NA_MEMORIA)
def contorno_do_estado(uf: str):
    return base_cartografica(uf).uf.geometry.union_all()


def mapa_dos_raios(uf: str, pecas: list[pdk.Layer], por_cima: bool) -> pdk.Deck:
    # O fundo, os municípios e o estado dos outros mapas navegáveis. Os flashes do Agora vão por cima
    # dos limites; as células da densidade, por baixo, como as superfícies
    limites = camadas.limites(*contornos_interativos(uf))
    pilha = [*limites, *pecas] if por_cima else [*pecas, *limites]
    visao = pdk.ViewState(**visao_inicial(config.recorte_de(uf)))
    return camadas.deck(pilha, visao, st.session_state.get("fundo_interativo", True))


@st.cache_resource(show_spinner=False, max_entries=1)
def regiao_interativa() -> tuple[dict, dict]:
    estados, paises = mapas.carregar_brasil_e_vizinhos()
    return tuple(camada.assign(geometry=camada.geometry.simplify(SIMPLIFICACAO_DA_REGIAO).set_precision(
        PRECISAO_DA_REGIAO)).__geo_interface__ for camada in (estados, paises))


@st.cache_resource(show_spinner=False, max_entries=1)
def regiao_do_boletim() -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    return mapas.carregar_brasil_e_vizinhos()


def mapa_do_circulo(uf: str, celulas: pdk.Layer, pontos: list[pdk.Layer], com_aneis: bool = True,
                    com_municipios: bool = True) -> pdk.Deck:
    # O círculo de Campo Grande: os quadradinhos por baixo dos limites, dos municípios do estado e dos
    # anéis (esses dois se podem tirar), e os flashes do estado por cima de tudo. Sem o mapa de fundo,
    # os estados do Brasil e os países vêm daqui
    com_fundo = st.session_state.get("fundo_interativo", True)
    estado, municipios_do_estado = contornos_interativos(uf)
    lon, lat = config.CENTRO_DOS_RAIOS
    linhas_dos_aneis = []
    if com_aneis:
        aneis = raios.aneis()
        # Os anéis como o contorno do estado, claro por baixo e escuro por cima: aparecem com e sem o fundo
        linhas_dos_aneis = [
            pdk.Layer("PathLayer", data=aneis[["caminho"]], id="aneis_fundo", get_path="caminho",
                      get_color=[235, 235, 235, 150], width_min_pixels=3),
            pdk.Layer("PathLayer", data=aneis[["caminho"]], id="aneis", get_path="caminho",
                      get_color=[40, 40, 40, 220], width_min_pixels=1.2),
            camadas.rotulos(aneis[["lon_rotulo", "lat_rotulo", "rotulo"]], "rotulo", ["lon_rotulo", "lat_rotulo"],
                            [0, -10], id="rotulos_dos_aneis"),
        ]
    regiao = []
    if not com_fundo:
        estados, paises = regiao_interativa()
        regiao = [pdk.Layer("GeoJsonLayer", data=paises, id="paises", stroked=True, filled=False,
                            get_line_color=[90, 90, 90, 200], line_width_min_pixels=1),
                  pdk.Layer("GeoJsonLayer", data=estados, id="estados_do_brasil", stroked=True, filled=False,
                            get_line_color=[110, 110, 110, 150], line_width_min_pixels=0.6)]
    # Os municípios do estado, como no mapa do alcance do estado (só eles: pedido da equipe, 24/11/2026)
    municipios = [camadas.municipios(municipios_do_estado)] if com_municipios else []
    pilha = [
        celulas,
        *municipios,
        *regiao,
        *camadas.contorno_do_estado(estado),
        *linhas_dos_aneis,
        *pontos,
        pdk.Layer("ScatterplotLayer", data=pd.DataFrame({"lon": [lon], "lat": [lat]}), id="centro",
                  get_position=["lon", "lat"], get_fill_color=[0, 0, 0], get_line_color=[255, 255, 255],
                  stroked=True, line_width_min_pixels=2, get_radius=6000, radius_min_pixels=5),
    ]
    _, sul, _, norte = calculos.caixa_do_circulo(config.CENTRO_DOS_RAIOS, config.RAIO_DOS_RAIOS_KM)
    visao = pdk.ViewState(latitude=raios.latitude_do_meio(sul, norte), longitude=lon,
                          zoom=round(raios.zoom_para_caber(sul, norte, ALTURA_DO_MAPA_AO_LADO), 2))
    return camadas.deck(pilha, visao, com_fundo)


@st.cache_data(ttl=ATUALIZACAO_DOS_RAIOS, show_spinner=False, max_entries=4)
def carregar_ultimo_do_glm(minuto: str) -> pd.Timestamp | None:
    # O arquivo do GLM mais novo no banco, nas 24 h da linha do tempo do Agora: um por minuto
    return fonte.ultimo_do_glm(datetime.now(config.FUSO_UTC) - timedelta(hours=raios.HORAS_DO_AGORA))


@st.cache_data(ttl=300, show_spinner=False, max_entries=64)
def carregar_celulas_do_quadro(inicio: datetime, fim: datetime) -> pd.DataFrame:
    return fonte.celulas_do_circulo(inicio, fim, [limite for limite, _ in raios.IDADES])


@st.cache_data(ttl=300, show_spinner=False, max_entries=4)
def carregar_raios_do_circulo(inicio: datetime, fim: datetime) -> pd.DataFrame:
    return fonte.raios_do_circulo(inicio, fim)


@st.cache_data(ttl=600, show_spinner=False, max_entries=60)
def carregar_momentos_da_hora(fim_da_hora: datetime, uf: str, versao: str) -> pd.Series:
    # Os horários dos flashes de dentro do estado numa hora, para o gráfico das 24 h do Agora. A hora
    # fechada fica guardada (`versao` vazia); a que ainda recebe arquivos muda de versão a cada minuto
    caixa = fonte.raios_da_caixa(fim_da_hora - timedelta(hours=1), fim_da_hora)
    return caixa.loc[raios.no_estado(caixa, contorno_do_estado(uf)), "hora_utc"].reset_index(drop=True)


def espec_do_circulo(agora: datetime, minutos: int, fuso) -> mapas.EspecMapa:
    inicio, fim = (agora - timedelta(minutes=minutos)).astimezone(fuso), agora.astimezone(fuso)
    return mapas.EspecMapa(tabela="", coluna="", arquivo="", cmap="", unidade="", ranking="", credito=raios.CREDITO,
                           titulo=f"Raios até {raios.em_km(config.RAIO_DOS_RAIOS_KM)} de "
                                  f"{config.NOME_DO_CENTRO_DOS_RAIOS}",
                           subtitulo=f"Flashes do GLM de {inicio:%d/%m/%Y %H:%M} a {fim:%H:%M}")


def figura_do_circulo(flashes: pd.DataFrame, agora: datetime, minutos: int, base: mapas.BaseCartografica, regiao,
                      fuso, com_aneis: bool, com_municipios: bool, tela: mapas.Tela | None = None) -> Figure:
    aneis = raios.aneis()
    return mapas.mapa_do_circulo(raios.flashes_da_janela(flashes, agora, minutos), raios.idades_ate(minutos),
                                 [rotulo for _, rotulo in raios.rotulos_das_idades(minutos)],
                                 espec_do_circulo(agora, minutos, fuso), base, regiao,
                                 aneis if com_aneis else aneis.iloc[:0], config.CENTRO_DOS_RAIOS,
                                 config.NOME_DO_CENTRO_DOS_RAIOS, raios.quadro_do_circulo(),
                                 legenda=raios.LEGENDA_DO_TEMPO, com_municipios=com_municipios, tela=tela)


@st.cache_data(ttl=300, show_spinner=False, max_entries=6)
def png_do_circulo(fim: datetime, minutos: int, uf: str, com_aneis: bool, com_municipios: bool, _fuso) -> bytes:
    flashes = carregar_raios_do_circulo(fim - timedelta(minutes=minutos), fim)
    figura = figura_do_circulo(flashes, fim, minutos, base_cartografica(uf), regiao_do_boletim(), _fuso, com_aneis,
                               com_municipios, tela=mapas.Tela())
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=DPI_MAPA, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


def desenho_do_circulo(fim: datetime, minutos: int, uf: str, fuso, com_aneis: bool, com_municipios: bool):
    # Como o da densidade: a base pronta antes, e os flashes lidos só no clique
    base, regiao = base_cartografica(uf), regiao_do_boletim()
    inicio = fim - timedelta(minutes=minutos)
    return lambda: figura_do_circulo(fonte.raios_do_circulo(inicio, fim), fim, minutos, base, regiao, fuso,
                                     com_aneis, com_municipios)


def figura_do_estado(flashes: pd.DataFrame, agora: datetime, minutos: int, uf: str, base: mapas.BaseCartografica,
                     fuso, tela: mapas.Tela | None = None) -> Figure:
    # O PNG do boletim do Agora com o alcance do estado: os flashes da caixa, um a um, no quadro do estado
    inicio, fim = (agora - timedelta(minutes=minutos)).astimezone(fuso), agora.astimezone(fuso)
    espec = mapas.EspecMapa(tabela="", coluna="", arquivo="", cmap="", unidade="", ranking="", credito=raios.CREDITO,
                            titulo=f"Raios em {uf}", subtitulo=f"Flashes do GLM de {inicio:%d/%m/%Y %H:%M} a {fim:%H:%M}")
    return mapas.mapa_de_flashes(raios.flashes_da_janela(flashes, agora, minutos), raios.idades_ate(minutos),
                                 [rotulo for _, rotulo in raios.rotulos_das_idades(minutos)], espec, base,
                                 legenda=raios.LEGENDA_DO_TEMPO, tela=tela)


@st.cache_data(ttl=300, show_spinner=False, max_entries=6)
def png_do_estado(fim: datetime, minutos: int, uf: str, _flashes: pd.DataFrame, _fuso) -> bytes:
    # Os flashes são os do quadro (carregar_raios_do_quadro): o fim e os minutos já dizem quais são
    figura = figura_do_estado(_flashes, fim, minutos, uf, base_cartografica(uf), _fuso, tela=mapas.Tela())
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=DPI_MAPA, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


def desenho_do_estado(flashes: pd.DataFrame, agora: datetime, minutos: int, uf: str, fuso):
    base = base_cartografica(uf)
    return lambda: figura_do_estado(flashes, agora, minutos, uf, base, fuso)


def quando_do_quadro(inicio: datetime, fim: datetime, fuso, ao_vivo: bool) -> str:
    de, ate = inicio.astimezone(fuso), fim.astimezone(fuso)
    minutos = round((fim - inicio).total_seconds() / 60)
    return f"nos últimos {minutos} min (até {ate:%H:%M})" if ao_vivo else f"de {de:%d/%m %H:%M} às {ate:%H:%M}"


def raios_no_circulo(uf: str, recorte: config.Recorte, inicio: datetime, fim: datetime, navegavel: bool,
                     ao_vivo: bool, com_aneis: bool, com_municipios: bool, rodape: str, info: DeltaGenerator) -> None:
    # O mapa vai onde a função é chamada (a caixa do mapa); a frase dele e o menu de baixar, no painel à
    # direita (`info`)
    minutos = round((fim - inicio).total_seconds() / 60)
    nome = f"{raios.em_km(config.RAIO_DOS_RAIOS_KM)} de {config.NOME_DO_CENTRO_DOS_RAIOS}"
    try:
        if navegavel:
            caixa = carregar_raios_do_quadro(inicio, fim)
            dentro = raios.no_estado(caixa, contorno_do_estado(uf))
            pontos, celulas, no_resto = raios.agora_no_circulo(caixa, dentro, carregar_celulas_do_quadro(inicio, fim),
                                                               fim, minutos, recorte.fuso, ao_vivo)
        else:
            png = png_do_circulo(fim, minutos, uf, com_aneis, com_municipios, recorte.fuso)
    except fonte.ErroFonte as erro:
        st.error(f"Não foi possível ler os raios do círculo no banco ({erro}). A página tenta de novo a cada minuto.")
        return
    quando = quando_do_quadro(inicio, fim, recorte.fuso, ao_vivo)
    if navegavel:
        st.pydeck_chart(mapa_do_circulo(uf, camadas.quadradinhos(celulas, "celulas_do_circulo"),
                                        camadas.flashes_por_tempo(pontos), com_aneis, com_municipios),
                        key="mapa_raios_circulo", height="stretch")
        escala_no_mapa("escala_raios_circulo",
                       camadas.legenda(raios.rotulos_das_idades(minutos), raios.LEGENDA_DO_TEMPO, sobre_o_mapa=True))
        total = len(pontos) + int(celulas["flashes"].sum())
        texto = (f"{inteiro_br(total)} flashes a até {nome} {quando}. Os de {uf} vão um a um "
                 f"({inteiro_br(len(pontos))})"
                 + (f", e os {inteiro_br(no_resto)} mais velhos, que passam de {inteiro_br(raios.LIMITE_DE_PONTOS)}, em "
                    "quadradinhos, para o mapa não pesar no navegador" if no_resto else "")
                 + "; os de fora, em quadradinhos de 0,1° (~10 km) na cor do flash mais novo. **Passe o mouse** "
                   "num flash ou num quadradinho para ver a hora e quantos são. " + rodape)
    else:
        st.image(png, width="stretch")
        texto = f"Os flashes a até {nome} {quando}, um a um, na cor do tempo, como no PNG do boletim. " + rodape
    fim_local = fim.astimezone(recorte.fuso)
    arquivo = f"Mapa_raios_{config.RAIO_DOS_RAIOS_KM}km_{fim_local:%Y%m%d_%H%M}.png"
    with info:
        st.caption(texto)
        with menu_de_baixar("raios_circulo"):
            botao_do_boletim("raios_circulo", arquivo,
                             desenho_do_circulo(fim, minutos, uf, recorte.fuso, com_aneis, com_municipios))


def grafico_dos_raios(barras: pd.DataFrame, uf: str) -> alt.Chart:
    return grafico(barras).mark_bar(color="#ff9900").encode(
        x=alt.X("inicio:T", title=None, axis=alt.Axis(format="%H:%M", labelFontSize=FONTE_DOS_EIXOS, grid=True,
                                                      gridOpacity=0.25)),
        y=alt.Y("flashes:Q", title=f"Flashes em {uf} a cada {raios.MINUTOS_POR_BARRA} min",
                axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS, grid=True, gridOpacity=0.25)),
        tooltip=[alt.Tooltip("inicio:T", title="A partir de", format="%d/%m %H:%M"),
                 alt.Tooltip("flashes:Q", title="Flashes", format=",d")],
    ).properties(height=220)


@st.fragment(run_every=ATUALIZACAO_DOS_RAIOS)
def cartoes_do_agora(uf: str, recorte: config.Recorte) -> None:
    # As contagens de agora, de dentro do estado, nos cartões do painel, e o aviso do GLM parado: fora da
    # linha do tempo
    try:
        flashes, ultimo, agora = carregar_raios_recentes(datetime.now(config.FUSO_UTC).strftime("%Y%m%d%H%M"))
    except fonte.ErroFonte as erro:
        st.error(f"Não foi possível ler os raios no banco ({erro}). A página tenta de novo a cada minuto.")
        return
    dentro = raios.no_estado(flashes, contorno_do_estado(uf))
    idade = raios.idade_em_minutos(flashes["hora_utc"], agora)
    if ultimo is None or agora - ultimo > ATRASO_ACEITO_DOS_RAIOS:
        desde = (f"desde {ultimo.tz_convert(recorte.fuso):%d/%m %H:%M}" if ultimo is not None
                 else f"há mais de {raios.HORAS_DO_GRAFICO} h")
        st.warning(f"O GLM não chega ao banco {desde}: o script que grava os raios pode estar parado. O mapa mostra "
                   "o que chegou até lá.")
    contagens = [(f"Flashes em {uf}", inteiro_br(int((dentro & (idade < minutos)).sum())), quando)
                 for minutos, quando in ((5, "nos últimos 5 min"), (15, "nos últimos 15 min"), (60, "na última hora"))]
    dados_ate = f"{ultimo.tz_convert(recorte.fuso):%H:%M:%S}" if ultimo is not None else "—"
    st.html(numeros_do_painel([*contagens, ("Dados até", dados_ate, "o arquivo mais novo do GLM")], f"Agora em {uf}"))


def raios_agora(uf: str, recorte: config.Recorte, filtros: DeltaGenerator, lado: DeltaGenerator,
                painel: DeltaGenerator, lugar_do_cartao: DeltaGenerator) -> None:
    # O Agora (pedido de 04/12/2026): as 24 h até o último arquivo do GLM numa linha do tempo de 5, 15,
    # 30 ou 60 min por quadro, que acompanha o tempo real quando está no fim, com o play no mapa
    # navegável (no boletim, a linha do tempo é só de arrastar). Desde 17/12/2026, com o mapa à esquerda
    # e o painel à direita (mapa_e_painel): em cima do mapa, o alcance, o mapa, as opções e a linha do
    # tempo; no painel, o cartão do quadro, as contagens de agora, a frase do quadro com o menu de baixar
    # e o gráfico
    alcance = filtros.segmented_control("Alcance", ALCANCES_DO_AGORA, default=ALCANCES_DO_AGORA[0],
                                        key="alcance_raios_agora", width="content",
                                        help=f"Até {raios.em_km(config.RAIO_DOS_RAIOS_KM)} de "
                                             f"{config.NOME_DO_CENTRO_DOS_RAIOS}, para ver o que vem do sul, ou só {uf} "
                                             "e ~1° em volta, com os flashes um a um.") or ALCANCES_DO_AGORA[0]
    vista = filtros.segmented_control("Mapa", VISTAS_DO_AGORA, default=VISTAS_DO_AGORA[0], key="vista_raios_agora",
                                      width="content") or VISTAS_DO_AGORA[0]
    com_aneis = com_municipios = False
    if alcance == ALCANCES_DO_AGORA[0]:
        distancias = ", ".join(raios.em_km(km) for km in config.ANEIS_DOS_RAIOS_KM)
        com_aneis = filtros.checkbox("Anéis de distância", value=True, key="aneis_raios_agora",
                                     help=f"Os círculos de {distancias} em volta de {config.NOME_DO_CENTRO_DOS_RAIOS}, "
                                          "no mapa navegável e no PNG do boletim.")
        com_municipios = filtros.checkbox(f"Municípios de {uf}", value=True, key="municipios_raios_agora",
                                          help=f"As divisas dos municípios de {uf}, no mapa navegável e no PNG do "
                                               "boletim.")
    navegavel = vista == VISTAS_DO_AGORA[0]
    if not navegavel:
        st.session_state[PLAY_DO_AGORA.tocando] = False
    passo = st.session_state.get(PLAY_DO_AGORA.passo) or PLAY_DO_AGORA.padrao
    if passo not in PLAY_DO_AGORA.passos:
        passo = PLAY_DO_AGORA.padrao
    ritmo = st.session_state.get(PLAY_DO_AGORA.ritmo) or "Normal"
    tocando = bool(st.session_state.get(PLAY_DO_AGORA.tocando))
    with painel:
        cartoes_do_agora(uf, recorte)
    lugar_do_quadro = painel.container()
    with painel:
        grafico_do_agora(uf, recorte)
    quadro = st.fragment(quadro_do_agora,
                         run_every=PLAY_DO_AGORA.ritmos[passo][ritmo] if tocando else ATUALIZACAO_DOS_RAIOS)
    # O boletim fica fora da tela cheia dos Raios: a do PNG traria a linha do tempo junto
    with lado.container(key="tela_cheia_raios_agora" if navegavel else None):
        quadro(uf, recorte, alcance, navegavel, passo, tocando, ritmo, com_aneis, com_municipios, lugar_do_cartao,
               lugar_do_quadro)


def quadro_do_agora(uf: str, recorte: config.Recorte, alcance: str, navegavel: bool, passo: str, tocando: bool,
                    ritmo: str, com_aneis: bool, com_municipios: bool, lugar_do_cartao: DeltaGenerator,
                    lugar_do_quadro: DeltaGenerator) -> None:
    # A linha do tempo e o mapa, à esquerda; o cartão e a frase do quadro, no painel à direita, fora deste
    # fragmento. O Streamlit 1.64 deixa um fragmento escrever num bloco de fora dele se o fez na execução
    # inteira da página (senão, dá erro quando ele se refaz sozinho): os dois lugares são tomados logo no
    # começo, antes de qualquer saída
    cartao, info = lugar_do_cartao.container(), lugar_do_quadro.container()
    try:
        ultimo = carregar_ultimo_do_glm(datetime.now(config.FUSO_UTC).strftime("%Y%m%d%H%M"))
    except fonte.ErroFonte as erro:
        st.error(f"Não foi possível ler os raios no banco ({erro}). A página tenta de novo a cada minuto.")
        return
    if ultimo is None:
        cartao.html(cartao_do_painel(SOBRE_DO_CARTAO_DOS_RAIOS, "Raios", "Agora · sem arquivos do GLM", False))
        info.info(f"Nenhum arquivo do GLM chegou ao banco nas últimas {raios.HORAS_DO_AGORA} h: o coletor do GLM "
                  "(`python coletar.py glm`, de minuto em minuto) pode estar parado.")
        return
    minutos = PLAY_DO_AGORA.passos[passo]
    paradas = [quadro.tz_convert(recorte.fuso) for quadro in raios.quadros_do_agora(raios.fim_do_agora(ultimo), minutos)]
    with st.container(key="linha_do_tempo_raios_agora"):
        escolhida = linha_do_tempo_com_play(paradas, passo, tocando, ritmo, PLAY_DO_AGORA, com_play=navegavel)
    fim = escolhida.tz_convert("UTC").to_pydatetime()
    inicio = fim - timedelta(minutes=minutos)
    ao_vivo = escolhida == paradas[-1]
    rodape = (f"A linha do tempo vai {raios.HORAS_DO_AGORA} h para trás e, no fim, acompanha o tempo real (atualiza "
              f"sozinha a cada minuto); o ▶ toca de {passo} em {passo}, em looping, até você pausar." if navegavel else
              f"Arraste a linha do tempo para ver as {raios.HORAS_DO_AGORA} h; no fim, ela acompanha o tempo real "
              "(atualiza sozinha a cada minuto).")
    onde = (f"até {raios.em_km(config.RAIO_DOS_RAIOS_KM)} de {config.NOME_DO_CENTRO_DOS_RAIOS}"
            if alcance == ALCANCES_DO_AGORA[0] else f"{uf} e ~1° em volta")
    cartao.html(cartao_do_painel(SOBRE_DO_CARTAO_DOS_RAIOS, "Raios",
                                 "Agora · ao vivo, atualiza sozinho a cada minuto" if ao_vivo
                                 else "Agora · quadro da linha do tempo", ao_vivo,
                                 f"Flashes {quando_do_quadro(inicio, fim, recorte.fuso, ao_vivo)}, {onde}"))
    with st.container(key="caixa_do_mapa_raios_agora"):
        if alcance == ALCANCES_DO_AGORA[0]:
            raios_no_circulo(uf, recorte, inicio, fim, navegavel, ao_vivo, com_aneis, com_municipios, rodape, info)
        else:
            raios_no_estado(uf, recorte, inicio, fim, navegavel, ao_vivo, rodape, info)


@st.fragment(run_every=ATUALIZACAO_DOS_RAIOS)
def grafico_do_agora(uf: str, recorte: config.Recorte) -> None:
    agora = datetime.now(config.FUSO_UTC)
    minuto = agora.strftime("%Y%m%d%H%M")
    try:
        ultimo = carregar_ultimo_do_glm(minuto)
        if ultimo is None:
            return
        fim = raios.fim_do_agora(ultimo)
        # As horas que ainda podem receber arquivos mudam de versão a cada minuto; as outras ficam
        momentos = [carregar_momentos_da_hora(hora.to_pydatetime(), uf,
                                              minuto if hora > agora - timedelta(minutes=70) else "")
                    for hora in raios.horas_do_grafico(fim)]
    except fonte.ErroFonte as erro:
        st.error(f"Não foi possível ler os raios no banco ({erro}). A página tenta de novo a cada minuto.")
        return
    flashes = pd.DataFrame({"hora_utc": pd.to_datetime(pd.concat(momentos, ignore_index=True), utc=True)})
    barras = raios.por_barra(flashes, fim - pd.Timedelta(seconds=1), recorte.fuso, horas=raios.HORAS_DO_AGORA)
    st.altair_chart(grafico_dos_raios(barras, uf), width="stretch")
    st.caption(f"Os flashes dentro de {uf} a cada {raios.MINUTOS_POR_BARRA} min, nas {raios.HORAS_DO_AGORA} h da linha "
               "do tempo: mostra se a atividade cresce ou enfraquece. A última barra está em andamento.")


def raios_no_estado(uf: str, recorte: config.Recorte, inicio: datetime, fim: datetime, navegavel: bool,
                    ao_vivo: bool, rodape: str, info: DeltaGenerator) -> None:
    minutos = round((fim - inicio).total_seconds() / 60)
    try:
        flashes = carregar_raios_do_quadro(inicio, fim)
    except fonte.ErroFonte as erro:
        st.error(f"Não foi possível ler os raios no banco ({erro}). A página tenta de novo a cada minuto.")
        return
    quando = quando_do_quadro(inicio, fim, recorte.fuso, ao_vivo)
    fim_local = fim.astimezone(recorte.fuso)
    arquivo = f"Mapa_raios_{uf}_{fim_local:%Y%m%d_%H%M}.png"
    if navegavel:
        texto = mapa_navegavel_do_estado(uf, recorte, flashes, fim, minutos, ao_vivo, quando, rodape)
    else:
        st.image(png_do_estado(fim, minutos, uf, flashes, recorte.fuso), width="stretch")
        texto = f"Os flashes {quando} em {uf} e em volta, um a um, na cor do tempo, como no PNG do boletim. " + rodape
    with info:
        st.caption(texto)
        with menu_de_baixar("raios_estado"):
            botao_do_boletim("raios_estado", arquivo, desenho_do_estado(flashes, fim, minutos, uf, recorte.fuso))


def mapa_navegavel_do_estado(uf: str, recorte: config.Recorte, flashes: pd.DataFrame, fim: datetime, minutos: int,
                             ao_vivo: bool, quando: str, rodape: str) -> str:
    # Os flashes um a um, como no mapa de camadas (pedido de 30/11/2026), até raios.LIMITE_DE_PONTOS;
    # acima disso, os mais velhos vão em quadradinhos, por baixo. Devolve a frase do mapa, para o painel
    pontos, resto = raios.um_a_um_e_o_resto(flashes, fim, minutos, recorte.fuso, ao_vivo)
    pecas = camadas.flashes_por_tempo(pontos)
    if not resto.empty:
        celulas = raios.celulas_da_janela(raios.em_celulas(resto, fim), fim, minutos, recorte.fuso, ao_vivo)
        pecas = [camadas.quadradinhos(celulas, "celulas_do_estado"), *pecas]
    st.pydeck_chart(mapa_dos_raios(uf, pecas, por_cima=True), key="mapa_raios_agora", height="stretch")
    escala_no_mapa("escala_raios_agora",
                   camadas.legenda(raios.rotulos_das_idades(minutos), raios.LEGENDA_DO_TEMPO, sobre_o_mapa=True))
    return (f"{inteiro_br(len(pontos) + len(resto))} flashes {quando} no mapa, de {uf} e de até ~1° em volta, um a "
            "um, com a cor do tempo: o mais novo por cima"
            + (f". Com mais de {inteiro_br(raios.LIMITE_DE_PONTOS)}, os {inteiro_br(len(resto))} mais velhos vão em "
               "quadradinhos de 0,1° (~10 km), para o mapa não pesar no navegador" if not resto.empty else "")
            + f". **Passe o mouse** num flash para ver a hora. As contagens de agora, nos cartões, são só de dentro "
              f"de {uf}. " + rodape)


def espec_da_densidade(quando: str, uf: str, rodape: str) -> mapas.EspecMapa:
    return mapas.EspecMapa(tabela="", coluna="densidade", titulo=f"Densidade de raios em {uf}", subtitulo=quando,
                           arquivo="", cmap="", unidade=raios.UNIDADE_DENSIDADE, ranking="", credito=raios.CREDITO,
                           rodape=rodape)


@st.cache_data(show_spinner=False, max_entries=10)
def mapa_de_densidade(por_celula: pd.DataFrame, quando: str, uf: str) -> bytes:
    lon, lat, valores = raios.matriz(raios.densidade(por_celula))
    figura = mapas.mapa_de_celulas(lon, lat, valores, espec_da_densidade(quando, uf, ""), base_cartografica(uf),
                                   raios.NIVEIS_DENSIDADE, raios.CORES_DENSIDADE,
                                   tela=mapas.Tela(barra_de_cores=True))
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=DPI_MAPA, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


def desenho_da_densidade(por_celula: pd.DataFrame, quando: str, uf: str, rodape: str):
    lon, lat, valores = raios.matriz(raios.densidade(por_celula))
    base = base_cartografica(uf)
    return lambda: mapas.mapa_de_celulas(lon, lat, valores, espec_da_densidade(quando, uf, rodape), base,
                                         raios.NIVEIS_DENSIDADE, raios.CORES_DENSIDADE)


def geotiff_dos_raios(por_celula: pd.DataFrame, uf: str, quando: str):
    def gravar() -> bytes:
        grade = grade_do_geotiff(uf)
        campo = raios.nos_pixels(por_celula, grade.lon, grade.lat)
        return geotiff.gravar(campo, grade, f"Densidade de raios ({raios.UNIDADE_DENSIDADE})", raios.UNIDADE_DENSIDADE,
                              {"TITULO": "Densidade de raios", "QUANDO": quando, "FONTE": raios.CREDITO,
                               "METODO": METODO_DOS_RAIOS})
    return gravar


@st.cache_data(show_spinner=False, max_entries=ESTADOS_NA_MEMORIA)
def municipios_dos_raios(uf: str) -> gpd.GeoDataFrame:
    # Os municípios do estado com a área e o lugar do número. cache_data, como contorno_do_estado:
    # cada chamada recebe a sua cópia, e a contagem prepara as geometrias nelas mesmas
    municipios = base_cartografica(uf).municipios
    geometrias = municipios.geometry.to_numpy()
    lon, lat = raios.pontos_dos_rotulos(geometrias)
    return gpd.GeoDataFrame({"Município": municipios[interativo.COLUNA_DO_MUNICIPIO].to_numpy(),
                             "Área (km²)": raios.areas_km2(geometrias), "lon_rotulo": lon, "lat_rotulo": lat},
                            geometry=geometrias, crs=municipios.crs)


@st.cache_data(ttl=300, show_spinner=False, max_entries=20)
def carregar_raios_por_municipio(inicio: datetime, fim: datetime, uf: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    # Os pontos do período (~2 milhões em 30 dias de novembro, ~1,5 s) e a conta de quantos caíram
    # em cada município (~1,5 s): ficam só a tabela dos municípios e os flashes de cada um por hora,
    # para o município clicado
    flashes = fonte.pontos_do_periodo(inicio, fim)
    municipios = municipios_dos_raios(uf)
    indice = raios.municipio_de_cada_flash(flashes["longitude"], flashes["latitude"], municipios.geometry.to_numpy())
    return (raios.tabela_por_municipio(indice, municipios["Município"], municipios["Área (km²)"]),
            raios.horas_por_municipio(indice, flashes["hora_utc"], municipios["Município"]))


def municipios_com_os_raios(uf: str, tabela: pd.DataFrame) -> gpd.GeoDataFrame:
    # Os contornos com a contagem, a cor da classe e o número escrito, para o PNG
    municipios = municipios_dos_raios(uf).drop(columns="Área (km²)").merge(tabela, on="Município")
    return municipios.assign(cor=raios.cor_do_municipio(municipios["Flashes"]),
                             rotulo=municipios["Flashes"].map(raios.inteiro))


def espec_dos_municipios(quando: str, uf: str, rodape: str) -> mapas.EspecMapa:
    return mapas.EspecMapa(tabela="", coluna="Flashes", titulo=f"Raios por município em {uf}", subtitulo=quando,
                           arquivo="", cmap="", unidade=raios.UNIDADE_MUNICIPIO, ranking="", credito=raios.CREDITO,
                           rodape=rodape)


@st.cache_data(show_spinner=False, max_entries=10)
def mapa_de_municipios(tabela: pd.DataFrame, quando: str, uf: str) -> bytes:
    figura = mapas.mapa_de_municipios(municipios_com_os_raios(uf, tabela), espec_dos_municipios(quando, uf, ""),
                                      base_cartografica(uf), raios.legenda_dos_municipios(tabela["Flashes"]),
                                      tela=TELA_DOS_MUNICIPIOS)
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=DPI_MAPA, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


def desenho_dos_municipios(tabela: pd.DataFrame, quando: str, uf: str, rodape: str):
    municipios = municipios_com_os_raios(uf, tabela)
    base = base_cartografica(uf)
    return lambda: mapas.mapa_de_municipios(municipios, espec_dos_municipios(quando, uf, rodape), base,
                                            raios.legenda_dos_municipios(tabela["Flashes"]),
                                            raios.ranking_do_boletim(tabela))


def mapa_navegavel_dos_municipios(uf: str, tabela: pd.DataFrame) -> pdk.Deck:
    # Cada município pintado na cor da classe, com o número em cima e o balão; o contorno do estado
    # por cima. Os contornos dos municípios vão uma vez só: são eles que levam a cor
    juntos = municipios_dos_raios(uf).merge(raios.municipios_no_mapa(tabela), on="Município")
    pintados = gpd.GeoDataFrame(juntos[["cor", "titulo", "detalhe"]],
                                geometry=interativo.leve(juntos.geometry)).__geo_interface__
    camada = pdk.Layer("GeoJsonLayer", data=pintados, id="municipios_dos_raios", filled=True, stroked=True,
                       get_fill_color="properties.cor", get_line_color=camadas.COR_DOS_MUNICIPIOS,
                       line_width_min_pixels=0.6, pickable=True)
    numeros = camadas.rotulos(pd.DataFrame(juntos[["lon_rotulo", "lat_rotulo", "rotulo"]]), "rotulo",
                              ["lon_rotulo", "lat_rotulo"], [0, 0], get_size=11)
    estado, _ = contornos_interativos(uf)
    visao = pdk.ViewState(**visao_inicial(config.recorte_de(uf)))
    return camadas.deck([camada, *camadas.contorno_do_estado(estado), numeros], visao,
                        st.session_state.get("fundo_interativo", True))


def barras_dos_municipios(tabela: pd.DataFrame, quantos: int) -> alt.Chart:
    # O ranking deitado, como o do acumulado da chuva: os que tiveram mais flashes, só os que tiveram
    # algum. Os números em texto, com o ponto do milhar
    dados = tabela[tabela["Flashes"] > 0].head(quantos)
    dados = pd.DataFrame({"nome": dados["Município"], "flashes": dados["Flashes"],
                          "texto": dados["Flashes"].map(raios.inteiro), "posicao": dados["Posição"],
                          "por_km2": dados["Flashes/km²"].map(lambda valor: f"{valor:.2f}".replace(".", ","))})
    base = grafico(dados)
    eixo = alt.Y("nome:N", sort=list(dados["nome"]), title=None,
                 axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS, labelOverlap=False, labelLimit=340))
    barras = base.mark_bar(color=raios.CORES_DENSIDADE[5], size=20).encode(
        x=alt.X("flashes:Q", title=raios.UNIDADE_MUNICIPIO,
                axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS, titleFontSize=13,
                              tickCount=8, format=",d", labelExpr="replace(datum.label, regexp(',', 'g'), '.')")),
        y=eixo,
        tooltip=[alt.Tooltip("nome:N", title="Município"), alt.Tooltip("posicao:Q", title="Posição"),
                 alt.Tooltip("texto:N", title="Flashes"), alt.Tooltip("por_km2:N", title="Flashes/km²")])
    numeros = base.mark_text(align="left", dx=6, color="#d0d0d0", fontSize=FONTE_DOS_ROTULOS).encode(
        x=alt.X("flashes:Q"), y=eixo, text=alt.Text("texto:N"))
    return (barras + numeros).properties(height=34 * len(dados) + 60)


def municipio_clicado_nos_raios(evento, tabela: pd.DataFrame) -> str | None:
    # O município marcado no mapa. O Streamlit guarda a marca de uma execução para a outra pela posição
    # do município nos dados, e eles vão sempre na ordem dos contornos (mapa_navegavel_dos_municipios):
    # trocar o período mantém o mesmo município. O clique fora dele desmarca
    objetos = (evento.selection.get("objects", {}) if evento is not None else {}).get("municipios_dos_raios") or []
    if not objetos:
        return None
    nome = (objetos[0].get("properties") or objetos[0]).get("titulo")
    return nome if nome in set(tabela["Município"]) else None


# As barras das horas do município clicado: as horas de pico do período num tom mais escuro, com a
# posição em cima; um vão de 3 minutos de cada lado separa as barras
COR_DAS_HORAS = raios.CORES_DENSIDADE[3]
COR_DOS_PICOS = raios.CORES_DENSIDADE[7]
VAO_DAS_BARRAS = pd.Timedelta(minutes=3)


def _data_do_eixo(momento) -> alt.DateTime:
    momento = pd.Timestamp(momento)
    return alt.DateTime(year=momento.year, month=momento.month, date=momento.day, hours=momento.hour)


def grafico_das_horas_do_municipio(horas: pd.DataFrame, pico: pd.DataFrame, de, ate) -> alt.LayerChart:
    # O histograma das horas de `de` a `ate` (o começo da primeira e o da última), escolhidas na barra
    mostradas = horas[(horas["inicio"] >= pd.Timestamp(de)) & (horas["inicio"] <= pd.Timestamp(ate))]
    posicao = dict(zip(pico["inicio"], pico["Posição"]))
    dados = pd.DataFrame({
        "inicio": mostradas["inicio"] + VAO_DAS_BARRAS, "fim": mostradas["fim"] - VAO_DAS_BARRAS,
        "meio": mostradas["inicio"] + pd.Timedelta(minutes=30), "Flashes": mostradas["Flashes"],
        "hora": [raios.nome_da_hora(comeco, final) for comeco, final in zip(mostradas["inicio"], mostradas["fim"])],
        "texto": mostradas["Flashes"].map(raios.inteiro),
        "pico": [f"{posicao[comeco]}º" if comeco in posicao else "" for comeco in mostradas["inicio"]]})
    base = grafico(dados)
    eixo = alt.X("inicio:T", title=None,
                 scale=alt.Scale(domain=[_data_do_eixo(de), _data_do_eixo(pd.Timestamp(ate) + pd.Timedelta(hours=1))]),
                 axis=alt.Axis(grid=True, gridOpacity=0.25, labelAngle=0, labelFontSize=FONTE_DOS_EIXOS,
                               labelExpr="[timeFormat(datum.value, '%H:%M'), timeFormat(datum.value, '%d/%m')]"))
    # Com o x em intervalo (x e x2), o Vega-Lite faria uma barra deitada na altura do y: o y2 no zero a põe
    # em pé
    barras = base.mark_bar().encode(
        x=eixo, x2="fim:T", y2=alt.datum(0),
        y=alt.Y("Flashes:Q", title="Flashes por hora",
                axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS, titleFontSize=13,
                              format=",d", labelExpr="replace(datum.label, regexp(',', 'g'), '.')")),
        color=alt.condition("datum.pico != ''", alt.value(COR_DOS_PICOS), alt.value(COR_DAS_HORAS)),
        tooltip=[alt.Tooltip("hora:N", title="Hora"), alt.Tooltip("texto:N", title="Flashes"),
                 alt.Tooltip("pico:N", title="Pico do período")])
    posicoes = base.transform_filter("datum.pico != ''").mark_text(dy=-8, color="#d0d0d0",
                                                                    fontSize=FONTE_DOS_ROTULOS).encode(
        x=alt.X("meio:T"), y=alt.Y("Flashes:Q"), text=alt.Text("pico:N"))
    return alt.layer(barras, posicoes).properties(height=260)


@st.fragment
def horas_do_municipio_nos_raios(municipio: str, linha: pd.Series, quantos: int, horas: pd.DataFrame,
                                 quando: str) -> None:
    # O município clicado (pedido de 18/12/2026): os números dele, os flashes hora a hora com uma barra de
    # duas alças que escolhe as horas do gráfico (como o "Horas de Gráfico" da REDEMET) e as horas de pico
    # do período inteiro. Num fragmento: mexer na barra refaz só este trecho, e não o mapa
    st.subheader(municipio)
    st.html(numeros_do_painel([
        ("Flashes", inteiro_br(int(linha["Flashes"])), "no período, contados um a um"),
        ("Posição", f"{int(linha['Posição'])}º de {quantos}", "no ranking dos municípios"),
        ("Flashes/km²", f"{linha['Flashes/km²']:.2f}".replace(".", ","), "os flashes pela área do município")],
        "No período"))
    if not int(horas["Flashes"].sum()):
        st.caption(f"Nenhum flash em {municipio} em {quando}.")
        return
    pico = raios.picos(horas)
    de, ate = horas["inicio"].iloc[0].to_pydatetime(), horas["inicio"].iloc[-1].to_pydatetime()
    if ate > de:
        de, ate = st.slider("Horas do gráfico", min_value=de, max_value=ate, value=(de, ate), step=timedelta(hours=1),
                            format="DD/MM HH:mm", key=f"horas_raios_{municipio}_{de:%Y%m%d%H}_{ate:%Y%m%d%H}",
                            help="Arraste as duas alças para escolher a primeira e a última hora do gráfico. As horas "
                                 "de pico, embaixo, são sempre as do período inteiro.")
    st.altair_chart(grafico_das_horas_do_municipio(horas, pico, de, ate), width="stretch")
    st.caption(f"Os flashes de {municipio} em cada hora, no horário de {config.UF}. As {len(pico)} horas com mais "
               f"flashes no período, num tom mais escuro, levam a posição em cima.")
    st.html(f'<div class="num-painel-titulo">As {len(pico)} horas de pico no período</div>')
    st.dataframe(pd.DataFrame({"Posição": pico["Posição"].map(lambda posicao: f"{posicao}º"),
                               "Hora": [raios.nome_da_hora(comeco, final, com_ano=True)
                                        for comeco, final in zip(pico["inicio"], pico["fim"])],
                               "Flashes": pico["Flashes"],
                               "Do período": pico["parte"].map(lambda parte: f"{100 * parte:.1f}%".replace(".", ","))}),
                 width="stretch", hide_index=True,
                 column_config={"Flashes": st.column_config.NumberColumn(format="localized")})


def raios_por_municipio(uf: str, inicio: datetime, fim: datetime, quando: str, sem_pontos: list[date],
                        navegavel: bool, lado: DeltaGenerator, painel: DeltaGenerator) -> None:
    # A quantidade de flashes por município no período (pedido de 10/12/2026): o mapa com o número em
    # cima de cada um, no navegável ou no PNG do boletim, à esquerda; o ranking, no painel à direita
    try:
        with lado, st.spinner("Contando os flashes de cada município"):
            tabela, por_hora = carregar_raios_por_municipio(inicio, fim, uf)
    except fonte.ErroFonte as erro:
        painel.error(f"Não foi possível ler os pontos dos raios no banco ({erro}).")
        return
    total = int(tabela["Flashes"].sum())
    rodape = f"{inteiro_br(total)} flashes nos {len(tabela)} municípios, contados um a um"
    if sem_pontos:
        painel.info(f"A conta por município sai dos flashes um a um, e os de {_dias_br(sem_pontos)} não estão no "
                    "banco: esses dias ficam de fora. Buscados de novo na NOAA (o botão logo acima), eles entram.")
    clicado = None
    if navegavel:
        # A tela cheia só com o mapa: o ranking, que também tem a dele, fica fora do bloco
        with lado.container(key="tela_cheia_raios_municipios"), st.container(key="caixa_do_mapa_raios_municipios"):
            evento = st.pydeck_chart(mapa_navegavel_dos_municipios(uf, tabela), key="mapa_raios_municipios",
                                     height="stretch", on_select="rerun", selection_mode="single-object")
            escala_no_mapa("escala_raios_municipios",
                           camadas.legenda(raios.legenda_dos_municipios(tabela["Flashes"]), raios.UNIDADE_MUNICIPIO,
                                           sobre_o_mapa=True))
        clicado = municipio_clicado_nos_raios(evento, tabela)
        texto = (f"{quando}: quantos flashes caíram em cada município de {uf}, contados um a um ({inteiro_br(total)} "
                 "ao todo). **Passe o mouse** num município para ver a posição dele no ranking e os flashes por km², "
                 "e **clique** para ver os flashes dele hora a hora.")
    else:
        with lado.container(key="caixa_do_mapa_raios_municipios"):
            st.image(mapa_de_municipios(tabela, quando, uf), width="stretch")
        texto = (f"{quando}: quantos flashes caíram em cada município de {uf}, contados um a um ({inteiro_br(total)} "
                 "ao todo), como no PNG do boletim.")
    recorte = config.recorte_de(uf)
    inicio_local, fim_local = (momento.astimezone(recorte.fuso) for momento in (inicio, fim))
    nome = f"raios_por_municipio_{uf}_{inicio_local:%Y%m%d_%H}h_a_{fim_local:%Y%m%d_%H}h"
    with painel:
        st.caption(texto)
        with menu_de_baixar("raios_municipios"):
            botao_do_boletim("raios_municipios", f"Mapa_{nome}.png", desenho_dos_municipios(tabela, quando, uf, rodape))
        if clicado is not None:
            linha = tabela.loc[tabela["Município"] == clicado].iloc[0]
            horas_do_municipio_nos_raios(clicado, linha, len(tabela),
                                         raios.horas_do_municipio(por_hora, clicado, inicio, fim, recorte.fuso), quando)
        else:
            st.html(dica_do_painel("Clique num município do mapa para ver os flashes dele hora a hora e as horas de "
                                   "pico." if navegavel else
                                   "No mapa Densidade (o navegável), um clique no município mostra aqui os flashes "
                                   "dele hora a hora e as horas de pico."))
        st.subheader("Ranking dos municípios")
        if total:
            st.altair_chart(barras_dos_municipios(tabela, raios.MUNICIPIOS_NO_GRAFICO), width="stretch")
            maior = tabela.loc[tabela["Área (km²)"].idxmax()]
            parte = f"{maior['Área (km²)'] / tabela['Área (km²)'].sum():.0%}"
            st.caption(f"Os {min(raios.MUNICIPIOS_NO_GRAFICO, int((tabela['Flashes'] > 0).sum()))} municípios com mais "
                       f"flashes em {quando}. O tamanho conta: {maior['Município']}, o maior município, tem {parte} da "
                       f"área de {uf}. Os flashes por km² de cada um estão na tabela.")
        else:
            st.caption(f"Nenhum flash contado um a um em {uf} em {quando}." if sem_pontos else
                       f"Nenhum flash em {uf} em {quando}.")
        with st.expander(f"Ver e baixar os {len(tabela)} municípios"):
            st.dataframe(coleta.arredondado(tabela), width="stretch", height=400, hide_index=True,
                         column_config={coluna: st.column_config.NumberColumn(format="localized")
                                        for coluna in ("Flashes", "Área (km²)", "Flashes/km²")})
            st.download_button("Baixar CSV", coleta.csv(tabela), file_name=f"{nome}.csv", mime="text/csv",
                               key="csv_raios_municipios")


@st.cache_data(ttl=300, show_spinner=False, max_entries=24)
def carregar_pontos_dos_raios(hora: datetime) -> pd.DataFrame:
    return fonte.pontos_de_raios(hora)


def periodo_dos_raios(uf: str, recorte: config.Recorte, filtros: DeltaGenerator,
                      painel: DeltaGenerator) -> tuple[date, date] | None:
    # O período fica dentro do Período (pedido de 04/12/2026), e não na barra lateral: os dias de MS,
    # desde que o GOES-19 tem GLM no bucket da NOAA
    hoje = datetime.now(recorte.fuso).date()
    intervalo = filtros.date_input("Período", min_value=config.PRIMEIRO_DIA_DO_GLM, max_value=hoje, format="DD/MM/YYYY",
                                   value=st.session_state.get("periodo_raios_guardado", (hoje - timedelta(days=1), hoje)),
                                   width=205,
                                   help=f"Os dias de {uf}, de 00:00 a 24:00 (até a última hora contada). O dia que "
                                        "falta no banco pode ser buscado na NOAA, no painel à direita.")
    if len(intervalo) != 2:
        painel.info("Escolha a data inicial e a final.")
        return None
    st.session_state["periodo_raios_guardado"] = intervalo
    return intervalo


def periodo_de_raios(uf: str, recorte: config.Recorte, filtros: DeltaGenerator, lado: DeltaGenerator,
                     painel: DeltaGenerator, lugar_do_cartao: DeltaGenerator) -> None:
    # Desde 17/12/2026, com o mapa à esquerda e o painel à direita (mapa_e_painel): em cima do mapa, o
    # período, o mapa e o que mostrar; no painel, o cartão, os avisos das horas que faltam, a busca na
    # NOAA, os números do período, a frase do mapa com o menu de baixar e, por município, o ranking
    try:
        primeira, ultima = carregar_alcance_dos_raios()
    except fonte.ErroFonte as erro:
        painel.error(f"Não foi possível ler a contagem dos raios no banco ({erro}).")
        return
    if ultima is None:
        painel.info("A contagem dos raios ainda não começou no banco. Ela vem do coletor (`python coletar.py raios`), "
                    "que roda de 10 em 10 minutos.")
        return
    intervalo = periodo_dos_raios(uf, recorte, filtros, painel)
    if intervalo is None:
        return
    inicio, fim = janela_do_periodo(intervalo, recorte)
    fim = min(fim, ultima.to_pydatetime())     # as horas que ainda não passaram não faltam
    if fim <= inicio:
        painel.info("Ainda não há hora contada nesse período.")
        return
    try:
        por_celula, cobertura = carregar_raios_do_periodo(inicio, fim)
    except fonte.ErroFonte as erro:
        painel.error(f"Não foi possível ler a contagem dos raios no banco ({erro}).")
        return
    inicio_local, fim_local = inicio.astimezone(recorte.fuso), fim.astimezone(recorte.fuso)
    quando = f"{inicio_local:%d/%m/%Y %H:%M} a {fim_local:%d/%m/%Y %H:%M}"
    mapa = filtros.segmented_control("Mapa", MAPAS_DO_PERIODO, default=MAPAS_DO_PERIODO[0], key="mapa_raios_periodo",
                                     width="content",
                                     help="Os pontos: os flashes de dentro do estado, um a um, hora a hora. A densidade "
                                          "e o boletim: os flashes do período inteiro por km², em células de 0,1°, ou "
                                          "quantos caíram em cada município, no mapa navegável ou no PNG do "
                                          "boletim.") or MAPAS_DO_PERIODO[0]
    medida = None
    if mapa != MAPAS_DO_PERIODO[0]:
        st.session_state[TOCANDO_OS_RAIOS] = False
        medida = filtros.segmented_control("Mostrar", MEDIDAS_DO_PERIODO, default=MEDIDAS_DO_PERIODO[0],
                                           key="medida_raios_periodo", width="content",
                                           help="A densidade: os flashes por km² em células de 0,1°. A quantidade por "
                                                "município: quantos flashes caíram em cada um, contados um a um, com o "
                                                "ranking no painel.") or MEDIDAS_DO_PERIODO[0]
    o_que = ("os flashes de dentro do estado, hora a hora" if mapa == MAPAS_DO_PERIODO[0]
             else "os flashes por município" if medida == MEDIDAS_DO_PERIODO[1] else "a densidade por km²")
    lugar_do_cartao.html(cartao_do_painel(SOBRE_DO_CARTAO_DOS_RAIOS, "Raios", f"Período · {o_que}", False, quando))
    faltam = raios.horas_que_faltam(cobertura, inicio, fim, chegando=fim >= ultima.to_pydatetime())
    agora = datetime.now(config.FUSO_UTC)
    sem_pontos = raios.dias_sem_pontos(cobertura, inicio, fim, recorte.fuso, agora)
    with painel:
        if faltam["ausentes"]:
            de, ate = (primeira - pd.Timedelta(hours=1)).tz_convert(recorte.fuso), ultima.tz_convert(recorte.fuso)
            st.warning(f"{faltam['ausentes']} das {faltam['esperadas']} horas de {quando} não estão na contagem: o GLM "
                       f"no banco vai de {de:%d/%m/%Y %H:%M} a {ate:%d/%m/%Y %H:%M}. O mapa soma só as horas contadas.")
        elif faltam["previstos"] and faltam["faltando"] / faltam["previstos"] >= FALTA_QUE_AVISA:
            parte = f"{100 * faltam['faltando'] / faltam['previstos']:.1f}%".replace(".", ",")
            st.info(f"Faltam {inteiro_br(faltam['faltando'])} dos {inteiro_br(faltam['previstos'])} arquivos de 20 s do "
                    f"GLM nas horas de {quando} ({parte}): o mapa soma só os flashes que estão no banco.")
        if faltam["ultima"] is not None:
            st.caption(f"A última hora ({fim_local - timedelta(hours=1):%H:%M} às {fim_local:%H:%M}) ainda está "
                       f"chegando: {faltam['ultima']} dos {config.ARQUIVOS_GLM_POR_HORA} arquivos de 20 s.")
        if sem_pontos:
            quais = (f"de {_dias_br(sem_pontos)}" if len(sem_pontos) == 1 else
                     f"de {len(sem_pontos)} dias do período ({_dias_br(sem_pontos)})")
            st.caption(f"Os pontos {quais} não estão no banco: os flashes um a um ficavam só "
                       f"{config.DIAS_DOS_FLASHES_GLM} dias até 04/12/2026, e a contagem por célula ficou. Buscado de "
                       "novo na NOAA, o dia volta com os pontos, e eles ficam.")
        dias = raios.dias_que_faltam(cobertura, inicio, fim, recorte.fuso, agora)
        if dias:
            busca_de_raios(dias, sem_pontos)
        total = raios.total_no_estado(por_celula, contorno_do_estado(uf))
        rodape = f"{inteiro_br(total)} flashes no estado, contados em células de 0,1°"
        tabela = raios.densidade(por_celula)
        maior = float(tabela["densidade"].max()) if not tabela.empty else 0.0
        st.html(numeros_do_painel(
            [(f"Flashes em {uf}", inteiro_br(total), "no período inteiro"),
             ("Maior densidade", f"{maior:.2f}".replace(".", ",") + f" <small>{raios.UNIDADE_DENSIDADE}</small>",
              "a célula de 0,1° com mais flashes por km², no mapa inteiro (o estado e ~1° em volta)")],
            "No período"))
    if mapa == MAPAS_DO_PERIODO[0]:
        pontos_do_periodo(uf, recorte, inicio, fim, cobertura, agora, lado, painel.container())
        return
    if medida == MEDIDAS_DO_PERIODO[1]:
        raios_por_municipio(uf, inicio, fim, quando, sem_pontos, mapa == MAPAS_DO_PERIODO[1], lado, painel)
        return
    if mapa == MAPAS_DO_PERIODO[1]:
        camada = camadas.quadradinhos(raios.celulas_do_mapa(por_celula), "celulas")
        with lado.container(key="tela_cheia_raios_densidade"), st.container(key="caixa_do_mapa_raios_densidade"):
            st.pydeck_chart(mapa_dos_raios(uf, [camada], por_cima=False), key="mapa_raios_densidade", height="stretch")
            classes = list(zip(raios.CORES_DENSIDADE, raios.rotulos_das_classes()))[::-1]
            escala_no_mapa("escala_raios_densidade",
                           camadas.legenda(classes, raios.UNIDADE_DENSIDADE, sobre_o_mapa=True))
        texto = (f"{quando}: os flashes por km² em cada célula de 0,1° (~10 km), de {uf} e de até ~1° em volta; a "
                 "célula sem flash fica sem cor. **Passe o mouse** numa célula para ver quantos flashes ela teve.")
    else:
        with lado.container(key="caixa_do_mapa_raios_densidade"):
            st.image(mapa_de_densidade(por_celula, quando, uf), width="stretch")
        texto = (f"{quando}: os flashes por km² em cada célula de 0,1° (~10 km), recortados pelo contorno do "
                 "estado, como no PNG do boletim.")
    arquivo = f"Mapa_densidade_raios_{uf}_{inicio_local:%Y%m%d_%H}h_a_{fim_local:%Y%m%d_%H}h.png"
    with painel:
        st.caption(texto)
        with menu_de_baixar("raios_densidade"):
            botao_do_boletim("raios", arquivo, desenho_da_densidade(por_celula, quando, uf, rodape))
            botao_do_geotiff("raios", nome_do_geotiff(arquivo),
                             geotiff_dos_raios(por_celula, uf, quando))


# Os pontos do Período: de 1 h (os pontos da hora, com a cor do quarto dela) ou de 10 min (só os
# flashes daqueles 10 minutos)
PASSOS_DO_PLAY = {"1 h": 60, "10 min": 10}
COR_DOS_10_MIN = "#fff200"
TOCANDO_OS_RAIOS = "raios_tocando"
PLAY_DOS_PONTOS = Play(
    tocando=TOCANDO_OS_RAIOS, quando="quando_raios_periodo", mostrado="raios_hora_mostrada", passo="passo_raios",
    ritmo="ritmo_raios", botao="play_raios", passos=PASSOS_DO_PLAY,
    ritmos={"1 h": RITMOS_DE_HORA, "10 min": RITMOS_DE_MINUTOS}, padrao="1 h",
    ajuda_do_passo="1 h: os flashes da hora, com a cor do quarto dela. 10 min: só os flashes daqueles 10 minutos, numa "
                   "cor só.", pelo_fim=False)
# O Agora: as 24 h até o último arquivo do GLM, de 5, 15, 30 ou 60 min por quadro
PLAY_DO_AGORA = Play(
    tocando="raios_agora_tocando", quando="quando_raios_agora", mostrado="raios_agora_mostrado",
    passo="passo_raios_agora", ritmo="ritmo_raios_agora", botao="play_raios_agora",
    passos={f"{minutos} min": minutos for minutos in raios.PASSOS_DO_AGORA},
    ritmos={f"{minutos} min": RITMOS_DE_MINUTOS if minutos <= 15 else RITMOS_DE_HORA
            for minutos in raios.PASSOS_DO_AGORA},
    padrao=f"{raios.PASSOS_DO_AGORA[-1]} min",
    ajuda_do_passo="Quantos minutos de flashes vão em cada quadro, com a cor do tempo até o fim dele, e de quanto a "
                   "linha do tempo anda. O último quadro é sempre o dos últimos tantos minutos.", pelo_fim=True)


def pontos_do_periodo(uf: str, recorte: config.Recorte, inicio: datetime, fim: datetime, cobertura: pd.DataFrame,
                      agora: datetime, lado: DeltaGenerator, lugar_do_quadro: DeltaGenerator) -> None:
    # Os flashes de dentro do estado hora a hora, um a um, com a cor do quarto da hora em que caíram
    # (pedido de 04/12/2026): a linha do tempo é a dos Mapas do observado, com o play. A linha do tempo
    # e o mapa vão no lado do mapa; a frase do quadro, no painel (`lugar_do_quadro`)
    comecos = raios.horas_do_periodo(inicio, fim, recorte.fuso)
    passo = st.session_state.get(PLAY_DOS_PONTOS.passo) or PLAY_DOS_PONTOS.padrao
    paradas = raios.paradas_do_play(comecos, PASSOS_DO_PLAY[passo])
    tocando = bool(st.session_state.get(PLAY_DOS_PONTOS.tocando)) and len(paradas) > 1
    ritmo = st.session_state.get(PLAY_DOS_PONTOS.ritmo) or "Normal"
    quadro = st.fragment(quadro_dos_pontos, run_every=PLAY_DOS_PONTOS.ritmos[passo][ritmo] if tocando else None)
    with lado.container(key="tela_cheia_raios_pontos"):
        quadro(uf, recorte, paradas, passo, cobertura, agora, tocando, ritmo, lugar_do_quadro)


def quadro_dos_pontos(uf: str, recorte: config.Recorte, paradas: list, passo: str, cobertura: pd.DataFrame,
                      agora: datetime, tocando: bool, ritmo: str, lugar_do_quadro: DeltaGenerator) -> None:
    # O lugar da frase, no painel e fora deste fragmento, é tomado logo no começo (veja quadro_do_agora)
    info = lugar_do_quadro.container()
    with st.container(key="linha_do_tempo_raios_pontos"):
        comeco = linha_do_tempo_com_play(paradas, passo, tocando, ritmo, PLAY_DOS_PONTOS)
    minutos = PASSOS_DO_PLAY[passo]
    inicio_da_hora = comeco.floor("h")
    hora = (inicio_da_hora + pd.Timedelta(hours=1)).tz_convert("UTC")
    rotulo = f"{comeco:%d/%m/%Y}, das {comeco:%H:%M} às {comeco + timedelta(minutes=minutos):%H:%M}"
    linha = cobertura[cobertura["hora_utc"] == hora]
    copiados = float(linha["pontos"].iloc[0]) if not linha.empty else math.nan
    if math.isnan(copiados):
        if linha.empty:
            info.info(f"A hora de {rotulo}, não está na contagem: os pontos dela também não.")
        elif hora <= pd.Timestamp(agora) - pd.Timedelta(days=config.DIAS_DOS_FLASHES_GLM):
            info.info(f"Os pontos de {rotulo}, não estão no banco: busque o dia na NOAA, no painel, para vê-los.")
        else:
            info.info(f"Os pontos de {rotulo}, ainda estão sendo copiados pelo coletor dos raios, que roda de 10 em "
                      "10 minutos.")
        with st.container(key="caixa_do_mapa_raios_pontos"):
            st.pydeck_chart(mapa_dos_raios(uf, [], por_cima=True), key="mapa_raios_pontos", height="stretch")
        return
    try:
        flashes = carregar_pontos_dos_raios(hora.to_pydatetime())
    except fonte.ErroFonte as erro:
        st.error(f"Não foi possível ler os pontos dos raios no banco ({erro}).")
        return
    if minutos < 60:
        flashes = raios.flashes_do_trecho(flashes, comeco, minutos)
    sobra = max(len(flashes) - raios.LIMITE_DE_PONTOS, 0)
    pontos = raios.pontos_por_quarto(flashes.iloc[sobra:], hora, recorte.fuso)
    if minutos < 60:
        pontos["cor"] = [interativo.rgba(COR_DOS_10_MIN)] * len(pontos)
        legenda = camadas.legenda([(COR_DOS_10_MIN, "flashes dos 10 min")], "10 min", sobre_o_mapa=True)
    else:
        legenda = camadas.legenda(raios.rotulos_dos_quartos(), raios.LEGENDA_DOS_QUARTOS, sobre_o_mapa=True)
    with st.container(key="caixa_do_mapa_raios_pontos"):
        st.pydeck_chart(mapa_dos_raios(uf, camadas.flashes_por_tempo(pontos), por_cima=True), key="mapa_raios_pontos",
                        height="stretch")
        escala_no_mapa("escala_raios_pontos", legenda)
    chegando = hora > pd.Timestamp(agora).floor("h")
    cores = ("com a cor do quarto da hora em que caíram: o mais novo por cima" if minutos == 60 else
             "o mais novo por cima")
    info.caption(f"{inteiro_br(len(flashes))} flashes em {uf} em {rotulo} (horário de {uf}), um a um, {cores}"
               + (f". Com mais de {inteiro_br(raios.LIMITE_DE_PONTOS)}, ficam os {inteiro_br(raios.LIMITE_DE_PONTOS)} "
                  "mais novos" if sobra else "")
               + (". A hora ainda está chegando" if chegando else "")
               + f". **Passe o mouse** num flash para ver a hora; o ▶ toca de {passo} em {passo}, em looping, até "
                 "você pausar.")


def _dias_br(dias) -> str:
    return ", ".join(f"{dia:%d/%m/%Y}" for dia in sorted(dias))


def _quanto_falta(falta: timedelta) -> str:
    minutos = math.ceil(falta.total_seconds() / 60)
    if minutos <= 1:
        return "menos de 1 min"
    return f"~{minutos} min" if minutos < 60 else f"~{minutos // 60} h {minutos % 60:02d} min"


def _avisos_dos_dias_prontos(situacao: dict) -> list[tuple[str, str]]:
    # Os dias que esta sessão pediu ou viu na fila e que já terminaram, um aviso para cada: eles saem
    # da lista, e o aviso não se repete (nem entre a página Raios e o vigia das outras)
    vistos = st.session_state.get(PEDIDOS_DA_SESSAO, set())
    prontos = sorted(dia for dia in vistos if situacao.get(dia) not in fonte.PEDIDO_PENDENTE)
    st.session_state[PEDIDOS_DA_SESSAO] = vistos - set(prontos)
    return [(f"Raios de {dia:%d/%m/%Y}: algum arquivo não veio do bucket da NOAA. Dá para pedir de novo na "
             "página Raios, no Período.", ":material/warning:") if situacao.get(dia) == fonte.PEDIDO_FALHOU else
            (f"Raios de {dia:%d/%m/%Y} buscados na NOAA: o dia já está na página Raios, no Período.",
             ":material/check_circle:")
            for dia in prontos]


def andamento_da_busca_de_raios(pedidos: pd.DataFrame, arquivos: dict) -> None:
    # A caixa azul com a barra do dia que está sendo buscado e a do pedido inteiro (pedido de 04/12/2026)
    andamento = raios.andamento_da_busca(pedidos, arquivos, datetime.now(config.FUSO_UTC), ARQUIVOS_GLM_POR_DIA)
    st.markdown(ESTILO_DA_BUSCA, unsafe_allow_html=True)
    with st.container(key="andamento_dos_raios"):
        st.markdown(":material/satellite_alt: Buscando na NOAA os dias pedidos, um por vez (~3 min cada). Pode sair "
                    "da página: a busca continua, o mapa se atualiza sozinho e um aviso aparece quando cada dia "
                    "ficar pronto.")
        for dia in andamento["buscando"]:
            texto = (f"**{dia['dia']:%d/%m/%Y}**: {inteiro_br(dia['arquivos'])} de {inteiro_br(ARQUIVOS_GLM_POR_DIA)} "
                     f"arquivos de 20 s ({dia['fracao']:.0%})")
            if dia["falta"] is not None:
                texto += f", falta {_quanto_falta(dia['falta'])}"
            st.progress(dia["fracao"], text=texto)
        if andamento["total"] > 1 or not andamento["buscando"]:
            texto = f"Pedido: {andamento['terminados']} de {andamento['total']} dias prontos"
            if andamento["na_fila"]:
                texto += " · na fila: " + ", ".join(f"{dia:%d/%m}" for dia in andamento["na_fila"])
            if andamento["falta"] is not None:
                texto += f" · falta {_quanto_falta(andamento['falta'])} no todo"
            elif not andamento["buscando"]:
                texto += " · a busca começa em até 1 minuto"
            st.progress(andamento["fracao"], text=texto)


@st.fragment(run_every=ATUALIZACAO_DOS_PEDIDOS)
def busca_de_raios(dias: list[date], sem_pontos=()) -> None:
    # Os dias que faltam no período: o botão que os pede e o andamento dos que já foram pedidos. O
    # dia já buscado que está sem os pontos (os flashes dele saíram da glm_rt) pode ser pedido de novo
    buscaveis = [dia for dia in dias if dia >= config.PRIMEIRO_DIA_DO_GLM]
    if len(buscaveis) < len(dias):
        st.caption(f"Antes de {config.PRIMEIRO_DIA_DO_GLM:%d/%m/%Y} o GOES-19 não tinha GLM no bucket da NOAA: "
                   f"{len(dias) - len(buscaveis)} dias do período não podem ser buscados.")
    if not buscaveis:
        return
    vistos = st.session_state.get(PEDIDOS_DA_SESSAO, set())
    try:
        pedidos, arquivos = fonte.pedidos_de_raios(sorted(set(buscaveis) | vistos))
    except fonte.ErroFonte as erro:
        if "pedidos_glm" in str(erro):
            st.caption("A busca de dias na NOAA precisa da tabela dos pedidos no banco: `python coletar.py esquema`.")
        else:
            st.caption(f"A busca de dias na NOAA não está disponível ({erro}).")
        return
    situacao = dict(zip(pedidos["dia"], pedidos["situacao"]))
    pendentes = [dia for dia in buscaveis if situacao.get(dia) in fonte.PEDIDO_PENDENTE]
    avisos = _avisos_dos_dias_prontos(situacao)
    st.session_state[PEDIDOS_DA_SESSAO] = st.session_state[PEDIDOS_DA_SESSAO] | set(pendentes)
    na_pagina = st.session_state.get("raios_pedidos_pendentes", set())
    st.session_state["raios_pedidos_pendentes"] = set(pendentes)
    if any(dia in buscaveis and dia not in pendentes for dia in na_pagina):
        # Um dia terminou e já está contado: o aviso e o mapa precisam da contagem nova
        carregar_raios_do_periodo.clear()
        carregar_pontos_dos_raios.clear()
        carregar_alcance_dos_raios.clear()
        st.session_state[AVISOS_DOS_RAIOS] = st.session_state.get(AVISOS_DOS_RAIOS, []) + avisos
        st.rerun()
    for texto, icone in avisos:
        st.toast(texto, icon=icone, duration="long")
    if pendentes:
        andamento_da_busca_de_raios(pedidos, arquivos)
    prontos = [dia for dia in buscaveis if situacao.get(dia) == fonte.PEDIDO_PRONTO and dia not in sem_pontos]
    if prontos:
        st.caption(f"Já buscados, mas a NOAA não tem todas as horas: {_dias_br(prontos)}.")
    falharam = [dia for dia in buscaveis if situacao.get(dia) == fonte.PEDIDO_FALHOU]
    if falharam:
        st.caption(f"Na última busca, algum arquivo não veio do bucket da NOAA: {_dias_br(falharam)}. Dá para "
                   "pedir de novo.")
    a_pedir = [dia for dia in buscaveis if dia not in pendentes and dia not in prontos]
    if not a_pedir:
        return
    pedir = a_pedir[:config.MAXIMO_DE_DIAS_POR_PEDIDO_GLM]    # os mais novos
    rotulo = "Buscar na NOAA o dia que falta" if len(pedir) == 1 else f"Buscar na NOAA os {len(pedir)} dias que faltam"
    if len(a_pedir) > len(pedir):
        rotulo += f" (os mais recentes dos {len(a_pedir)})"
    if st.button(rotulo, icon=":material/satellite_alt:", key="pedir_raios",
                 help=f"{_dias_br(pedir)}. O coletor busca um dia por vez no bucket da NOAA (~3 min e ~1,2 GB "
                      f"cada), até {config.MAXIMO_DE_DIAS_POR_PEDIDO_GLM} por clique, e a contagem deles fica "
                      "guardada no banco."):
        try:
            fonte.pedir_raios(pedir)
        except fonte.ErroFonte as erro:
            st.error(f"Não foi possível gravar o pedido ({erro}).")
            return
        st.session_state["raios_pedidos_pendentes"] = set(pendentes) | set(pedir)
        st.session_state[PEDIDOS_DA_SESSAO] = st.session_state[PEDIDOS_DA_SESSAO] | set(pedir)
        st.rerun(scope="fragment")


@st.fragment(run_every=ATUALIZACAO_DOS_PEDIDOS)
def vigia_dos_pedidos_de_raios() -> None:
    # Em qualquer página, o aviso flutuante de quando um dia que esta sessão pediu (ou viu na fila)
    # termina; o cache dos raios recomeça, para o Período e o mapa de camadas lerem o dia novo
    vistos = st.session_state.get(PEDIDOS_DA_SESSAO, set())
    if not vistos:
        return
    try:
        pedidos, _ = fonte.pedidos_de_raios(sorted(vistos))
    except fonte.ErroFonte:
        return
    avisos = _avisos_dos_dias_prontos(dict(zip(pedidos["dia"], pedidos["situacao"])))
    if avisos:
        carregar_raios_do_periodo.clear()
        carregar_pontos_dos_raios.clear()
        carregar_alcance_dos_raios.clear()
    for texto, icone in avisos:
        st.toast(texto, icon=icone, duration="long")


def pagina_raios() -> None:
    # Desde 17/12/2026, com o mapa à esquerda e o painel à direita (mapa_e_painel), como o Mapa de
    # camadas: o título e a explicação ficam no painel, no cartão do alto e em "Sobre os raios"
    st.html(ESTILO_DA_TELA_CHEIA)
    # Só MS (pedido de 04/12/2026): sem o estado na barra lateral, e o período fica dentro do Período
    uf, recorte = config.UF, config.recorte_de(config.UF)
    with st.sidebar:
        st.checkbox("Mapa de fundo", value=True, key="fundo_interativo",
                    help="Países, cidades, estradas e rios, da internet. Desligado, ficam só os limites do estado e "
                         "dos municípios (no círculo do Agora, os estados do Brasil e os países em volta).")
    lado, painel = mapa_e_painel("raios")
    filtros = filtros_do_mapa(lado, "raios")
    lugar_do_cartao = painel.container()
    vista = filtros.segmented_control("Ver", VISTAS_DOS_RAIOS, default=VISTAS_DOS_RAIOS[0], key="vista_raios",
                                      label_visibility="collapsed", width="content") or VISTAS_DOS_RAIOS[0]
    if vista == VISTAS_DOS_RAIOS[0]:
        st.session_state[TOCANDO_OS_RAIOS] = False
        raios_agora(uf, recorte, filtros, lado, painel, lugar_do_cartao)
    else:
        st.session_state[PLAY_DO_AGORA.tocando] = False
        periodo_de_raios(uf, recorte, filtros, lado, painel, lugar_do_cartao)
    with painel.expander("Sobre os raios", icon=":material/info:", key="expansor_sobre_os_raios"):
        st.caption(SOBRE_O_GLM + f" O **Agora** mostra as últimas {raios.HORAS_DO_AGORA} h até "
                   f"{raios.em_km(config.RAIO_DOS_RAIOS_KM)} de {config.NOME_DO_CENTRO_DOS_RAIOS}, numa linha do tempo "
                   f"que acompanha o tempo real; o **Período**, os flashes de {uf} hora a hora, um a um, e os do "
                   "período por km² e por município.")
