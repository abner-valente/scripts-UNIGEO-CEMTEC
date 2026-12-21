"""O que as páginas do painel dividem: o código que duas ou mais famílias de páginas usam.

As famílias são o Observado (Mapas, Chuva, Risco de Fogo), a Previsão (Mapas, Chuva, Risco de Fogo e
Semanas), os Raios, os Rios e o Mapa de camadas do CICOE. O que só uma família usa fica com ela: no
explorador.py enquanto a divisão da v0.6.0 não termina, e depois em app/paginas/. Aqui ficam as cargas
das leituras e dos cadastros, os desenhos do boletim, os mapas navegáveis, o painel ao lado do mapa, o
imóvel do CAR, as gavetas das retiradas, o menu Baixar e a linha do tempo com play.

As seções seguem as do explorador.py, para achar o código pelo assunto de onde ele veio. Este módulo
não importa nenhuma página: elas é que importam dele. Como os outros módulos do painel, ele só é relido
quando o painel reinicia.
"""
import base64
import html
import io
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import altair as alt
import geopandas as gpd
import numpy as np
import pandas as pd
import pydeck as pdk
import shapely
import streamlit as st
from streamlit.delta_generator import DeltaGenerator
from matplotlib import colormaps
from matplotlib.cm import ScalarMappable
from matplotlib.colors import BoundaryNorm, Normalize
from matplotlib.figure import Figure

from app import boletim
from app import camadas
from app import car
from app import chuva as chuva_calc
from app import dados as coleta
from app import interativo
from app import previsao
from app import raios
from app import rios
from app import risco
from app import superficie
from app import variaveis
from modulos import config, fonte, geotiff, mapas, retiradas


# A API manda o vento em m/s; os produtos trabalham em km/h, e aqui seguimos a mesma unidade
CONVERSOES = {"VEN_VEL": 3.6, "VEN_RAJ": 3.6}
# O gráfico não tem o período inteiro: um valor só não faz série no tempo.
MODOS_GRAFICO = {"Hora a hora": variaveis.HORA, "Por dia": variaveis.DIA}
DPI_MAPA = 150       # serve para a tela e para o PNG baixado: um desenho só, codificado uma vez
# O GIF é feito de dezenas de quadros: em 150 dpi cada um sairia com 1780 px e o arquivo
# passaria de 20 MB. Em 72 dpi o quadro tem 854 px — legível na tela e ~68 KB no GIF.
DPI_GIF = 72
# O GeoTIFF de cada mapa, para a UNIGEO abrir no SIG (pedido de 23/11/2026)
AJUDA_DO_GEOTIFF = ("Para o QGIS, o ArcGIS ou o PIN MS: o valor de cada pixel de 0,01° (~1 km), em SIRGAS 2000 "
                    "(EPSG:4674), recortado pelo estado. A superfície é a deste mapa; as cores ficam por conta do SIG.")
AJUDA_DO_GEOTIFF_DO_RISCO = ("Para o QGIS, o ArcGIS ou o PIN MS: o nível de cada pixel de 0,01° (~1 km), de 0 (sem "
                             "condição) a 3 (risco alto), em SIRGAS 2000 (EPSG:4674), recortado pelo estado e já com "
                             "as cores do painel. O risco é calculado na grade dos produtos, de ~8 km: os pixels de "
                             "uma célula têm o mesmo nível.")
AJUDA_DO_GEOTIFF_DAS_HORAS = ("Para o QGIS, o ArcGIS ou o PIN MS: as horas em risco alto de cada pixel de 0,01° "
                              "(~1 km), em SIRGAS 2000 (EPSG:4674), recortado pelo estado. A conta é feita na grade "
                              "dos produtos, de ~8 km: os pixels de uma célula têm o mesmo número.")
# Quantos estados ficam com os shapefiles na memória ao mesmo tempo. Cada um prende ~25 MB de
# GeoDataFrame e grade, e esses caches são **do processo, não da sessão**: na nuvem um
# contêiner serve a equipe inteira, então quem passeia pelo seletor enche a memória de todos.
# Sem teto, 25 estados visitados prendiam ~740 MB — e o Streamlit Community Cloud corta perto
# de 1 GB. Com 3, quem compara um estado com os vizinhos não sente; quem volta a um antigo
# espera 1 a 3 s para reler os shapefiles, e as leituras continuam no cache de disco.
ESTADOS_NA_MEMORIA = 3
# Altura dos gráficos de série. Em 320 px, quatro estações com duas séries cada davam oito
# linhas quase coladas: não dava para dizer qual era qual.
ALTURA_GRAFICO = 420
ALTURA_GRAFICO_DO_RISCO = 260   # cada uma das três medidas do risco, uma embaixo da outra
NAVEGAR_NO_GRAFICO = (" Arraste o gráfico para deslocar e use **Shift + roda do mouse** para aproximar; o cursor "
                      "mostra os números do instante mais próximo.")
# O tamanho dos números em todos os gráficos, do observado e da previsão, a pedido da equipe em
# 16/10/2026, em pixels: os dos eixos, e os escritos sobre as barras e as linhas. Um só para todos:
# tamanhos diferentes fariam um gráfico parecer menos importante que o outro.
FONTE_DOS_EIXOS = 15
FONTE_DOS_ROTULOS = 12
# Mapas interativos: o enquadramento inicial sai do recorte — o centro do estado e um zoom que
# cabe o maior lado dele na tela.
ZOOM_POR_GRAU = 5.9 + 3.0  # calibrado em MS, que tem 8° de largura e abre bem no zoom 5,9
VISAO_3D = {"pitch": 52, "bearing": -18}   # a inclinação e o giro do protótipo que a equipe escolheu
PONTOS_NO_RELEVO = "pontos_no_relevo"     # a grade que responde ao mouse no 3D (no plano, "pontos")
# O imóvel do CAR: magenta não se confunde com o azul da chuva, com as cores do risco nem com o
# vermelho e o ciano da célula clicada
COR_DO_IMOVEL = [255, 0, 255]
ACIMA_DO_BLOCO = 1500           # metros: no 3D, o contorno do imóvel fica acima dos blocos
LADO_MINIMO_DO_IMOVEL = 0.15    # graus: um imóvel pequeno (ou um ponto) abre com as células em volta
FOLGA_DO_IMOVEL = 2.5
ZOOM_DO_IMOVEL_EM_3D = 7.0
ESCOLHAS_INTERATIVAS = ("escolha_mapa_interativo", "escolha_chuva_interativa", "escolha_risco_interativo",
                        "escolha_previsao_interativa")
# Dois ajustes no balão dos gráficos. Ele é um elemento só, pendurado no corpo da página fora
# do gráfico, então as regras valem para todos eles; os seletores repetem o caminho inteiro do
# estilo do Streamlit porque um mais curto perde na especificidade e não pega.
#  1. O rótulo vinha cortado em 150 px: "Campo Grande · Média compens…".
#  2. Linha sem valor sai do balão. É assim que a legenda filtra o que ele mostra: as colunas
#     dele são fixas no spec, então a série escondida vira texto vazio em vez de sumir.
ESTILO_BALAO = """<style>
#vg-tooltip-element table tr td.key { max-width: 20rem; }
#vg-tooltip-element table tr:has(td.value:empty) { display: none; }
</style>"""
# A linha do tempo dos mapas (ver linha_do_tempo). O deslizante do Streamlit pinta o trilho do
# começo até o ponto escolhido, e a equipe lia isso como acumulado (13/10/2026). Aqui o trilho
# fica neutro, com um risco em cada virada de dia, e as datas das pontas ficam sempre à mostra (o
# Streamlit só as mostra com o mouse em cima). Vale só para os deslizantes com essas chaves: se um
# dia o Streamlit mudar o desenho dele, eles voltam a ser o deslizante de sempre, e nada quebra.
COR_DA_LINHA_DO_TEMPO = "rgba(128, 128, 128, 0.35)"   # cinza translúcido: serve ao tema claro e ao escuro
COR_DO_RISCO_DO_DIA = "rgba(128, 128, 128, 0.75)"
# A gaveta das estações retiradas (ver gaveta_das_retiradas): flutua à direita, por cima dos mapas,
# e aberta vira uma barra lateral, da altura do que ela tem e no máximo da altura da tela, com a
# rolagem por dentro. A altura não é forçada no expansor: o Streamlit anima a abertura dele até a
# altura do conteúdo, e com uma lista maior que a tela as duas alturas brigavam e a gaveta piscava
# sem parar (visto em 30/11/2026, com a lista da regra da chuva). O fundo é o da barra lateral do
# Streamlit nos dois temas: light-dark() segue o color-scheme que ele põe no .stApp, e acompanha a
# troca de tema no menu. Se um dia o Streamlit mudar esse desenho, a gaveta volta a ser um expansor
# no meio da aba, e nada quebra.
# Nos mapas de chuva são três gavetas, uma embaixo da outra, uma por rede (pedido de 08/12/2026): a
# coluna tem no máximo a altura da tela e rola por dentro quando há mais de uma aberta. A folga em
# volta dela é a da sombra das gavetas, e não pega o clique no mapa
GAVETA = '[class*="st-key-gaveta_retiradas_"]'
ESTILO_DA_GAVETA = f"""<style>
{GAVETA} {{ position: fixed; top: 4.5rem; right: 0.25rem; z-index: 100; width: auto;
  max-width: calc(100vw - 0.5rem); max-height: calc(100vh - 5rem); overflow-y: auto;
  padding: 0 0.75rem 1rem; gap: 0.4rem; pointer-events: none; }}
{GAVETA} > * {{ pointer-events: auto; }}
{GAVETA}:has(details[open]) {{ width: 23.5rem; }}
{GAVETA} details {{ background-color: light-dark(#f0f2f6, #262730);
  box-shadow: 0 0.25rem 1rem rgba(0, 0, 0, 0.3); }}
{GAVETA} [data-testid="stExpanderDetails"] {{ max-height: calc(100vh - 14rem); overflow-y: auto; }}
{GAVETA} [class*="st-key-regra_da_gaveta_"] {{ gap: 0.1rem; }}
[data-testid="stLayoutWrapper"]:has(> {GAVETA}) {{ display: contents; }}
</style>"""


def _estilo_da_linha_do_tempo(chave: str, marcas: list[float]) -> str:
    deslizante = f".st-key-{chave} [data-testid='stSlider']"
    riscos = ", ".join(
        f"linear-gradient(to right, transparent calc({p:.3f}% - 1px), {COR_DO_RISCO_DO_DIA} calc({p:.3f}% - 1px), "
        f"{COR_DO_RISCO_DO_DIA} calc({p:.3f}% + 1px), transparent calc({p:.3f}% + 1px))" for p in marcas)
    # Os riscos vão no fundo da caixa do trilho, 14 px de altura em volta dele
    dias = (f"{deslizante} [role='group'] > div {{ background-image: {riscos}; background-size: 100% 14px; "
            "background-repeat: no-repeat; background-position: 0 13px; }") if marcas else ""
    return (f"<style>{deslizante} [role='group'] > div > div:first-child {{ background-image: none !important; "
            f"background-color: {COR_DA_LINHA_DO_TEMPO} !important; }} "
            f"{deslizante} [data-testid='stSliderTickBar'] {{ opacity: 1 !important; }} {dias}</style>")


# A sigla da UF entra em toda função guardada em cache. Sem ela na chave, duas pessoas com
# estados diferentes no mesmo processo dividiriam o mesmo mapa — e a segunda veria o da primeira.
@st.cache_data(ttl=3600, show_spinner=False)
def carregar_estacoes(uf: str) -> pd.DataFrame:
    return fonte.estacoes(uf)


@st.cache_data(ttl=3600, show_spinner=False)
def carregar_apoio(uf: str) -> pd.DataFrame:
    base = base_cartografica(uf)
    return fonte.estacoes_de_apoio(config.recorte_de(uf), base.lon_grade[base.dentro_uf],
                                   base.lat_grade[base.dentro_uf])


@st.cache_data(ttl=3600, show_spinner=False)
def carregar_leituras(codigos: tuple[str, ...], nomes: tuple[str, ...],
                      inicio: datetime, fim: datetime, uf: str,
                      _mensagem: str = "Consultando o INMET") -> tuple[pd.DataFrame, list[str]]:
    barra = st.progress(0.0, text=_mensagem)

    def avancar(concluidas: int, total: int) -> None:
        barra.progress(concluidas / total, text=f"{_mensagem} — {concluidas} de {total} estações")

    tabela, falharam = coleta.varias(codigos, nomes, inicio, fim, avancar,
                                     config.recorte_de(uf).fuso)
    barra.empty()
    for coluna, fator in CONVERSOES.items():
        if coluna in tabela:
            tabela[coluna] = tabela[coluna] * fator
    return tabela, falharam


@st.cache_data(ttl=3600, show_spinner=False)
def _cadastro_cemaden(uf: str) -> pd.DataFrame:
    return fonte.estacoes_cemaden(uf)


def estacoes_do_cemaden(uf: str) -> pd.DataFrame:
    # Os pluviômetros do CEMADEN do estado, para a gaveta dos mapas de chuva. Vazio com a fonte
    # "apis" (o Streamlit Cloud), e também com o banco fora do ar: aí os mapas saem só com o INMET
    try:
        return _cadastro_cemaden(uf)
    except fonte.ErroFonte:
        return pd.DataFrame(columns=fonte.COLUNAS_ESTACOES_CEMADEN)


# Dez minutos, e não uma hora como as do INMET: o coletor do CEMADEN grava a cada hora, aos 5
# minutos, e a leitura do banco não custa nada à PED
@st.cache_data(ttl=600, show_spinner=False)
def carregar_chuva_cemaden(inicio: datetime, fim: datetime, uf: str) -> pd.DataFrame:
    # A chuva de todos os pluviômetros do CEMADEN do estado, como as leituras de carregar_leituras:
    # uma linha por estação e hora cheia de (inicio, fim], com a coluna "Estação"
    fuso = config.recorte_de(uf).fuso
    try:
        coletados = fonte.chuva_cemaden(estacoes_do_cemaden(uf), inicio, fim, fuso)
    except fonte.ErroFonte:
        coletados = []
    return coleta.juntar_pluviometros(coletados, inicio, fim, fuso)


@st.cache_data(ttl=3600, show_spinner=False)
def _cadastro_ana() -> pd.DataFrame:
    return fonte.estacoes_ana()


@st.cache_data(ttl=3600, show_spinner=False)
def _ana_sem_pluviometro() -> set[str]:
    return fonte.ana_sem_pluviometro()


def _cadastro_da_chuva_ana(uf: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    # O cadastro da ANA para a chuva, e à parte as réguas sem pluviômetro (config.ANA_SEM_PLUVIOMETRO_DIAS)
    vazio = pd.DataFrame(columns=fonte.COLUNAS_ESTACOES_ANA)
    if uf != config.UF:
        return vazio, vazio
    try:
        cadastro, sem = _cadastro_ana(), _ana_sem_pluviometro()
    except fonte.ErroFonte:
        return vazio, vazio
    sem_pluviometro = cadastro["CD_ESTACAO"].isin(sem)
    return cadastro[~sem_pluviometro].reset_index(drop=True), cadastro[sem_pluviometro].reset_index(drop=True)


def estacoes_da_ana(uf: str) -> pd.DataFrame:
    # As telemétricas da ANA dos mapas de chuva: as de MS e as dos vizinhos a até 100 km da divisa, que
    # seguram a borda como as vizinhas do INMET. Só MS tem a faixa (o coletor é dele). Sem as réguas que
    # nunca mediram chuva (ana_sem_pluviometro). A que fica junto de uma estação do INMET ou do CEMADEN
    # entra também (pedido da equipe, 02/12/2026: em Porto Murtinho a do INMET está parada desde
    # 09/10, e a da ANA era tirada por estar a 0,8 km dela): com o estado inteiro na tela, o agrupamento
    # de 15 km mostra o maior valor, e aproximando aparece o de cada uma. Vazio com a fonte "apis" e
    # com o banco fora do ar, como o CEMADEN
    return _cadastro_da_chuva_ana(uf)[0]


def como_do_estado(cadastro_ana: pd.DataFrame, uf: str) -> pd.Series:
    # As telemétricas da ANA que entram nos mapas de chuva como as do estado (ponto, valor, barras): as
    # dele e as de fora que a equipe pediu (config.ANA_DE_FORA_COMO_DE_MS). Só o painel de MS tem a ANA
    return ((cadastro_ana["SG_ESTADO"] == uf)
            | cadastro_ana["CD_ESTACAO"].astype(str).isin(config.ANA_DE_FORA_COMO_DE_MS))


def ana_sem_pluviometro(uf: str) -> list[str]:
    # Os nomes das réguas da ANA que ficam sempre fora dos mapas da chuva, para a gaveta das retiradas
    return list(_cadastro_da_chuva_ana(uf)[1]["Estação"])


# Como a do CEMADEN: o coletor da ANA grava a cada hora, aos 35 minutos
@st.cache_data(ttl=600, show_spinner=False)
def carregar_chuva_ana(inicio: datetime, fim: datetime, uf: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    # A chuva das telemétricas da ANA como a do CEMADEN, em duas tabelas: a das estações do estado (e
    # das de fora que entram como elas, como_do_estado), que entram no mapa como as do INMET, e a das
    # vizinhas, que só seguram a borda
    fuso = config.recorte_de(uf).fuso
    cadastro = estacoes_da_ana(uf)
    do_mapa = set(cadastro.loc[como_do_estado(cadastro, uf), "CD_ESTACAO"])
    try:
        coletados = fonte.chuva_ana(cadastro, inicio, fim, fuso)
    except fonte.ErroFonte:
        coletados = []
    do_estado = [(estacao, dados) for estacao, dados in coletados if estacao["CD_ESTACAO"] in do_mapa]
    de_fora = [(estacao, dados) for estacao, dados in coletados if estacao["CD_ESTACAO"] not in do_mapa]
    return (coleta.juntar_pluviometros(do_estado, inicio, fim, fuso),
            coleta.juntar_pluviometros(de_fora, inicio, fim, fuso))


def juntas(*tabelas: pd.DataFrame) -> pd.DataFrame:
    # As leituras de várias redes numa tabela só, pela coluna "Estação" (a coluna que uma rede não tem
    # fica vazia nas linhas dela: o CEMADEN e a ANA só têm a chuva)
    cheias = [tabela for tabela in tabelas if not tabela.empty]
    if len(cheias) > 1:
        return pd.concat(cheias, ignore_index=True)
    return cheias[0] if cheias else tabelas[0]


def grafico(dados) -> alt.Chart:
    # Todo gráfico do painel nasce aqui, com os números em no máximo 2 casas: o "Show data" do Streamlit
    # mostra e baixa a tabela do gráfico como ela é, e a soma das leituras deixava rabichos como
    # 66.60000000000001 (pedido da equipe, 26/11/2026)
    return alt.Chart(coleta.arredondado(dados) if isinstance(dados, pd.DataFrame) else dados)


def _apelidos(longo: pd.DataFrame) -> dict[tuple[str, str], str]:
    pares = (longo[["Estação", "Série"]].drop_duplicates()
             .sort_values(["Estação", "Série"]).itertuples(index=False))
    return {(estacao, serie): f"s{indice}" for indice, (estacao, serie) in enumerate(pares)}


def _regua(dados: pd.DataFrame, linhas_do_balao: list[tuple[str, str, str]], casas: int,
           por_dia: bool, apontar: alt.Parameter) -> alt.Chart:
    regua = grafico(dados).transform_pivot("chave", value="valor", groupby=["dt_local"])
    balao = [alt.Tooltip("dt_local:T", title="Quando", format="%d/%m" if por_dia else "%d/%m %H:%M")]
    for nome, apelido, serie in linhas_do_balao:
        # Sem nada escolhido na legenda, tudo aparece; com uma série escolhida, só ela
        visivel = (f"!length(data('isolar_store')) "
                   f"|| vlSelectionTest('isolar_store', {{'Série': {serie!r}}})")
        regua = regua.transform_calculate(**{
            f"t{apelido}": f"({visivel}) && isValid(datum[{apelido!r}]) "
                           f"? format(datum[{apelido!r}], '.{casas}f') : ''"})
        balao.append(alt.Tooltip(f"t{apelido}:N", title=nome))

    return (regua
            .mark_rule(color="#9a9a9a", strokeWidth=1)
            .encode(x=alt.X("dt_local:T", title=None),
                    opacity=alt.condition(apontar, alt.value(0.5), alt.value(0)),
                    tooltip=balao)
            .add_params(apontar))


def _escala_das_cores(cores: dict[str, str] | None, presentes: pd.Series):
    if not cores:
        return alt.Undefined
    nomes = [nome for nome in cores if nome in set(presentes)]
    return alt.Scale(domain=nomes, range=[cores[nome] for nome in nomes])


def desenhar(longo: pd.DataFrame, rotulo_y: str, zero_na_base: bool, modo: str, casas: int = 1,
             cores: dict[str, str] | None = None) -> alt.Chart:
    # Arrastar move e Shift+roda aproxima. Sem o Shift, a roda do mouse em cima do gráfico
    # aproximaria em vez de rolar a página, e quem passa por vários gráficos fica preso no
    # primeiro (é o que o .interactive() faz por padrão).
    navegar = alt.selection_interval(bind="scales", zoom="wheel![event.shiftKey]")
    # Nomeada porque o balão precisa perguntar, lá dentro, que série a legenda escolheu
    isolar = alt.selection_point(name="isolar", fields=["Série"], bind="legend")
    # O cursor em qualquer lugar do gráfico marca a hora mais próxima, e não só quando cai em
    # cima de um ponto: o Vega monta a vizinhança de cada instante e o balão traz todas as
    # estações daquela hora de uma vez — que é a comparação que se quer fazer.
    apontar = alt.selection_point(fields=["dt_local"], nearest=True, on="pointerover", empty=False)

    # Hora em cima e data embaixo, como nos meteogramas; por dia, só a data — e aí uma marca por
    # dia, senão o eixo marca de meio em meio dia e a mesma data aparece duas vezes.
    por_dia = modo == variaveis.DIA
    formato = ("[timeFormat(datum.value, '%d/%m')]" if por_dia
               else "[timeFormat(datum.value, '%H:%M'), timeFormat(datum.value, '%d/%m')]")
    apelidos = _apelidos(longo)
    chaves = pd.Series(list(zip(longo["Estação"], longo["Série"])), index=longo.index)
    dados = longo.assign(chave=chaves.map(apelidos))

    eixo_x = alt.X("dt_local:T", title=None,
                   axis=alt.Axis(grid=True, gridOpacity=0.25, labelAngle=0, labelExpr=formato,
                                 labelFontSize=FONTE_DOS_EIXOS, tickCount="day" if por_dia else alt.Undefined))
    base = grafico(dados).encode(
        x=eixo_x,
        y=alt.Y("valor:Q", title=rotulo_y, scale=alt.Scale(zero=zero_na_base),
                axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS)),
        color=alt.Color("Estação:N", title=None, legend=alt.Legend(orient="bottom"),
                        scale=_escala_das_cores(cores, longo["Estação"])),
        opacity=alt.condition(isolar, alt.value(1), alt.value(0.12)))
    linhas = (base.mark_line(strokeWidth=2, point=alt.OverlayMarkDef(filled=True, size=32))
              .encode(strokeDash=alt.StrokeDash("Série:N", title=None,
                                                legend=alt.Legend(orient="bottom")))
              .add_params(navegar, isolar))
    # O ponto da hora apontada cresce, nas linhas que a legenda deixa à mostra: sem isto, o balão
    # diz números que quem olha não sabe a qual altura do gráfico pertencem.
    destaque = (base.mark_point(size=150, filled=True)
                .transform_filter(apontar).transform_filter(isolar))

    # Com uma série só (a direção do vento), repetir o nome dela em cada linha seria ruído
    series = list(dict.fromkeys(serie for _, serie in apelidos))
    linhas_do_balao = [(estacao if len(series) == 1 else f"{estacao} · {serie}", apelido, serie)
                       for (estacao, serie), apelido in apelidos.items()]
    regua = _regua(dados, linhas_do_balao, casas, por_dia, apontar)

    return alt.layer(linhas, destaque, regua).properties(height=ALTURA_GRAFICO)


def visao_inicial(recorte: config.Recorte) -> dict:
    oeste, leste, sul, norte = recorte.limites
    maior_lado = max(leste - oeste, norte - sul)
    return {"latitude": (sul + norte) / 2, "longitude": (oeste + leste) / 2,
            "zoom": round(ZOOM_POR_GRAU - math.log2(maior_lado), 1)}


def niveis_da_escala(produto: variaveis.Produto, horas_janela=None, ajustar: bool = False):
    if ajustar:
        return None
    escolhida = variaveis.escala(produto, horas_janela)
    if escolhida is None:
        return None
    tipo, valores = escolhida
    return np.linspace(*valores, 21) if tipo == "faixa" else list(valores)


@st.cache_data(show_spinner=False, max_entries=20)
def barra_de_escala(paleta: str, niveis: tuple, unidade: str, vertical: bool = False) -> bytes:
    so_acima = float(min(niveis)) > 0
    continua = len(niveis) > mapas.MAX_CLASSES  # faixa fixa vira 21 níveis; classes são poucas
    norma = (Normalize(vmin=min(niveis), vmax=max(niveis)) if continua
             else BoundaryNorm(niveis, ncolors=256, extend="max" if so_acima else "both"))

    # A vertical vai por cima do mapa interativo, num fundo escuro: letras mais claras
    fig = Figure(figsize=(0.9, 3.4) if vertical else (4.0, 0.62))
    eixo = fig.add_axes([0.05, 0.03, 0.3, 0.94] if vertical else [0.02, 0.55, 0.96, 0.38])
    cor = "#d6d6d6" if vertical else "#9a9a9a"
    barra = fig.colorbar(ScalarMappable(norm=norma, cmap=colormaps[paleta]), cax=eixo,
                         orientation="vertical" if vertical else "horizontal",
                         extend="max" if so_acima else "both",
                         ticks=None if continua else list(niveis))
    barra.set_label(unidade, color=cor, size=8, labelpad=2)
    barra.ax.tick_params(colors=cor, labelsize=7, length=2, pad=1)
    barra.outline.set_edgecolor(cor)
    barra.outline.set_alpha(0.4)
    fig.patch.set_alpha(0)

    arquivo = io.BytesIO()
    fig.savefig(arquivo, format="png", dpi=150, bbox_inches="tight", transparent=True)
    return arquivo.getvalue()


@st.cache_resource(show_spinner=False, max_entries=ESTADOS_NA_MEMORIA)
def base_cartografica(uf: str) -> mapas.BaseCartografica:
    return mapas.carregar_base(config.recorte_de(uf))


@st.cache_resource(show_spinner=False, max_entries=ESTADOS_NA_MEMORIA)
def malha_fina(uf: str) -> superficie.Malha:
    recorte = config.recorte_de(uf)
    return superficie.malha(base_cartografica(uf).uf.geometry.union_all(), recorte=recorte)


@st.cache_data(show_spinner=False, max_entries=30)
def camada_superficie(valores: pd.Series, nome_produto: str, quando: str, uf: str, niveis=None,
                      apoio: pd.Series | None = None) -> str:
    produto = variaveis.por_nome(nome_produto)
    pontos = _com_coordenadas(valores, nome_produto, uf)
    vizinhas = (_com_coordenadas(apoio, nome_produto, uf)
                if apoio is not None and not apoio.dropna().empty else None)
    return superficie.como_uri(
        superficie.superficie_png(pontos, nome_produto, malha_fina(uf), produto.paleta, niveis,
                                  apoio=vizinhas))


def estacoes_vizinhas(uf: str, avisar: bool = True) -> pd.DataFrame:
    try:
        return carregar_apoio(uf)
    except fonte.ErroFonte:
        if avisar:
            st.warning("O INMET não devolveu agora a lista das estações vizinhas. Os mapas saem só com "
                       "as estações do estado, com a borda menos firme. Tente de novo em alguns minutos.")
        return carregar_estacoes(uf).iloc[0:0]


def retiradas_da_variavel(grandeza: str) -> set[str]:
    # As estações que a equipe tirou dos mapas da variável nesta sessão (veja modulos/retiradas.py).
    # A lista mora num dicionário da sessão, e não só no widget: o Streamlit apaga o estado de um
    # widget que deixa de ser desenhado, e a lista da temperatura sumiria quando o mapa dela saísse
    # da tela. Assim ela vale para os mapas da variável em todas as abas, até a página fechar.
    return set(st.session_state.get("retiradas", {}).get(grandeza, []))


def devolvidas_da_chuva() -> set[str]:
    # As que a regra da chuva tirou e a equipe devolveu ao mapa na gaveta (pedido de 08/12/2026): voltam
    # ao ponto, ao ranking e à interpolação, em todas as janelas e abas, até a página fechar
    return set(st.session_state.get("devolvidas", set()))


def _devolver(estacao: str, chave: str) -> None:
    devolvidas = st.session_state.setdefault("devolvidas", set())
    (devolvidas.add if st.session_state[chave] else devolvidas.discard)(estacao)


def _guardar_a_parte(grandeza: str, opcoes: list[str], chave: str) -> None:
    guardadas = st.session_state.setdefault("retiradas", {})
    guardadas[grandeza] = retiradas.com_a_parte(guardadas.get(grandeza, []), opcoes, st.session_state[chave])


# Como cada gaveta se chama nos mapas de chuva, e o que ela diz embaixo das listas
GAVETAS_DAS_REDES = {"INMET": "do INMET/SEMADESC", "CEMADEN": "do CEMADEN", "ANA": "da ANA"}
RODAPE_DA_GAVETA = {
    "INMET": "Para quando uma estação manda dado errado e a correção do INMET ainda não chegou: ela sai do mapa, "
             "do ranking e da interpolação da variável, e continua nos gráficos e nas tabelas. A lista vale para "
             "os mapas da variável em todas as abas e nos Mapas interativos, enquanto o painel estiver aberto.",
    "CEMADEN": "Os pluviômetros do CEMADEN entram nos mapas de chuva como as estações do INMET: o que está nesta "
               "lista sai do mapa, do ranking e da interpolação, e continua nas barras e nos gráficos, enquanto o "
               "painel estiver aberto.",
    "ANA": "As telemétricas da ANA entram nos mapas de chuva como as estações do INMET: a que está nesta lista sai "
           "do mapa, do ranking e da interpolação, e continua nas barras e nos gráficos, enquanto o painel estiver "
           "aberto.",
}


def gaveta_das_retiradas(onde: str, grandezas: list[str], estacoes: pd.DataFrame,
                         vizinhas: pd.DataFrame, cadastro_cemaden: pd.DataFrame | None = None,
                         pela_regra: dict[str, str] | None = None, regra: str | None = None,
                         cadastro_ana: pd.DataFrame | None = None, sem_pluviometro: list[str] | None = None,
                         aviso: str | None = None) -> None:
    # A gaveta à direita dos mapas: uma lista de estações a retirar para cada variável na tela.
    # Flutua por cima da aba (ESTILO_DA_GAVETA) e abre e fecha sem refazer os mapas; fechada, mostra
    # quantas estações estão fora, para ninguém esquecer delas. `onde` separa as gavetas das abas,
    # que o Streamlit desenha todas de uma vez. As do estado vêm primeiro, e as vizinhas (que seguram
    # a borda da interpolação) depois, marcadas.
    # Nos mapas de chuva são três gavetas, uma embaixo da outra (pedido de 08/12/2026): a do INMET (com
    # as da SEMADESC), a dos pluviômetros do CEMADEN (`cadastro_cemaden`) e a das telemétricas da ANA
    # (`cadastro_ana`, as do estado e depois as vizinhas). As que a regra da chuva tirou (`pela_regra`,
    # com o motivo) vêm numa seção à parte na gaveta da rede delas, que ganha o ⚠️ (pedido da equipe,
    # 27/11/2026), cada uma com a caixa que a devolve ao mapa (devolvidas_da_chuva). As réguas da ANA
    # sem pluviômetro (`sem_pluviometro`), fora sempre, só são citadas. `aviso` vem no alto, sem o ⚠️
    # (a janela em que a regra não roda)
    pela_regra = pela_regra or {}
    guardadas = st.session_state.setdefault("retiradas", {})
    devolvidas = devolvidas_da_chuva()
    uf = _uf_das(estacoes)
    vizinhas_do_inmet = sorted(set(vizinhas["Estação"]) - set(estacoes["Estação"]))
    ana = cadastro_ana if cadastro_ana is not None else pd.DataFrame(columns=["Estação", "SG_ESTADO", "CD_ESTACAO"])
    da_ana_no_estado = como_do_estado(ana, uf)
    de_fora = set(vizinhas_do_inmet) | set(ana.loc[~da_ana_no_estado, "Estação"])
    # As gavetas e, em cada uma, as opções de cada variável
    listas = {"INMET": {grandeza: list(estacoes["Estação"]) + vizinhas_do_inmet for grandeza in grandezas}}
    if "Chuva" in grandezas and cadastro_cemaden is not None:
        listas["CEMADEN"] = {"Chuva": list(cadastro_cemaden["Estação"])}
    if "Chuva" in grandezas and cadastro_ana is not None:
        listas["ANA"] = {"Chuva": list(ana.loc[da_ana_no_estado, "Estação"]) + list(ana.loc[~da_ana_no_estado, "Estação"])}
    cadastro = cadastro_da_regra(estacoes, vizinhas, cadastro_cemaden, cadastro_ana)
    with st.container(key=f"gaveta_retiradas_{onde}"):
        st.html(ESTILO_DA_GAVETA)
        for rede, das_grandezas in listas.items():
            da_regra = {nome: motivo for nome, motivo in pela_regra.items() if mapas.rede(nome) == rede}
            tiradas = chuva_calc.sem_as_devolvidas(da_regra, devolvidas)
            a_pedido = {grandeza: [nome for nome in guardadas.get(grandeza, []) if nome in opcoes]
                        for grandeza, opcoes in das_grandezas.items()}
            fora = sum(map(len, a_pedido.values())) + len(set(tiradas) - set(a_pedido.get("Chuva", [])))
            titulo = "Estações retiradas" if len(listas) == 1 else f"Retiradas {GAVETAS_DAS_REDES[rede]}"
            titulo += f" ({fora})" if fora else ""
            with st.expander(f"⚠️ {titulo}" if tiradas else titulo, icon=":material/location_off:",
                             key=f"expansor_retiradas_{onde}_{rede}"):
                if aviso:
                    st.caption(aviso)
                if da_regra:
                    regra_na_gaveta(f"{onde}_{rede}", da_regra, devolvidas, cadastro, uf)
                    st.caption(regra or REGRA_DA_CHUVA)
                for grandeza, opcoes in das_grandezas.items():
                    chave = f"retiradas_{grandeza}" + ("" if rede == "INMET" else f"_{rede}")
                    # O valor sai do dicionário a cada execução; trocando o estado, as do anterior ficam
                    # de fora das opções, e o Streamlit recusaria o valor guardado
                    st.session_state[chave] = a_pedido[grandeza]
                    st.multiselect(f"Dos mapas de {grandeza.lower()}", opcoes, key=chave, placeholder="Nenhuma",
                                   format_func=lambda nome: mapas.sem_a_rede(nome) + (" (vizinha)" if nome in de_fora
                                                                                      else ""),
                                   on_change=_guardar_a_parte, args=(grandeza, opcoes, chave))
                st.caption(RODAPE_DA_GAVETA[rede])
                if rede == "ANA" and sem_pluviometro:
                    st.caption(f"Fora sempre dos mapas de chuva, {len(sem_pluviometro)} réguas da ANA que nunca passaram "
                               f"de 0,0 mm em {config.ANA_SEM_PLUVIOMETRO_DIAS} dias ou mais de leitura (não têm "
                               "pluviômetro): " + ", ".join(mapas.sem_a_rede(nome) for nome in sem_pluviometro) + ".")


def regra_na_gaveta(onde: str, da_regra: dict[str, str], devolvidas: set[str], cadastro: pd.DataFrame,
                    uf: str) -> None:
    # As que a regra da chuva tirou numa rede, por estado (o do painel primeiro, pedido de 30/11/2026),
    # cada uma com a caixa que a devolve ao mapa. A caixa sai do conjunto da sessão a cada execução, e
    # a devolvida continua na lista, com o motivo, para sair de novo
    voltaram = sum(nome in devolvidas for nome in da_regra)
    st.markdown("**⚠️ Pela regra da chuva**" + (f" · {voltaram} devolvida{'s' if voltaram > 1 else ''} ao mapa"
                                                if voltaram else ""))
    st.caption("Marque a estação que deve voltar ao mapa, ao ranking e à interpolação. Vale até o painel fechar.")
    for estado, redes in chuva_calc.por_estado_e_rede(da_regra, cadastro, uf):
        nome = f"{config.ESTADOS[estado][0]} ({estado})" if estado in config.ESTADOS else "Outras"
        with st.container(key=f"regra_da_gaveta_{onde}_{estado or 'outras'}"):
            st.markdown(f"**{nome}** · {sum(len(lista) for _, lista in redes)}")
            for _, lista in redes:
                for estacao, motivo in lista:
                    chave = f"devolver_{onde}_{estacao}"
                    st.session_state[chave] = estacao in devolvidas
                    st.checkbox(f"{mapas.sem_a_rede(estacao)}: {motivo}", key=chave, on_change=_devolver,
                                args=(estacao, chave))


def _uf_das(estacoes: pd.DataFrame) -> str:
    # O estado do painel, pelas estações dele
    return estacoes["SG_ESTADO"].mode().iat[0] if not estacoes.empty else config.UF


def cadastro_da_regra(estacoes: pd.DataFrame, vizinhas: pd.DataFrame, cadastro_cemaden: pd.DataFrame | None,
                      cadastro_ana: pd.DataFrame | None = None) -> pd.DataFrame:
    # O estado e a rede de cada estação, para agrupar as que a regra da chuva tirou
    cemaden = cadastro_cemaden if cadastro_cemaden is not None else estacoes.iloc[0:0]
    ana = cadastro_ana if cadastro_ana is not None else estacoes.iloc[0:0]
    return pd.concat([estacoes.assign(rede="INMET"), vizinhas.assign(rede="INMET"), cemaden.assign(rede="CEMADEN"),
                      ana.assign(rede="ANA")], ignore_index=True)


REGRA_DA_CHUVA = (f"Nas janelas de 96 h, mensal e do período, sai sozinha do mapa e da interpolação da chuva a "
                  f"estação que "
                  f"mandou leitura em menos de {chuva_calc.FRACAO_MINIMA:.0%} das horas (o zero conta como leitura), "
                  f"ou que somou 0,0 mm enquanto pelo menos {'/'.join(map(str, chuva_calc.VIZINHAS_COM_CHUVA))} das "
                  f"vizinhas a até {chuva_calc.RAIO_DAS_VIZINHAS_KM:.0f} km mediram "
                  f"{chuva_calc.CHUVA_DAS_VIZINHAS_MM:.0f} mm ou mais. Ela continua nas barras e nos gráficos.")


def nota_das_retiradas(fora: set[str], automaticas: dict[str, str] | None = None,
                       pela_regra: dict[str, str] | None = None) -> str:
    # Embaixo de um mapa interativo, quem a lista das retiradas e a regra da chuva tiraram dele, e as
    # que a regra tirou e a equipe devolveu (as de `pela_regra` que não estão em `fora`)
    automaticas = automaticas or {}
    a_pedido = sorted(set(fora) - set(automaticas))
    devolvidas = sorted(set(pela_regra or {}) - set(fora))
    return ((f" Fora deste mapa, a pedido: {', '.join(a_pedido)}." if a_pedido else "")
            + (f" ⚠️ Fora pela regra da chuva: {', '.join(sorted(automaticas))}." if automaticas else "")
            + (f" Devolvidas ao mapa pela equipe, apesar da regra da chuva: {', '.join(devolvidas)}."
               if devolvidas else ""))


def cadastro_dos_mapas(uf: str) -> pd.DataFrame:
    # Todas as estações que um mapa pode ter, nas colunas do INMET: as do estado, as vizinhas, o CEMADEN
    # e a ANA (os nomes das duas redes começam pela sigla, e não se confundem com os do INMET)
    return pd.concat([carregar_estacoes(uf), estacoes_vizinhas(uf, avisar=False), estacoes_do_cemaden(uf),
                      estacoes_da_ana(uf)], ignore_index=True)


def coordenadas_dos_mapas(uf: str) -> pd.DataFrame:
    # Onde fica cada estação dos mapas, para a regra da chuva e para a série do ponto clicado
    return (cadastro_dos_mapas(uf).rename(columns={"VL_LATITUDE": "Latitude", "VL_LONGITUDE": "Longitude"})
            [["Estação", "Longitude", "Latitude"]])


def sem_lista_de_estacoes(onde, uf: str) -> None:
    onde.error(f"O INMET não respondeu à lista de estações de {uf} agora. Costuma passar em alguns "
               "minutos.")
    onde.button("Tentar de novo", key="tentar_lista_de_novo")
    st.stop()


def _com_coordenadas(valores: pd.Series, nome_variavel: str, uf: str, extras: tuple[str, ...] = ()) -> pd.DataFrame:
    # `extras`: outras colunas do cadastro que vão junto (o código e o estado, para o GeoPackage)
    coordenadas = (cadastro_dos_mapas(uf).set_index("Estação")[["VL_LATITUDE", "VL_LONGITUDE", *extras]]
                   .rename(columns={"VL_LATITUDE": "Latitude", "VL_LONGITUDE": "Longitude"}))
    return (coordenadas.join(valores.rename(nome_variavel), how="inner").reset_index()
            .dropna(subset=["Latitude", "Longitude", nome_variavel]))


# Pedido da equipe (24/11/2026): os arquivos de cada mapa ficam num botão só, "Baixar", que abre um
# menu. O nome do mapa já está no título dele, e cada item diz só o formato, com um ícone
ICONE_PNG = ":material/image:"
ICONE_BOLETIM = ":material/description:"
ICONE_GEOTIFF = ":material/grid_on:"
ICONE_ESTACOES = ":material/location_on:"
ICONE_GIF = ":material/movie:"


def menu_de_baixar(chave: str, onde: DeltaGenerator | None = None) -> DeltaGenerator:
    return (st if onde is None else onde).popover("Baixar", icon=":material/download:", key=f"menu_{chave}")


def estilo_do_menu(icone: str) -> dict:
    # Dentro do menu, os itens não têm borda e ficam um embaixo do outro, alinhados à esquerda, como numa lista
    return {"icon": icone, "type": "tertiary"}


def botao_do_png(png: bytes, chave: str, arquivo: str) -> None:
    st.download_button("PNG da tela", png, mime="image/png", key=chave, file_name=arquivo, on_click="ignore",
                       help="O mapa como aparece na tela, sem o título e os logos do boletim.",
                       **estilo_do_menu(ICONE_PNG))


def botao_do_boletim(chave: str, arquivo: str, desenhar) -> None:
    st.download_button("PNG do boletim (300 dpi)", lambda: boletim.png(desenhar()),
                       mime="image/png", key=f"boletim_{chave}", file_name=arquivo, on_click="ignore",
                       help="Como o main.py grava: título, logos do CEMTEC e da SEMADESC, ranking e "
                            "barra de cores, em 300 dpi. As cores e a escala são as da tela.",
                       **estilo_do_menu(ICONE_BOLETIM))


@st.cache_resource(show_spinner=False, max_entries=ESTADOS_NA_MEMORIA)
def grade_do_geotiff(uf: str) -> geotiff.Grade:
    base = base_cartografica(uf)
    return geotiff.grade_do_estado(base.uf.geometry.union_all(), base.recorte)


def nome_do_geotiff(png: str) -> str:
    # O nome do PNG do boletim com a outra extensão: o estado e o instante já estão nele
    return png.removesuffix(".png") + ".tif"


def botao_do_geotiff(chave: str, arquivo: str, gravar, ajuda: str = AJUDA_DO_GEOTIFF) -> None:
    # Como o do boletim, o arquivo só é feito no clique
    st.download_button("GeoTIFF", gravar, mime=geotiff.MIME, key=f"geotiff_{chave}", file_name=arquivo,
                       on_click="ignore", help=ajuda, **estilo_do_menu(ICONE_GEOTIFF))


def geotiff_da_grade(campo: np.ndarray, uf: str, nome: str, quando: str, credito: str, metodo: str,
                     classes: bool, unidade: str = ""):
    # Uma superfície da grade dos produtos (o risco de fogo), levada aos pixels pelo vizinho mais próximo
    def gravar() -> bytes:
        base, grade = base_cartografica(uf), grade_do_geotiff(uf)
        nos_pixels = geotiff.da_malha(campo, base.lon_grade, base.lat_grade, grade)
        metadados = {"TITULO": nome, "QUANDO": quando, "FONTE": credito, "METODO": metodo}
        if classes:
            return geotiff.gravar_classes(nos_pixels, grade, config.CORES_RISCO, config.ROTULOS_RISCO, nome,
                                          metadados)
        return geotiff.gravar(nos_pixels, grade, f"{nome} ({unidade})", unidade, metadados)
    return gravar


def niveis_das_horas(grade):
    maximo = int(grade.max())
    return np.arange(0, max(maximo, 1) + 1) if maximo < 12 else 12


def estacoes_no_mapa(valores: pd.Series) -> str:
    # Sob o mapa da tela: "23 estações", e quantas delas são do CEMADEN e da ANA
    medidas = valores.dropna()
    partes = [f"{quantas} {'da' if rede == 'ANA' else 'do'} {rede}" for rede in config.REDES_POR_PREFIXO.values()
              if (quantas := sum(mapas.rede(nome) == rede for nome in medidas.index))]
    return f"{len(medidas)} estações" + (f" ({' e '.join(partes)})" if partes else "")


def credito_das_redes(valores: pd.Series) -> str:
    # Sob o mapa da tela, quando ele tem estação do CEMADEN ou da ANA: o crédito com as redes dele
    credito = mapas.credito(valores.dropna().index)
    return f" Dados: {credito}." if credito != mapas.CREDITO else ""


# A régua das cores embaixo da imagem do boletim, na página com o painel ao lado: mais estreita e no
# meio, para sobrar altura para o mapa (na largura toda, ela tomava 160 px)
LARGURA_DA_REGUA_AO_LADO = 520


def imagem_na_caixa(png: bytes, caixa: str | None, regua: bytes | None = None) -> None:
    # O PNG do boletim e a régua das cores embaixo dele: na largura da coluna ou, na página com o mapa
    # ao lado, os dois no bloco `caixa`, e a imagem na altura que a régua deixa. Até 18/12/2026 a régua
    # vinha depois do bloco, e numa tela de 1366×700, com os filtros em duas linhas, ficava abaixo dela
    if caixa is None:
        st.image(png, width="stretch")
        if regua is not None:
            st.image(regua, width="stretch")
        return
    with st.container(key=caixa):
        st.image(png, width="stretch")
        if regua is not None:
            with st.container(key=f"regua_{caixa}", horizontal_alignment="center"):
                st.image(regua, width=LARGURA_DA_REGUA_AO_LADO)


@st.cache_data(show_spinner=False, max_entries=2)
def risco_avaliado(leituras: pd.DataFrame, estacoes_do_estado: pd.DataFrame, uf: str):
    # `leituras` e `estacoes_do_estado` já vêm com as vizinhas dentro: a grade de risco de uma
    # célula da divisa depende do que acontece dos dois lados. Quem separa o produto do apoio é
    # `risco.da_uf`, na aba.
    completas = risco.por_estacao(leituras, estacoes_do_estado)
    if not completas:
        return [], {}
    quais = risco.horas(completas)
    barra = st.progress(0.0, text="Avaliando a regra 30-30-30 hora a hora")
    avaliadas = {}
    for indice, hora in enumerate(quais, start=1):
        avaliadas.update(risco.avaliar(completas, [hora], base_cartografica(uf)))
        barra.progress(indice / len(quais),
                       text=f"Avaliando a regra 30-30-30 — hora {indice} de {len(quais)}")
    barra.empty()
    return completas, avaliadas


# =====================================================
# FILTROS EM COMUM DAS PÁGINAS DO OBSERVADO
# =====================================================
def janela_do_periodo(intervalo: tuple, recorte: config.Recorte) -> tuple[datetime, datetime]:
    # O dia é o do estado escolhido: em MS ele começa às 04 h UTC, no Paraná às 03 h
    inicio = datetime.combine(intervalo[0], datetime.min.time(), tzinfo=recorte.fuso).astimezone(config.FUSO_UTC)
    fim = (datetime.combine(intervalo[1], datetime.min.time(), tzinfo=recorte.fuso)
           + timedelta(days=1)).astimezone(config.FUSO_UTC)
    return inicio, fim


# =====================================================
# MAPAS INTERATIVOS (pydeck)
# =====================================================
@st.cache_resource(show_spinner=False, max_entries=ESTADOS_NA_MEMORIA)
def contornos_interativos(uf: str) -> tuple[dict, dict]:
    base = base_cartografica(uf)
    return interativo.estado(base), interativo.municipios(base)


# A pasta que o Streamlit serve em app/static/, com o server.enableStaticServing do
# .streamlit/config.toml
PASTA_ESTATICA = Path(__file__).parent / "static"


@st.cache_resource(show_spinner=False, max_entries=ESTADOS_NA_MEMORIA)
def _limites_em_arquivo(uf: str) -> tuple[str, str]:
    return tuple(camadas.arquivo_estatico(contorno, PASTA_ESTATICA, f"limites_{uf.lower()}_{nome}")
                 for nome, contorno in zip(("estado", "municipios"), contornos_interativos(uf)))


def limites_por_endereco(uf: str) -> tuple[dict | str, dict | str]:
    # O estado e os municípios do Mapa de camadas em arquivos (camadas.arquivo_estatico): o mapa leva
    # só o endereço, e o navegador não recebe nem refaz 1,1 MB de contornos a cada passo do play
    # (11/12/2026). Sem a pasta servida, ou sem poder escrever nela, vão dentro do mapa, como antes.
    # Um arquivo apagado com o painel no ar é escrito de novo
    if not st.get_option("server.enableStaticServing"):
        return contornos_interativos(uf)
    try:
        enderecos = _limites_em_arquivo(uf)
        if not all((PASTA_ESTATICA / Path(endereco).name).exists() for endereco in enderecos):
            _limites_em_arquivo.clear()
            enderecos = _limites_em_arquivo(uf)
        return enderecos
    except OSError:
        return contornos_interativos(uf)


@st.cache_resource(show_spinner=False, max_entries=ESTADOS_NA_MEMORIA)
def grade_do_ponto(uf: str) -> interativo.GradeDoPonto:
    return interativo.grade_do_ponto(base_cartografica(uf))


@st.cache_data(show_spinner=False, max_entries=30)
def celulas_do_ponto(valores: pd.Series, apoio: pd.Series, nome_produto: str, quando: str, uf: str,
                     direcoes: pd.Series | None = None, nome: str | None = None) -> pd.DataFrame:
    # As mesmas estações da superfície (as do estado e as vizinhas), para o balão bater com a cor.
    # `nome` é o que o balão diz quando não é o nome do produto (na chuva, a janela: "Chuva 24 h")
    produto = variaveis.por_nome(nome_produto)
    nome = nome or nome_produto
    entrada = pd.concat([_com_coordenadas(valores, nome, uf), _com_coordenadas(apoio, nome, uf)], ignore_index=True)
    return interativo.celulas_do_ponto(grade_do_ponto(uf), entrada, nome, produto.unidade, produto.decimais, direcoes)


@st.cache_data(show_spinner=False, max_entries=10)
def celulas_do_imovel(_imovel: car.Imovel, chave: str, uf: str) -> np.ndarray:
    # A chave identifica o imóvel no cache (a forma em si não entra na conta do cache)
    return car.celulas_do_imovel(grade_do_ponto(uf), _imovel.forma)


def visao_do_imovel(imovel: car.Imovel, em_3d: bool) -> dict:
    # Centrado no imóvel, com folga para as células vizinhas. No 3D, não tão perto: os blocos de até
    # 100 km encheriam a tela
    oeste, sul, leste, norte = imovel.forma.bounds
    zoom = ZOOM_POR_GRAU - math.log2(max(leste - oeste, norte - sul, LADO_MINIMO_DO_IMOVEL) * FOLGA_DO_IMOVEL)
    return {"latitude": (sul + norte) / 2, "longitude": (oeste + leste) / 2,
            "zoom": round(min(zoom, ZOOM_DO_IMOVEL_EM_3D) if em_3d else zoom, 1)}


def camadas_do_imovel(imovel: car.Imovel, altura: float = 0.0) -> list[pdk.Layer]:
    # O contorno do imóvel (ou o ponto) em magenta, com uma borda clara por baixo. As células da
    # grade que ele toca fazem a conta do painel embaixo do mapa, mas não aparecem: os quadrados
    # confundiam quem não conhece a grade (pedido de 02/12/2026). No 3D, o contorno sobe à `altura`,
    # acima dos blocos, e fica sempre na frente. Nada disso responde ao mouse
    # Vários imóveis juntos (car.juntos) vêm numa coleção: um desenho por imóvel
    formas = list(imovel.forma.geoms) if imovel.forma.geom_type == "GeometryCollection" else [imovel.forma]
    formas = [shapely.force_3d(forma, altura) for forma in formas] if altura else formas
    contorno = gpd.GeoDataFrame(geometry=formas, crs="EPSG:4326").__geo_interface__
    ponto = all(forma.geom_type in ("Point", "MultiPoint") for forma in formas)
    na_frente = {"parameters": {"depthCompare": "always"}} if altura else {}
    return [
        pdk.Layer("GeoJsonLayer", data=contorno, id="imovel_borda", stroked=True, filled=ponto,
                  get_fill_color=[*COR_DO_IMOVEL, 255], get_line_color=[255, 255, 255, 230],
                  line_width_min_pixels=4, point_radius_min_pixels=7, pickable=False, **na_frente),
        pdk.Layer("GeoJsonLayer", data=contorno, id="imovel", stroked=True, filled=False,
                  get_line_color=[*COR_DO_IMOVEL, 255], line_width_min_pixels=2, point_radius_min_pixels=7,
                  pickable=False, **na_frente),
    ]


def mapa_interativo(imagem: str | None, pontos: pd.DataFrame, uf: str, escritos: bool,
                    celulas: pd.DataFrame | None = None,
                    escolhido: list[int] = interativo.COR_DO_PONTO_ESCOLHIDO,
                    relevo: pd.DataFrame | None = None, imovel: car.Imovel | None = None,
                    cemaden: pd.DataFrame | None = None, ana: pd.DataFrame | None = None) -> pdk.Deck:
    # Com o relevo (o 3D, de interativo.relevo ou relevo_de_classes), os blocos tomam o lugar da
    # imagem, e as estações sobem à altura que vem na coluna "altura" dos pontos. Com o imóvel do
    # CAR, o mapa abre nele, com o contorno e as células que ele toca. `cemaden` são os pluviômetros
    # do CEMADEN no mapa da chuva (interativo.pontos_do_cemaden), numa camada própria, e `ana` as
    # telemétricas da ANA (interativo.pontos_da_ana), em outra
    recorte = config.recorte_de(uf)
    estado, municipios = contornos_interativos(uf)
    com_celulas = celulas is not None and not celulas.empty
    em_3d = com_celulas and relevo is not None
    quadrado = camadas.quadrado(*grade_do_ponto(uf).meio_passo)
    pilha = []
    if em_3d:
        # Os blocos vão numa GridCellLayer porque, no clique, o Streamlit apaga para 40% as camadas que
        # conhece (PolygonLayer, ColumnLayer...), e o relevo inteiro ficaria translúcido; esta ele deixa
        # como está. A grade que responde ao mouse vai por cima, em colunas de quatro lados com a mesma
        # medida e a mesma altura dos blocos: o balão é o do bloco sob o cursor, e o escolhido fica na
        # cor dele a 50%, como no mapa plano (veja abaixo). O nome é outro que o da grade plana: com o
        # mesmo, ao ligar o 3D, o deck.gl passaria o estado da camada plana à de colunas, e ela quebra.
        # Os limites vêm depois, como sobre a imagem: no chão, por cima do que fica no nível 0
        lado = interativo.lado_do_bloco(grade_do_ponto(uf))
        pilha.append(pdk.Layer(
            "GridCellLayer", data=relevo.loc[relevo["pintada"], interativo.COLUNAS_DO_RELEVO], id="relevo",
            get_position=["Longitude", "Latitude"], cell_size=lado, offset=[0, 0], extruded=True,
            get_elevation="altura", get_fill_color="cor", pickable=False))
        pilha.append(pdk.Layer(
            "ColumnLayer", data=interativo.da_camada(celulas).assign(altura=relevo["altura"].to_numpy()),
            id=PONTOS_NO_RELEVO, get_position=["Longitude", "Latitude"], disk_resolution=4, angle=45,
            radius=lado / math.sqrt(2), extruded=True, get_elevation="altura", get_fill_color=[*escolhido, 2],
            opacity=0.5, pickable=True))
    else:
        pilha.append(camadas.imagem(imagem, superficie.limites(recorte)))
    # Os municípios respondem ao mouse com o nome. Com a grade do ponto por cima, quem responde é ela,
    # que já traz o município; clicável, o município inteiro ficaria pintado no clique (veja a camada
    # da grade)
    pilha += camadas.limites(estado, municipios, clicaveis=not com_celulas)
    if com_celulas and not em_3d:
        # A grade invisível do valor em qualquer ponto, por cima dos municípios (o balão dela já traz
        # o nome do município) e por baixo das estações, que continuam respondendo ao clique.
        # No clique, o Streamlit pinta o objeto escolhido com a cor dele, mas opaca, e apaga os outros:
        # a célula leva o vermelho quase transparente, e a opacidade da camada deixa o escolhido em 50%
        pilha.append(pdk.Layer(
            "PolygonLayer", data=interativo.da_camada(celulas), id="pontos", filled=True,
            stroked=False, get_fill_color=[*escolhido, 2], opacity=0.5, pickable=True, get_polygon=quadrado))
    if imovel is not None and com_celulas:
        # O contorno do imóvel do CAR (veja camadas_do_imovel); no 3D, acima do bloco mais alto das
        # células que ele toca. O balão continua sendo o da célula
        altura = 0.0
        if em_3d:
            dele = celulas["celula"].isin(celulas_do_imovel(imovel, imovel.chave, uf)).to_numpy()
            altura = (float(relevo["altura"].to_numpy()[dele].max()) if dele.any() else 0.0) + ACIMA_DO_BLOCO
        pilha += camadas_do_imovel(imovel, altura)
    # No 3D, as estações e os números ficam no alto e sempre na frente: no chão, sumiriam dentro dos blocos
    posicao, na_frente = ((["Longitude", "Latitude", "altura"], {"parameters": {"depthCompare": "always"}})
                          if em_3d and "altura" in pontos else (["Longitude", "Latitude"], {}))
    pilha.append(camadas.estacoes(pontos, posicao, **na_frente))
    redes = [(tabela, id, cor) for tabela, id, cor in ((cemaden, "cemaden", interativo.COR_DO_CEMADEN),
                                                       (ana, "ana", interativo.COR_DA_ANA))
             if tabela is not None and not tabela.empty]
    for tabela, id, cor in redes:
        pilha.append(camadas.pluviometros(tabela, posicao, id=id, cor=cor, **na_frente))
    if escritos:
        # Na chuva, com a coluna "maior_do_grupo" (veja com_o_maior_do_grupo)
        escritas = pd.concat([pontos, *(tabela for tabela, _, _ in redes)], ignore_index=True) if redes else pontos
        pilha += camadas.rotulos_dos_valores(escritas, posicao, **na_frente)
    if "angulo" in pontos:
        # As setas do vento, ao lado de cada estação
        setas = pdk.Layer("TextLayer", data=pontos.dropna(subset=["angulo"]).assign(seta="↑"),
                          get_position=["Longitude", "Latitude"], get_text="seta", get_angle="angulo",
                          get_size=22, get_color=[25, 25, 25], get_pixel_offset=[18, 0])
        # Como a imagem acima: passado no construtor, o "↑" viraria expressão ("@@=↑") e a seta não sairia
        setas.character_set = "↑"
        pilha.append(setas)
    visao = visao_inicial(recorte) if imovel is None else visao_do_imovel(imovel, em_3d)
    visao = pdk.ViewState(**visao, **(VISAO_3D if em_3d else {}))
    return camadas.deck(pilha, visao, st.session_state.get("fundo_interativo", True))


def legenda_do_risco(vertical: bool = False) -> str:
    # Do mais alto para o mais baixo; na vertical, uma classe por linha, como numa escala
    item = "display:flex;align-items:center;margin-bottom:0.3rem" if vertical else \
        "display:inline-flex;align-items:center;margin-right:1.1rem"
    itens = "".join(f'<span style="{item}">'
                    f'<span style="width:0.9rem;height:0.9rem;border-radius:2px;margin-right:0.35rem;'
                    f'background:{cor}"></span>{rotulo}</span>'
                    for cor, rotulo in zip(reversed(config.CORES_RISCO), reversed(config.ROTULOS_RISCO)))
    return f'<div style="font-size:{"0.8rem;color:#e0e0e0" if vertical else "0.85rem"}">{itens}</div>'


def escala_no_mapa(chave: str, conteudo: str) -> None:
    # A escala no canto de baixo à direita do mapa interativo, por cima dele e acima dos créditos do
    # mapa de fundo. É um bloco de altura zero logo depois do mapa, com o conteúdo puxado para cima
    # (medido no Streamlit 1.64: o pé da escala fica uns 48 px acima do pé do mapa); não recebe o
    # mouse, para o mapa continuar respondendo embaixo. Na tela cheia do mapa, só aparece num bloco
    # tela_cheia_* (veja ESTILO_DA_TELA_CHEIA)
    with st.container(key=chave):
        st.markdown(
            f"<style>.st-key-{chave} {{position: relative; height: 0; margin-bottom: -1rem; z-index: 3}}"
            f".st-key-{chave} [data-testid='stElementContainer'] {{position: absolute; right: 10px; "
            f"bottom: calc(1rem + 64px); width: auto !important; pointer-events: none}}</style>"
            f"<div style='background: rgba(14, 17, 23, 0.72); border-radius: 6px; padding: 6px 8px'>"
            f"{conteudo}</div>", unsafe_allow_html=True)


# A tela cheia dos mapas dos Raios (pedido de 14/12/2026). O botão de tela cheia do Streamlit não usa a
# do navegador: só prende o mapa por cima da página (position: fixed e z-index 1000050, medidos no
# Streamlit 1.64), e o resto fica atrás dele. Num bloco tela_cheia_*, com o mapa dele em tela cheia, a
# linha do tempo (o bloco linha_do_tempo_*) vai para o alto do mapa e a escala (escala_no_mapa), para
# o canto de baixo, acima dos créditos do mapa de fundo; fora da tela cheia, nada muda. O Streamlit não
# marca o elemento em tela cheia: o sinal é o botão de sair dela, que só existe aí. Se um Streamlit
# novo o mudar, a linha do tempo e a escala só deixam de aparecer na tela cheia. Num bloco desses, só
# o mapa pode ter tela cheia: a de uma tabela ou de uma imagem traria a linha do tempo junto
NA_TELA_CHEIA = ("[class*='st-key-tela_cheia_']:has([data-testid='stFullScreenFrame'] "
                 "button[aria-label='Close fullscreen'])")
ACIMA_DA_TELA_CHEIA = 1000060
# Uma caixa por cima do mapa em tela cheia, com o fundo do tema: o inverso da cor das letras (claras no
# tema escuro, escuras no claro), quase opaco. Num navegador sem essa conta de cores, o fundo do escuro
CAIXA_NA_TELA_CHEIA = (f"z-index: {ACIMA_DA_TELA_CHEIA}; padding: 8px 12px; border-radius: 8px; "
                       "background: rgba(14, 17, 23, 0.85); "
                       "background: rgb(from currentColor calc(255 - r) calc(255 - g) calc(255 - b) / 0.85)")
LINHA_NA_TELA_CHEIA = ("position: fixed; top: 12px; left: 16px; right: 72px; width: auto !important; "
                       + CAIXA_NA_TELA_CHEIA)
ESTILO_DA_TELA_CHEIA = f"""<style>
{NA_TELA_CHEIA} [class*='st-key-linha_do_tempo_'] {{{LINHA_NA_TELA_CHEIA}}}
{NA_TELA_CHEIA} [class*='st-key-escala_'] {{z-index: {ACIMA_DA_TELA_CHEIA}}}
{NA_TELA_CHEIA} [class*='st-key-escala_'] [data-testid='stElementContainer'] {{
    position: fixed; right: 16px; bottom: 48px}}
</style>"""


# O mapa à esquerda e as informações num painel à direita, como no painel de clima da Aprosoja/MS: no
# Mapa de camadas desde 16/12/2026, na página Raios desde 17/12/2026. À esquerda, os filtros, a linha
# do tempo e o mapa; os dois lados com a altura da tela: a página não rola, o mapa (num bloco
# caixa_do_mapa_*) ocupa o que sobra embaixo dos filtros e o painel rola sozinho. Os contêineres do
# Streamlit são itens flex com `flex: 1 1 0%`, que ignoram a altura: sem o `flex: none`, os dois lados
# ficavam com a altura do conteúdo. Todo bloco do lado do mapa que tem a caixa dentro (o do fragmento,
# o da tela cheia) cresce com ela. A imagem do boletim cabe na altura da caixa, com a régua embaixo, e
# a caixa dela desce até 260 px, e não 380, para a régua não passar da tela. A gaveta das retiradas,
# que flutua por cima das outras páginas (ESTILO_DA_GAVETA), fica parada dentro do painel
PROPORCAO_DO_MAPA_E_PAINEL = [0.65, 0.35]
ESTILO_DO_MAPA_E_PAINEL = """<style>
.stMainBlockContainer {padding-top: 3.4rem; padding-bottom: 0}
[class*="st-key-lado_do_mapa_"], [class*="st-key-painel_ao_lado_"] {flex: none !important;
    height: calc(100dvh - 4.4rem) !important; min-height: 620px; flex-wrap: nowrap}
[class*="st-key-lado_do_mapa_"] div:has([class*="st-key-caixa_do_mapa_"]),
[class*="st-key-caixa_do_mapa_"] {flex: 1 1 0 !important; min-height: 380px; display: flex; flex-direction: column}
[class*="st-key-caixa_do_mapa_"] > [data-testid="stElementContainer"]:has([data-testid="stImage"]) {flex: 1 1 0;
    min-height: 0}
[class*="st-key-caixa_do_mapa_"] > [data-testid="stElementContainer"]:has([data-testid="stImage"]) :is(
    [data-testid="stFullScreenFrame"], [data-testid="stFullScreenFrame"] > div, [data-testid="stImage"],
    [data-testid="stImageContainer"]) {height: 100%; min-height: 0; width: 100%; justify-content: center}
[class*="st-key-caixa_do_mapa_"] > [data-testid="stElementContainer"] [data-testid="stImage"] img {
    max-height: 100%; width: auto !important; max-width: 100%; object-fit: contain}
[class*="st-key-regua_caixa_do_mapa_"] {flex: none !important}
[class*="st-key-lado_do_mapa_"] div:has([class*="st-key-caixa_do_mapa_"] > [data-testid="stElementContainer"] img),
[class*="st-key-caixa_do_mapa_"]:has(> [data-testid="stElementContainer"] img) {min-height: 260px}
[class*="st-key-painel_ao_lado_"] {overflow-y: auto; overflow-x: hidden; padding-right: 0.5rem; scrollbar-width: thin}
[class*="st-key-painel_ao_lado_"] [class*="st-key-gaveta_retiradas_"] {position: static; width: auto !important;
    max-height: none; overflow: visible; padding: 0; z-index: auto}
[class*="st-key-painel_ao_lado_"] [class*="st-key-gaveta_retiradas_"] details {box-shadow: none}
.cab-painel {background: linear-gradient(135deg, #0d3b5e 0%, #12507a 100%); color: #fff; border-radius: 10px;
    padding: 14px 18px 14px}
.cab-painel .cab-sobre {font-size: 0.72rem; letter-spacing: 0.08em; text-transform: uppercase; color: #9fd0f0;
    font-weight: 600}
.cab-painel .cab-titulo {font-size: 1.45rem; font-weight: 700; line-height: 1.25; margin-top: 2px}
.cab-painel .cab-quando {font-size: 0.86rem; margin-top: 8px; display: flex; align-items: center; gap: 8px}
.cab-painel .cab-detalhe {font-size: 0.82rem; color: #cfe6f5; margin-top: 2px}
.cab-painel .cab-ponto {width: 9px; height: 9px; border-radius: 50%; background: #9fb3c2; flex: none}
.cab-painel .cab-ponto.ao-vivo {background: #4ade80; box-shadow: 0 0 0 0 rgba(74, 222, 128, 0.7);
    animation: pulso-painel 2s infinite}
@keyframes pulso-painel {70% {box-shadow: 0 0 0 7px rgba(74, 222, 128, 0)} 100% {box-shadow: 0 0 0 0 rgba(74, 222, 128, 0)}}
.num-painel-titulo {font-size: 0.8rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em;
    opacity: 0.65; margin: 2px 0 6px}
.num-painel {display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
    border: 1px solid rgba(128, 128, 128, 0.28); border-radius: 10px; overflow: hidden}
.num-painel .num {padding: 10px 14px; border-right: 1px solid rgba(128, 128, 128, 0.2);
    border-bottom: 1px solid rgba(128, 128, 128, 0.2); margin: 0 -1px -1px 0}
.num-painel .num-rotulo {font-size: 0.78rem; opacity: 0.7}
.num-painel .num-valor {font-size: 1.45rem; font-weight: 700; line-height: 1.3}
.num-painel .num-valor small {font-size: 0.85rem; font-weight: 600; opacity: 0.8}
.num-painel .num-sub {font-size: 0.74rem; opacity: 0.6; line-height: 1.25}
.dica-painel {border: 1px dashed rgba(128, 128, 128, 0.45); border-radius: 10px; padding: 12px 14px;
    font-size: 0.86rem; opacity: 0.8}
</style>"""


def mapa_e_painel(chave: str) -> tuple[DeltaGenerator, DeltaGenerator]:
    # O lado do mapa (lado_do_mapa_<chave>) e o painel à direita (painel_ao_lado_<chave>); o mapa vai
    # num bloco caixa_do_mapa_*, dentro do lado
    st.html(ESTILO_DO_MAPA_E_PAINEL)
    esquerda, direita = st.columns(PROPORCAO_DO_MAPA_E_PAINEL, gap="medium")
    return (esquerda.container(key=f"lado_do_mapa_{chave}", gap="small"),
            direita.container(key=f"painel_ao_lado_{chave}"))


def filtros_do_mapa(lado: DeltaGenerator, chave: str) -> DeltaGenerator:
    # Os filtros lado a lado em cima do mapa, cada um com a largura dele, quebrando a linha numa tela
    # estreita
    return lado.container(horizontal=True, gap="small", vertical_alignment="bottom", key=f"filtros_{chave}")


def cartao_do_painel(sobre: str, titulo: str, estado: str, ao_vivo: bool, detalhe: str = "") -> str:
    # O cartão do alto do painel, no lugar do título da página: ao vivo (o ponto verde pulsando) ou o
    # quadro mostrado, e uma linha de detalhe
    ponto = "cab-ponto ao-vivo" if ao_vivo else "cab-ponto"
    return (f'<div class="cab-painel"><div class="cab-sobre">{html.escape(sobre)}</div>'
            f'<div class="cab-titulo">{html.escape(titulo)}</div>'
            f'<div class="cab-quando"><span class="{ponto}"></span>{html.escape(estado)}</div>'
            + (f'<div class="cab-detalhe">{html.escape(detalhe)}</div>' if detalhe else "") + "</div>")


def numeros_do_painel(numeros: list[tuple[str, str, str]], titulo: str, colunas: int | None = None) -> str:
    # Os cartões dos números, em grade, como os da Aprosoja/MS: (rótulo, valor, complemento). O valor já
    # vem em HTML (com a unidade em <small>); o rótulo e o complemento, que trazem nomes de estações, são
    # escapados. Com `colunas`, todos numa linha (os quatro níveis do risco), e não quantos couberem
    cartoes = "".join(f'<div class="num"><div class="num-rotulo">{html.escape(rotulo)}</div>'
                      f'<div class="num-valor">{valor}</div>'
                      f'<div class="num-sub" title="{html.escape(sub)}">{html.escape(sub)}</div></div>'
                      for rotulo, valor, sub in numeros)
    grade = f' style="grid-template-columns: repeat({colunas}, minmax(0, 1fr))"' if colunas else ""
    return f'<div class="num-painel-titulo">{html.escape(titulo)}</div><div class="num-painel"{grade}>{cartoes}</div>'


def dica_do_painel(texto: str) -> str:
    return f'<div class="dica-painel">{html.escape(texto)}</div>'


def barra_no_mapa(chave: str, paleta: str, niveis: tuple, unidade: str) -> None:
    imagem = base64.b64encode(barra_de_escala(paleta, niveis, unidade, vertical=True)).decode()
    escala_no_mapa(chave, f"<img src='data:image/png;base64,{imagem}' style='height: 300px; display: block'>")


# Os gráficos que abrem no clique dos mapas interativos (a estação ou o ponto) navegam como os das
# séries: arrastar move e Shift+roda aproxima, só no tempo, e o cursor aponta o instante mais
# próximo, com a régua e o balão. Sem o Shift, a roda aproximaria em vez de rolar a página.
def _eixo_do_tempo(campo: str, por_dia: bool = False) -> alt.X:
    # Hora em cima e data embaixo; por dia, só a data, com uma marca por dia
    formato = ("[timeFormat(datum.value, '%d/%m')]" if por_dia
               else "[timeFormat(datum.value, '%H:%M'), timeFormat(datum.value, '%d/%m')]")
    return alt.X(f"{campo}:T", title=None, axis=alt.Axis(
        grid=True, gridOpacity=0.25, labelAngle=0, labelExpr=formato, labelFontSize=FONTE_DOS_EIXOS,
        tickCount="day" if por_dia else alt.Undefined))


def _quando_no_balao(campo: str, por_dia: bool = False) -> alt.Tooltip:
    return alt.Tooltip(f"{campo}:T", title="Dia" if por_dia else "Hora",
                       format="%d/%m/%Y" if por_dia else "%d/%m %H:%M")


def ponto_clicado(celulas: pd.DataFrame, celula: int, uf: str) -> tuple[pd.Series, float, float] | None:
    escolhida = celulas[celulas["celula"] == celula]
    if escolhida.empty:
        return None
    grade = grade_do_ponto(uf)
    return escolhida.iloc[0], float(np.ravel(grade.lon)[celula]), float(np.ravel(grade.lat)[celula])


# O imóvel do CAR (ou o ponto informado) na barra lateral: nos três mapas, o painel dele abre
# embaixo do mapa, com as células que ele toca. Nas variáveis e na chuva, a média das células;
# no risco, o pior nível delas
def na_tabela(decimais: int, unidade: str) -> Callable[[pd.DataFrame], str]:
    return lambda dele: car.resumo_curto(dele["valor"], decimais, unidade)


def risco_na_tabela(dele: pd.DataFrame) -> str:
    pior = int(dele["nivel"].max())
    return f"{config.ROTULOS_RISCO[pior]} ({pior} de 3)"


def paineis_dos_imoveis(imovel: car.Imovel, celulas: pd.DataFrame, uf: str, nome_do_valor: str,
                        valor: Callable[[pd.DataFrame], str], painel: Callable[[car.Imovel], None], chave: str,
                        com_grafico: bool = True) -> None:
    # Um imóvel (ou o ponto): o painel dele. Vários (car.juntos): uma tabela com o valor de cada um no
    # mapa e, embaixo, o painel do que for escolhido na lista (no mapa de camadas, sem gráfico)
    if not imovel.partes:
        painel(imovel)
        return
    linhas = []
    for parte in imovel.partes:
        dele = celulas[celulas["celula"].isin(celulas_do_imovel(parte, parte.chave, uf))]
        linhas.append({"Imóvel": parte.titulo, "Município": parte.municipio, "Área": parte.detalhe,
                       nome_do_valor: valor(dele) if not dele.empty else f"fora de {uf}"})
    st.subheader(f"{len(imovel.partes)} imóveis")
    st.dataframe(pd.DataFrame(linhas), hide_index=True, width="stretch")
    st.caption("O valor de cada imóvel no mapa: nas células da grade que ele toca, a média e, entre parênteses, a "
               "faixa (no risco, o pior nível)." + (" O gráfico vai embaixo, do imóvel escolhido na lista." if com_grafico
                                                  else ""))
    posicao = st.selectbox("Gráfico do imóvel" if com_grafico else "Imóvel em detalhe", range(len(imovel.partes)),
                           key=f"{chave}_{imovel.chave}",
                           format_func=lambda indice: imovel.partes[indice].titulo)
    painel(imovel.partes[posicao])


def celulas_dele(celulas: pd.DataFrame, imovel: car.Imovel, uf: str) -> pd.DataFrame | None:
    dele = celulas[celulas["celula"].isin(celulas_do_imovel(imovel, imovel.chave, uf))]
    if dele.empty:
        st.warning(f"**{imovel.titulo}** não toca nenhuma célula de {uf}: fica fora do estado, ou a latitude e "
                   "a longitude vieram trocadas (a latitude vem primeiro).")
        return None
    return dele


def coordenadas_das_celulas(dele: pd.DataFrame, uf: str) -> tuple[np.ndarray, np.ndarray]:
    grade = grade_do_ponto(uf)
    indices = dele["celula"].to_numpy()
    return np.ravel(grade.lon)[indices], np.ravel(grade.lat)[indices]


def mais_perto_do_centro(dele: pd.DataFrame, imovel: car.Imovel) -> pd.Series:
    lon, lat = imovel.centro
    return dele.iloc[int(np.argmin(np.hypot(dele["Longitude"] - lon, dele["Latitude"] - lat)))]


def cabecalho_do_imovel(imovel: car.Imovel, dele: pd.DataFrame, linha_do_valor: str, uf: str, conta: str) -> None:
    lon, lat = imovel.centro
    perto = mais_perto_do_centro(dele, imovel)
    lado = 2 * grade_do_ponto(uf).meio_passo[1] * interativo.METROS_POR_GRAU / 1000
    coordenadas = f"{abs(lat):.2f}° S, {abs(lon):.2f}° O".replace(".", ",")
    st.subheader(f"{imovel.titulo} · {perto['titulo']} · {coordenadas}")
    st.markdown(linha_do_valor)
    quantas = f"{len(dele)} {'célula' if len(dele) == 1 else 'células'} da grade de ~{lado:.0f} km"
    de_onde = "do ponto" if imovel.ponto else "do centro do imóvel"
    # Na previsão a célula não sai das estações, e a mais próxima não entra
    estacao = (f" Estação mais próxima {de_onde}: **{perto['mais_proxima']}**, a {perto['km']:.0f} km."
               if "mais_proxima" in perto else "")
    st.caption(" · ".join(parte for parte in (imovel.detalhe, quantas) if parte) + f".{estacao} {conta}")


@st.cache_data(show_spinner="Lendo o arquivo do imóvel", max_entries=3)
def camadas_do_car(arquivos: tuple[tuple[str, bytes], ...]) -> tuple[dict[str, tuple[gpd.GeoDataFrame, list[str]]],
                                                                     list[str]]:
    # As camadas com desenho, cada uma com os rótulos dos imóveis, e o que ficou de fora, com o porquê
    fontes, de_fora = car.fontes(list(arquivos))
    lidas = {}
    for nome, fonte in fontes.items():
        try:
            tabela = car.ler(fonte)
        except car.ErroDoArquivo as erro:
            de_fora.append(f"{nome}: {erro}")
            continue
        if tabela.empty:
            de_fora.append(f"{nome}: sem nenhum desenho")
            continue
        lidas[nome] = (tabela, car.rotulos(tabela))
    return lidas, de_fora


def imovel_da_barra() -> car.Imovel | None:
    # Na barra lateral: as coordenadas de um ponto ou os arquivos do imóvel (um ou vários imóveis do
    # mesmo arquivo, car.juntos), com o tipo de cada arquivo reconhecido pelo conteúdo. O arquivo fica
    # só na memória: não é gravado
    # O nome na barra é "Geolocalização" (pedido de 02/12/2026), para o ponto e para o imóvel do CAR
    entrada = st.radio("Geolocalização", ["Nenhum", "Coordenadas", "Arquivos"], horizontal=True,
                       key="imovel_entrada",
                       help="Para ver as condições num ponto ou num imóvel do CAR: nos mapas aparece o ponto ou o "
                            "contorno do imóvel, e o painel dele abre embaixo do mapa. O arquivo fica só na "
                            "memória: não é gravado.")
    imovel = None
    if entrada == "Arquivos":
        # Sem filtro de extensão: o tipo sai do conteúdo, e o que não for mapa fica de fora com aviso
        arquivos = st.file_uploader("Arquivos do imóvel", accept_multiple_files=True, key="imovel_arquivos",
                                    help="Shapefile (o .zip do SICAR, ou o .shp com o .dbf, o .shx e o .prj), "
                                         "GeoJSON, GeoPackage, KML ou KMZ, soltos ou num .zip. O tipo de cada um é "
                                         "reconhecido pelo conteúdo.")
        if arquivos:
            try:
                lidas, de_fora = camadas_do_car(tuple((arquivo.name, arquivo.getvalue()) for arquivo in arquivos))
            except car.ErroDoArquivo as erro:
                st.error(str(erro))
                lidas, de_fora = {}, []
            if de_fora:
                st.caption("Ficou de fora: " + "; ".join(de_fora) + ".")
            if not lidas:
                st.error("Nenhum mapa com desenho no que veio. Valem shapefile (com o .shp, o .shx e o .dbf), "
                         "GeoJSON, GeoPackage, KML e KMZ.")
            else:
                nomes = sorted(lidas)
                if len(nomes) == 1:
                    camada = nomes[0]
                    st.caption(f"Reconhecido: **{camada}**.")
                else:
                    camada = st.selectbox(
                        "Camada", nomes, index=nomes.index(car.camada_padrao(nomes)), key="imovel_camada",
                        help="Uma por arquivo (o GeoPackage e o KML podem ter várias), com o tipo reconhecido entre "
                             "parênteses. Do SICAR, a da área do imóvel vem primeiro.")
                tabela, rotulos = lidas[camada]
                # Um ou vários de uma vez (pedido de 02/12/2026): o mapa mostra todos, e embaixo dele vai
                # uma tabela com o valor de cada um e o gráfico do que for escolhido
                posicoes = [0] if len(tabela) == 1 else st.multiselect(
                    f"Imóveis ({len(tabela)} no arquivo)", range(len(tabela)), default=[0],
                    format_func=rotulos.__getitem__, key=f"imoveis_escolhidos_{camada}",
                    placeholder="Escolha um ou mais imóveis",
                    help="Um ou mais. Digite parte do código do CAR para procurar. Com vários, o mapa mostra todos, "
                         "e embaixo dele vai uma tabela com o valor de cada um e o gráfico do que for escolhido.")
                imovel = car.juntos([car.imovel_da_linha(tabela, posicao) for posicao in posicoes])
    elif entrada == "Coordenadas":
        texto = st.text_input("Latitude e longitude", key="imovel_coordenadas", placeholder="-20.4697, -54.6201",
                              help="A latitude primeiro, como sai do Google Maps, com ponto ou vírgula decimal; ou "
                                   "em graus, minutos e segundos: 20°28'11\" S 54°37'12\" O.")
        if texto.strip():
            try:
                imovel = car.imovel_do_ponto(*car.ler_coordenadas(texto))
            except ValueError as erro:
                st.error(str(erro))
    # Imóvel novo: a escolha de antes (o ponto ou a estação clicada) sai, e o painel dele fica sozinho
    chave = imovel.chave if imovel is not None else None
    if chave != st.session_state.get("imovel_chave"):
        for nome in ESCOLHAS_INTERATIVAS:
            st.session_state.pop(nome, None)
        st.session_state["imovel_chave"] = chave
    return imovel


def chave_do_mapa(nome: str, em_3d: bool = False, imovel: car.Imovel | None = None) -> str:
    # Uma chave para cada modo e para cada imóvel: depois que a pessoa mexe no mapa, o Streamlit
    # guarda a câmera, e sem a chave nova o mapa não inclinaria, não voltaria a ficar plano nem
    # abriria no imóvel novo
    return nome + ("_3d" if em_3d else "") + (f"_{imovel.chave}" if imovel is not None else "")


def com_o_maior_do_grupo(*pares: tuple[pd.DataFrame, pd.Series]) -> list[pd.DataFrame]:
    # Pedido da equipe (24/11/2026): com o estado inteiro na tela, o agrupamento de 15 km do boletim
    # (mapas.o_maior_de_cada_grupo, as redes juntas); aproximando, o número de cada estação.
    # camadas.rotulos_dos_valores escreve em metros o de quem não é o maior do grupo. `pares`: os
    # pontos de cada rede e a série dos valores, pelo nome da estação
    juntos = pd.concat(
        [tabela[["Longitude", "Latitude"]].assign(valor=tabela["Estação"].map(serie).to_numpy(dtype=float))
         for tabela, serie in pares], ignore_index=True)
    maior = juntos.index.isin(mapas.o_maior_de_cada_grupo(juntos, "valor", config.AGRUPAR_CHUVA_KM).index)
    marcados, comeco = [], 0
    for tabela, _ in pares:
        marcados.append(tabela.assign(maior_do_grupo=maior[comeco:comeco + len(tabela)]))
        comeco += len(tabela)
    return marcados


def da_rede(valores: pd.Series, rede: str) -> pd.Series:
    # Só as estações de uma rede ("INMET", "CEMADEN", "ANA"), pelo começo do nome
    return valores[[mapas.rede(nome) == rede for nome in valores.index]]


# =====================================================
# PÁGINAS DO OBSERVADO: MAPAS, CHUVA E RISCO DE FOGO
# =====================================================
VISTAS_DO_MAPA = ("Navegável", "Boletim")
MODOS_DA_CHUVA = ("Acumulado", "Hora a hora", "Por dia")
MAPAS_DO_PERIODO_NO_RISCO = ("Pior nível", "Horas em risco alto")


def texto_do_periodo(intervalo: tuple) -> str:
    return (f"{intervalo[0]:%d/%m/%Y}" if intervalo[0] == intervalo[1]
            else f"{intervalo[0]:%d/%m/%Y} a {intervalo[1]:%d/%m/%Y}")


def sem_token() -> None:
    if config.TOKEN_INMET in ("", config.TOKEN_EXEMPLO):
        st.error("Token do INMET não configurado. Preencha `TOKEN_INMET` no arquivo `.env` e recarregue a página.")
        st.stop()


def numeros_da_variavel(produto: variaveis.Produto | previsao.MapaPrevisto,
                        valores: pd.Series) -> list[tuple[str, str, str]]:
    # Os cartões do painel: a maior e a menor medida, com a estação, e a média delas, do estado e sem
    # as retiradas, como no mapa. Na previsão, o valor do modelo no ponto de cada estação
    medidas = valores.dropna()
    if medidas.empty:
        return []

    def com_unidade(numero: float) -> str:
        return f"{numero_br(numero, produto.decimais)} <small>{html.escape(produto.unidade)}</small>"

    return [("Maior", com_unidade(medidas.max()), str(medidas.idxmax())),
            ("Menor", com_unidade(medidas.min()), str(medidas.idxmin())),
            ("Média das estações", com_unidade(medidas.mean()), f"de {inteiro_br(len(medidas))} estações")]


def numeros_da_chuva(valores: pd.Series) -> list[tuple[str, str, str]]:
    # Os cartões do painel, como os da chuva no Mapa de camadas: a maior chuva e quantas estações
    # tiveram 1 mm ou mais, do estado e sem as retiradas, como no mapa
    medidas = valores.dropna()
    if medidas.empty:
        return []
    return [("Maior chuva", f"{numero_br(medidas.max(), 1)} <small>mm</small>", str(medidas.idxmax())),
            ("Estações com chuva", inteiro_br(int((medidas >= 1).sum())),
             f"de {inteiro_br(len(medidas))}, com 1 mm ou mais")]


def numeros_do_risco(niveis: pd.Series) -> list[tuple[str, str, str]]:
    # Os cartões do painel: quantas estações do estado (sem as retiradas, como no mapa) em cada nível,
    # do alto para o sem condição, com o quadrado na cor do nível, como na legenda
    niveis = pd.to_numeric(niveis, errors="coerce").dropna().astype(int)
    if niveis.empty:
        return []
    total = f"de {inteiro_br(len(niveis))} estações"
    return [(rotulo, f'<span style="display:inline-block;width:0.75rem;height:0.75rem;border-radius:2px;'
                     f'background:{cor};margin-right:0.4rem"></span>{inteiro_br(int((niveis == nivel).sum()))}', total)
            for nivel, (rotulo, cor) in reversed(list(enumerate(zip(config.ROTULOS_RISCO, config.CORES_RISCO))))]


# =====================================================
# MAPAS INTERATIVOS DA PREVISÃO
# =====================================================
def numero_br(valor: float, casas: int, com_sinal: bool = False) -> str:
    return f"{valor:{'+' if com_sinal else ''}.{casas}f}".replace(".", ",")


# =====================================================
# RAIOS (GOES-19 GLM)
# =====================================================
ATUALIZACAO_DOS_RAIOS = 60     # segundos
ATRASO_ACEITO_DOS_RAIOS = timedelta(minutes=10)


def inteiro_br(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


@st.cache_data(ttl=ATUALIZACAO_DOS_RAIOS, show_spinner=False, max_entries=6)
def carregar_raios_recentes(minuto: str) -> tuple[pd.DataFrame, pd.Timestamp | None, datetime]:
    # Um cache por minuto: quem abre a página no mesmo minuto não consulta o banco de novo. Um momento
    # passado (no Mapa de camadas) lê só os minutos dele, em carregar_raios_do_quadro
    agora = datetime.now(config.FUSO_UTC)
    flashes, ultimo = fonte.raios_recentes(agora - timedelta(hours=raios.HORAS_DO_GRAFICO), agora)
    return flashes, ultimo, agora


@st.cache_data(ttl=300, show_spinner=False, max_entries=20)
def carregar_raios_do_periodo(inicio: datetime, fim: datetime) -> tuple[pd.DataFrame, pd.DataFrame]:
    return fonte.raios_do_periodo(inicio, fim)


@st.cache_data(ttl=300, show_spinner=False)
def carregar_alcance_dos_raios() -> tuple:
    return fonte.alcance_dos_raios()


# Um quadro da linha do tempo do Agora quase não muda depois que passa (um arquivo atrasado entra em
# até 5 min); o dos últimos minutos muda de chave a cada minuto. Tocando de 5 em 5 min, as 24 h são
# 288 quadros, cada um com uma consulta pequena
@st.cache_data(ttl=300, show_spinner=False, max_entries=64)
def carregar_raios_do_quadro(inicio: datetime, fim: datetime) -> pd.DataFrame:
    return fonte.raios_da_caixa(inicio, fim)


# O play das linhas do tempo dos raios (pedido de 04/12/2026): tocando, o quadro se refaz sozinho a
# cada tantos segundos e anda um passo. Ligar e desligar refaz a página inteira: é quando o
# Streamlit liga ou desliga o "rodar sozinho" de um fragmento (o navegador zera os timers a cada
# página inteira). Fora do mapa que toca (outra vista, outro mapa ou outra página), o play para.
# Abaixo de ~0,6 s por quadro o servidor não acompanha: em 0,2 s, saía ~1 quadro por segundo, e
# alguns fora de ordem (medido em 17/11/2026, o dia mais cheio, no painel de teste)
RITMOS_DE_HORA = {"Lento": 3.0, "Normal": 2.0, "Rápido": 1.0}
RITMOS_DE_MINUTOS = {"Lento": 1.0, "Normal": 0.8, "Rápido": 0.6}


@dataclass(frozen=True)
class Play:
    # As chaves da Session State e as opções de uma linha do tempo com play
    tocando: str
    quando: str
    mostrado: str
    passo: str
    ritmo: str
    botao: str
    passos: dict          # o rótulo do passo e os minutos dele
    ritmos: dict          # para cada passo, a velocidade e os segundos por quadro
    padrao: str           # o passo de quem chega
    ajuda_do_passo: str
    pelo_fim: bool        # as paradas são o fim de cada quadro (o Agora), e não o começo (o Período)

    @property
    def no_fim(self) -> str:
        return f"{self.mostrado}_no_fim"


def linha_do_tempo_com_play(paradas: list, passo: str, tocando: bool, ritmo: str, play: Play,
                            com_play: bool = True, rotulo: Callable[[pd.Timestamp], str] | None = None) -> pd.Timestamp:
    # `rotulo`: o que a linha do tempo escreve de cada parada; sem ele, o trecho do passo
    estado = st.session_state
    # O passo ou a velocidade mudaram: a página inteira, para refazer as paradas e o ritmo do play
    if ((estado.get(play.passo) or play.padrao) != passo
            or (tocando and (estado.get(play.ritmo) or "Normal") != ritmo)):
        st.rerun()
    # Quem estava no último quadro e não arrastou a linha do tempo acompanha o fim (o Agora)
    arrastou = estado.get(play.quando) != estado.get(play.mostrado)
    no_fim = play.pelo_fim and estado.get(play.no_fim, True) and not arrastou
    # Sempre pela Session State: com as paradas novas (outro passo), o Streamlit trata a linha do tempo
    # como outra e, sem isto, ela voltaria para o começo
    estado[play.quando] = raios.parada_da_linha_do_tempo(paradas, estado.get(play.quando), play.pelo_fim, no_fim)
    if len(paradas) == 1:
        estado[play.mostrado] = paradas[0]
        estado[play.no_fim] = True
        return paradas[0]
    # O quadro que veio sozinho, e não de um clique no play ou na linha do tempo, anda um passo; depois
    # do último, volta ao primeiro: o play só para no botão (pedido de 14/12/2026)
    sozinho = not estado.get(play.botao) and estado[play.quando] == estado.get(play.mostrado)
    if tocando and sozinho:
        estado[play.quando] = raios.parada_seguinte(paradas, estado[play.quando])
    if com_play:
        botao, deslizante, de_quanto, velocidade = st.columns([1, 10, 2.5, 2.5], vertical_alignment="bottom")
        if botao.button("", icon=":material/pause:" if tocando else ":material/play_arrow:", key=play.botao,
                        help="Pausar" if tocando else "Tocar em looping: depois do último quadro, volta ao primeiro, "
                                                      "até você pausar (do começo, se estiver no fim)"):
            if not tocando and estado[play.quando] == paradas[-1]:
                estado[play.quando] = paradas[0]
            estado[play.tocando] = not tocando
            st.rerun()
    else:
        deslizante, de_quanto = st.columns([13.5, 2.5], vertical_alignment="bottom")
    de_quanto.selectbox("Passo", list(play.passos), index=list(play.passos).index(play.padrao), key=play.passo,
                        help=play.ajuda_do_passo)
    if com_play:
        ritmos = play.ritmos[passo]
        velocidade.selectbox("Velocidade", list(ritmos), index=list(ritmos).index("Normal"), key=play.ritmo,
                             help="; ".join(f"{nome}: um passo a cada {segundos:g} s".replace(".", ",")
                                            for nome, segundos in ritmos.items()) + ".")
    minutos = timedelta(minutes=play.passos[passo])

    def do_passo(marca: pd.Timestamp) -> str:
        comeco = marca - minutos if play.pelo_fim else marca
        return f"{comeco:%d/%m %H:%M} às {comeco + minutos:%H:%M}"

    with deslizante:
        st.html(_estilo_da_linha_do_tempo(play.quando, variaveis.marcas_dos_dias(paradas)))
        escolhida = st.select_slider("Quando", options=paradas, key=play.quando, format_func=rotulo or do_passo)
    estado[play.mostrado] = escolhida
    estado[play.no_fim] = escolhida == paradas[-1]
    return escolhida


# =====================================================
# OS RIOS (ANA)
# =====================================================
def fluviometricas() -> pd.DataFrame:
    # As fluviométricas da ANA com leitura no banco, sem o "ANA · " do nome: na página só há a ANA
    try:
        cadastro = _cadastro_ana()
    except fonte.ErroFonte:
        return pd.DataFrame(columns=fonte.COLUNAS_ESTACOES_ANA)
    delas = cadastro[cadastro["TIPO"] == fonte.FLUVIOMETRICA]
    return delas.assign(**{"Estação": delas["Estação"].map(mapas.sem_a_rede)}).reset_index(drop=True)


# Como a chuva da ANA: o coletor grava a cada hora
@st.cache_data(ttl=600, show_spinner=False)
def carregar_rios(inicio: datetime, fim: datetime) -> pd.DataFrame:
    try:
        return rios.juntar(fonte.rio_ana(fluviometricas(), inicio, fim))
    except fonte.ErroFonte:
        return pd.DataFrame(columns=rios.COLUNAS_DAS_LEITURAS)


def legenda_dos_rios(contagem: dict[str, int], titulo: str = "A cota em 24 h", sobre_o_mapa: bool = True,
                     janela: pd.Timedelta = rios.VARIACAO) -> str:
    itens = [("rgb({}, {}, {})".format(*rios.CORES[nome]), f"{rios.nome_da_tendencia(nome, janela)} ({quantas})")
             for nome, quantas in contagem.items() if quantas]
    return camadas.legenda(itens, titulo, sobre_o_mapa=sobre_o_mapa)


# =====================================================
# CICOE: O MAPA DE CAMADAS
# =====================================================
def _em_utc(momento) -> datetime:
    return pd.Timestamp(momento).tz_convert(config.FUSO_UTC).to_pydatetime()


def mascara_das_datas(inicio, fim, chaves: tuple[str, str] = ("inicio_camadas", "fim_camadas")) -> str:
    # As datas início e fim vazias mostram, em cinza, no lugar de "dd/mm/yyyy", as datas que valem sem
    # elas: 30 dias atrás e hoje (como a data de hoje no campo da data e hora, pedido de 30/11/2026). É
    # só a máscara: o campo continua vazio. Os pedaços do campo são do react-aria, que marca o pedaço
    # vazio com data-placeholder. `chaves`: as dos dois campos (os do Mapa de camadas ou os da página Rios)
    regras = []
    for chave, dia in zip(chaves, (inicio, fim)):
        if dia is None:
            continue
        vazio = f'.st-key-{chave} [data-placeholder="true"][data-type="{{}}"]'
        regras += [f'{vazio.format(pedaco)} {{ font-size: 0; }} {vazio.format(pedaco)}::after {{ content: "{texto}"; '
                   "font-size: 0.875rem; }"
                   for pedaco, texto in (("day", f"{dia:%d}"), ("month", f"{dia:%m}"), ("year", f"{dia:%Y}"))]
    return "<style>" + "".join(regras) + "</style>"
