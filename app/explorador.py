"""Explorador de séries temporais das estações automáticas do INMET, por estado.

Ferramenta de análise, separada dos produtos: aqui não se gera planilha nem mapa, se olha o dado
para entender tendências e conferir a qualidade da medição. Os produtos continuam sendo gerados
pelo main.py, e nada aqui altera o que eles produzem.

Para abrir:  streamlit run app/explorador.py
"""
import base64
import html
import io
import math
import sys
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field, fields
from datetime import date, datetime, timedelta
from pathlib import Path

# O streamlit coloca a pasta do script no sys.path, e não a raiz do projeto
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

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
from PIL import Image

from app import animacao
from app import boletim
from app import camadas
from app import car
from app import chuva as chuva_calc
from app import dados as coleta
from app import interativo
from app import previsao
from app import qualidade
from app import raios
from app import rios
from app import referencia
from app import risco
from app import servicos
from app import superficie
from app import variaveis
from modulos import arcgis, calculos, config, fonte, geotiff, gpkg, mapas, openmeteo, paletas, retiradas
from modulos.produtos import risco_fogo

# A API manda o vento em m/s; os produtos trabalham em km/h, e aqui seguimos a mesma unidade
CONVERSOES = {"VEN_VEL": 3.6, "VEN_RAJ": 3.6}
# Direção é ângulo: entre 350° e 10° o vento mal mudou, mas uma linha desceria o gráfico inteiro
COLUNAS_CIRCULARES = {"VEN_DIR"}
FAIXAS_VENTO = [(0, 10), (10, 20), (20, 30), (30, float("inf"))]
ROSAS_MAXIMAS = 6  # as das primeiras estações escolhidas: mais que isso e o painel vira só rosas
ROSAS_POR_LINHA = 2  # no painel ao lado do mapa: mais que isso e cada uma fica pequena demais para se ler
CORES_VENTO = ["#c6dbef", "#6baed6", "#2171b5", "#08306b"]  # sequencial: claro = fraco, escuro = forte
# Nomes curtos para o eixo dos mapas de calor da qualidade, onde os códigos da API não ajudam
NOMES_CURTOS = {
    "TEM_INS": "Temperatura", "TEM_MAX": "Temp. máx.", "TEM_MIN": "Temp. mín.", "PTO_INS": "Orvalho",
    "UMD_INS": "Umidade", "UMD_MAX": "Umid. máx.", "UMD_MIN": "Umid. mín.", "CHUVA": "Chuva",
    "RAD_GLO": "Radiação", "PRE_INS": "Pressão", "VEN_VEL": "Vento", "VEN_RAJ": "Rajada", "VEN_DIR": "Direção",
}
# Modos de agregação dos mapas. Cada um tem os seus produtos no catálogo (app/variaveis.py):
# a regra é da variável, não escolha de quem olha.
MODOS_MAPA = {"Hora a hora": variaveis.HORA, "Por dia": variaveis.DIA, "Período inteiro": variaveis.PERIODO}
# O gráfico não tem o período inteiro: um valor só não faz série no tempo.
MODOS_GRAFICO = {"Hora a hora": variaveis.HORA, "Por dia": variaveis.DIA}
DPI_MAPA = 150       # serve para a tela e para o PNG baixado: um desenho só, codificado uma vez
# O GIF é feito de dezenas de quadros: em 150 dpi cada um sairia com 1780 px e o arquivo
# passaria de 20 MB. Em 72 dpi o quadro tem 854 px — legível na tela e ~68 KB no GIF.
DPI_GIF = 72
MAPAS_POR_LINHA = 3  # acima disso cada mapa fica estreito demais para se lerem os valores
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
AJUDA_DAS_ESTACOES = ("Os pontos das estações que fizeram o mapa, com o valor de cada uma, em SIRGAS 2000 (EPSG:4674) "
                      "como o GeoTIFF: é pôr a camada sobre ele no QGIS ou no ArcGIS. Vêm também as estações dos "
                      "estados vizinhos, que firmam a borda (coluna uf). No QGIS a camada abre com os pontos pretos "
                      "de borda branca dos mapas; os rótulos com o valor já vêm prontos, é só ligá-los.")
METODO_DO_RISCO = ("Regra 30-30-30: temperatura, umidade e rajada das estações interpoladas separadas (IDW) na grade "
                   "dos produtos (~8 km), e a regra aplicada célula a célula; nos pixels, pelo vizinho mais próximo")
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
ALTURA_MAPA = 900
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

# O streamlit redireciona a saída dos módulos, e no Windows ela vai em cp1252: sem isto, o
# primeiro aviso com emoji (uma nova tentativa na API, por exemplo) derruba a tela inteira.
for _fluxo in (sys.stdout, sys.stderr):
    if hasattr(_fluxo, "reconfigure"):
        _fluxo.reconfigure(encoding="utf-8", errors="replace")

st.set_page_config(page_title="Painel Meteorológico", page_icon="🌡️", layout="wide")

# O Altair recusa, por padrão, mais de 5 mil linhas num gráfico — um limite pensado para
# caderno de notas, onde o dado fica embutido no arquivo. Aqui o spec vai pelo websocket e
# pesa cerca de 0,4 MB a cada 2,5 mil linhas. Doze estações numa semana de dado horário, com
# três séries cada, dão 6 mil linhas: sem isto a aba caía com MaxRowsError. O limite real é a
# legibilidade — trinta linhas no mesmo desenho já não se leem —, e não o tamanho do spec.
alt.data_transformers.enable("default", max_rows=20000)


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


def series_da_grandeza(tabela: pd.DataFrame, grandeza: str, modo: str):
    pedacos, usados = [], []
    for produto in variaveis.disponiveis(modo, variaveis.GRAFICO):
        if produto.grandeza != grandeza:
            continue
        largo = variaveis.no_tempo(produto, tabela, modo)
        if largo.empty:
            continue
        pedacos.append(largo.reset_index()
                       .melt("dt_local", var_name="Estação", value_name="valor")
                       .assign(Série=variaveis.rotulo_curto(produto)))
        usados.append(produto)
    if not pedacos:
        return pd.DataFrame(columns=["dt_local", "Estação", "valor", "Série"]), []
    return pd.concat(pedacos, ignore_index=True).dropna(subset=["valor"]), usados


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


def barras_do_acumulado(valores: pd.Series, unidade: str, quantas: int | None) -> alt.Chart:
    tabela = (valores.dropna().rename("valor").rename_axis("Estação").reset_index()
              .sort_values("valor", ascending=False, ignore_index=True))
    if quantas:
        # Só quem choveu: numa janela seca, quinze barras de 0,0 mm não dizem nada
        tabela = tabela[tabela["valor"] > 0].head(quantas)
    base = grafico(tabela)
    # labelOverlap=False obriga o eixo a escrever todos os nomes. Com pouca altura ele descarta
    # um sim, um não — e aí uma lista de 15 estações parece uma de 8.
    # labelLimit de 340 px cabe "CEMADEN · Campo Grande (Jardim Panamá)" inteiro, sem reticências
    eixo_estacao = alt.Y("Estação:N", sort="-x", title=None,
                         axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS, labelOverlap=False, labelLimit=340))
    # size, e não height: em barra deitada é ele que define a espessura. Com height a barra
    # engorda até preencher a faixa, e os nomes das estações ficam espremidos entre elas.
    barras = base.mark_bar(color="#2171b5", size=20).encode(
        x=alt.X("valor:Q", title=unidade,
                axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS, titleFontSize=13,
                              tickCount=8)),
        y=eixo_estacao,
        tooltip=[alt.Tooltip("Estação:N"), alt.Tooltip("valor:Q", title=unidade, format=".1f")])
    numeros = base.mark_text(align="left", dx=6, color="#d0d0d0", fontSize=FONTE_DOS_ROTULOS).encode(
        x=alt.X("valor:Q"), y=eixo_estacao, text=alt.Text("valor:Q", format=".1f"))
    # Altura por estação, mais uma folga para o eixo de baixo: é o que garante espaço para cada
    # nome. Com altura fixa, três estações ficavam espremidas e quinze viravam oito.
    return (barras + numeros).properties(height=34 * len(tabela) + 60)


def cascata_da_chuva(barras: pd.DataFrame, por_dia: bool, titulo: str = "", teto: float | None = None,
                     altura: int = 300) -> alt.Chart:
    ordem = list(barras.sort_values("ordem")["Passo"].unique())
    base = grafico(barras).encode(
        x=alt.X("Passo:N", title=None, sort=ordem, axis=alt.Axis(labelAngle=-45, labelFontSize=FONTE_DOS_EIXOS)))
    desenho = base.mark_bar(size=14 if por_dia else 8).encode(
        y=alt.Y("base:Q", title="Chuva (mm)",
                axis=alt.Axis(grid=True, gridOpacity=0.25, format=".1f", labelFontSize=FONTE_DOS_EIXOS),
                # Uma folga acima do teto, para o número da barra mais alta caber
                scale=alt.Scale(domain=[0, teto * 1.12]) if teto else alt.Undefined),
        y2="topo:Q",
        color=alt.Color("tipo:N", title=None,
                        scale=alt.Scale(domain=["passo", "total"], range=["#6baed6", "#08306b"]),
                        legend=None),
        tooltip=[alt.Tooltip("Estação:N"), alt.Tooltip("Passo:N", title="Quando"),
                 alt.Tooltip("valor:Q", title="Chuva (mm)", format=".1f"),
                 alt.Tooltip("topo:Q", title="Acumulado (mm)", format=".1f")])
    # O número vai em cima da barra, e só onde choveu: a hora seca é a maioria das horas, e um
    # "0.0" em cada uma cobriria justamente as barras que interessam.
    numeros = (base.transform_filter(alt.datum.valor > 0)
               .mark_text(baseline="bottom", dy=-4, fontSize=FONTE_DOS_ROTULOS, color="#d0d0d0")
               .encode(y=alt.Y("topo:Q"), text=alt.Text("valor:Q", format=".1f")))
    return (desenho + numeros).properties(height=altura, title=titulo)


def rosa_dos_ventos(tabela: pd.DataFrame, nome_estacao: str):
    dados = tabela[tabela["Estação"] == nome_estacao].dropna(subset=["VEN_DIR", "VEN_VEL"])
    setores = ((dados["VEN_DIR"] % 360) / 22.5).round().astype(int) % 16
    rotulos = [f"{menor:g}–{maior:g}" if maior != float("inf") else f"≥ {menor:g}" for menor, maior in FAIXAS_VENTO]
    faixas = pd.cut(dados["VEN_VEL"], bins=[menor for menor, _ in FAIXAS_VENTO] + [float("inf")],
                    right=False, labels=rotulos)
    contagem = pd.crosstab(setores, faixas).reindex(range(16), fill_value=0).reindex(columns=rotulos, fill_value=0)

    # Figure direto, e não plt.figure: o pyplot guarda as figuras num estado global, que num
    # servidor com várias pessoas ao mesmo tempo vaza memória e pode embaralhar dois desenhos.
    # O corpo do texto é grande para o tamanho da figura porque ela é mostrada em cerca de 200 px,
    # uma de cada ROSAS_MAXIMAS colunas: no tamanho natural ficaria miúdo.
    fig = Figure(figsize=(3.2, 3.6))
    ax = fig.add_subplot(projection="polar")
    angulos, base = np.deg2rad(np.arange(16) * 22.5), np.zeros(16)
    for rotulo, cor in zip(rotulos, CORES_VENTO):
        alturas = contagem[rotulo].to_numpy()
        ax.bar(angulos, alturas, width=np.deg2rad(20), bottom=base, color=cor, edgecolor="none", label=rotulo)
        base += alturas

    ax.set_theta_zero_location("N")
    ax.set_theta_direction(-1)  # norte no topo e sentido horário, como na bússola
    ax.set_xticks(np.deg2rad([0, 90, 180, 270]), ["N", "L", "S", "O"])
    ax.set_yticklabels([])
    ax.set_title(nome_estacao, fontsize=12, color="#9a9a9a", pad=12)
    ax.tick_params(colors="#9a9a9a", labelsize=11)
    ax.grid(color="#9a9a9a", alpha=0.25)
    ax.spines["polar"].set_color("#9a9a9a")
    ax.spines["polar"].set_alpha(0.3)
    fig.patch.set_alpha(0)
    ax.set_facecolor("none")
    legenda = ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.04), ncols=2, fontsize=10,
                        frameon=False, handlelength=1.2, columnspacing=1.0, title="km/h", title_fontsize=10)
    legenda.get_title().set_color("#9a9a9a")
    for texto in legenda.get_texts():
        texto.set_color("#9a9a9a")
    return fig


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


@st.cache_data(show_spinner=False, max_entries=30)
def mapa_do_instante(valores: pd.Series, titulo: str, unidade: str, paleta: str, decimais: int,
                     quando: str, rotulos: bool, uf: str, niveis=None, direcoes=None,
                     dpi: int = DPI_MAPA, apoio: pd.Series | None = None, agrupar: bool = False) -> bytes | None:
    gdf = _pontos_do_mapa(valores, titulo, uf, quando, direcoes)
    if gdf is None or len(gdf) < config.MIN_ESTACOES_INTERPOLACAO:
        return None

    espec = mapas.EspecMapa(tabela="", coluna=titulo, titulo=titulo, subtitulo=quando, arquivo="",
                            cmap=paleta, ranking="", decimais=decimais, unidade=f"{titulo} ({unidade})",
                            direcao_vento=direcoes is not None,
                            agrupar_km=config.AGRUPAR_CHUVA_KM if agrupar else 0.0)
    figura = mapas.mapa_interpolado(gdf, espec, base_cartografica(uf), tela=mapas.Tela(rotulos=rotulos),
                                    niveis=niveis, apoio=_vizinhas_do_mapa(apoio, titulo, uf, quando))
    if figura is None:
        return None
    # Codifica uma vez só: os mesmos bytes vão para a tela e para o botão de baixar
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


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
# Na gaveta da página Chuva, nas outras janelas, para ninguém procurar a seção da regra (pedido da
# equipe, 02/12/2026)
SEM_A_REGRA_DA_CHUVA = ("A regra da chuva, que tira sozinha a estação com falha, só roda nas janelas de 96 h, "
                        "mensal e do período.")


REGRA_DA_CHUVA_NO_CICOE = (f"Nas janelas de 96 h e 30 dias, sai sozinha da chuva do mapa e da ficha dos relatos a "
                           f"estação que mandou leitura em menos de {chuva_calc.FRACAO_MINIMA:.0%} das horas (o zero "
                           f"conta como leitura), ou que somou 0,0 mm enquanto pelo menos "
                           f"{'/'.join(map(str, chuva_calc.VIZINHAS_COM_CHUVA))} das vizinhas a até "
                           f"{chuva_calc.RAIO_DAS_VIZINHAS_KM:.0f} km mediram {chuva_calc.CHUVA_DAS_VIZINHAS_MM:.0f} mm "
                           "ou mais.")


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


def _pontos_do_mapa(valores: pd.Series, nome: str, uf: str, quando: str, direcoes=None):
    pontos = _com_coordenadas(valores, nome, uf)
    if direcoes is not None:
        # A direção não vira superfície: vai como seta sobre a estação, e o valor do mapa dá o
        # comprimento dela.
        pontos["Direção (°)"] = pontos["Estação"].map(direcoes)
    return mapas.preparar_pontos(pontos, nome, quando)


def _vizinhas_do_mapa(apoio: pd.Series | None, nome: str, uf: str, quando: str):
    if apoio is None or apoio.dropna().empty:
        return None
    return mapas.preparar_pontos(_com_coordenadas(apoio, nome, uf), nome, quando)


def linha_do_tempo(rotulo: str, paradas: list, chave: str, formatar, dia_de=None):
    marcas = (variaveis.marcas_dos_dias(paradas, dia_de) if dia_de
              else variaveis.marcas_dos_dias(paradas))
    st.html(_estilo_da_linha_do_tempo(chave, marcas))   # só estilo: o Streamlit não reserva espaço para ele
    estado = st.session_state
    estado[chave] = variaveis.parada_da_linha(paradas, estado.get(chave), estado.get(f"fim_de_{chave}"))
    estado[f"fim_de_{chave}"] = paradas[-1]
    return st.select_slider(rotulo, options=paradas, format_func=formatar, key=chave)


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


def geotiff_das_estacoes(valores: pd.Series, apoio: pd.Series | None, nome: str, unidade: str, uf: str,
                         quando: str):
    # O IDW das mesmas medidas do mapa, com as vizinhas na borda, refeito em cada pixel
    def gravar() -> bytes:
        pontos = _com_coordenadas(valores, nome, uf)
        if apoio is not None and not apoio.dropna().empty:
            pontos = pd.concat([pontos, _com_coordenadas(apoio, nome, uf)], ignore_index=True)
        grade = grade_do_geotiff(uf)
        campo = geotiff.idw(pontos["Longitude"], pontos["Latitude"], pontos[nome], grade)
        return geotiff.gravar(campo, grade, f"{nome} ({unidade})", unidade,
                              {"TITULO": nome, "QUANDO": quando, "FONTE": boletim.credito(valores.dropna().index),
                               "METODO": geotiff.METODO_IDW})
    return gravar


def estacoes_do_mapa(valores: pd.Series, apoio: pd.Series | None, nome: str, unidade: str, casas: int, uf: str,
                     quando: str):
    # Os pontos das mesmas medidas do GeoTIFF das estações, as vizinhas da borda junto
    def gravar() -> bytes:
        extras = ("CD_ESTACAO", "SG_ESTADO")
        pontos = _com_coordenadas(valores, nome, uf, extras)
        if apoio is not None and not apoio.dropna().empty:
            pontos = pd.concat([pontos, _com_coordenadas(apoio, nome, uf, extras)], ignore_index=True)
        return gpkg.gravar(gpkg.tabela_das_estacoes(pontos, nome, casas, unidade), f"Estações — {nome}",
                           f"{nome} ({unidade}) · {quando} · {boletim.credito(valores.dropna().index)}")
    return gravar


def botoes_do_sig(chave: str, png: str, valores: pd.Series, apoio: pd.Series | None, nome: str, unidade: str,
                  casas: int, uf: str, quando: str) -> None:
    # Nos mapas de estações, o GeoTIFF e, ao lado dele, os pontos das estações num GeoPackage. Só o
    # observado tem mapa de estações, e os dois vão sempre no menu "Baixar"
    botao_do_geotiff(chave, nome_do_geotiff(png),
                     geotiff_das_estacoes(valores, apoio, nome, unidade, uf, quando))
    st.download_button("Estações (GeoPackage)",
                       estacoes_do_mapa(valores, apoio, nome, unidade, casas, uf, quando), mime=gpkg.MIME,
                       key=f"gpkg_{chave}", file_name=png.removesuffix(".png") + "_estacoes.gpkg",
                       on_click="ignore", help=AJUDA_DAS_ESTACOES, **estilo_do_menu(ICONE_ESTACOES))


def geotiff_previsto(valores: pd.Series, pontos_grade: pd.DataFrame, nome: str, unidade: str, quando: str,
                     metodo: str, descricao: str | None = None):
    # A superfície do modelo pela mesma bilinear dos mapas, calculada direto nos pixels
    def gravar() -> bytes:
        grade = grade_do_geotiff(previsao.UF)
        campo = previsao.superficie(valores, pontos_grade, grade.lon, grade.lat)
        return geotiff.gravar(np.full(grade.lon.shape, np.nan) if campo is None else campo, grade,
                              descricao or f"{nome} ({unidade})", unidade,
                              {"TITULO": nome, "QUANDO": quando, "FONTE": previsao.CREDITO, "METODO": metodo})
    return gravar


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


def passo_da_grade(pontos_grade: pd.DataFrame) -> str:
    return f"{previsao.espacamento(pontos_grade):g}°".replace(".", ",")


def metodo_previsto(modelo: str, rodada: datetime, pontos_grade: pd.DataFrame) -> str:
    return (f"{openmeteo.NOMES[modelo]}, rodada de {rodada:%d/%m/%Y %H} UTC: a superfície do modelo, na grade de "
            f"{passo_da_grade(pontos_grade)}, levada aos pixels por interpolação bilinear (não é IDW de estação)")


def metodo_do_risco_previsto(modelo: str, rodada: datetime) -> str:
    return (f"Regra 30-30-30 com as três medidas de cada hora do {openmeteo.NOMES[modelo]} (rodada de "
            f"{rodada:%d/%m/%Y %H} UTC), levadas à grade dos produtos (~8 km) por interpolação bilinear, e a regra "
            "aplicada célula a célula; nos pixels, pelo vizinho mais próximo")


def geotiff_do_risco_previsto(mapa: previsao.MapaPrevisto, nivel: np.ndarray, horas_alto: np.ndarray, quando: str,
                              modelo: str, rodada: datetime):
    # O nível, com a paleta, ou as horas em risco alto, conforme o mapa
    do_nivel = mapa.risco == "nivel"
    return geotiff_da_grade(nivel if do_nivel else horas_alto, previsao.UF, mapa.titulo, quando, previsao.CREDITO,
                            metodo_do_risco_previsto(modelo, rodada), classes=do_nivel, unidade="" if do_nivel else "h")


def geotiff_semanal(mapa: previsao.MapaSemanal, valores: pd.Series, pontos_grade: pd.DataFrame, semana: date,
                    rodada: datetime):
    metodo = (f"EC46 (média dos membros), rodada de {rodada:%d/%m/%Y %H} UTC: o desvio em relação ao normal da época, "
              f"na grade de {passo_da_grade(pontos_grade)}, levado aos pixels por interpolação bilinear")
    return geotiff_previsto(valores, pontos_grade, mapa.titulo, mapa.unidade, previsao.subtitulo_da_semana(semana),
                            metodo, f"{mapa.titulo} ({mapa.unidade} em relação ao normal)")


def desenho_do_boletim(valores: pd.Series, nome: str, grandeza: str, unidade: str, paleta: str,
                       decimais: int, subtitulo: str, uf: str, niveis=None, direcoes=None, apoio=None):
    gdf = _pontos_do_mapa(valores, nome, uf, subtitulo, direcoes)
    vizinhas = _vizinhas_do_mapa(apoio, nome, uf, subtitulo)
    espec = boletim.espec(nome, grandeza, unidade, paleta, decimais, uf, subtitulo, direcoes is not None,
                          credito=boletim.credito(valores.dropna().index),
                          agrupar_km=config.AGRUPAR_CHUVA_KM if grandeza == "Chuva" else 0.0)
    base = base_cartografica(uf)
    return lambda: mapas.mapa_interpolado(gdf, espec, base, niveis=niveis, apoio=vizinhas)


def desenho_de_classes(grade, pontos: pd.DataFrame, coluna: str, espec: mapas.EspecClasses, uf: str,
                       indicadores: mapas.Indicadores | None = None):
    gdf = mapas.preparar_pontos(pontos, coluna, espec.subtitulo)
    base = base_cartografica(uf)
    return lambda: mapas.mapa_classes_interpolado(grade, gdf, coluna, espec, base, indicadores=indicadores)


def desenho_das_horas(grade, pontos: pd.DataFrame, espec: mapas.EspecMapa, uf: str):
    gdf = mapas.preparar_pontos(pontos, espec.coluna, espec.subtitulo)
    base = base_cartografica(uf)
    return lambda: mapas.mapa_de_grade(grade, gdf, espec, base, niveis=niveis_das_horas(grade))


def niveis_das_horas(grade):
    maximo = int(grade.max())
    return np.arange(0, max(maximo, 1) + 1) if maximo < 12 else 12


def estacoes_no_mapa(valores: pd.Series) -> str:
    # Sob o mapa da tela: "23 estações", e quantas delas são do CEMADEN e da ANA
    medidas = valores.dropna()
    partes = [f"{quantas} {'da' if rede == 'ANA' else 'do'} {rede}" for rede in config.REDES_POR_PREFIXO.values()
              if (quantas := sum(mapas.rede(nome) == rede for nome in medidas.index))]
    return f"{len(medidas)} estações" + (f" ({' e '.join(partes)})" if partes else "")


def nota_do_grupo(valores: pd.Series, nome: str, uf: str) -> str:
    # Sob o mapa de chuva da tela: quantas estações o agrupamento deixou sem ponto, por estarem perto
    # de uma com mais chuva
    pontos = _com_coordenadas(valores, nome, uf)
    sem_ponto = len(pontos) - len(mapas.o_maior_de_cada_grupo(pontos, nome, config.AGRUPAR_CHUVA_KM))
    return (f" Estações a até {config.AGRUPAR_CHUVA_KM:g} km umas das outras mostram só o maior valor "
            f"({sem_ponto} ficaram sem ponto)." if sem_ponto else "")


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


def painel_do_mapa(produto: variaveis.Produto, valores: pd.Series, rotulo: str, subtitulo: str,
                   carimbo: str, rotulos: bool, uf: str, niveis=None, direcoes=None,
                   apoio=None, info: DeltaGenerator | None = None, caixa: str | None = None) -> DeltaGenerator | None:
    # Devolve o menu "Baixar", onde o boletim_da_variavel ainda põe o GIF. Na página com o mapa à
    # esquerda e o painel à direita (mapa_e_painel), a imagem vai num bloco `caixa`, da altura que sobra
    # no lado do mapa, a escala embaixo dele, e o resto (o nome, a legenda e o menu) em `info`, sem o
    # nome, que o cartão do painel já traz
    texto = st if info is None else info
    if info is None:
        st.markdown(f"**{produto.nome}**")
    medida = produto.nome.lower()
    if valores.dropna().empty:
        st.info(f"Nenhuma estação mediu {medida} em {rotulo}.")
        return

    chuva = produto.grandeza == "Chuva"
    png = mapa_do_instante(valores, produto.nome, produto.unidade, produto.paleta,
                           produto.decimais, rotulo, rotulos, uf, niveis, direcoes, apoio=apoio, agrupar=chuva)
    if png is None:
        st.warning(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram {medida} em {rotulo}: "
                   "com tão poucos pontos a superfície inventaria mais do que mostra.")
        return

    imagem_na_caixa(png, caixa,
                    None if niveis is None else barra_de_escala(produto.paleta, tuple(niveis), produto.unidade))
    # A regra do produto vai junto, para ninguém precisar adivinhar que conta é aquela
    casas = produto.decimais
    texto.caption(f"{valores.min():.{casas}f} a {valores.max():.{casas}f} {produto.unidade} · "
                  f"{estacoes_no_mapa(valores)} · {produto.regra}.{credito_das_redes(valores)}"
                  + (nota_do_grupo(valores, produto.nome, uf) if chuva else ""))
    arquivo = produto.nome.lower().replace("/", "").replace(" ", "_")
    menu = menu_de_baixar(f"mapa_{produto.nome}", info)
    with menu:
        botao_do_png(png, f"baixar_{produto.nome}", f"Mapa_{arquivo}_{carimbo}.png")
        # O título do boletim pode não ser o nome da tela: "Rajada s/ direção" sai "Rajada máxima em MS"
        botao_do_boletim(produto.nome, boletim.nome_do_arquivo(produto.nome, uf, carimbo),
                         desenho_do_boletim(valores, produto.titulo or produto.nome, produto.grandeza,
                                            produto.unidade, produto.paleta, produto.decimais, subtitulo, uf,
                                            niveis, direcoes, apoio))
        botoes_do_sig(produto.nome, boletim.nome_do_arquivo(produto.nome, uf, carimbo), valores, apoio,
                      produto.nome, produto.unidade, produto.decimais, uf, subtitulo)
    return menu


def escala_do_periodo(produto: variaveis.Produto, leituras: pd.DataFrame, horas_janela):
    niveis = niveis_da_escala(produto, horas_janela)
    if niveis is not None:
        return niveis
    coluna = produto.colunas[0]
    if coluna not in leituras or leituras[coluna].dropna().empty:
        return None
    menor, maior = float(leituras[coluna].min()), float(leituras[coluna].max())
    return np.linspace(menor, maior, 21) if maior > menor else None


@st.cache_data(show_spinner=False, max_entries=3)
def gif_do_mapa(nome_produto: str, leituras: pd.DataFrame, modo: str, momentos: tuple,
                rotulos: bool, uf: str, niveis=None) -> bytes | None:
    produto = variaveis.por_nome(nome_produto)
    barra = st.progress(0.0, text=f"Desenhando o GIF de {produto.nome.lower()}")
    quadros = []
    for indice, momento in enumerate(momentos, start=1):
        fatia = variaveis.recorte(leituras, modo, momento)
        setas = variaveis.direcoes(produto, fatia)
        png = mapa_do_instante(variaveis.por_estacao(produto, fatia), produto.nome, produto.unidade,
                               produto.paleta, produto.decimais, animacao.carimbo(momento, modo == variaveis.DIA),
                               rotulos, uf, niveis, None if setas.empty else setas, DPI_GIF)
        if png is not None:
            quadros.append((png, animacao.carimbo(momento, modo == variaveis.DIA)))
        barra.progress(indice / len(momentos),
                       text=f"Desenhando o GIF de {produto.nome.lower()} — quadro {indice} de {len(momentos)}")
    barra.empty()
    return animacao.montar(quadros) if quadros else None


def painel_do_gif(menu: DeltaGenerator, produto: variaveis.Produto, leituras: pd.DataFrame, modo: str,
                  paradas: list, rotulos: bool, horas_janela, uf: str) -> None:
    # No menu "Baixar": o "Gerar GIF" desenha os quadros ali mesmo, com a barra de progresso, e vira
    # "Baixar GIF"; a animação aparece embaixo do mapa
    momentos = animacao.passos(paradas)
    salto = animacao.intervalo(paradas, momentos)
    passo = f"{salto} {'dia' if modo == variaveis.DIA else 'hora'}{'s' if salto > 1 else ''}"
    chave = f"gif_{produto.nome}"
    with menu:
        if not st.session_state.get(chave):
            st.button("Gerar GIF", key=f"botao_{chave}", help=f"{len(momentos)} quadros, um a cada {passo}.",
                      on_click=lambda: st.session_state.update({chave: True}), **estilo_do_menu(ICONE_GIF))
            return
        gif = gif_do_mapa(produto.nome, leituras, modo, tuple(momentos), rotulos, uf,
                          escala_do_periodo(produto, leituras, horas_janela))
        if gif is None:
            st.warning("Não houve dado suficiente para desenhar a sequência.")
            return
        st.download_button("Baixar GIF", gif, mime="image/gif", key=f"baixar_{chave}", on_click="ignore",
                           file_name=f"Animacao_{produto.nome.lower().replace('/', '').replace(' ', '_')}_"
                                     f"{momentos[0]:%Y%m%d}_a_{momentos[-1]:%Y%m%d}.gif",
                           **estilo_do_menu(ICONE_GIF))

    st.image(gif, width="stretch")
    st.caption(f"{len(momentos)} quadros, um a cada {passo}, com a escala de cores travada para "
               f"o período inteiro. {len(gif) / 1e6:.1f} MB.")


def carimbo_do_momento(modo: str, momento, intervalo: tuple) -> str:
    # No nome dos arquivos baixados: a hora, o dia ou o período do mapa
    if modo == variaveis.PERIODO:
        return f"{intervalo[0]:%Y%m%d}_a_{intervalo[1]:%Y%m%d}"
    return f"{momento:%Y%m%d}" if modo == variaveis.DIA else f"{momento:%Y%m%d_%H}h"


def carimbo_da_chuva(rotulo: str, comeco, ate, metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> str:
    # O do período leva no nome do arquivo os dias que soma, como o "período inteiro" dos Mapas Boletim.
    # No INMET, na OMM e no UTC, `comeco` e `ate` vêm no relógio do método (os dias dele), e o nome leva o
    # método e, nas outras janelas, a hora em UTC (no do UTC, sem repetir o nome: "20261214_15UTC")
    sufixo = f"_{metodo.nome}" if metodo.em_utc else ""
    if rotulo == chuva_calc.PERIODO:
        # O começo trazido para uma hora dentro do dia (no horário do estado) leva a hora também
        if comeco.hour != 0:
            return f"{comeco:%Y%m%d_%H}h_a_{ate:%Y%m%d_%H}h{sufixo}"
        return (f"{comeco:%Y%m%d}_a_{ate - timedelta(days=1):%Y%m%d}{sufixo}" if ate.hour == 0
                else f"{comeco:%Y%m%d}_a_{ate:%Y%m%d_%H}h{sufixo}")
    if metodo.em_utc:
        return f"{pd.Timestamp(ate).tz_convert(chuva_calc.UTC):%Y%m%d_%H}UTC{'' if metodo.qualquer_hora else sufixo}"
    return f"{ate:%Y%m%d_%H}h"


def painel_da_chuva(rotulo: str, valores: pd.Series, janela: str, subtitulo: str, carimbo: str,
                    rotulos: bool, uf: str, info: DeltaGenerator, niveis=None, apoio=None) -> None:
    # Na página Chuva, com o mapa à esquerda e o painel à direita (de 17/12/2026): a imagem na caixa do
    # mapa, a escala embaixo dela, e a legenda e o menu "Baixar" em `info`, no painel
    legenda = chuva_calc.legenda(rotulo)
    if valores.dropna().empty:
        st.info(f"Nenhuma estação mediu chuva em {janela}.")
        return

    png = mapa_do_instante(valores, legenda, "mm", paletas.CHUVA, 1, janela, rotulos, uf,
                           niveis, apoio=apoio, agrupar=True)
    if png is None:
        st.warning(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram chuva em {janela}.")
        return

    imagem_na_caixa(png, "caixa_do_mapa_chuva",
                    None if niveis is None else barra_de_escala(paletas.CHUVA, tuple(niveis), "mm"))
    info.caption(f"{valores.min():.1f} a {valores.max():.1f} mm · {estacoes_no_mapa(valores)} · "
                 f"soma das horas de {janela}.{credito_das_redes(valores)}"
                 + nota_do_grupo(valores, legenda, uf))
    arquivo = carimbo if rotulo == chuva_calc.PERIODO else rotulo.replace(" ", "")
    nome = boletim.nome_da_chuva(rotulo)
    with menu_de_baixar(f"chuva_{rotulo}", info):
        botao_do_png(png, f"baixar_chuva_{rotulo}", f"Mapa_chuva_{arquivo}.png")
        botao_do_boletim(f"chuva_{rotulo}",
                         boletim.nome_do_arquivo(nome, uf, carimbo),
                         desenho_do_boletim(valores, nome, "Chuva", "mm", paletas.CHUVA, 1, subtitulo, uf, niveis,
                                            apoio=apoio))
        botoes_do_sig(f"chuva_{rotulo}", boletim.nome_do_arquivo(nome, uf, carimbo), valores, apoio,
                      legenda, "mm", 1, uf, subtitulo)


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


@st.cache_data(show_spinner=False, max_entries=30)
def mapa_de_risco(grade, pontos: pd.DataFrame, coluna: str, quando: str, detalhes: bool, uf: str,
                  dpi: int = DPI_MAPA) -> bytes | None:
    gdf = mapas.preparar_pontos(pontos, coluna, quando)
    if gdf is None:
        return None
    espec = mapas.EspecClasses(f"Risco de fogo em {uf}", quando, "",
                               config.CORES_RISCO, config.ROTULOS_RISCO)
    figura = mapas.mapa_classes_interpolado(
        grade, gdf, coluna, espec, base_cartografica(uf),
        indicadores=risco.indicadores(pontos, detalhes), tela=mapas.Tela(rotulos=detalhes))
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


@st.cache_data(show_spinner=False, max_entries=6)
def mapa_de_horas_altas(grade, pontos: pd.DataFrame, quando: str, detalhes: bool,
                        uf: str) -> bytes | None:
    gdf = mapas.preparar_pontos(pontos, risco_fogo.COLUNA_HORAS_ALTO, quando)
    if gdf is None:
        return None
    espec = mapas.EspecMapa(tabela="", coluna=risco_fogo.COLUNA_HORAS_ALTO,
                            titulo=f"Horas em risco alto em {uf}", subtitulo=quando,
                            arquivo="", cmap="YlOrRd", ranking="",
                            unidade="Horas em risco alto", decimais=0)
    figura = mapas.mapa_de_grade(grade, gdf, espec, base_cartografica(uf), niveis=niveis_das_horas(grade),
                                 tela=mapas.Tela(rotulos=detalhes))
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=DPI_MAPA, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


@st.cache_data(show_spinner=False, max_entries=2)
def gif_do_risco(instantes: tuple, detalhes: bool, uf: str, _avaliadas: dict,
                 _do_estado: set | None = None, retiradas_do_mapa: tuple = ()) -> bytes | None:
    # retiradas_do_mapa só entra na chave do cache: as estações retiradas mudam as grades de
    # _avaliadas sem mudar as horas
    barra = st.progress(0.0, text="Desenhando o GIF do risco")
    quadros = []
    for indice, hora in enumerate(instantes, start=1):
        avaliada = _avaliadas[hora]
        carimbo = animacao.carimbo(hora.tz_convert(config.recorte_de(uf).fuso), por_dia=False)
        pontos = (avaliada.estacoes if _do_estado is None
                  else avaliada.estacoes[avaliada.estacoes["Estação"].isin(_do_estado)])
        png = mapa_de_risco(avaliada.grade, pontos, risco_fogo.COLUNA_NIVEL_HORA,
                            carimbo, detalhes, uf, DPI_GIF)
        if png is not None:
            quadros.append((png, carimbo))
        barra.progress(indice / len(instantes),
                       text=f"Desenhando o GIF do risco — quadro {indice} de {len(instantes)}")
    barra.empty()
    return animacao.montar(quadros) if quadros else None


def ordem_das_estacoes(horaria: pd.DataFrame) -> list[str]:
    por_nivel = (horaria.pivot_table(index="Estação", columns=risco_fogo.COLUNA_NIVEL_HORA,
                                     values="dia", aggfunc="count")
                 .reindex(columns=[1, risco.NIVEL_MEDIO, risco.NIVEL_ALTO]).fillna(0))
    return list(por_nivel.sort_values([risco.NIVEL_ALTO, risco.NIVEL_MEDIO, 1],
                                      ascending=False).index)


# Do pior nível para o mais brando, nas barras e nas legendas: a estação que chegou ao risco alto
# mostra o vermelho primeiro (pedido da equipe, 13/10/2026)
NIVEIS_DO_PIOR = [risco.NIVEL_ALTO, risco.NIVEL_MEDIO, 1]
NOMES_DOS_NIVEIS = {0: "Sem condição", 1: "Baixo", risco.NIVEL_MEDIO: "Médio", risco.NIVEL_ALTO: "Alto"}


def _legenda_dos_niveis(niveis: list[int]) -> alt.Legend:
    nomes = ", ".join(f"'{nivel}': '{NOMES_DOS_NIVEIS[nivel]}'" for nivel in niveis)
    return alt.Legend(orient="bottom", labelExpr=f"{{{nomes}}}[datum.label]")


def barras_de_niveis(horaria: pd.DataFrame, ordem: list[str]) -> alt.Chart:
    contagem = (horaria[horaria[risco_fogo.COLUNA_NIVEL_HORA] > 0]
                .groupby(["Estação", risco_fogo.COLUNA_NIVEL_HORA]).size().reset_index(name="Horas"))
    return (grafico(contagem)
            .mark_bar()
            .encode(x=alt.X("Horas:Q", title="Horas",
                            axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS)),
                    y=alt.Y("Estação:N", sort=ordem, title=None,
                            axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS, labelOverlap=False, labelLimit=230)),
                    color=alt.Color(f"{risco_fogo.COLUNA_NIVEL_HORA}:O", title="Nível",
                                    scale=alt.Scale(domain=NIVEIS_DO_PIOR,
                                                    range=[config.CORES_RISCO[nivel] for nivel in NIVEIS_DO_PIOR]),
                                    legend=_legenda_dos_niveis(NIVEIS_DO_PIOR)),
                    # A ordem do empilhamento: o alto encostado no nome da estação
                    order=alt.Order(f"{risco_fogo.COLUNA_NIVEL_HORA}:Q", sort="descending"),
                    tooltip=["Estação", alt.Tooltip(f"{risco_fogo.COLUNA_NIVEL_HORA}:O", title="Nível"),
                             "Horas"])
            .properties(height=22 * max(contagem["Estação"].nunique(), 1) + 60))


def calendario_de_risco(horaria: pd.DataFrame, ordem: list[str]) -> alt.Chart:
    por_dia = (horaria.groupby(["Estação", "dia"])[risco_fogo.COLUNA_NIVEL_HORA].max()
               .reset_index().assign(dia=lambda tabela: tabela["dia"].astype(str)))
    return (grafico(por_dia)
            .mark_rect(stroke="#111111", strokeWidth=1)
            .encode(x=alt.X("dia:O", title=None, axis=alt.Axis(labelAngle=-45, labelFontSize=FONTE_DOS_EIXOS)),
                    y=alt.Y("Estação:N", sort=ordem, title=None,
                            axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS, labelOverlap=False, labelLimit=230)),
                    color=alt.Color(f"{risco_fogo.COLUNA_NIVEL_HORA}:O", title="Pior nível do dia",
                                    scale=alt.Scale(domain=[*NIVEIS_DO_PIOR, 0],
                                                    range=[config.CORES_RISCO[nivel] for nivel in [*NIVEIS_DO_PIOR, 0]]),
                                    legend=_legenda_dos_niveis([*NIVEIS_DO_PIOR, 0])),
                    tooltip=["Estação", alt.Tooltip("dia:O", title="Dia"),
                             alt.Tooltip(f"{risco_fogo.COLUNA_NIVEL_HORA}:O", title="Pior nível")])
            .properties(height=20 * max(por_dia["Estação"].nunique(), 1) + 60))


def condicoes_do_dia(horaria: pd.DataFrame, dia, ordem: list[str]) -> alt.Chart:
    do_dia = horaria[horaria["dia"] == dia]
    somas = (do_dia.groupby("Estação")[risco_fogo.COLUNAS_CONDICOES].sum().reset_index()
             .melt("Estação", var_name="Condição", value_name="Horas"))
    somas = somas[somas["Horas"] > 0]
    rotulos = dict(zip(risco_fogo.COLUNAS_CONDICOES, risco_fogo.rotulos_condicoes()))
    somas["Condição"] = somas["Condição"].map(rotulos)
    return (grafico(somas)
            .mark_bar()
            .encode(x=alt.X("Horas:Q", title="Horas",
                            axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS)),
                    y=alt.Y("Estação:N", sort=ordem, title=None,
                            axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS, labelOverlap=False, labelLimit=230)),
                    yOffset=alt.YOffset("Condição:N"),
                    color=alt.Color("Condição:N", title=None,
                                    scale=alt.Scale(domain=list(rotulos.values()),
                                                    range=config.CORES_CONDICOES),
                                    legend=alt.Legend(orient="bottom", columns=1)),
                    tooltip=["Estação", "Condição", "Horas"])
            .properties(height=30 * max(somas["Estação"].nunique(), 1) + 80))


# =====================================================
# PREVISÃO
# =====================================================
@st.cache_resource(show_spinner=False, max_entries=1)
def guarda_da_previsao() -> previsao.Guarda:
    return previsao.Guarda()


# O nome de cada conjunto de pontos na guarda da página e no banco
CONJUNTOS_NO_BANCO = {"grade": "grade", "estações": "estacao", "grade-semanas": "grade",
                      "estações-semanas": "estacao"}


@st.cache_data(ttl=300, show_spinner=False)
def rodadas_atuais(conjunto: str) -> tuple[dict | None, str | None]:
    try:
        return fonte.rodadas_da_previsao(conjunto, config.MODELOS_PREVISAO), None
    except fonte.ErroPrevisao as erro:
        return None, str(erro)


def previsao_dos_pontos(conjunto: str, pontos: pd.DataFrame,
                        modelos: tuple[str, ...]) -> tuple[list[pd.DataFrame], list[str]]:
    no_banco = CONJUNTOS_NO_BANCO[conjunto]
    rodadas, falha = rodadas_atuais(no_banco)
    tabelas, avisos = [], []
    for modelo in modelos:
        rodada = rodadas.get(modelo) if rodadas else None
        tabela = _obter_previsao(conjunto, modelo, rodada, falha,
                                 lambda modelo=modelo, rodada=rodada: fonte.previsao(no_banco, pontos, modelo, rodada),
                                 avisos)
        if tabela is not None:
            tabelas.append(tabela)
    return tabelas, avisos


@st.cache_data(ttl=300, show_spinner=False)
def rodada_semanal_atual(conjunto: str) -> tuple[datetime | None, str | None]:
    try:
        return fonte.rodada_das_semanas(conjunto), None
    except fonte.ErroPrevisao as erro:
        return None, str(erro)


def semanas_dos_pontos(conjunto: str, pontos: pd.DataFrame) -> tuple[pd.DataFrame | None, list[str]]:
    no_banco = CONJUNTOS_NO_BANCO[conjunto]
    rodada, falha = rodada_semanal_atual(no_banco)
    avisos = []
    tabela = _obter_previsao(conjunto, config.MODELO_SEMANAS, rodada, falha,
                             lambda: fonte.semanas(no_banco, pontos, rodada), avisos)
    return tabela, avisos


def _obter_previsao(conjunto: str, modelo: str, rodada: datetime | None, falha: str | None, buscar,
                    avisos: list[str]) -> pd.DataFrame | None:
    nome = openmeteo.NOMES[modelo]
    origem = fonte.origem_da_previsao()   # "o Open-Meteo", "o banco"
    guarda = guarda_da_previsao()
    try:
        if not guarda.precisa_buscar(conjunto, modelo, rodada):
            obtida = guarda.obter(conjunto, modelo, rodada, buscar)
        elif rodada is None:
            # Nada guardado e nem os metadados responderam: a busca falharia do mesmo jeito,
            # depois de esperar as tentativas. No banco, sem falha, é o modelo que não tem rodada
            motivo = f"{origem} não respondeu ({falha})" if falha else f"não há rodada dele n{origem}"
            avisos.append(f"**{nome}** ficou de fora: {motivo}.")
            return None
        else:
            with st.spinner(f"Buscando a previsão do {nome} ({conjunto}) n{origem}…"):
                obtida = guarda.obter(conjunto, modelo, rodada, buscar)
    except fonte.ErroPrevisao as erro:
        avisos.append(f"**{nome}** ficou de fora: {origem} não respondeu ({erro}).")
        return None
    guardada = previsao.rodada_da(obtida.tabela)
    if obtida.aviso and guardada is not None:
        avisos.append(f"**{nome}**: mostrando a rodada de {guardada:%d/%m %H} UTC, a última guardada, "
                      f"porque {obtida.aviso}.")
    return obtida.tabela


@dataclass
class Prevista:
    # O que os mapas de um modelo de 14 dias pedem, buscado uma vez por página (previsao_do_modelo)
    modelo: str
    rodada: datetime
    horaria: pd.DataFrame
    horaria_estacoes: pd.DataFrame
    pontos_grade: pd.DataFrame
    origem: str


@dataclass
class Semanal:
    # O mesmo, nas semanas do EC46 (previsao_semanal)
    rodada: datetime
    grade: pd.DataFrame
    estacoes: pd.DataFrame
    pontos_grade: pd.DataFrame
    origem: str


@dataclass(frozen=True)
class PainelDaPrevisao:
    # As partes de uma página da previsão com o mapa à esquerda e o painel à direita (mapa_e_painel):
    # o menu "Opções" vai na linha dos filtros, o mapa num bloco caixa_do_mapa_<chave>, que toma a
    # altura que sobra no lado dele, e o cartão, os números e o resto (info) no painel
    chave: str
    filtros: DeltaGenerator
    cartao: DeltaGenerator
    numeros: DeltaGenerator
    info: DeltaGenerator

    @property
    def caixa(self) -> str:
        return f"caixa_do_mapa_{self.chave}"


def previsao_do_modelo(modelo: str, estacoes: pd.DataFrame, aviso) -> Prevista:
    # A grade do estado e o ponto de cada estação, de um modelo só: o do mapa
    pontos_grade = fonte.pontos_da_grade()
    grades, avisos = previsao_dos_pontos("grade", pontos_grade, (modelo,))
    nas_estacoes, avisos_estacoes = previsao_dos_pontos("estações", openmeteo.pontos_das_estacoes(estacoes), (modelo,))
    for texto in avisos + avisos_estacoes:
        aviso.warning(texto)
    if not grades:
        st.stop()
    return Prevista(modelo, previsao.rodada_da(grades[0]), grades[0],
                    nas_estacoes[0] if nas_estacoes else pd.DataFrame(columns=openmeteo.COLUNAS_HORARIAS),
                    pontos_grade, origem_da_grade(modelo, pontos_grade))


def dias_das_estacoes(prevista: Prevista, metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> pd.DataFrame:
    # A previsão de cada dia no ponto das estações; vazia se a busca das estações falhou
    if prevista.horaria_estacoes.empty:
        return pd.DataFrame()
    return diario_previsto("estações", prevista.modelo, previsao.rodada_da(prevista.horaria_estacoes),
                           prevista.horaria_estacoes, metodo.nome)


def previsao_semanal(estacoes: pd.DataFrame, aviso) -> Semanal:
    pontos_grade = fonte.pontos_da_grade_semanal()
    semanal_grade, avisos = semanas_dos_pontos("grade-semanas", pontos_grade)
    semanal_estacoes, avisos_estacoes = semanas_dos_pontos("estações-semanas", openmeteo.pontos_das_estacoes(estacoes))
    for texto in avisos + avisos_estacoes:
        aviso.warning(texto)
    if semanal_grade is None:
        st.stop()
    return Semanal(previsao.rodada_da(semanal_grade), semanal_grade,
                   pd.DataFrame() if semanal_estacoes is None else semanal_estacoes, pontos_grade,
                   origem_da_grade(config.MODELO_SEMANAS, pontos_grade))


def barras_da_chuva_prevista(longo: pd.DataFrame, titulo: str = "Chuva (mm)", formato: str = ".1f") -> alt.Chart:
    # Também as horas em risco alto, nos mapas interativos da previsão
    base = grafico(longo).encode(
        x=alt.X("yearmonthdate(dt_local):O", title=None,
                axis=alt.Axis(format="%d/%m", formatType="time", labelAngle=0,
                              labelFontSize=FONTE_DOS_EIXOS)),
        xOffset=alt.XOffset("Modelo:N", sort=list(previsao.CORES)),
        y=alt.Y("valor:Q", title=titulo,
                axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS)))
    barras = base.mark_bar().encode(
        color=alt.Color("Modelo:N", title=None, legend=alt.Legend(orient="bottom"),
                        scale=_escala_das_cores(previsao.CORES, longo["Modelo"])),
        tooltip=[alt.Tooltip("yearmonthdate(dt_local):T", title="Dia", format="%d/%m"),
                 alt.Tooltip("Modelo:N"),
                 alt.Tooltip("valor:Q", title=titulo, format=formato)])
    # O número em cima de cada barra, e só onde choveu: os dias secos são a maioria, e um "0.0"
    # em cada um cobriria as barras que interessam
    numeros = (base.transform_filter(alt.datum.valor > 0)
               .mark_text(baseline="bottom", dy=-4, fontSize=FONTE_DOS_ROTULOS, color="#d0d0d0")
               .encode(text=alt.Text("valor:Q", format=formato)))
    return (barras + numeros).properties(height=ALTURA_GRAFICO)


# O Streamlit apaga o que se escolheu num widget quando ele não aparece numa execução. Cada
# página aparece sozinha, então ir à previsão e voltar perderia as estações escolhidas no
# observado. Ficam as escolhas que valem para mais de uma página (o estado; as estações e as
# grandezas das séries; o modelo dos mapas da previsão, a estação e os modelos dos gráficos
# dela); as outras voltam ao padrão.
CHAVES_DOS_FILTROS = ("uf", "estacoes", "grandezas",
                      "previsao_estacao", "previsao_modelos", "previsao_grandezas", "previsao_modo",
                      "mapas_previstos_modelo")


def lembrar_filtros() -> None:
    for chave in CHAVES_DOS_FILTROS:
        if chave in st.session_state:
            st.session_state[chave] = st.session_state[chave]


# Os dias do estado; na página Chuva, também os do INMET e os da OMM (`metodo`, ver app/chuva.py)
@st.cache_data(show_spinner=False, max_entries=24)
def diario_previsto(conjunto: str, modelo: str, rodada: datetime, _horaria: pd.DataFrame,
                    metodo: str = chuva_calc.LOCAL.nome) -> pd.DataFrame:
    return previsao.diario_com_risco(_horaria, chuva_calc.METODOS[metodo].relogio(config.FUSO_MS))


def subtitulo_previsto(mapa: previsao.MapaPrevisto, dia: date, hoje: date, metodo: chuva_calc.Metodo) -> str:
    texto = previsao.subtitulo(mapa, dia, hoje)
    return f"{texto} · {metodo.nome} ({metodo.regra})" if metodo.em_utc else texto


def carimbo_previsto(modelo: str, rodada: datetime, mapa: previsao.MapaPrevisto, dia: date, hoje: date,
                     metodo: chuva_calc.Metodo) -> str:
    return previsao.carimbo(modelo, rodada, mapa, dia, hoje) + (f"_{metodo.nome}" if metodo.em_utc else "")


@st.cache_data(show_spinner=False, max_entries=12)
def risco_na_grade_prevista(modelo: str, rodada: datetime, dia: date, _horaria: pd.DataFrame,
                            _pontos: pd.DataFrame) -> tuple[np.ndarray, np.ndarray] | None:
    base = base_cartografica(previsao.UF)
    return previsao.risco_na_grade(_horaria, _pontos, dia, base.lon_grade, base.lat_grade, config.FUSO_MS)


@st.cache_data(show_spinner=False, max_entries=20)
def mapa_de_risco_previsto(origem: tuple, nome: str, rotulos: bool, _grade: np.ndarray,
                           _estacoes: pd.DataFrame) -> bytes:
    return png_do_risco_previsto(nome, rotulos, _grade, _estacoes)


def png_do_risco_previsto(nome: str, rotulos: bool, grade: np.ndarray, estacoes: pd.DataFrame,
                          dpi: int = DPI_MAPA) -> bytes:
    # Fora do cache, para os quadros do GIF não tirarem dele os mapas da tela
    espec = mapas.EspecClasses(nome, "", "", config.CORES_RISCO, config.ROTULOS_RISCO)
    figura = mapas.mapa_classes_interpolado(grade, _pontos_previstos(estacoes, nome), nome, espec,
                                            base_cartografica(previsao.UF), tela=mapas.Tela(rotulos=rotulos))
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


@st.cache_data(show_spinner=False, max_entries=40)
def mapa_previsto(origem: tuple, nome: str, paleta: str, unidade: str, decimais: int, setas: bool,
                  rotulos: bool, niveis: tuple | None, _grade: np.ndarray, _estacoes: pd.DataFrame,
                  com_sinal: bool = False) -> bytes:
    return png_previsto(nome, paleta, unidade, decimais, setas, rotulos, niveis, _grade, _estacoes, com_sinal)


def png_previsto(nome: str, paleta: str, unidade: str, decimais: int, setas: bool, rotulos: bool,
                 niveis: tuple | None, grade: np.ndarray, estacoes: pd.DataFrame, com_sinal: bool = False,
                 dpi: int = DPI_MAPA) -> bytes:
    espec = mapas.EspecMapa(tabela="", coluna=nome, titulo=nome, subtitulo="", arquivo="",
                            cmap=paleta, unidade=f"{nome} ({unidade})", ranking="",
                            decimais=decimais, direcao_vento=setas, com_sinal=com_sinal)
    figura = mapas.mapa_de_grade(grade, _pontos_previstos(estacoes, nome), espec,
                                 base_cartografica(previsao.UF), niveis=list(niveis) if niveis else 20,
                                 tela=mapas.Tela(rotulos=rotulos))
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


def _pontos_previstos(estacoes: pd.DataFrame, nome: str):
    pontos = mapas.preparar_pontos(estacoes, nome, nome)
    if pontos is None:
        colunas = ["Estação", "Latitude", "Longitude", nome, "Direção (°)"]
        pontos = gpd.GeoDataFrame(pd.DataFrame(columns=colunas), geometry=gpd.points_from_xy([], []),
                                  crs="EPSG:4326")
    return pontos


def painel_do_mapa_previsto(mapa: previsao.MapaPrevisto, modelo: str, rodada: datetime, dia: date,
                            hoje: date, rotulos: bool, ajustar: bool, diaria_grade: pd.DataFrame,
                            pontos_grade: pd.DataFrame, diaria_estacoes: pd.DataFrame,
                            estacoes: pd.DataFrame, horaria_grade: pd.DataFrame, metodo: chuva_calc.Metodo,
                            ao_lado: PainelDaPrevisao) -> DeltaGenerator | None:
    # A imagem e a escala na caixa do mapa, e a legenda e o menu no painel, sem o nome, que o cartão já
    # traz
    texto, caixa = ao_lado.info, ao_lado.caixa
    if mapa.risco:
        return painel_do_risco_previsto(mapa, modelo, rodada, dia, hoje, rotulos, horaria_grade, pontos_grade,
                                        diaria_estacoes, estacoes, ao_lado)
    base = base_cartografica(previsao.UF)
    valores = previsao.valores_do_dia(diaria_grade, mapa, dia, hoje)
    grade = previsao.superficie(valores, pontos_grade, base.lon_grade, base.lat_grade)
    if grade is None:
        st.info(f"O {openmeteo.NOMES[modelo]} não traz {mapa.nome.lower()} para {previsao.nome_do_dia(dia)}.")
        return
    pontos = previsao.nas_estacoes(diaria_estacoes, estacoes, mapa, dia, hoje)
    niveis = previsao.niveis(mapa, previsao.dias_somados(mapa, dia, hoje), ajustar)
    escala = None if niveis is None else tuple(float(nivel) for nivel in niveis)

    png = mapa_previsto(("dias", modelo, rodada, dia, hoje, metodo.nome), mapa.nome, mapa.paleta, mapa.unidade,
                        mapa.decimais, mapa.setas, rotulos, escala, _grade=grade, _estacoes=pontos)
    imagem_na_caixa(png, caixa, None if escala is None else barra_de_escala(mapa.paleta, escala, mapa.unidade))
    no_estado = grade[base.dentro_uf]
    texto.caption(f"{np.nanmin(no_estado):.{mapa.decimais}f} a {np.nanmax(no_estado):.{mapa.decimais}f} "
                  f"{mapa.unidade} · {mapa.regra}.{chuva_calc.nota_dos_dias(metodo)}")

    carimbo = carimbo_previsto(modelo, rodada, mapa, dia, hoje, metodo)
    espec = boletim.espec(mapa.titulo, mapa.grandeza, mapa.unidade, mapa.paleta, mapa.decimais,
                          previsao.UF, subtitulo_previsto(mapa, dia, hoje, metodo), mapa.setas,
                          credito=previsao.CREDITO, coluna=mapa.nome)
    gdf = _pontos_previstos(pontos, mapa.nome)
    menu = menu_de_baixar(f"previsto_{mapa.nome}", ao_lado.info)
    with menu:
        botao_do_png(png, f"baixar_previsto_{mapa.nome}", f"Mapa_{mapa.titulo.replace(' ', '_')}_{carimbo}.png")
        botao_do_boletim(f"previsto_{mapa.nome}",
                         boletim.nome_do_arquivo(mapa.titulo, previsao.UF, carimbo),
                         lambda: mapas.mapa_de_grade(grade, gdf, espec, base,
                                                     niveis=list(escala) if escala else 20))
        botao_do_geotiff(f"previsto_{mapa.nome}",
                         nome_do_geotiff(boletim.nome_do_arquivo(mapa.titulo, previsao.UF, carimbo)),
                         geotiff_previsto(valores, pontos_grade, mapa.nome, mapa.unidade,
                                          subtitulo_previsto(mapa, dia, hoje, metodo),
                                          metodo_previsto(modelo, rodada, pontos_grade)))
    return menu


def painel_do_risco_previsto(mapa: previsao.MapaPrevisto, modelo: str, rodada: datetime, dia: date,
                             hoje: date, rotulos: bool, horaria_grade: pd.DataFrame,
                             pontos_grade: pd.DataFrame, diaria_estacoes: pd.DataFrame,
                             estacoes: pd.DataFrame, ao_lado: PainelDaPrevisao) -> DeltaGenerator | None:
    # Como no painel_do_mapa_previsto
    texto, caixa = ao_lado.info, ao_lado.caixa
    base = base_cartografica(previsao.UF)
    calculado = risco_na_grade_prevista(modelo, rodada, dia, _horaria=horaria_grade, _pontos=pontos_grade)
    if calculado is None:
        st.info(f"O {openmeteo.NOMES[modelo]} não traz as três variáveis da regra para {previsao.nome_do_dia(dia)}.")
        return
    nivel, horas_alto = calculado
    pontos = previsao.nas_estacoes(diaria_estacoes, estacoes, mapa, dia, hoje)
    carimbo = previsao.carimbo(modelo, rodada, mapa, dia, hoje)
    subtitulo = previsao.subtitulo_do_risco(dia)
    gdf = _pontos_previstos(pontos, mapa.nome)
    no_estado = (nivel if mapa.risco == "nivel" else horas_alto)[base.dentro_uf]

    if mapa.risco == "nivel":
        png = mapa_de_risco_previsto(("dias", modelo, rodada, dia), mapa.nome, rotulos, _grade=nivel,
                                     _estacoes=pontos)
        imagem_na_caixa(png, caixa)
        partes = [f"{config.ROTULOS_RISCO[classe].replace('Risco ', '').capitalize()} em "
                  f"{(no_estado == classe).mean():.0%}" for classe in range(len(config.CORES_RISCO) - 1, -1, -1)
                  if (no_estado == classe).any()]
        texto.caption(f"{' · '.join(partes)} do estado · {mapa.regra}.")
        espec = mapas.EspecClasses(boletim.titulo(mapa.titulo, previsao.UF), subtitulo, "", config.CORES_RISCO,
                                   config.ROTULOS_RISCO, credito=previsao.CREDITO)
        desenhar = lambda: mapas.mapa_classes_interpolado(nivel, gdf, mapa.nome, espec, base)  # noqa: E731
    else:
        niveis = niveis_das_horas(horas_alto)
        escala = tuple(float(valor) for valor in niveis) if np.ndim(niveis) else None
        png = mapa_previsto(("dias", modelo, rodada, dia, hoje), mapa.nome, mapa.paleta, mapa.unidade,
                            mapa.decimais, False, rotulos, escala, _grade=horas_alto, _estacoes=pontos)
        imagem_na_caixa(png, caixa, None if escala is None else barra_de_escala(mapa.paleta, escala, "horas"))
        texto.caption(f"0 a {int(no_estado.max())} h · {mapa.regra}.")
        espec = mapas.EspecMapa("", mapa.nome, boletim.titulo(mapa.titulo, previsao.UF), subtitulo, "",
                                mapa.paleta, "Horas em risco alto", "5 MAIORES EXPOSIÇÕES", decimais=0,
                                credito=previsao.CREDITO)
        desenhar = lambda: mapas.mapa_de_grade(horas_alto, gdf, espec, base, niveis=niveis)  # noqa: E731

    arquivo = mapa.titulo.replace(" — ", " ")   # sem o travessão no nome do arquivo
    menu = menu_de_baixar(f"previsto_{mapa.nome}", ao_lado.info)
    with menu:
        botao_do_png(png, f"baixar_previsto_{mapa.nome}", f"Mapa_{arquivo.replace(' ', '_')}_{carimbo}.png")
        botao_do_boletim(f"previsto_{mapa.nome}",
                         boletim.nome_do_arquivo(arquivo, previsao.UF, carimbo), desenhar)
        botao_do_geotiff(f"previsto_{mapa.nome}",
                         nome_do_geotiff(boletim.nome_do_arquivo(arquivo, previsao.UF, carimbo)),
                         geotiff_do_risco_previsto(mapa, nivel, horas_alto, subtitulo, modelo, rodada),
                         AJUDA_DO_GEOTIFF_DO_RISCO if mapa.risco == "nivel" else AJUDA_DO_GEOTIFF_DAS_HORAS)
    return menu


def calendario_do_risco_previsto(dias: pd.DataFrame) -> alt.Chart:
    dados = dias.assign(Modelo=dias["modelo"].map(openmeteo.NOMES),
                        dia=dias["dia_previsto"].map(previsao.nome_do_dia),
                        risco_max=dias["risco_max"].astype(int))
    ordem_dos_dias = list(dict.fromkeys(dados.sort_values("dia_previsto")["dia"]))
    return (grafico(dados)
            .mark_rect(stroke="#111111", strokeWidth=1)
            .encode(x=alt.X("dia:O", sort=ordem_dos_dias, title=None, axis=alt.Axis(labelAngle=0, labelFontSize=FONTE_DOS_EIXOS)),
                    y=alt.Y("Modelo:N", sort=list(previsao.CORES), title=None,
                            axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS)),
                    color=alt.Color("risco_max:O", title="Pior nível do dia",
                                    scale=alt.Scale(domain=[0, 1, risco.NIVEL_MEDIO, risco.NIVEL_ALTO],
                                                    range=config.CORES_RISCO),
                                    legend=alt.Legend(orient="bottom",
                                                      labelExpr="{'0': 'Sem condição', '1': 'Baixo', "
                                                                "'2': 'Médio', '3': 'Alto'}[datum.label]")),
                    tooltip=[alt.Tooltip("Modelo:N"), alt.Tooltip("dia:O", title="Dia"),
                             alt.Tooltip("risco_max:O", title="Pior nível"),
                             alt.Tooltip("horas_risco_alto:Q", title="Horas em risco alto")])
            # A altura vai por linha, e não total: o Streamlit encaixa o gráfico na altura pedida, e o
            # eixo dos dias e a legenda tomam uns 120 px dela. Com um total de 45 px por modelo, um
            # modelo só ficava sem linha nenhuma, e dois, com linhas de 13 px.
            .properties(height=alt.Step(32)))


def painel_do_mapa_semanal(mapa: previsao.MapaSemanal, rodada: datetime, semana: date, rotulos: bool,
                           semanal_grade: pd.DataFrame, pontos_grade: pd.DataFrame,
                           semanal_estacoes: pd.DataFrame, estacoes: pd.DataFrame,
                           titulo: str) -> DeltaGenerator | None:
    st.markdown(f"**{titulo}**")
    base = base_cartografica(previsao.UF)
    valores = previsao.valores_da_semana(semanal_grade, mapa, semana)
    grade = previsao.superficie(valores, pontos_grade, base.lon_grade, base.lat_grade)
    if grade is None:
        st.info(f"O EC46 não traz {mapa.nome.lower()} para a semana de {previsao.nome_da_semana(semana)}.")
        return
    pontos = previsao.nas_estacoes_na_semana(semanal_estacoes, estacoes, mapa, semana)
    escala = tuple(float(nivel) for nivel in mapa.niveis)

    png = mapa_previsto(("semanas", rodada, semana), mapa.titulo, mapa.paleta, mapa.unidade, mapa.decimais,
                        False, rotulos, escala, _grade=grade, _estacoes=pontos, com_sinal=True)
    st.image(png, width="stretch")
    st.image(barra_de_escala(mapa.paleta, escala, f"{mapa.unidade} em relação ao normal"), width="stretch")
    no_estado = grade[base.dentro_uf]
    st.caption(f"De {np.nanmin(no_estado):+.{mapa.decimais}f} a {np.nanmax(no_estado):+.{mapa.decimais}f} "
               f"{mapa.unidade} em relação ao normal · {mapa.regra}.")

    carimbo = previsao.carimbo_da_semana(rodada, semana)
    chave = f"{mapa.nome}_{semana:%Y%m%d}"
    # O ranking é o dos maiores desvios, para cima ou para baixo, em qualquer mapa: o "mínima" do
    # nome, que nos outros mapas pede as menores, aqui não muda o que se procura
    espec = mapas.EspecMapa(tabela="", coluna=mapa.titulo, titulo=boletim.titulo(mapa.titulo, previsao.UF),
                            subtitulo=previsao.subtitulo_da_semana(semana), arquivo="",
                            cmap=mapa.paleta, unidade=f"{mapa.unidade} em relação ao normal",
                            ranking=previsao.RANKING_SEMANAS, decimais=mapa.decimais,
                            credito=previsao.CREDITO, ranking_absoluto=True,
                            com_sinal=True)
    gdf = _pontos_previstos(pontos, mapa.titulo)
    menu = menu_de_baixar(f"semana_{chave}")
    with menu:
        botao_do_png(png, f"baixar_semana_{chave}", f"Mapa_{mapa.titulo.replace(' ', '_')}_{carimbo}.png")
        botao_do_boletim(f"semana_{chave}",
                         boletim.nome_do_arquivo(mapa.titulo, previsao.UF, carimbo),
                         lambda: mapas.mapa_de_grade(grade, gdf, espec, base, niveis=list(escala)))
        botao_do_geotiff(f"semana_{chave}",
                         nome_do_geotiff(boletim.nome_do_arquivo(mapa.titulo, previsao.UF, carimbo)),
                         geotiff_semanal(mapa, valores, pontos_grade, semana, rodada))
    return menu


def semana_contra_o_normal(tabela: pd.DataFrame, grandeza: str, unidade: str | None = None) -> alt.Chart:
    # `grandeza` dá o título do eixo; sem `unidade`, ela vem de previsao.SERIES_SEMANAIS (a página Semanas)
    unidade = unidade or previsao.SERIES_SEMANAIS[grandeza][2]
    chuva = unidade == "mm"
    acima, abaixo = ("#1b7837", "#8c510a") if chuva else ("#d6604d", "#4393c3")
    ordem = list(tabela["rotulo"])
    # "12/10 a 18/10" em duas linhas: numa linha só, metade das semanas sumia do eixo por falta de lugar
    eixo_x = alt.X("rotulo:O", sort=ordem, title=None,
                   axis=alt.Axis(labelAngle=0, labelFontSize=FONTE_DOS_EIXOS, labelOverlap=False,
                                 labelExpr="[split(datum.label, ' a ')[0], 'a ' + split(datum.label, ' a ')[1]]"))
    series = [previsao.PREVISTA, previsao.NORMAL]
    longo = (tabela.melt(id_vars=["rotulo"], value_vars=["prevista", "normal"], var_name="qual", value_name="valor")
             .assign(Série=lambda dados: dados["qual"].map({"prevista": previsao.PREVISTA,
                                                           "normal": previsao.NORMAL})))
    linhas = (grafico(longo).mark_line(point=alt.OverlayMarkDef(filled=True, size=60), strokeWidth=2.5)
              .encode(x=eixo_x,
                      y=alt.Y("valor:Q", title=f"{grandeza} ({unidade})", scale=alt.Scale(zero=chuva),
                              axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS)),
                      color=alt.Color("Série:N", title=None, legend=alt.Legend(orient="bottom"),
                                      scale=alt.Scale(domain=series, range=["#1f77b4", "#9e9e9e"])),
                      strokeDash=alt.StrokeDash("Série:N", legend=None,
                                                scale=alt.Scale(domain=series, range=[[1, 0], [6, 4]])),
                      tooltip=[alt.Tooltip("rotulo:O", title="Semana"), alt.Tooltip("Série:N"),
                               alt.Tooltip("valor:Q", title=unidade, format=".1f")]))
    com_sinal = tabela.assign(lado=np.where(tabela["anomalia"] >= 0, "acima", "abaixo"),
                              texto=tabela["anomalia"].map(lambda valor: f"{valor:+.1f}".replace(".", ",")),
                              meio=(tabela["prevista"] + tabela["normal"]) / 2)
    cor_do_lado = alt.Color("lado:N", legend=None, scale=alt.Scale(domain=["acima", "abaixo"], range=[acima, abaixo]))
    barras = (grafico(com_sinal).mark_rule(strokeWidth=7, opacity=0.5)
              .encode(x=eixo_x, y="normal:Q", y2="prevista:Q", color=cor_do_lado,
                      tooltip=[alt.Tooltip("rotulo:O", title="Semana"),
                               alt.Tooltip("prevista:Q", title=previsao.PREVISTA, format=".1f"),
                               alt.Tooltip("normal:Q", title=previsao.NORMAL, format=".1f"),
                               alt.Tooltip("anomalia:Q", title="Anomalia", format="+.1f")]))
    numeros = (grafico(com_sinal).mark_text(align="left", dx=8, fontSize=FONTE_DOS_ROTULOS,
                                              fontWeight="bold")
               .encode(x=eixo_x, y="meio:Q", text="texto:N", color=cor_do_lado))
    return alt.layer(barras, linhas, numeros).resolve_scale(color="independent").properties(height=320)


# =====================================================
# PÁGINAS
# =====================================================
# =====================================================
# FILTROS EM COMUM DAS PÁGINAS DO OBSERVADO
# =====================================================
def periodo_padrao(hoje: date) -> tuple[date, date]:
    return hoje - timedelta(days=7), hoje


def filtros_de_estado_e_periodo() -> tuple[str, config.Recorte, tuple]:
    # O estado vem primeiro porque tudo abaixo depende dele: as estações, o fuso que define o
    # dia, os shapefiles do mapa. Só aparecem as UFs que têm shapefile na pasta shp/.
    ufs = config.ufs_disponiveis()
    st.session_state.setdefault("uf", config.UF if config.UF in ufs else ufs[0])
    uf = st.selectbox("Estado", ufs, key="uf",
                      format_func=lambda sigla: f"{sigla} — {config.ESTADOS[sigla][0]}",
                      help="Para acrescentar um estado, rode "
                           "ferramentas/simplificar_municipios.py --uf SIGLA, que busca a "
                           "malha dele no IBGE.")
    recorte = config.recorte_de(uf)
    hoje = date.today()
    # Pedido de 09/12/2026: o período abre nos 7 dias antes de hoje até hoje. Quem não mexeu nele
    # continua acompanhando o dia, mesmo com o painel aberto de um dia para o outro
    guardado, padrao = st.session_state.get("periodo_guardado"), periodo_padrao(hoje)
    if guardado is None or tuple(guardado) == st.session_state.get("periodo_padrao"):
        guardado = padrao
    st.session_state["periodo_padrao"] = padrao
    intervalo = st.date_input("Período", max_value=hoje, format="DD/MM/YYYY", value=guardado)
    if len(intervalo) != 2:
        st.info("Escolha a data inicial e a final.")
        st.stop()
    st.session_state["periodo_guardado"] = intervalo
    return uf, recorte, intervalo


def janela_do_periodo(intervalo: tuple, recorte: config.Recorte) -> tuple[datetime, datetime]:
    # O dia é o do estado escolhido: em MS ele começa às 04 h UTC, no Paraná às 03 h
    inicio = datetime.combine(intervalo[0], datetime.min.time(), tzinfo=recorte.fuso).astimezone(config.FUSO_UTC)
    fim = (datetime.combine(intervalo[1], datetime.min.time(), tzinfo=recorte.fuso)
           + timedelta(days=1)).astimezone(config.FUSO_UTC)
    return inicio, fim


# =====================================================
# MAPAS INTERATIVOS (pydeck, sem mapa de fundo da internet)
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
# A altura para que o zoom do círculo dos raios o faça caber no mapa: a do mapa num notebook de 768 px,
# embaixo dos filtros e da linha do tempo; numa tela maior, sobra borda
ALTURA_DO_MAPA_AO_LADO = 560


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


def _navegar_e_apontar(campo: str) -> tuple[alt.Parameter, alt.Parameter]:
    return (alt.selection_interval(bind="scales", encodings=["x"], zoom="wheel![event.shiftKey]"),
            alt.selection_point(fields=[campo], nearest=True, on="pointerover", empty=False))


def _regua_do_instante(base: alt.Chart, apontar: alt.Parameter, balao: list) -> alt.Chart:
    return (base.mark_rule(color="#9a9a9a", strokeWidth=1)
            .encode(opacity=alt.condition(apontar, alt.value(0.5), alt.value(0)), tooltip=balao)
            .add_params(apontar))


def _quando_no_balao(campo: str, por_dia: bool = False) -> alt.Tooltip:
    return alt.Tooltip(f"{campo}:T", title="Dia" if por_dia else "Hora",
                       format="%d/%m/%Y" if por_dia else "%d/%m %H:%M")


def graficos_do_risco(serie: pd.DataFrame, hora_local=None) -> list[alt.LayerChart]:
    # Um gráfico por medida, cada um com a sua tela cheia
    cores = alt.Scale(domain=["atendida", "não"], range=[config.CORES_RISCO[-1], "#9e9e9e"])
    graficos = []
    for medida, dela in serie.groupby("Medida", sort=False):
        navegar, apontar = _navegar_e_apontar("dt_local")
        base = grafico(dela).encode(x=_eixo_do_tempo("dt_local"))
        cor = alt.Color("Condição:N", scale=cores, legend=alt.Legend(orient="bottom", title=None))
        camadas = [
            base.mark_line(color="#607d8b", strokeWidth=1.4).encode(
                y=alt.Y("valor:Q", title=medida, scale=alt.Scale(zero=False),
                        axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS)))
            .add_params(navegar),
            base.mark_circle(size=26).encode(y="valor:Q", color=cor),
            # O ponto da hora apontada cresce, para o número do balão ter onde morar no gráfico
            base.mark_circle(size=150).encode(y="valor:Q", color=cor).transform_filter(apontar),
            grafico(dela.head(1)).mark_rule(color=config.CORES_RISCO[-1], strokeDash=[5, 4]).encode(y="limiar:Q"),
            _regua_do_instante(base, apontar, [
                _quando_no_balao("dt_local"), alt.Tooltip("valor:Q", title=medida, format=".1f"),
                alt.Tooltip("limiar:Q", title="Limiar", format=".0f"), alt.Tooltip("Condição:N")]),
        ]
        if hora_local is not None:
            camadas.append(grafico(pd.DataFrame({"agora": [hora_local]})).mark_rule(color="#29b6f6", strokeWidth=2)
                           .encode(x="agora:T"))
        graficos.append(alt.layer(*camadas).properties(height=ALTURA_GRAFICO_DO_RISCO))
    return graficos


def grafico_da_chuva_na_estacao(serie: pd.DataFrame, por_dia: bool) -> alt.LayerChart:
    navegar, apontar = _navegar_e_apontar("quando")
    base = grafico(serie).encode(x=_eixo_do_tempo("quando", por_dia))
    # A barra do instante apontado acende e o acumulado ganha um ponto: o balão diz de que altura fala.
    # As camadas ficam todas no mesmo nível (aninhadas, o Vega recusa o apontador repetido), e com o
    # eixo vertical de cada uma independente: o ponto leva a mesma escala da linha do acumulado
    acumulado = alt.Scale(domain=[0, max(float(serie["acumulado"].max()), 0.1)])
    return alt.layer(
        base.mark_bar(color="#1e88e5").encode(
            y=alt.Y("chuva:Q", title="Chuva (mm)",
                    axis=alt.Axis(orient="left", grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS)),
            opacity=alt.condition(apontar, alt.value(1), alt.value(0.8)))
        .add_params(navegar),
        _regua_do_instante(base, apontar, [
            _quando_no_balao("quando", por_dia), alt.Tooltip("chuva:Q", title="Chuva (mm)", format=".1f"),
            alt.Tooltip("acumulado:Q", title="Acumulado (mm)", format=".1f")]),
        base.mark_line(color="#90a4ae", strokeDash=[5, 3]).encode(
            y=alt.Y("acumulado:Q", title="Acumulado (mm)", scale=acumulado,
                    axis=alt.Axis(orient="right", labelFontSize=FONTE_DOS_EIXOS))),
        base.mark_circle(size=90, color="#cfd8dc").encode(y=alt.Y("acumulado:Q", scale=acumulado, axis=None))
        .transform_filter(apontar),
    ).resolve_scale(y="independent").properties(height=240)


def grafico_da_variavel_na_estacao(serie: pd.DataFrame, produto: variaveis.Produto, por_dia: bool,
                                    momento=None) -> alt.LayerChart:
    titulo = f"{produto.nome} ({produto.unidade})"
    navegar, apontar = _navegar_e_apontar("quando")
    base = grafico(serie).encode(x=_eixo_do_tempo("quando", por_dia))
    camadas = [
        base.mark_line(color="#607d8b", strokeWidth=1.5).encode(
            y=alt.Y("valor:Q", title=titulo, scale=alt.Scale(zero=produto.zero_na_base),
                    axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS)))
        .add_params(navegar),
        base.mark_circle(size=24, color="#455a64").encode(y="valor:Q"),
        # O ponto do instante apontado cresce, para o número do balão ter onde morar no gráfico
        base.mark_circle(size=120, color="#cfd8dc").encode(y="valor:Q").transform_filter(apontar),
        _regua_do_instante(base, apontar, [
            _quando_no_balao("quando", por_dia),
            alt.Tooltip("valor:Q", title=titulo, format=f".{produto.decimais}f")]),
    ]
    if momento is not None:
        camadas.append(grafico(pd.DataFrame({"agora": [momento]})).mark_rule(color="#29b6f6", strokeWidth=2)
                       .encode(x="agora:T"))
    return alt.layer(*camadas).properties(height=240)


def mapa_navegavel_da_variavel(produto: variaveis.Produto, modo: str, momento, rotulo: str,
                               leituras: pd.DataFrame, apoio: pd.DataFrame, estacoes: pd.DataFrame, fora: set[str],
                               escritos: bool, niveis, uf: str, intervalo: tuple,
                               imovel: car.Imovel | None = None, info: DeltaGenerator | None = None) -> None:
    # A vista navegável da página Mapas: a superfície da variável num mapa que se aproxima e se
    # arrasta. O clique numa estação ou num ponto abre a série dele no painel ao lado (info)
    fatia, fatia_apoio = (retiradas.retirar(variaveis.recorte(dados, modo, momento), fora)
                          for dados in (leituras, apoio))
    valores = variaveis.por_estacao(produto, fatia)
    medidas = valores.dropna()
    if len(medidas) < config.MIN_ESTACOES_INTERPOLACAO:
        st.warning(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram {produto.nome.lower()} "
                   f"em {rotulo}.")
        return
    valores_apoio = variaveis.por_estacao(produto, fatia_apoio)
    imagem = camada_superficie(valores, produto.nome, rotulo, uf, tuple(niveis) if niveis is not None else None,
                               valores_apoio)
    pontos = interativo.pontos_de_valores(_com_coordenadas(valores, produto.nome, uf), produto.nome, produto.nome,
                                          produto.unidade, produto.decimais)
    setas = variaveis.direcoes(produto, fatia)
    if not setas.empty:
        pontos = interativo.com_direcao(pontos, setas)
    rumos = pd.concat([setas, variaveis.direcoes(produto, fatia_apoio)]) if not setas.empty else None
    celulas = celulas_do_ponto(valores, valores_apoio, produto.nome, rotulo, uf, rumos)
    with st.container(key="caixa_do_mapa_mapas"):
        evento = st.pydeck_chart(mapa_interativo(imagem, pontos, uf, escritos, celulas, imovel=imovel),
                                 on_select="rerun", selection_mode="single-object",
                                 key=chave_do_mapa("mapa_variavel_interativo", imovel=imovel), height="stretch")
        if niveis is not None:
            barra_no_mapa("escala_mapa_variavel_interativo", produto.paleta, tuple(niveis), produto.unidade)
    with info if info is not None else nullcontext():
        casas = produto.decimais
        st.caption(f"{produto.nome}, {rotulo}: de {medidas.min():.{casas}f} a {medidas.max():.{casas}f} "
                   f"{produto.unidade} em {len(medidas)} estações · {produto.regra}. A superfície é a do mapa do "
                   "boletim (o IDW das estações, com as vizinhas na borda)"
                   + ("; a seta aponta para onde o vento vai" if not setas.empty else "")
                   + ". **Passe o mouse** em qualquer ponto para ler o valor interpolado, e **clique** para ver a "
                     "série do ponto, ou a de uma estação."
                     + nota_das_retiradas(fora))
        carimbo = carimbo_do_momento(modo, momento, intervalo)
        with menu_de_baixar(f"interativo_{produto.nome}"):
            botoes_do_sig(f"interativo_{produto.nome}",
                          boletim.nome_do_arquivo(produto.nome, uf, carimbo), valores, valores_apoio, produto.nome,
                          produto.unidade, casas, uf, f"{momento:%d/%m/%Y %H:%M}" if modo == variaveis.HORA else rotulo)

        # No período inteiro, a série é a do dia: o produto do período é o diário somado no tempo
        modo_serie = variaveis.DIA if modo == variaveis.PERIODO else modo
        marca = None if momento is None else pd.Timestamp(momento).tz_localize(None)
        # A série do ponto e a do imóvel são o IDW refeito a cada instante: sem as retiradas, como o mapa
        do_mapa = retiradas.retirar(pd.concat([leituras, apoio], ignore_index=True), fora)
        if imovel is not None:
            paineis_dos_imoveis(imovel, celulas, uf, produto.nome, na_tabela(produto.decimais, produto.unidade),
                                lambda escolhido: painel_do_imovel(produto, celulas, escolhido, do_mapa, uf, modo_serie,
                                                                   marca), "imovel_do_grafico_variavel")
        objetos = evento.selection.get("objects", {}) if evento is not None else {}
        if objetos.get("estacoes"):
            st.session_state["escolha_mapa_interativo"] = ("estacao", objetos["estacoes"][0]["titulo"])
        elif objetos.get("pontos"):
            st.session_state["escolha_mapa_interativo"] = ("ponto", int(objetos["pontos"][0]["celula"]))
        tipo, escolhida = st.session_state.get("escolha_mapa_interativo", (None, None))
        if tipo is None and imovel is None:
            st.html(dica_do_painel("Clique num ponto do mapa ou numa estação para ver a série dele aqui."))
        if tipo == "ponto":
            painel_do_ponto(produto, celulas, escolhida, do_mapa, uf, modo_serie, marca)
        elif tipo == "estacao" and escolhida in set(estacoes["Estação"]):
            serie = (interativo.serie_da_variavel(produto, leituras, escolhida, modo_serie)
                     if modo_serie in produto.modos else pd.DataFrame())
            st.subheader(escolhida)
            if modo_serie not in produto.modos:
                st.info(f"{produto.nome} só existe para o período inteiro: não há série dia a dia.")
            elif serie.empty:
                st.info(f"A estação não mediu {produto.nome.lower()} no período.")
            else:
                st.altair_chart(grafico_da_variavel_na_estacao(serie, produto, modo_serie == variaveis.DIA, marca),
                                width="stretch")
                st.caption(f"{produto.nome} na estação, "
                           + ("dia a dia" if modo_serie == variaveis.DIA else "hora a hora")
                           + " no período." + (" A linha azul é o instante do mapa." if marca is not None else "")
                           + NAVEGAR_NO_GRAFICO)


def boletim_da_variavel(produto: variaveis.Produto, modo: str, momento, rotulo: str, leituras: pd.DataFrame,
                        apoio: pd.DataFrame, paradas: list, fora: set[str], escritos: bool, niveis,
                        horas_janela: float, uf: str, intervalo: tuple, periodo_painel: config.Periodo,
                        info: DeltaGenerator) -> None:
    # A vista do boletim da página Mapas: o PNG do mapa como o main.py desenha, na altura que sobra à
    # esquerda, com a legenda e o menu de baixar no painel (info), que no hora a hora e no por dia tem
    # também o GIF da sequência
    carimbo = carimbo_do_momento(modo, momento, intervalo)
    fatia, fatia_apoio = (retiradas.retirar(variaveis.recorte(dados, modo, momento), fora)
                          for dados in (leituras, apoio))
    setas = variaveis.direcoes(produto, fatia)
    # O "Desenhando o mapa" no painel: no lado do mapa, a mensagem (um elemento passageiro, desde o
    # Streamlit 1.4x) deixava uma régua repetida embaixo do mapa quando se trocava do por dia para o
    # período inteiro, que não tem linha do tempo, antes de a página acabar de rodar (18/12/2026)
    with info.spinner("Desenhando o mapa..."):
        menu = painel_do_mapa(produto, variaveis.por_estacao(produto, fatia), rotulo,
                              boletim.subtitulo(modo, momento, periodo_painel), carimbo, escritos, uf, niveis,
                              None if setas.empty else setas, variaveis.por_estacao(produto, fatia_apoio),
                              info=info, caixa="caixa_do_mapa_mapas")
    # No período inteiro não há sequência: é um mapa só para a janela toda
    if menu is not None and modo != variaveis.PERIODO:
        with info:
            painel_do_gif(menu, produto, retiradas.retirar(leituras, fora), modo, paradas, escritos, horas_janela,
                          uf)


def ponto_clicado(celulas: pd.DataFrame, celula: int, uf: str) -> tuple[pd.Series, float, float] | None:
    escolhida = celulas[celulas["celula"] == celula]
    if escolhida.empty:
        return None
    grade = grade_do_ponto(uf)
    return escolhida.iloc[0], float(np.ravel(grade.lon)[celula]), float(np.ravel(grade.lat)[celula])


def cabecalho_do_ponto(ponto: pd.Series, lon: float, lat: float, linha_do_valor: str,
                       conta: str = "O valor é o IDW") -> None:
    st.subheader(f"{ponto['titulo']} · {abs(lat):.2f}° S, {abs(lon):.2f}° O".replace(".", ","))
    st.markdown(linha_do_valor)
    st.caption(f"Estação mais próxima: **{ponto['mais_proxima']}**, a {ponto['km']:.0f} km. {conta} das "
               f"{config.IDW_VIZINHOS} estações mais próximas que mediram, com peso pelo inverso do quadrado "
               "da distância: o mesmo que pinta o mapa. Quanto mais longe das estações, menos ele representa o lugar.")


def painel_do_ponto(produto: variaveis.Produto, celulas: pd.DataFrame, celula: int, leituras: pd.DataFrame,
                    uf: str, modo_serie: str, marca) -> None:
    # O ponto clicado: o valor interpolado do instante do mapa (o do balão), a estação mais próxima ao
    # lado, e a série do próprio ponto, com o IDW refeito a cada instante
    clicado = ponto_clicado(celulas, celula, uf)
    if clicado is None:
        return
    ponto, lon, lat = clicado
    valor = f"{ponto['valor']:.{produto.decimais}f}".replace(".", ",")
    rumo = (f", de {ponto['graus']:.0f}° ({interativo.rumo(ponto['graus'])})" if pd.notna(ponto["graus"]) else "")
    cabecalho_do_ponto(ponto, lon, lat, f"**{produto.nome} interpolado:** {valor} {produto.unidade}{rumo}")
    if modo_serie not in produto.modos:
        st.info(f"{produto.nome} só existe para o período inteiro: não há série dia a dia.")
        return
    serie = interativo.serie_do_ponto(produto, leituras, coordenadas_dos_mapas(uf), lon, lat, modo_serie,
                                      grade_do_ponto(uf).centro)
    if serie.empty:
        st.info(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram {produto.nome.lower()} no período.")
        return
    st.altair_chart(grafico_da_variavel_na_estacao(serie, produto, modo_serie == variaveis.DIA, marca),
                    width="stretch")
    st.caption(f"{produto.nome} interpolado no ponto, " + ("dia a dia" if modo_serie == variaveis.DIA else "hora a hora")
               + " no período." + (" A linha azul é o instante do mapa." if marca is not None else "")
                       + NAVEGAR_NO_GRAFICO)


def painel_do_risco_no_ponto(celulas: pd.DataFrame, celula: int, avaliadas: dict, uf: str, legenda: str,
                             fuso, hora_local) -> None:
    # O ponto clicado no risco: o nível do balão e as três medidas do próprio ponto, hora a hora no
    # período, no mesmo gráfico da estação
    clicado = ponto_clicado(celulas, celula, uf)
    if clicado is None:
        return
    ponto, lon, lat = clicado
    nivel = int(ponto["nivel"])
    cabecalho_do_ponto(ponto, lon, lat, f"**{legenda}:** {config.ROTULOS_RISCO[nivel]} ({nivel} de 3)",
                       conta="A regra 30-30-30 é aplicada no ponto, hora a hora, a cada uma das três medidas "
                             "interpoladas pelo IDW")
    serie = interativo.serie_do_risco_no_ponto(avaliadas, lon, lat, grade_do_ponto(uf).centro, fuso)
    if serie.empty:
        return
    for grafico in graficos_do_risco(serie, hora_local):
        st.altair_chart(grafico, width="stretch")
    st.caption(f"As três medidas interpoladas no ponto, hora a hora. A linha tracejada é o limiar de cada condição "
               f"({config.LIMIAR_TEMP_MAX:g} °C, {config.LIMIAR_UMIDADE_MIN:g} % e {config.LIMIAR_RAJADA:g} km/h); "
               "os pontos vermelhos, as horas em que ela valeu." + (" A linha azul é a hora do mapa."
                                                                     if hora_local is not None else "")
               + NAVEGAR_NO_GRAFICO)


@st.cache_data(show_spinner=False, max_entries=30)
def celulas_do_risco(niveis: np.ndarray, estacoes: pd.DataFrame, legenda: str, uf: str, com_medidas: bool,
                     horas_alto: np.ndarray | None = None, por_hora: pd.DataFrame | None = None) -> pd.DataFrame:
    return interativo.celulas_do_risco(grade_do_ponto(uf), niveis, legenda, estacoes, com_medidas, horas_alto,
                                       por_hora)


def painel_da_chuva_no_ponto(celulas: pd.DataFrame, celula: int, leituras: pd.DataFrame, uf: str, legenda: str,
                             quando: str, de, ate, por_dia: bool, acumulado: bool,
                             metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
    # O ponto clicado na chuva: o valor do balão e a chuva do próprio ponto na mesma janela da
    # estação, com o IDW refeito a cada hora (ou dia)
    clicado = ponto_clicado(celulas, celula, uf)
    if clicado is None:
        return
    ponto, lon, lat = clicado
    valor = f"{ponto['valor']:.1f}".replace(".", ",")
    cabecalho_do_ponto(ponto, lon, lat, f"**{legenda} interpolada, {quando}:** {valor} mm")
    serie = interativo.serie_da_chuva_no_ponto(leituras, coordenadas_dos_mapas(uf), lon, lat, de, ate, por_dia,
                                               grade_do_ponto(uf).centro)
    if serie.empty:
        st.info(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram a chuva nessa janela.")
        return
    total = f"{serie['acumulado'].iloc[-1]:.1f}".replace(".", ",")
    st.altair_chart(grafico_da_chuva_na_estacao(serie, por_dia), width="stretch")
    janela = chuva_calc.janela_em_texto(de, ate, metodo, config.recorte_de(uf).fuso, uf)
    st.caption(f"A chuva interpolada no ponto em cada {'dia' if por_dia else 'hora'}, de {janela}: {total} mm "
               "somados. A linha tracejada é o acumulado."
               + (" O mapa interpola o total de cada estação; quando alguma deixou de mandar horas, a soma das "
                  "barras sai um pouco diferente do valor dele." if acumulado else "") + NAVEGAR_NO_GRAFICO)


# O imóvel do CAR (ou o ponto informado) na barra lateral: nos três mapas, o painel dele abre
# embaixo do mapa, com as células que ele toca. Nas variáveis e na chuva, a média das células;
# no risco, o pior nível delas
def na_tabela(decimais: int, unidade: str) -> Callable[[pd.DataFrame], str]:
    return lambda dele: car.resumo_curto(dele["valor"], decimais, unidade)


def risco_na_tabela(dele: pd.DataFrame) -> str:
    pior = int(dele["nivel"].max())
    return f"{config.ROTULOS_RISCO[pior]} ({pior} de 3)"


def horas_na_tabela(dele: pd.DataFrame) -> str:
    return f"{int(dele['valor'].max())} h"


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


def painel_do_imovel(produto: variaveis.Produto, celulas: pd.DataFrame, imovel: car.Imovel, leituras: pd.DataFrame,
                     uf: str, modo_serie: str, marca) -> None:
    # Nas variáveis: a média das células no instante do mapa e a série da média, com o IDW refeito
    # em cada célula a cada instante
    dele = celulas_dele(celulas, imovel, uf)
    if dele is None:
        return
    cabecalho_do_imovel(imovel, dele, f"**{produto.nome} {imovel.onde}:** "
                                      f"{car.resumo(dele['valor'], produto.decimais, produto.unidade)}", uf,
                        conta="Cada célula leva o IDW das estações, o mesmo que pinta o mapa.")
    if modo_serie not in produto.modos:
        st.info(f"{produto.nome} só existe para o período inteiro: não há série dia a dia.")
        return
    lons, lats = coordenadas_das_celulas(dele, uf)
    serie = interativo.serie_do_ponto(produto, leituras, coordenadas_dos_mapas(uf), lons, lats, modo_serie,
                                      grade_do_ponto(uf).centro)
    if serie.empty:
        st.info(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram {produto.nome.lower()} no período.")
        return
    st.altair_chart(grafico_da_variavel_na_estacao(serie, produto, modo_serie == variaveis.DIA, marca),
                    width="stretch")
    st.caption(f"{produto.nome} {imovel.onde}, " + ("dia a dia" if modo_serie == variaveis.DIA else "hora a hora")
               + " no período" + (f": a média das {len(dele)} células." if len(dele) > 1 else ".")
               + (" A linha azul é o instante do mapa." if marca is not None else "") + NAVEGAR_NO_GRAFICO)


def painel_da_chuva_no_imovel(celulas: pd.DataFrame, imovel: car.Imovel, leituras: pd.DataFrame, uf: str,
                              legenda: str, quando: str, de, ate, por_dia: bool, acumulado: bool,
                              metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
    dele = celulas_dele(celulas, imovel, uf)
    if dele is None:
        return
    cabecalho_do_imovel(imovel, dele, f"**{legenda} {imovel.onde}, {quando}:** {car.resumo(dele['valor'], 1, 'mm')}",
                        uf, conta="Cada célula leva o IDW das estações, o mesmo que pinta o mapa.")
    lons, lats = coordenadas_das_celulas(dele, uf)
    serie = interativo.serie_da_chuva_no_ponto(leituras, coordenadas_dos_mapas(uf), lons, lats, de, ate, por_dia,
                                               grade_do_ponto(uf).centro)
    if serie.empty:
        st.info(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram a chuva nessa janela.")
        return
    total = f"{serie['acumulado'].iloc[-1]:.1f}".replace(".", ",")
    st.altair_chart(grafico_da_chuva_na_estacao(serie, por_dia), width="stretch")
    st.caption(f"A chuva {imovel.onde} em cada {'dia' if por_dia else 'hora'}"
               + (f" (a média das {len(dele)} células)" if len(dele) > 1 else "")
               + f", de {chuva_calc.janela_em_texto(de, ate, metodo, config.recorte_de(uf).fuso, uf)}: {total} mm "
                 "somados. A linha tracejada é o acumulado."
               + (" O mapa interpola o total de cada estação; quando alguma deixou de mandar horas, a soma das "
                  "barras sai um pouco diferente do valor dele." if acumulado else "") + NAVEGAR_NO_GRAFICO)


def painel_do_risco_no_imovel(celulas: pd.DataFrame, imovel: car.Imovel, avaliadas: dict, uf: str, legenda: str,
                              fuso, hora_local) -> None:
    # No risco, o imóvel leva o pior nível das células dele, e as três medidas são as da célula de
    # pior nível (entre as de mesmo nível, a mais perto do centro do imóvel)
    dele = celulas_dele(celulas, imovel, uf)
    if dele is None:
        return
    pior = int(dele["nivel"].max())
    com_o_pior = dele[dele["nivel"] == pior]
    escolhida = mais_perto_do_centro(com_o_pior, imovel)
    quantas = ("" if len(dele) == 1 else f", nas {len(dele)} células" if len(com_o_pior) == len(dele)
               else f", em {len(com_o_pior)} das {len(dele)} células")
    nivel = f"{config.ROTULOS_RISCO[pior]} ({pior} de 3){quantas}"
    cabecalho_do_imovel(imovel, dele, f"**{imovel.onde.capitalize()}, {legenda.lower()}:** {nivel}", uf,
                        conta="A regra 30-30-30 é aplicada célula a célula, às três medidas interpoladas pelo IDW"
                              + ("." if imovel.ponto else "; o imóvel leva o pior nível das células dele."))
    grade = grade_do_ponto(uf)
    serie = interativo.serie_do_risco_no_ponto(avaliadas, float(np.ravel(grade.lon)[escolhida["celula"]]),
                                               float(np.ravel(grade.lat)[escolhida["celula"]]), grade.centro, fuso)
    if serie.empty:
        return
    for grafico in graficos_do_risco(serie, hora_local):
        st.altair_chart(grafico, width="stretch")
    st.caption("As três medidas interpoladas hora a hora "
               + ("na célula do ponto" if imovel.ponto else "na célula de pior nível do imóvel")
               + (", a mais perto do centro dele entre as de mesmo nível" if len(com_o_pior) > 1 else "")
               + f". A linha tracejada é o limiar de cada condição ({config.LIMIAR_TEMP_MAX:g} °C, "
                 f"{config.LIMIAR_UMIDADE_MIN:g} % e {config.LIMIAR_RAJADA:g} km/h); os pontos vermelhos, as horas "
                 "em que ela valeu." + (" A linha azul é a hora do mapa." if hora_local is not None else "")
               + NAVEGAR_NO_GRAFICO)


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


def mapa_navegavel_da_chuva(produto: variaveis.Produto, valores: pd.Series, do_inmet: pd.Series,
                            valores_apoio: pd.Series, valores_das_redes: pd.Series, niveis, escritos: bool,
                            em_3d: bool, quando: str, legenda: str, nome_do_arquivo: str, carimbo: str,
                            quando_no_arquivo: str, serie_de, serie_ate, acumulado: bool, leituras: pd.DataFrame,
                            apoio: pd.DataFrame, das_redes: pd.DataFrame, cadastro_das_redes: pd.DataFrame,
                            estacoes: pd.DataFrame, fora: set[str], uf: str, imovel: car.Imovel | None = None,
                            automaticas: dict[str, str] | None = None,
                            metodo: chuva_calc.Metodo = chuva_calc.LOCAL,
                            pela_regra: dict[str, str] | None = None, info: DeltaGenerator | None = None) -> None:
    # A vista navegável da página Chuva: a superfície (ou o relevo) da janela escolhida, com os
    # pluviômetros do CEMADEN em laranja e as telemétricas da ANA em roxo. O clique abre a chuva do
    # ponto ou da estação no painel ao lado (`info`, de 17/12/2026; o mapa vai onde a função é chamada,
    # numa caixa da altura que sobra). `fora` já traz as que a regra da chuva tirou (`automaticas`, sem as que
    # a equipe devolveu; `pela_regra`, com elas). As
    # outras redes do estado (o CEMADEN e a ANA) vêm juntas: `valores_das_redes`, as leituras delas
    # (`das_redes`) e o cadastro (`cadastro_das_redes`); as vizinhas da ANA vêm em `apoio`, com as do INMET
    medidas = valores.dropna()
    if len(medidas) < config.MIN_ESTACOES_INTERPOLACAO:
        st.warning(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram a chuva em {quando}.")
        return
    niveis = tuple(niveis) if niveis is not None else None
    pontos = interativo.pontos_de_valores(_com_coordenadas(do_inmet, produto.nome, uf), produto.nome, legenda,
                                          produto.unidade, produto.decimais)
    pontos_cemaden, pontos_ana = (
        nos_pontos(_com_coordenadas(da_rede(valores_das_redes, rede), produto.nome, uf), produto.nome, legenda,
                   produto.unidade, produto.decimais)
        for nos_pontos, rede in ((interativo.pontos_do_cemaden, "CEMADEN"), (interativo.pontos_da_ana, "ANA")))
    if escritos:
        pontos, pontos_cemaden, pontos_ana = com_o_maior_do_grupo((pontos, do_inmet), (pontos_cemaden, valores_das_redes),
                                                                  (pontos_ana, valores_das_redes))
    celulas = celulas_do_ponto(valores, valores_apoio, produto.nome, quando, uf, nome=legenda)
    por_unidade = None
    if em_3d:
        por_unidade = interativo.metros_por_unidade(niveis, medidas)
        imagem, relevo = None, interativo.relevo(celulas, produto.paleta, niveis, medidas, por_unidade)
        pontos, pontos_cemaden, pontos_ana = (
            tabela.assign(altura=tabela["Estação"].map(valores).fillna(0).to_numpy(dtype=float) * por_unidade)
            for tabela in (pontos, pontos_cemaden, pontos_ana))
    else:
        imagem, relevo = camada_superficie(valores, produto.nome, quando, uf, niveis, valores_apoio), None
    redes_na_tela = " e ".join(texto for tabela, texto in ((pontos_cemaden, "em laranja, os pluviômetros do CEMADEN"),
                                                           (pontos_ana, "em roxo, as telemétricas da ANA"))
                               if not tabela.empty)
    with st.container(key="caixa_do_mapa_chuva"):
        evento = st.pydeck_chart(mapa_interativo(imagem, pontos, uf, escritos, celulas, relevo=relevo, imovel=imovel,
                                                 cemaden=pontos_cemaden, ana=pontos_ana),
                                 on_select="rerun", selection_mode="single-object",
                                 key=chave_do_mapa("mapa_chuva_interativa", em_3d, imovel), height="stretch")
        if niveis is not None:
            barra_no_mapa("escala_mapa_chuva_interativa", produto.paleta, niveis, produto.unidade)
    with info if info is not None else nullcontext():
        resto_do_mapa_da_chuva(evento, produto, valores, medidas, valores_apoio, celulas, escritos, em_3d, por_unidade,
                               quando, legenda, nome_do_arquivo, carimbo, quando_no_arquivo, serie_de, serie_ate,
                               acumulado, leituras, apoio, das_redes, cadastro_das_redes, estacoes, fora, uf, imovel,
                               automaticas, metodo, pela_regra, redes_na_tela)


def resto_do_mapa_da_chuva(evento, produto: variaveis.Produto, valores: pd.Series, medidas: pd.Series,
                           valores_apoio: pd.Series, celulas: pd.DataFrame, escritos: bool, em_3d: bool, por_unidade,
                           quando: str, legenda: str, nome_do_arquivo: str, carimbo: str, quando_no_arquivo: str,
                           serie_de, serie_ate, acumulado: bool, leituras: pd.DataFrame, apoio: pd.DataFrame,
                           das_redes: pd.DataFrame, cadastro_das_redes: pd.DataFrame, estacoes: pd.DataFrame,
                           fora: set[str], uf: str, imovel: car.Imovel | None, automaticas: dict[str, str] | None,
                           metodo: chuva_calc.Metodo, pela_regra: dict[str, str] | None, redes_na_tela: str) -> None:
    # O que vem com o mapa navegável da chuva, fora dele: a legenda, o "Baixar" e a chuva do ponto, da
    # estação ou do imóvel clicado
    if medidas.max() == 0:
        st.info(f"Não choveu em nenhuma estação em {quando}.")
    st.caption(f"{legenda}, {quando}: de {medidas.min():.1f} a {medidas.max():.1f} mm em {estacoes_no_mapa(valores)}. "
               "A superfície é a do mapa do boletim (o IDW das estações, com as vizinhas na borda), e abaixo "
               "da primeira classe, onde não choveu, fica branca. **Passe o mouse** em qualquer ponto para ler a chuva interpolada, "
               "e **clique** para ver a chuva do ponto, ou a de uma estação."
               + (f" Com o estado inteiro na tela, das estações a até {config.AGRUPAR_CHUVA_KM:g} km umas das outras "
                  "só aparece o número da que mais choveu, como no boletim: **aproxime o mapa** para ver o de "
                  "cada estação." if escritos else "")
               + (f" No relevo, {interativo.ALTURA_DO_TETO / por_unidade:g} mm sobem 100 km; **arraste com o "
                  "botão direito** para inclinar e girar." if em_3d and por_unidade else "")
               + nota_das_retiradas(fora, automaticas, pela_regra)
               + (f" **{redes_na_tela[:1].upper()}{redes_na_tela[1:]}**, que entram na superfície como as estações "
                  f"do INMET.{credito_das_redes(valores)}" if redes_na_tela else ""))
    with menu_de_baixar("interativo_chuva"):
        botoes_do_sig("interativo_chuva", boletim.nome_do_arquivo(nome_do_arquivo, uf, carimbo),
                      valores, valores_apoio, legenda, produto.unidade, produto.decimais, uf, quando_no_arquivo)

    objetos = evento.selection.get("objects", {}) if evento is not None else {}
    celula_clicada = objetos.get("pontos") or objetos.get(PONTOS_NO_RELEVO)
    clicada = objetos.get("estacoes") or objetos.get("cemaden") or objetos.get("ana")
    if clicada:
        st.session_state["escolha_chuva_interativa"] = ("estacao", clicada[0]["titulo"])
    elif celula_clicada:
        st.session_state["escolha_chuva_interativa"] = ("ponto", int(celula_clicada[0]["celula"]))
    tipo, escolhida = st.session_state.get("escolha_chuva_interativa", (None, None))
    if tipo is None and imovel is None:
        st.html(dica_do_painel("Clique num ponto do mapa ou numa estação para ver a chuva dele aqui."))
    # Hora a hora até 4 dias; mais que isso, por dia, para as barras caberem
    por_dia = (serie_ate - serie_de) > timedelta(days=4)
    # Por dia, os dias são os do método; hora a hora, as horas ficam no horário do estado
    fuso = config.recorte_de(uf).fuso
    if por_dia:
        leituras, apoio, das_redes = (chuva_calc.no_relogio(dados, metodo, fuso) for dados in (leituras, apoio, das_redes))
    # A chuva do ponto e a do imóvel, sem as retiradas e com o CEMADEN e a ANA, como o mapa
    do_mapa = retiradas.retirar(pd.concat([leituras, apoio, das_redes], ignore_index=True), fora)
    if imovel is not None:
        paineis_dos_imoveis(imovel, celulas, uf, legenda, na_tabela(1, "mm"),
                            lambda escolhido: painel_da_chuva_no_imovel(celulas, escolhido, do_mapa, uf, legenda, quando,
                                                                        serie_de, serie_ate, por_dia, acumulado,
                                                                        metodo),
                            "imovel_do_grafico_chuva")
    if tipo == "ponto":
        painel_da_chuva_no_ponto(celulas, escolhida, do_mapa, uf, legenda, quando, serie_de, serie_ate, por_dia,
                                 acumulado, metodo)
    elif tipo == "estacao" and escolhida in set(estacoes["Estação"]) | set(cadastro_das_redes["Estação"]):
        da_rede_clicada = escolhida in set(cadastro_das_redes["Estação"])
        serie = interativo.serie_da_chuva(das_redes if da_rede_clicada else leituras, escolhida, serie_de,
                                          serie_ate, por_dia)
        total = serie["chuva"].sum(min_count=1)
        st.subheader(f"{escolhida} — " + (f"{total:.1f} mm".replace(".", ",") if pd.notna(total) else "sem dado")
                     + f" de {chuva_calc.janela_em_texto(serie_de, serie_ate, metodo, fuso, uf)}")
        if serie.empty or pd.isna(total):
            st.info("A estação não registrou chuva nessa janela.")
        else:
            st.altair_chart(grafico_da_chuva_na_estacao(serie, por_dia), width="stretch")
            st.caption("As barras são a chuva de cada " + ("dia" if por_dia else "hora")
                       + "; a linha tracejada, o acumulado ao longo da janela." + NAVEGAR_NO_GRAFICO
                       + (f" Dados: {mapas.credito([escolhida])}." if da_rede_clicada else ""))


def mapa_navegavel_do_risco(modo: str, hora, dia, avaliadas: dict, completas: list, do_produto: list,
                            nomes_do_estado: set[str], fora: set[str], escritos: bool, em_3d: bool, uf: str,
                            recorte: config.Recorte, intervalo: tuple, imovel: car.Imovel | None = None,
                            info: DeltaGenerator | None = None) -> None:
    # A vista navegável da página Risco de Fogo: as classes da regra 30-30-30 no mapa que se aproxima
    # e se arrasta, com as três medidas no balão (no hora a hora). O clique abre as medidas do ponto
    # ou da estação no período, no painel ao lado (`info`, de 18/12/2026; o mapa vai onde a função é
    # chamada, numa caixa da altura que sobra)
    hora_local = por_hora = None
    if modo == variaveis.HORA:
        grade, pontos = avaliadas[hora].grade, avaliadas[hora].estacoes
        coluna, legenda = risco_fogo.COLUNA_NIVEL_HORA, "Na hora"
        hora_local = hora.tz_convert(recorte.fuso).tz_localize(None)
        das_celulas, horas_alto = avaliadas[hora].estacoes, None
        momento, quando = hora_local, f"{hora_local:%d/%m/%Y %H:%M}"
    elif modo == variaveis.DIA:
        # O balão traz a pior hora do dia e as três medidas dela (as horas em risco alto vêm junto)
        dias = risco.por_dia(avaliadas)
        grade, pontos = dias[dia], risco.pior_hora_das_estacoes(avaliadas, dia, recorte.fuso)
        coluna, legenda = risco_fogo.COLUNA_NIVEL_HORA, "Pior nível do dia"
        por_hora = pd.concat([avaliada.estacoes[["Estação", "Longitude", "Latitude", *interativo.MEDIDAS_DO_RISCO]]
                              .assign(hora=hora_do_dia.tz_convert(recorte.fuso))
                              for hora_do_dia, avaliada in risco.do_dia(avaliadas, dia).items()], ignore_index=True)
        horas_alto = None
        momento, quando = dia, f"{dia:%d/%m/%Y}"
    else:
        grade = risco.pior_nivel(avaliadas)
        pontos = risco.resumo(do_produto, config.Periodo.de_datas(*intervalo, fuso=recorte.fuso), uf)
        coluna, legenda = risco_fogo.COLUNA_NIVEL, "Pior nível do período"
        horas_alto = risco.horas_em_risco_alto(avaliadas)
        momento, quando = None, texto_do_periodo(intervalo)
    if modo != variaveis.HORA:
        das_celulas = pd.concat([avaliada.estacoes for avaliada in avaliadas.values()]).drop_duplicates("Estação")
    # As vizinhas já entraram na superfície; nos pontos, só as do estado, e sem as retiradas (o
    # resumo do período sai de todas)
    do_estado = retiradas.retirar(pontos[pontos["Estação"].isin(nomes_do_estado)], fora)
    nivel_da_estacao = do_estado.drop_duplicates("Estação").set_index("Estação")[coluna]
    pontos = interativo.pontos_de_risco(do_estado, coluna, legenda)
    com_medidas = modo == variaveis.HORA
    colunas = ["Estação", "Longitude", "Latitude"] + (list(interativo.MEDIDAS_DO_RISCO) if com_medidas else [])
    celulas = celulas_do_risco(grade, das_celulas[colunas].reset_index(drop=True), legenda, uf, com_medidas,
                               horas_alto, por_hora)
    if em_3d:
        imagem, relevo = None, interativo.relevo_de_classes(celulas)
        pontos = pontos.assign(altura=pontos["Estação"].map(nivel_da_estacao).to_numpy(dtype=float)
                               * interativo.metros_por_nivel())
    else:
        imagem, relevo = interativo.imagem_de_classes(grade, malha_fina(uf).dentro), None
    mapa = mapa_interativo(imagem, pontos, uf, escritos, celulas, interativo.COR_DO_PONTO_ESCOLHIDO_NO_RISCO,
                           relevo, imovel)
    with st.container(key="caixa_do_mapa_risco"):
        evento = st.pydeck_chart(mapa, on_select="rerun", selection_mode="single-object",
                                 key=chave_do_mapa("mapa_risco_interativo", em_3d, imovel), height="stretch")
        escala_no_mapa("escala_mapa_risco_interativo", legenda_do_risco(vertical=True))
    with info if info is not None else nullcontext():
        st.caption("Role para aproximar, arraste para deslocar, passe o mouse em qualquer ponto para ver o nível"
                   + (" e as três medidas interpoladas" if com_medidas
                      else ", a hora em que ele veio, com as três medidas dela, e as horas em risco alto"
                      if por_hora is not None else " e as horas em risco alto")
                   + ", e **clique** para ver as três medidas do ponto, ou as de uma estação, no período. A superfície "
                   "é a mesma do mapa do boletim: as três variáveis interpoladas separadas e a regra aplicada célula a "
                   "célula."
                   + (f" No relevo, cada nível sobe {interativo.metros_por_nivel() / 1000:.0f} km; **arraste com o "
                      "botão direito** para inclinar e girar." if em_3d else "")
                   + nota_das_retiradas(fora))
        titulo = "Risco de fogo na hora" if modo == variaveis.HORA else f"Risco de fogo: {legenda.lower()}"
        with menu_de_baixar("interativo_risco"):
            botao_do_geotiff("interativo_risco",
                             nome_do_geotiff(boletim.nome_do_arquivo("Risco de fogo", uf,
                                                                     carimbo_do_momento(modo, momento, intervalo))),
                             geotiff_da_grade(grade, uf, titulo, quando, mapas.CREDITO, METODO_DO_RISCO, classes=True),
                             AJUDA_DO_GEOTIFF_DO_RISCO)

        if imovel is not None:
            paineis_dos_imoveis(imovel, celulas, uf, legenda, risco_na_tabela,
                                lambda escolhido: painel_do_risco_no_imovel(celulas, escolhido, avaliadas, uf, legenda,
                                                                            recorte.fuso, hora_local),
                                "imovel_do_grafico_risco")
        # O ponto ou a estação clicada fica escolhida enquanto o deslizante anda, até outro clique
        objetos = evento.selection.get("objects", {}) if evento is not None else {}
        celula_clicada = objetos.get("pontos") or objetos.get(PONTOS_NO_RELEVO)
        if objetos.get("estacoes"):
            st.session_state["escolha_risco_interativo"] = ("estacao", objetos["estacoes"][0]["titulo"])
        elif celula_clicada:
            st.session_state["escolha_risco_interativo"] = ("ponto", int(celula_clicada[0]["celula"]))
        tipo, escolhida = st.session_state.get("escolha_risco_interativo", (None, None))
        if tipo is None and imovel is None:
            st.html(dica_do_painel("Clique num ponto do mapa ou numa estação para ver as três medidas dele aqui."))
        if tipo == "ponto":
            painel_do_risco_no_ponto(celulas, escolhida, avaliadas, uf, legenda, recorte.fuso, hora_local)
        elif tipo == "estacao" and escolhida in nomes_do_estado:
            st.subheader(escolhida)
            serie = interativo.serie_da_estacao(completas, escolhida, recorte.fuso)
            for grafico in graficos_do_risco(serie, hora_local):
                st.altair_chart(grafico, width="stretch")
            st.caption(f"A linha tracejada é o limiar de cada condição ({config.LIMIAR_TEMP_MAX:g} °C, "
                       f"{config.LIMIAR_UMIDADE_MIN:g} % e {config.LIMIAR_RAJADA:g} km/h); os pontos vermelhos, "
                       "as horas em que ela valeu." + (" A linha azul é a hora do mapa." if hora_local is not None
                                                       else "") + NAVEGAR_NO_GRAFICO)


# =====================================================
# PÁGINAS DO OBSERVADO: MAPAS, CHUVA E RISCO DE FOGO
# =====================================================
# Até a v0.4.4 cada assunto tinha duas páginas: o Painel, com os mapas do boletim, e os Mapas
# interativos. Desde a v0.4.5 (pedido da equipe, 24/11/2026) é uma página por assunto, com o seletor
# "Mapa: Navegável | Boletim" dos Raios, e uma variável por vez nas duas vistas. Os controles comuns
# (a agregação, a variável, o instante) ficam em cima e valem para as duas: trocar de vista não
# muda a escolha nem consulta de novo. O que não é mapa (as séries, as cascatas, os gráficos do
# risco) vem embaixo, rolando a página
VISTAS_DO_MAPA = ("Navegável", "Boletim")
LOCALIZACAO = "Localização das estações"
MODOS_DA_CHUVA = ("Acumulado", "Hora a hora", "Por dia")
MAPAS_DO_PERIODO_NO_RISCO = ("Pior nível", "Horas em risco alto")


def texto_do_periodo(intervalo: tuple) -> str:
    return (f"{intervalo[0]:%d/%m/%Y}" if intervalo[0] == intervalo[1]
            else f"{intervalo[0]:%d/%m/%Y} a {intervalo[1]:%d/%m/%Y}")


def sem_token() -> None:
    if config.TOKEN_INMET in ("", config.TOKEN_EXEMPLO):
        st.error("Token do INMET não configurado. Preencha `TOKEN_INMET` no arquivo `.env` e recarregue a página.")
        st.stop()


def barra_do_observado(aviso) -> tuple[str, config.Recorte, tuple, pd.DataFrame, car.Imovel | None]:
    # A barra lateral das três páginas: o estado e o período, que valem para tudo; o mapa de fundo e o
    # imóvel do CAR, que valem para a vista navegável; e o cache local
    with st.sidebar:
        st.header("Filtros")
        uf, recorte, intervalo = filtros_de_estado_e_periodo()
        try:
            estacoes = carregar_estacoes(uf).sort_values("Estação")
        except fonte.ErroFonte:
            sem_lista_de_estacoes(aviso, uf)
        st.checkbox("Mapa de fundo", value=True, key="fundo_interativo",
                    help="No mapa navegável: países, cidades, estradas e rios, para ver além do estado. Vem da "
                         "internet: sem rede, o fundo some e o resto do mapa continua. Desligado, ficam só os "
                         "limites do estado e dos municípios.")
        imovel = imovel_da_barra()
        st.divider()
        guardadas, megabytes = coleta.tamanho_do_cache()
        st.caption(f"Cache local: {guardadas} estações, {megabytes:.1f} MB")
        if st.button("Limpar cache", width="stretch"):
            st.cache_data.clear()
            st.success(f"{coleta.limpar_cache()} arquivos removidos.")
    return uf, recorte, intervalo, estacoes, imovel


def carregar_todas_as_estacoes(uf: str, estacoes: pd.DataFrame, chave: str) -> bool:
    # Os mapas usam todas as estações do estado, e não só as escolhidas nas séries. A primeira consulta
    # demora: ela só sai quando alguém pede
    if st.session_state.get("mapa_liberado"):
        return True
    st.info(f"O mapa usa as {len(estacoes)} estações do estado, mais as vizinhas para a borda. Na primeira vez a "
            "consulta demora alguns minutos; depois vem do cache.")
    if st.button(f"Carregar todas as estações de {uf}", type="primary", key=chave):
        st.session_state["mapa_liberado"] = True
        st.rerun()
    return False


# ----- MAPAS ---------------------------------------------------------------------------------
def pagina_mapas() -> None:
    # Desde 18/12/2026, com o mapa à esquerda e o painel à direita (mapa_e_painel), como a Chuva e o
    # Risco de Fogo: à esquerda, os controles, a linha do tempo e o mapa; no painel, o cartão no lugar
    # do título, a maior, a menor e a média das estações, a legenda e o "Baixar" do mapa, a série do
    # ponto clicado, a gaveta das retiradas, as séries temporais e, num expansor, a qualidade dos dados,
    # que era uma aba
    lado, painel = mapa_e_painel("mapas")
    with lado:
        corpo_dos_mapas(lado, painel)


def corpo_dos_mapas(lado: DeltaGenerator, painel: DeltaGenerator) -> None:
    filtros = filtros_do_mapa(lado, "mapas")
    cartao, aviso, lugar_dos_numeros, info, lugar_da_gaveta, embaixo = (
        painel.empty(), *(painel.container() for _ in range(5)))
    cartao.html(cartao_do_painel("Observado · estações", "Mapas", "Uma variável por vez", False))
    sem_token()
    uf, recorte, intervalo, estacoes, imovel = barra_do_observado(aviso)
    inicio, fim = janela_do_periodo(intervalo, recorte)
    mapa_das_variaveis(uf, recorte, intervalo, estacoes, inicio, fim, imovel,
                       filtros, cartao, lugar_dos_numeros, info, lugar_da_gaveta)
    with embaixo:
        st.divider()
        tabela, falharam, nomes = series_das_estacoes(uf, intervalo, estacoes, inicio, fim)
        with st.expander("Qualidade dos dados", icon=":material/fact_check:", key="expansor_qualidade_dos_dados"):
            qualidade_dos_dados(uf, estacoes, inicio, fim, tabela, falharam, nomes)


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


def mapa_das_variaveis(uf: str, recorte: config.Recorte, intervalo: tuple, estacoes: pd.DataFrame,
                       inicio: datetime, fim: datetime, imovel: car.Imovel | None, filtros: DeltaGenerator,
                       cartao, lugar_dos_numeros: DeltaGenerator, info: DeltaGenerator,
                       lugar_da_gaveta: DeltaGenerator) -> None:
    rotulo_modo = filtros.segmented_control("Agregação", list(MODOS_MAPA), default=list(MODOS_MAPA)[0],
                                            key="modo_mapa", width="content") or list(MODOS_MAPA)[0]
    modo = MODOS_MAPA[rotulo_modo]
    # A chuva tem página própria: os acumulados dela olham para trás do período
    catalogo = [produto.nome for produto in variaveis.disponiveis(modo, variaveis.MAPA) if produto.grandeza != "Chuva"]
    catalogo.append(LOCALIZACAO)
    padrao = next((nome for nome in variaveis.PADRAO_MAPA[modo] if nome in catalogo), catalogo[0])
    nome = filtros.selectbox("Variável", catalogo, index=catalogo.index(padrao), key=f"variavel_mapa_{modo}",
                             width=280,
                             help="Uma por vez. Cada uma traz a sua regra: a máxima do dia é a maior das máximas "
                                  "horárias, nunca a média delas. A última mostra onde fica cada estação.")
    if nome == LOCALIZACAO:
        # Onde fica cada estação é a referência dos pontos dos outros mapas: não tem boletim
        filtros.segmented_control("Mapa", VISTAS_DO_MAPA[:1], default=VISTAS_DO_MAPA[0], disabled=True,
                                  key="vista_localizacao", help="A localização das estações não tem boletim.",
                                  width="content")
        localizacao_das_estacoes(uf, filtros, cartao, lugar_dos_numeros, info)
        return
    vista = filtros.segmented_control("Mapa", VISTAS_DO_MAPA, default=VISTAS_DO_MAPA[0], key="vista_mapa",
                                      width="content") or VISTAS_DO_MAPA[0]
    # As opções do desenho num menu, para a linha de cima caber numa linha só
    with filtros.popover("Opções", icon=":material/tune:", key="opcoes_mapas"):
        escritos = st.checkbox("Mostrar o valor de cada estação", value=True, key="valores_mapa",
                               help="Lado a lado os valores se cobrem: desligue para ler só o padrão das cores, ou "
                                    "aproxime o mapa.")
        ajustar = st.checkbox("Ajustar a escala ao dado", value=False, key="ajustar_mapa",
                              help="Desligada, a escala é fixa: a mesma cor quer dizer o mesmo valor em qualquer "
                                   "dia. Ligue para ver o padrão de um dia sem variação, sabendo que as cores "
                                   "mudam de significado.")
    if not carregar_todas_as_estacoes(uf, estacoes, "liberar_mapas"):
        return
    leituras, ausentes = carregar_leituras(tuple(estacoes["CD_ESTACAO"]), tuple(estacoes["Estação"]), inicio, fim, uf)
    # As vizinhas vêm numa consulta à parte para o caminho do produto ficar intocado: o que sai delas
    # só alimenta a interpolação da borda
    vizinhas = estacoes_vizinhas(uf)
    apoio, _ = carregar_leituras(tuple(vizinhas["CD_ESTACAO"]), tuple(vizinhas["Estação"]), inicio, fim, uf,
                                 "Consultando as estações vizinhas")
    produto = variaveis.por_nome(nome)
    if not all(coluna in leituras for coluna in produto.colunas):
        st.warning(f"A API não devolveu {produto.nome.lower()} no período.")
        return
    # As estações retiradas da variável saem do ponto e da superfície nas duas vistas; a série da
    # estação clicada fica com todas
    with lugar_da_gaveta:
        gaveta_das_retiradas("mapas", [produto.grandeza], estacoes, vizinhas)
    fora = retiradas_da_variavel(produto.grandeza)
    paradas = variaveis.momentos(leituras, modo, produto.colunas)
    if modo == variaveis.PERIODO:
        momento, rotulo = None, texto_do_periodo(intervalo)
    elif not paradas:
        st.warning("Sem leituras no período escolhido.")
        return
    else:
        formatar = ((lambda marca: f"{marca:%d/%m/%Y}") if modo == variaveis.DIA
                    else (lambda marca: f"{marca:%d/%m %H:%M}"))
        momento = linha_do_tempo("Quando", paradas, f"quando_mapa_{modo}", formatar)
        rotulo = formatar(momento)
    # O cartão e os números do que o mapa mostra: as estações do estado, sem as retiradas
    estado = (f"No período · {rotulo}" if modo == variaveis.PERIODO
              else f"No dia · {rotulo}" if modo == variaveis.DIA else f"Na hora · {momento:%d/%m/%Y %H:%M}")
    cartao.html(cartao_do_painel(f"Observado · {uf}", produto.nome, estado, False,
                                 produto.regra[:1].upper() + produto.regra[1:]))
    numeros = numeros_da_variavel(produto, variaveis.por_estacao(
        produto, retiradas.retirar(variaveis.recorte(leituras, modo, momento), fora)))
    if numeros:
        lugar_dos_numeros.html(numeros_do_painel(numeros, "Nas estações", colunas=len(numeros)))
    horas_janela = {variaveis.HORA: 1.0, variaveis.DIA: 24.0}.get(modo, (fim - inicio).total_seconds() / 3600)
    niveis = niveis_da_escala(produto, horas_janela, ajustar)
    if vista == VISTAS_DO_MAPA[0]:
        mapa_navegavel_da_variavel(produto, modo, momento, rotulo, leituras, apoio, estacoes, fora, escritos,
                                   niveis, uf, intervalo, imovel, info)
    else:
        boletim_da_variavel(produto, modo, momento, rotulo, leituras, apoio, paradas, fora, escritos, niveis,
                            horas_janela, uf, intervalo, config.Periodo.de_datas(*intervalo, fuso=recorte.fuso), info)
        info.caption(f"Interpolação IDW (potência {config.IDW_POTENCIA}, {config.IDW_VIZINHOS} vizinhos) sobre as "
                     f"{len(estacoes)} estações do estado mais {len(vizinhas)} de fora dele, que seguram a "
                     "superfície na borda sem entrar em tabela nem ranking.")
    if ausentes:
        info.caption(f"Sem dados no período ({len(ausentes)}): {', '.join(ausentes)}")


def series_das_estacoes(uf: str, intervalo: tuple, estacoes: pd.DataFrame, inicio: datetime,
                        fim: datetime) -> tuple[pd.DataFrame, list[str], list[str]]:
    # As séries das estações escolhidas, no painel, embaixo do que é do mapa. Elas e as grandezas são
    # escolhidas aqui, e não na barra lateral: só as séries (e a Qualidade dos dados) usam essa escolha
    st.subheader("Séries temporais")
    # As escolhidas que não são do estado saem antes do widget: trocando o estado, as do anterior não
    # estão mais entre as opções, e o Streamlit recusaria o valor guardado
    st.session_state["estacoes"] = [nome for nome in st.session_state.get("estacoes", [])
                                    if nome in set(estacoes["Estação"])]
    nomes = st.multiselect("Estações", estacoes["Estação"].tolist(), key="estacoes",
                           help="Cada estação vira uma linha no gráfico. Os mapas usam sempre todas as estações do "
                                "estado.")
    # Uma grandeza dá um gráfico, com as suas séries dentro (máxima, mínima, média): escalas diferentes
    # nunca se misturam num eixo só. A chuva fica na página dela, em cascata
    st.session_state.setdefault("grandezas", ["Temperatura", "Vento"])
    escolhidas = st.multiselect(
        "Grandezas", [nome for nome in variaveis.grandezas(variaveis.HORA, variaveis.GRAFICO) if nome != "Chuva"],
        key="grandezas", help="Cada grandeza ganha o seu gráfico, com as séries que a equipe de meteorologia definiu.")
    if not nomes:
        st.info("Escolha ao menos uma estação para ver as séries.")
        return pd.DataFrame(), [], []
    codigos = tuple(estacoes.set_index("Estação").loc[nomes, "CD_ESTACAO"])
    tabela, falharam = carregar_leituras(codigos, tuple(nomes), inicio, fim, uf)
    if tabela.empty:
        st.warning("Nenhuma das estações escolhidas tem dados nesse período.")
        return tabela, falharam, nomes
    if falharam:
        st.warning(f"Sem dados ou falha na consulta: {', '.join(falharam)}")
    horas_esperadas = max(qualidade.horas_esperadas(inicio, fim, datetime.now(config.FUSO_UTC)), 1)
    modo_grafico = MODOS_GRAFICO[st.radio("Agregação", list(MODOS_GRAFICO), horizontal=True, key="modo_serie")]
    st.markdown(ESTILO_BALAO, unsafe_allow_html=True)
    lidas = len(qualidade.com_medida(tabela))
    st.caption(f"{lidas} leituras de {tabela['Estação'].nunique()} estações · "
               f"{lidas / (horas_esperadas * len(nomes)):.0%} das horas do período têm registro · "
               "Na legenda, **clique numa série** para deixar só ela no gráfico e no balão; "
               "**Shift+clique** na série destacada traz todas de volta.")
    if not escolhidas:
        st.info("Escolha ao menos uma grandeza acima.")
    for grandeza in escolhidas:
        longo, produtos = series_da_grandeza(tabela, grandeza, modo_grafico)
        if longo.empty:
            st.warning(f"{grandeza}: a API não devolveu essa medição no período.")
            continue
        st.subheader(grandeza)
        # A direção sai num gráfico próprio: em graus, ela não divide o eixo com km/h — juntar duas
        # unidades num eixo só é o tipo de gráfico que engana quem lê
        circulares = [produto for produto in produtos if produto.colunas[0] in COLUNAS_CIRCULARES]
        for produto in circulares:
            rotulo = variaveis.rotulo_curto(produto)
            st.altair_chart(desenhar(longo[longo["Série"] == rotulo], f"{produto.nome} ({produto.unidade})", False,
                                     modo_grafico, produto.decimais), width="stretch")
            st.caption("A direção ligada por linha engana: entre 350° e 10° o vento mal mudou, mas o traço "
                       "desce o gráfico inteiro. Para o rumo do período, veja a rosa dos ventos abaixo.")
            longo = longo[longo["Série"] != rotulo]
        restantes = [produto for produto in produtos if produto not in circulares]
        if not restantes:
            continue
        primeiro = restantes[0]
        st.altair_chart(desenhar(longo, f"{grandeza} ({primeiro.unidade})", primeiro.zero_na_base, modo_grafico,
                                 primeiro.decimais), width="stretch")
        st.caption(" · ".join(f"**{variaveis.rotulo_curto(produto)}**: {produto.regra}" for produto in restantes))

    if "VEN_DIR" in tabela and "VEN_VEL" in tabela:
        with st.expander("Rosa dos ventos do período"):
            st.caption("De onde o vento veio, em horas. Cada anel é uma faixa de velocidade; a faixa mais escura "
                       f"é a que interessa ao risco de fogo (≥ {FAIXAS_VENTO[-1][0]:g} km/h).")
            mostradas = nomes[:ROSAS_MAXIMAS]
            # Duas por linha no painel; a que fica sozinha na linha sai do mesmo tamanho das outras e no
            # meio, em vez de esticada na largura inteira
            for comeco in range(0, len(mostradas), ROSAS_POR_LINHA):
                fila = mostradas[comeco:comeco + ROSAS_POR_LINHA]
                colunas = st.columns(ROSAS_POR_LINHA) if len(fila) > 1 else st.columns([1, 2, 1])[1:2]
                for coluna_tela, nome_estacao in zip(colunas, fila):
                    with coluna_tela:
                        st.pyplot(rosa_dos_ventos(tabela, nome_estacao), width="stretch")
            if len(nomes) > ROSAS_MAXIMAS:
                st.caption(f"Mostrando as {ROSAS_MAXIMAS} primeiras de {len(nomes)} estações escolhidas.")

    with st.expander("Ver e baixar os dados"):
        # Tudo o que a API devolveu, e não só as grandezas escolhidas: quem baixa quer o dado bruto, e os
        # códigos são os do próprio INMET
        visivel = coleta.planilha(tabela, uf)
        st.caption("Todas as colunas que a API do INMET devolve para as estações e o período escolhidos, com os "
                   "códigos dela — inclusive as que nenhum gráfico usa, como a sensação térmica (`TEM_SEN`) e a "
                   "tensão da bateria (`TEN_BAT`). **Vento em km/h**: a API manda em m/s e o painel converte ao "
                   f"carregar, como fazem os produtos. `{coleta.DATA_LOCAL} ({uf})` é o horário do estado; "
                   "`DT_MEDICAO` e `HR_MEDICAO` são os da API, em UTC.")
        st.dataframe(coleta.arredondado(visivel), width="stretch", height=300)
        st.download_button("Baixar CSV", coleta.csv(visivel),
                           file_name=f"leituras_{intervalo[0]:%Y%m%d}_a_{intervalo[1]:%Y%m%d}.csv", mime="text/csv")
    return tabela, falharam, nomes


def qualidade_dos_dados(uf: str, estacoes: pd.DataFrame, inicio: datetime, fim: datetime, tabela: pd.DataFrame,
                        falharam: list[str], nomes: list[str]) -> None:
    todas = st.checkbox(f"Analisar todas as estações de {uf}", value=False,
                        help="Ignora as estações escolhidas nas séries temporais. Na primeira vez demora, porque "
                             "baixa tudo; depois vem do cache.")
    if todas:
        base, ausentes = carregar_leituras(tuple(estacoes["CD_ESTACAO"]), tuple(estacoes["Estação"]), inicio, fim, uf)
    elif not nomes:
        st.info("Escolha as estações nas **Séries temporais**, logo acima, ou marque a caixa para analisar "
                "todas.")
        return
    else:
        base, ausentes = tabela, falharam
    if base.empty:
        st.warning("Sem dados para analisar nesse período.")
        return
    agora = datetime.now(config.FUSO_UTC)
    resumo = qualidade.resumo_por_estacao(base, qualidade.horas_esperadas(inicio, fim, agora))
    impossiveis = qualidade.valores_impossiveis(base)
    travados = qualidade.sensores_travados(base)

    # Os números como os do painel, dois por linha: quatro métricas lado a lado não cabem nele
    st.html(numeros_do_painel([
        ("Estações analisadas", inteiro_br(len(resumo)), f"todas de {uf}" if todas else "as escolhidas nas séries"),
        ("Completude média", f"{resumo['Completude'].mean():.0f} <small>%</small>", "das horas do período"),
        ("Valores impossíveis", inteiro_br(len(impossiveis)), "fora da faixa plausível"),
        ("Horas travadas", inteiro_br(int(resumo["Horas travadas"].sum())), "a mesma leitura repetida"),
    ], "No período", colunas=2))
    if ausentes:
        st.warning(f"Sem dados ou falha na consulta ({len(ausentes)}): {', '.join(ausentes)}")

    st.subheader("Por estação")
    st.caption("Da pior para a melhor. Completude é quanto das horas do período tem registro.")
    st.dataframe(coleta.arredondado(resumo), width="stretch", hide_index=True, height=340, column_config={
        "Completude": st.column_config.ProgressColumn("Completude", format="%.0f%%", min_value=0, max_value=100),
    })

    st.subheader("Completude por dia")
    completude = qualidade.completude_por_dia(base, agora)
    longo = (completude.reset_index()
             .melt("Estação", var_name="Dia", value_name="Completude")
             .assign(Dia=lambda dias: dias["Dia"].astype(str)))
    st.altair_chart(
        grafico(longo).mark_rect().encode(
            x=alt.X("Dia:O", title=None, axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS)),
            y=alt.Y("Estação:N", title=None, sort=list(resumo["Estação"]), axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS)),
            color=alt.Color("Completude:Q", title="% das horas", scale=alt.Scale(scheme="blues", domain=[0, 100])),
            tooltip=["Estação", "Dia", alt.Tooltip("Completude:Q", format=".0f")],
        ).properties(height=max(18 * len(completude), 120)),
        width="stretch")

    st.subheader("Completude por variável")
    st.caption("A estação pode registrar a hora e mesmo assim não medir tudo. Aqui aparece o sensor que parou "
               "sozinho, sem a estação sair do ar.")
    por_variavel = qualidade.completude_por_variavel(base).rename(columns=NOMES_CURTOS)
    longo_variavel = por_variavel.reset_index().melt("Estação", var_name="Variável", value_name="Completude")
    st.altair_chart(
        grafico(longo_variavel).mark_rect().encode(
            x=alt.X("Variável:N", title=None, axis=alt.Axis(labelAngle=-45, labelFontSize=FONTE_DOS_EIXOS)),
            y=alt.Y("Estação:N", title=None, sort=list(resumo["Estação"]), axis=alt.Axis(labelFontSize=FONTE_DOS_EIXOS)),
            color=alt.Color("Completude:Q", title="% das horas", scale=alt.Scale(scheme="blues", domain=[0, 100])),
            tooltip=["Estação", "Variável", alt.Tooltip("Completude:Q", format=".0f")],
        ).properties(height=max(18 * len(por_variavel), 120)),
        width="stretch")

    with st.expander(f"Valores impossíveis ({len(impossiveis)})"):
        impossiveis = impossiveis.assign(
            Variável=impossiveis["Variável"].map(NOMES_CURTOS).fillna(impossiveis["Variável"]))
        st.caption("Leituras fora da faixa plausível da variável — costuma ser defeito de sensor.")
        st.dataframe(coleta.arredondado(impossiveis), width="stretch", hide_index=True, height=260)

    with st.expander(f"Sensores travados ({len(travados)} trecho{'s' if len(travados) != 1 else ''})"):
        travados = travados.assign(Variável=travados["Variável"].map(NOMES_CURTOS).fillna(travados["Variável"]))
        st.caption(f"A mesma leitura repetida por {qualidade.HORAS_TRAVADO} horas ou mais, em temperatura, umidade "
                   "ou pressão. Chuva e vento ficam de fora: zero repetido ali é normal.")
        st.dataframe(coleta.arredondado(travados), width="stretch", hide_index=True, height=260)

    st.caption(f"**Radiação negativa** à noite é ruído comum do sensor, não defeito — por isso aparece numa coluna "
               f"própria, e não como valor impossível. **Bateria** abaixo de {qualidade.TENSAO_MINIMA:g} V costuma "
               "anteceder a estação sair do ar.")


# ----- CHUVA ---------------------------------------------------------------------------------
# A chuva tem página própria porque é a única que precisa de dado fora do período escolhido: o
# acumulado de 96 h, e o do mês, começam antes do início da janela da barra lateral. Uma consulta
# só, desde a véspera do começo do mês da primeira hora do período, fecha qualquer janela de qualquer
# instante, em qualquer método
def barra_da_janela(onde, fins: list, rotulo: str, metodo: chuva_calc.Metodo, fuso, inicio_m,
                    uf: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    # A barra "Acumulado até" com os dois marcadores da janela, que andam juntos (chuva_calc.janela_na_barra).
    # O Streamlit guarda o par que a pessoa arrastou; quando a janela tem de ser outra (o outro marcador
    # vai atrás, a janela muda de tamanho, chega a hora nova), a barra nasce de novo, com outra chave,
    # já no par certo. Escrever o par na chave não serve: o modo de intervalo exige o `value`, e os dois
    # juntos deixam um aviso no log do servidor
    versao = st.session_state.setdefault("versao_da_barra_chuva", 0)
    escolhida = st.session_state.get(f"ate_chuva_{versao}")
    comeco, fim = chuva_calc.janela_na_barra(escolhida, st.session_state.get("janela_da_barra_chuva"), fins,
                                             rotulo, metodo, fuso, inicio_m)
    if escolhida is not None and tuple(escolhida) != (comeco, fim):
        versao += 1
        st.session_state["versao_da_barra_chuva"] = versao
    fixa = chuva_calc.tamanho_fixo(rotulo)
    comeco, fim = onde.select_slider(
        "Acumulado até", options=chuva_calc.marcas_da_barra(fins, rotulo, metodo, fuso, inicio_m),
        value=(comeco, fim), key=f"ate_chuva_{versao}",
        format_func=lambda marca: chuva_calc.hora(marca, metodo, fuso, uf),
        help="Os dois marcadores são o começo e o fim da janela"
             + (", e andam juntos: arraste qualquer um deles." if fixa
                else ". Arraste os dois, dentro do período da barra lateral: o acumulado é a chuva entre eles."
                if rotulo == chuva_calc.PERIODO
                else ". Arraste o do fim: o começo fica no dia 1º do mês.")
             + " A barra vai até o último registro do INMET: com o período da barra lateral chegando a ontem, "
               "até o de hoje."
             + (f" No {metodo.nome}, só os horários em que a janela fecha, em UTC, com a hora de {uf} ao lado."
                if metodo.fixo
                else f" No UTC, qualquer hora, em UTC, com a hora de {uf} ao lado." if metodo.em_utc else ""))
    st.session_state["janela_da_barra_chuva"] = chuva_calc.lembranca_da_barra(comeco, fim, fins, rotulo, inicio_m)
    return comeco, fim


def manter_a_escolha(chave: str, opcoes: list, ate_ela=lambda opcao, anterior: opcao <= anterior) -> None:
    # Para o select_slider sem `value`: fica a escolha de antes, se ainda é uma das opções; se não (outro
    # método, outra janela, outro período), a última opção até ela, ou a última de todas
    anterior = st.session_state.get(chave)
    antes = [] if anterior is None else [opcao for opcao in opcoes if ate_ela(opcao, anterior)]
    st.session_state[chave] = antes[-1] if antes else opcoes[-1]


def numeros_da_chuva(valores: pd.Series) -> list[tuple[str, str, str]]:
    # Os cartões do painel, como os da chuva no Mapa de camadas: a maior chuva e quantas estações
    # tiveram 1 mm ou mais, do estado e sem as retiradas, como no mapa
    medidas = valores.dropna()
    if medidas.empty:
        return []
    return [("Maior chuva", f"{numero_br(medidas.max(), 1)} <small>mm</small>", str(medidas.idxmax())),
            ("Estações com chuva", inteiro_br(int((medidas >= 1).sum())),
             f"de {inteiro_br(len(medidas))}, com 1 mm ou mais")]


def pagina_chuva() -> None:
    # Desde 17/12/2026, com o mapa à esquerda e o painel à direita (mapa_e_painel), como o Mapa de
    # camadas, os Raios e os Rios: à esquerda, os controles, a barra da janela (ou o "Quando") e o mapa;
    # no painel, o cartão no lugar do título, os números, a legenda e o "Baixar" do mapa, a chuva do
    # ponto clicado, as gavetas das retiradas (paradas, e não flutuando), as barras por estação e as
    # cascatas. O que só avisa (a consulta por fazer, a janela que não fechou) fica no lugar do mapa
    lado, painel = mapa_e_painel("chuva")
    with lado:
        corpo_da_chuva(lado, painel)


def corpo_da_chuva(lado: DeltaGenerator, painel: DeltaGenerator) -> None:
    filtros = filtros_do_mapa(lado, "chuva")
    cartao, aviso, lugar_dos_numeros, info, lugar_da_gaveta, embaixo = (
        painel.empty(), *(painel.container() for _ in range(5)))
    # O cartão de antes do mapa (a consulta por fazer, a janela que não fechou); com o mapa, ele traz a janela
    cartao.html(cartao_do_painel("Observado · estações", "Chuva", "INMET, SEMADESC, CEMADEN e ANA", False))
    sem_token()
    uf, recorte, intervalo, estacoes, imovel = barra_do_observado(aviso)
    inicio, fim = janela_do_periodo(intervalo, recorte)
    fuso = recorte.fuso
    inicio_local, fim_local = inicio.astimezone(fuso), fim.astimezone(fuso)
    horas_do_periodo = pd.date_range(inicio_local + pd.Timedelta(hours=1), fim_local, freq="h")
    desde = chuva_calc.inicio_necessario(horas_do_periodo[0])
    carga = chuva_calc.inicio_da_carga(horas_do_periodo[0])
    modo = filtros.segmented_control("Agregação", MODOS_DA_CHUVA, default=MODOS_DA_CHUVA[0], key="modo_chuva",
                                     width="content") or MODOS_DA_CHUVA[0]
    if modo == MODOS_DA_CHUVA[0]:
        # No acumulado, com o período chegando a ontem, a consulta e a barra vão até o último registro de
        # hoje, e a janela anda com ele (pedido de 08/12/2026). Hora a hora e por dia ficam no período
        _, fim = janela_do_periodo((intervalo[0], chuva_calc.ultimo_dia_da_barra(intervalo[1], date.today())),
                                   recorte)
        fim_local = fim.astimezone(fuso)
        horas_do_periodo = pd.date_range(inicio_local + pd.Timedelta(hours=1), fim_local, freq="h")
    nome_do_metodo = filtros.segmented_control(
        "Método", list(chuva_calc.METODOS), default=chuva_calc.LOCAL.nome, key="metodo_chuva", width="content",
        format_func=lambda nome: uf if nome == chuva_calc.LOCAL.nome else nome, disabled=modo == "Hora a hora",
        help=f"Onde o dia vira e onde a janela fecha. **{uf}**: o dia de 00:00 a 24:00 no horário do estado, e a "
             "janela termina em qualquer hora. **INMET**: o dia de 12 a 12 UTC, com a data do fim. **OMM**: o dia "
             "de 00 a 24 UTC. No INMET e na OMM, as janelas de 3, 6 e 12 h fecham nos múltiplos delas, em UTC, e "
             "as de um dia ou mais, o mensal e o do período na virada do dia do método. **UTC**: o dia da OMM, mas "
             f"a janela termina em qualquer hora, como no {uf}, com as horas em UTC. Na hora a hora, não muda "
             "nada.")
    # Hora a hora, a hora é a mesma em qualquer método
    metodo = (chuva_calc.METODOS.get(nome_do_metodo or "", chuva_calc.LOCAL) if modo != "Hora a hora"
              else chuva_calc.LOCAL)
    # O período da barra lateral nos dias do método: no INMET, das 12 UTC da véspera do primeiro dia às
    # 12 UTC do último; na OMM e no UTC, das 00 UTC do primeiro às 24 UTC do último. O fim do último dia no
    # estado é o teto
    inicio_m = chuva_calc.comeco_do_dia(intervalo[0], metodo, fuso)
    fim_m = min(fim_local, chuva_calc.comeco_do_dia(intervalo[1] + timedelta(days=1), metodo, fuso))
    vista = filtros.segmented_control("Mapa", VISTAS_DO_MAPA, default=VISTAS_DO_MAPA[0], key="vista_chuva",
                                      width="content") or VISTAS_DO_MAPA[0]
    # As opções do desenho num menu, para a linha de cima caber numa linha só
    with filtros.popover("Opções", icon=":material/tune:", key="opcoes_chuva"):
        escritos = st.checkbox("Mostrar o valor de cada estação", value=True, key="valores_chuva",
                               help="O número sobre cada estação. Desligado, fica só o ponto.")
        ajustar = st.checkbox("Ajustar a escala ao dado", value=False, key="ajustar_chuva",
                              help="Desligada, as classes são as do boletim: 20 mm têm a mesma cor em qualquer mapa.")
        em_3d = st.checkbox(
            "Relevo 3D", value=False, key="relevo_chuva", disabled=vista != VISTAS_DO_MAPA[0],
            help="Só no mapa navegável. A chuva vira altura: o topo da escala sobe 100 km, e o mapa abre "
                 "inclinado. Arraste com o botão direito para inclinar e girar.") and vista == VISTAS_DO_MAPA[0]
    if not st.session_state.get("chuva_liberada"):
        st.info(f"Os acumulados olham para trás: para fechar o mensal, a consulta vai até **{carga:%d/%m}**. São as "
                f"{len(estacoes)} estações do estado, mais as vizinhas para a borda. Na primeira vez demora; depois "
                "vem do cache.")
        if st.button("Carregar a chuva do mês", type="primary", key="liberar_chuva"):
            st.session_state["chuva_liberada"] = True
            st.rerun()
        return
    leituras, ausentes = carregar_leituras(tuple(estacoes["CD_ESTACAO"]), tuple(estacoes["Estação"]),
                                           carga.astimezone(config.FUSO_UTC), fim, uf,
                                           f"Consultando a chuva desde {carga:%d/%m}")
    vizinhas = estacoes_vizinhas(uf)
    apoio, _ = carregar_leituras(tuple(vizinhas["CD_ESTACAO"]), tuple(vizinhas["Estação"]),
                                 carga.astimezone(config.FUSO_UTC), fim, uf, "Consultando a chuva das estações vizinhas")
    if leituras.empty or chuva_calc.COLUNA not in leituras:
        st.warning("Não veio chuva de nenhuma estação no período.")
        return
    # Os pluviômetros do CEMADEN e as telemétricas da ANA (lendo do banco) entram como as estações do
    # INMET, e saem pela mesma gaveta: as do estado, juntas, são "as outras redes"; as da ANA dos estados
    # vizinhos seguram a borda com as vizinhas do INMET
    cadastro_cemaden, cadastro_ana = estacoes_do_cemaden(uf), estacoes_da_ana(uf)
    cadastro_das_redes = pd.concat([cadastro_cemaden, cadastro_ana[como_do_estado(cadastro_ana, uf)]], ignore_index=True)
    # A gaveta sai depois da janela escolhida, com as que a regra da chuva tirar, mas no lugar dela no
    # painel

    def gaveta(pela_regra: dict[str, str] | None = None, com_a_regra: bool = False) -> None:
        with lugar_da_gaveta:
            gaveta_das_retiradas("chuva", ["Chuva"], estacoes, vizinhas, cadastro_cemaden, pela_regra,
                                 cadastro_ana=cadastro_ana, sem_pluviometro=ana_sem_pluviometro(uf),
                                 aviso=None if com_a_regra else SEM_A_REGRA_DA_CHUVA)

    fora = retiradas_da_variavel("Chuva")
    ana_do_estado, ana_vizinhas = carregar_chuva_ana(carga.astimezone(config.FUSO_UTC), fim, uf)
    das_redes = juntas(carregar_chuva_cemaden(carga.astimezone(config.FUSO_UTC), fim, uf), ana_do_estado)
    apoio = juntas(apoio, ana_vizinhas)
    periodo_painel = config.Periodo.de_datas(*intervalo, fuso=recorte.fuso)
    if modo == MODOS_DA_CHUVA[0]:
        janela_tela = ate_tela = st.container(horizontal=True, gap="small", vertical_alignment="bottom",
                                              key="janela_e_barra_chuva")
        rotulos_janela = chuva_calc.rotulos()
        rotulo = janela_tela.selectbox("Janela", rotulos_janela, index=rotulos_janela.index("24 h"), key="janela_chuva",
                                       width=140,
                                       help="Uma por vez. Cada janela conta para trás a partir do fim marcado na barra "
                                            "ao lado. O mensal começa no dia 1º; o do período, no primeiro dia da barra "
                                            "lateral.")
        # Onde a janela pode terminar: até o último registro do INMET (a última hora com chuva), e não
        # até o fim do dia; no INMET e na OMM, só nos instantes em que ela fecha (a do período, depois
        # do começo dele)
        ultimo = leituras.loc[leituras[chuva_calc.COLUNA].notna(), "dt_local"].max()
        fins = [hora for hora in chuva_calc.fechamentos(horas_do_periodo, rotulo, metodo, fuso)
                if inicio_m < hora and pd.notna(ultimo) and hora <= ultimo]
        if not fins:
            gaveta()
            st.warning(f"A janela de {rotulo} ainda não fechou no método {metodo.nome} dentro do período.")
            return
        comeco_marcado, ate = barra_da_janela(ate_tela, fins, rotulo, metodo, fuso, inicio_m, uf)
        # As contas no relógio do método: é nele que o mês e o período começam à 00:00. No do período, o
        # começo é o marcador da barra, que a pessoa pode trazer para dentro do período
        ate_m = ate.tz_convert(metodo.relogio(fuso))
        inicio_da_janela = (comeco_marcado.tz_convert(metodo.relogio(fuso)) if rotulo == chuva_calc.PERIODO
                            else inicio_m)
        if not chuva_calc.cobre(leituras, ate_m, rotulo, inicio_da_janela):
            gaveta(com_a_regra=chuva_calc.validada(rotulo))
            st.warning(f"Não há dado que alcance o começo da janela de {rotulo}: o acumulado mostraria menos chuva do "
                       "que caiu.")
            return
        produto = variaveis.por_nome("Chuva acumulada")
        valores, valores_apoio, valores_das_redes = (chuva_calc.acumulado(dados, ate_m, rotulo, inicio_da_janela)
                                                     for dados in (leituras, apoio, das_redes))
        horas = chuva_calc.horas_da_janela(ate_m, rotulo, inicio_da_janela)
        comeco, _ = chuva_calc.janela(ate_m, rotulo, inicio_da_janela)
        # A regra da chuva, nas janelas de 96 h, mensal e do período: o INMET e a ANA dos vizinhos (com o
        # estado), e as outras redes do estado. Saem do mapa as que a equipe não devolveu na gaveta
        com_a_regra = chuva_calc.validada(rotulo)
        pela_regra = (chuva_calc.invalidas([pd.concat([leituras, apoio], ignore_index=True), das_redes], comeco, ate,
                                           coordenadas_dos_mapas(uf))
                      if com_a_regra else {})
        automaticas = chuva_calc.sem_as_devolvidas(pela_regra, devolvidas_da_chuva())
        quando, legenda = chuva_calc.janela_em_texto(comeco, ate, metodo, fuso, uf), chuva_calc.legenda(rotulo)
        serie_de, serie_ate = comeco, ate
        carimbo, nome_do_arquivo = carimbo_da_chuva(rotulo, comeco, ate_m, metodo), boletim.nome_da_chuva(rotulo)
        quando_no_arquivo = chuva_calc.janela_em_texto(comeco, ate, metodo, fuso, uf, com_ano=True)
        subtitulo = (chuva_calc.janela_no_boletim(comeco, ate, metodo) if metodo.em_utc
                     else periodo_painel.descrever_janela(comeco, ate))
    else:
        # Hora a hora e por dia respeitam o período escolhido, como as outras páginas. Por dia, os dias
        # são os do método, e ficam os que têm a data dentro do período
        tipo = variaveis.HORA if modo == "Hora a hora" else variaveis.DIA
        do_periodo, apoio_periodo, redes_periodo = (chuva_calc.no_relogio(dados[dados["dt_local"] > inicio_m], metodo,
                                                                          fuso)
                                                    for dados in (leituras, apoio, das_redes))
        paradas = [parada for parada in variaveis.momentos(do_periodo, tipo, [chuva_calc.COLUNA])
                   if tipo == variaveis.HORA or intervalo[0] <= parada.date() <= intervalo[1]]
        if not paradas:
            gaveta()
            st.warning("Sem leituras no período escolhido.")
            return
        formatar = ((lambda marca: f"{marca:%d/%m/%Y}") if tipo == variaveis.DIA
                    else (lambda marca: f"{marca:%d/%m %H:%M}"))
        # O dia escolhido continua o mesmo ao trocar de método (as datas são as mesmas, os instantes não)
        manter_a_escolha(f"quando_chuva_{tipo}", paradas,
                         (lambda opcao, anterior: opcao.date() <= anterior.date()) if tipo == variaveis.DIA
                         else (lambda opcao, anterior: opcao <= anterior))
        momento = st.select_slider("Quando", options=paradas, format_func=formatar, key=f"quando_chuva_{tipo}")
        produto = variaveis.por_nome("Chuva na hora" if tipo == variaveis.HORA else "Chuva acumulada")
        valores, valores_apoio, valores_das_redes = (
            variaveis.por_estacao(produto, variaveis.recorte(dados, tipo, momento))
            for dados in (do_periodo, apoio_periodo, redes_periodo))
        horas = 1.0 if tipo == variaveis.HORA else 24.0
        quando = chuva_calc.dia_em_texto(momento.date(), metodo, fuso, uf) if metodo.em_utc else formatar(momento)
        legenda = "Chuva na hora" if tipo == variaveis.HORA else "Chuva do dia"
        serie_de, serie_ate = inicio_m, chuva_calc.ate_o_ultimo_registro(fim_m, leituras, das_redes)
        carimbo = carimbo_do_momento(tipo, momento, intervalo) + (f"_{metodo.nome}" if metodo.em_utc else "")
        nome_do_arquivo = produto.nome
        quando_no_arquivo = (quando if metodo.em_utc else f"{momento:%d/%m/%Y}" if tipo == variaveis.DIA
                             else f"{momento:%d/%m/%Y %H:%M}")
        subtitulo = (chuva_calc.dia_no_boletim(momento.date(), metodo, fuso) if metodo.em_utc
                     else boletim.subtitulo(tipo, momento, periodo_painel))
        ate = None
        pela_regra, automaticas, com_a_regra = {}, {}, False
    gaveta(pela_regra, com_a_regra)
    fora = fora | set(automaticas)
    # As barras, embaixo, ficam com todas as estações (é onde o valor errado aparece); o mapa, sem as retiradas
    todas_as_medidas = (pd.concat([valores, valores_das_redes]) if not valores_das_redes.dropna().empty else valores)
    valores, valores_apoio, valores_das_redes = (retiradas.retirar(serie, fora)
                                                 for serie in (valores, valores_apoio, valores_das_redes))
    do_inmet = valores
    # Os pluviômetros do CEMADEN e as telemétricas da ANA entram na superfície com o mesmo peso das
    # estações do INMET
    if not valores_das_redes.dropna().empty:
        valores = pd.concat([valores, valores_das_redes])
    cartao.html(cartao_do_painel(
        f"Observado · {uf}", "Chuva", legenda, False,
        quando + (f" · método {metodo.nome}" if metodo.em_utc else "")))
    numeros = numeros_da_chuva(valores)
    if numeros:
        lugar_dos_numeros.html(numeros_do_painel(numeros, "No mapa"))
    niveis = niveis_da_escala(produto, horas, ajustar)
    if vista == VISTAS_DO_MAPA[0]:
        mapa_navegavel_da_chuva(produto, valores, do_inmet, valores_apoio, valores_das_redes, niveis, escritos, em_3d,
                                quando, legenda, nome_do_arquivo, carimbo, quando_no_arquivo, serie_de, serie_ate,
                                modo == MODOS_DA_CHUVA[0], leituras, apoio, das_redes, cadastro_das_redes, estacoes,
                                fora, uf, imovel, automaticas, metodo, pela_regra, info)
    else:
        with st.spinner("Desenhando o mapa..."):
            if modo == MODOS_DA_CHUVA[0]:
                painel_da_chuva(rotulo, valores, quando, subtitulo, carimbo, escritos, uf, info, niveis, valores_apoio)
            else:
                painel_do_mapa(produto, valores, quando, subtitulo, carimbo, escritos, uf, niveis,
                               apoio=valores_apoio, info=info, caixa="caixa_do_mapa_chuva")
    with embaixo:
        if modo == MODOS_DA_CHUVA[0]:
            com_leitura = (das_redes.loc[das_redes["CHUVA"].notna(), "Estação"].nunique()
                           if "CHUVA" in das_redes else 0)
            barras_da_janela(rotulo, todas_as_medidas, len(estacoes) + com_leitura)
            st.divider()
        cascata_do_estado(leituras, estacoes, desde,
                          ate if ate is not None else chuva_calc.ate_o_ultimo_registro(fim_m, leituras), metodo, uf,
                          fuso)
        st.divider()
        cascata_das_escolhidas(estacoes, leituras, inicio_m,
                               chuva_calc.ate_o_ultimo_registro(fim_m, leituras, das_redes), metodo, fuso, das_redes,
                               cadastro_das_redes)
        if ausentes:
            st.caption(f"Sem dados no período ({len(ausentes)}): {', '.join(ausentes)}")


def barras_da_janela(rotulo: str, valores: pd.Series, nas_contas: int) -> None:
    # Quanto choveu em cada estação na janela, ordenado: é o número que vai para o texto do boletim
    st.subheader(f"{chuva_calc.legenda(rotulo)} por estação")
    if valores.dropna().empty or valores.max() <= 0:
        st.info(f"Sem chuva em nenhuma estação em {rotulo}.")
        return
    quantas = int((valores > 0).sum())
    todas = st.checkbox(f"Listar as {nas_contas} estações", value=False, key="todas_chuva",
                        help="Desligada, a lista traz as 15 que mais choveram.")
    st.caption(f"{quantas} de {nas_contas} estações com registro. Aqui entram todas, mesmo as retiradas do mapa.")
    st.altair_chart(barras_do_acumulado(valores, "mm", None if todas else 15), width="stretch")
    tabela = (valores.dropna().rename(f"{chuva_calc.legenda(rotulo)} (mm)").rename_axis("Estação").reset_index()
              .sort_values(f"{chuva_calc.legenda(rotulo)} (mm)", ascending=False))
    st.download_button("Baixar CSV", coleta.csv(tabela), file_name=f"chuva_{rotulo.replace(' ', '')}_por_estacao.csv",
                       mime="text/csv", key="baixar_chuva_por_estacao",
                       help="Todas as estações com registro, da que mais choveu à que menos choveu, separadas "
                            "por \"|\" e com a vírgula nas casas decimais.")


def cascata_do_estado(leituras: pd.DataFrame, estacoes: pd.DataFrame, desde, ate, metodo: chuva_calc.Metodo,
                      uf: str, fuso) -> None:
    # Sai do mesmo dado dos acumulados, então não custa consulta nenhuma: responde quando choveu no
    # período, e não onde. Por dia, os dias do método, desde o primeiro que as janelas pedem
    st.subheader("Cascata do estado")
    por_dia = MODOS_GRAFICO[st.radio("Agregação", list(MODOS_GRAFICO), horizontal=True,
                                     key="modo_cascata_estado")] == variaveis.DIA
    ate_ela = leituras[leituras["dt_local"] <= ate]
    if por_dia:
        primeiro = chuva_calc.comeco_do_dia(desde.date(), metodo, fuso)
        ate_ela = chuva_calc.no_relogio(ate_ela[ate_ela["dt_local"] > primeiro], metodo, fuso)
    barras = chuva_calc.cascata_do_estado(ate_ela, por_dia=por_dia)
    quando = chuva_calc.hora(ate, metodo, fuso, uf)
    if barras["valor"].sum() == 0:
        st.info(f"Nenhuma estação do estado registrou chuva até {quando}.")
        return
    st.altair_chart(cascata_da_chuva(barras, por_dia), width="stretch")
    st.caption(f"**Soma das {len(estacoes)} estações** em cada passo, empilhada no que já tinha caído. É o ritmo da "
               "chuva no período, e **não** quanto choveu num lugar: milímetros de estações diferentes somados não "
               "descrevem ponto nenhum do mapa. " +
               (f"Um dia por barra{f', no método {metodo.nome}' if metodo.em_utc else ''}, de {desde:%d/%m} até "
                f"{quando}." if por_dia else f"As últimas 24 horas até {quando}."))


def cascata_das_escolhidas(estacoes: pd.DataFrame, leituras: pd.DataFrame, de, ate, metodo: chuva_calc.Metodo,
                           fuso, das_redes: pd.DataFrame | None = None,
                           cadastro_das_redes: pd.DataFrame | None = None) -> None:
    # Do mesmo dado dos acumulados (todas as estações do estado), no período nos dias do método. Com os
    # pluviômetros do CEMADEN e as telemétricas da ANA do mapa (`cadastro_das_redes`, leituras em
    # `das_redes`) na lista, depois das do INMET (pedido da equipe, 08/12/2026)
    st.subheader("Cascata das estações escolhidas")
    redes = cadastro_das_redes["Estação"] if cadastro_das_redes is not None else pd.Series(dtype=str)
    das_redes_na_lista = (sorted(nome for nome in redes if mapas.rede(nome) == "CEMADEN")
                          + sorted(nome for nome in redes if mapas.rede(nome) == "ANA"))
    opcoes = estacoes["Estação"].tolist() + das_redes_na_lista
    # As do INMET são as mesmas das séries temporais da página Mapas (a escolha vale para as duas
    # páginas). As das outras redes ficam guardadas à parte, porque a página Mapas, que só tem o INMET,
    # tira da escolha o que não é dela; voltando aqui, elas voltam
    guardadas = st.session_state.get("estacoes", []) + st.session_state.get("estacoes_das_redes", [])
    st.session_state["estacoes"] = [nome for nome in dict.fromkeys(guardadas) if nome in set(opcoes)]

    def guardar_as_das_redes() -> None:
        st.session_state["estacoes_das_redes"] = [nome for nome in st.session_state["estacoes"]
                                                  if nome in set(das_redes_na_lista)]

    nomes = st.multiselect("Estações", opcoes, key="estacoes", on_change=guardar_as_das_redes,
                           help="As do INMET são as mesmas das séries temporais, na página Mapas. Depois delas, "
                                "os pluviômetros do CEMADEN e as telemétricas da ANA do mapa.")
    if not nomes:
        st.info("Escolha ao menos uma estação para ver a cascata dela.")
        return
    por_dia = MODOS_GRAFICO[st.radio("Agregação", list(MODOS_GRAFICO), horizontal=True,
                                     key="modo_cascata")] == variaveis.DIA
    todas = juntas(leituras, das_redes) if das_redes is not None else leituras
    tabela = todas[todas["Estação"].isin(nomes) & (todas["dt_local"] > de) & (todas["dt_local"] <= ate)]
    if por_dia:
        tabela = chuva_calc.no_relogio(tabela, metodo, fuso)
    barras = chuva_calc.cascata(tabela, por_dia=por_dia)
    if barras.empty:
        st.warning("A API não devolveu chuva nas estações escolhidas.")
        return
    if barras["valor"].sum() == 0:
        # Um quadro vazio parece defeito; a frase deixa claro que o dado existe e é zero
        st.info("Não choveu em nenhuma das estações escolhidas " +
                ("no período." if por_dia else "nas últimas 24 horas do período."))
        return
    # Um gráfico por estação, e não um só com um painel para cada: assim cada um amplia sozinho na tela
    # cheia. O teto do eixo é o mesmo em todos, para lado a lado se compararem
    nomes_cascata = sorted(barras["Estação"].unique())
    teto = float(barras["topo"].max())
    por_linha = min(len(nomes_cascata), 2)
    for primeiro in range(0, len(nomes_cascata), por_linha):
        linha = nomes_cascata[primeiro:primeiro + por_linha]
        for coluna_tela, nome in zip(st.columns(por_linha), linha):
            with coluna_tela:
                st.altair_chart(cascata_da_chuva(barras[barras["Estação"] == nome], por_dia, titulo=nome, teto=teto,
                                                 altura=240), width="stretch")
    st.caption("Cada barra é a chuva daquele passo, empilhada no que já tinha caído; a barra escura no fim é o "
               "total. O rótulo só vai onde choveu — num período seco seriam dezenas de zeros cobrindo o desenho. " +
               (f"Um dia por barra{f', no método {metodo.nome}' if metodo.em_utc else ''}." if por_dia
                else "As últimas 24 horas do período — uma semana daria 168 barras.")
               + (f" Dados: {mapas.credito(nomes)}." if any(mapas.rede(nome) != "INMET" for nome in nomes) else ""))


# ----- RISCO DE FOGO -------------------------------------------------------------------------
# A regra 30-30-30 é a mesma dos produtos, importada de modulos/produtos/risco_fogo.py: a tela e o
# relatório não podem dizer números diferentes sobre a mesma hora. O dado é o mesmo da página Mapas
# (mesma janela, mesma chave de cache): esta página não custa consulta nenhuma a mais à API
SOBRE_O_RISCO = (f"Conta quantas das três condições valem **em cada hora**: temperatura máxima ≥ "
                 f"{config.LIMIAR_TEMP_MAX:g} °C, umidade mínima ≤ {config.LIMIAR_UMIDADE_MIN:g} % e rajada ≥ "
                 f"{config.LIMIAR_RAJADA:g} km/h. Hora a hora porque os extremos do dia acontecem em horários "
                 "diferentes: 32 °C às 15 h, 28 % às 18 h e rajada às 03 h não são um dia de risco alto.")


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


def numeros_das_horas_em_risco(horas: pd.Series) -> list[tuple[str, str, str]]:
    # Os cartões do mapa das horas em risco alto, como os da chuva: a estação com mais horas e quantas
    # passam ao menos uma hora no risco alto
    horas = pd.to_numeric(horas, errors="coerce").dropna()
    if horas.empty:
        return []
    mais = int(horas.max())
    return [("Mais horas em risco alto", f"{inteiro_br(mais)} <small>h</small>",
             str(horas.idxmax()) if mais else "em nenhuma estação"),
            ("Estações em risco alto", inteiro_br(int((horas >= 1).sum())),
             f"de {inteiro_br(len(horas))}, com 1 h ou mais")]


def pagina_risco() -> None:
    # Desde 18/12/2026, com o mapa à esquerda e o painel à direita (mapa_e_painel), como a Chuva: à
    # esquerda, os controles, a linha do tempo e o mapa; no painel, o cartão no lugar do título, as
    # estações em cada nível, a legenda e o "Baixar" do mapa, as medidas do ponto clicado, a gaveta das
    # retiradas, a tabela e os gráficos do período, e a regra, em "Sobre o risco de fogo"
    lado, painel = mapa_e_painel("risco")
    with lado:
        corpo_do_risco(lado, painel)


def corpo_do_risco(lado: DeltaGenerator, painel: DeltaGenerator) -> None:
    filtros = filtros_do_mapa(lado, "risco")
    cartao, aviso, lugar_dos_numeros, info, lugar_da_gaveta, embaixo = (
        painel.empty(), *(painel.container() for _ in range(5)))
    cartao.html(cartao_do_painel("Observado · estações", "Risco de Fogo", "Regra 30-30-30, hora a hora", False))
    with painel.expander("Sobre o risco de fogo", icon=":material/info:", key="expansor_sobre_o_risco"):
        st.caption(SOBRE_O_RISCO)
    sem_token()
    uf, recorte, intervalo, estacoes, imovel = barra_do_observado(aviso)
    inicio, fim = janela_do_periodo(intervalo, recorte)
    periodo_painel = config.Periodo.de_datas(*intervalo, fuso=recorte.fuso)
    rotulo_modo = filtros.segmented_control("Agregação", list(MODOS_MAPA), default=list(MODOS_MAPA)[0],
                                            key="modo_risco", width="content") or list(MODOS_MAPA)[0]
    modo = MODOS_MAPA[rotulo_modo]
    vista = filtros.segmented_control("Mapa", VISTAS_DO_MAPA, default=VISTAS_DO_MAPA[0], key="vista_risco",
                                      width="content") or VISTAS_DO_MAPA[0]
    # As opções do desenho num menu, para a linha de cima caber numa linha só
    with filtros.popover("Opções", icon=":material/tune:", key="opcoes_risco"):
        # Ligada por padrão desde 13/10/2026, a pedido da equipe: o nível de cada estação é o que se
        # procura primeiro no mapa
        detalhes = st.checkbox(
            "Mostrar o nível de cada estação", value=True, key="detalhes_risco",
            help="O nível escrito em cada estação e, no boletim hora a hora, um ponto abaixo dela para cada "
                 "condição atendida. Por dia e no período inteiro sai só o nível: eles juntam horas diferentes, e as "
                 "condições de uma hora não representam o dia.")
        so_alto = st.checkbox(
            f"Só as horas em que alguma estação chegou ao {config.ROTULOS_RISCO[risco.NIVEL_ALTO].lower()}",
            value=False, key="so_risco_alto", disabled=modo != variaveis.HORA,
            help="Só no hora a hora. O deslizante passa a parar só nessas horas. O critério é o nível medido nas "
                 "estações, e não o da superfície: ela pode mostrar nível 2 onde nenhuma estação chegou a 2."
        ) and modo == variaveis.HORA
        em_3d = st.checkbox(
            "Relevo 3D", value=False, key="relevo_risco", disabled=vista != VISTAS_DO_MAPA[0],
            help="Só no mapa navegável. O nível vira altura: cada nível sobe um degrau, e o risco alto chega a 100 "
                 "km; o mapa abre inclinado. Arraste com o botão direito para inclinar e girar."
        ) and vista == VISTAS_DO_MAPA[0]
    # No navegável do período, o pior nível traz as horas em risco alto no balão; no boletim, um por vez
    mapa_do_periodo = MAPAS_DO_PERIODO_NO_RISCO[0]
    if modo == variaveis.PERIODO and vista == VISTAS_DO_MAPA[1]:
        mapa_do_periodo = filtros.segmented_control("Mapa do período", MAPAS_DO_PERIODO_NO_RISCO,
                                                    default=MAPAS_DO_PERIODO_NO_RISCO[0], key="mapa_periodo_risco",
                                                    width="content") or MAPAS_DO_PERIODO_NO_RISCO[0]
    if not carregar_todas_as_estacoes(uf, estacoes, "liberar_risco"):
        return
    leituras, _ = carregar_leituras(tuple(estacoes["CD_ESTACAO"]), tuple(estacoes["Estação"]), inicio, fim, uf)
    vizinhas = estacoes_vizinhas(uf)
    apoio, _ = carregar_leituras(tuple(vizinhas["CD_ESTACAO"]), tuple(vizinhas["Estação"]), inicio, fim, uf,
                                 "Consultando as estações vizinhas")
    completas, avaliadas = risco_avaliado(pd.concat([leituras, apoio], ignore_index=True),
                                          pd.concat([estacoes, vizinhas], ignore_index=True), uf)
    do_produto = risco.da_uf(completas, uf)
    nomes_do_estado = {estacao["Estação"] for estacao, _ in do_produto}
    if not completas:
        st.warning("Nenhuma estação tem temperatura, umidade e rajada no período: sem as três não dá para dizer "
                   "quantas condições valeram.")
        return
    if not avaliadas:
        st.warning(f"Nenhuma hora teve {config.MIN_ESTACOES_INTERPOLACAO} estações com as três medidas: com tão "
                   "poucos pontos a superfície inventaria mais do que mostra.")
        return
    # Os mapas saem sem as estações retiradas (as três medidas delas); os gráficos e a tabela, com todas.
    # Sem retirada nenhuma, a avaliação é a mesma e não se refaz
    with lugar_da_gaveta:
        gaveta_das_retiradas("risco", ["Risco de Fogo"], estacoes, vizinhas)
    fora = retiradas_da_variavel("Risco de Fogo")
    avaliadas_mapa = avaliadas
    if fora:
        _, sem_elas = risco_avaliado(retiradas.retirar(pd.concat([leituras, apoio], ignore_index=True), fora),
                                     retiradas.retirar(pd.concat([estacoes, vizinhas], ignore_index=True), fora), uf)
        if sem_elas:
            avaliadas_mapa = sem_elas
        else:
            aviso.warning(f"Sem as estações retiradas, nenhuma hora fica com {config.MIN_ESTACOES_INTERPOLACAO} "
                          "estações com as três medidas: os mapas saem com todas.")
            fora = set()
    horaria = risco.hora_a_hora(do_produto)
    ordem = ordem_das_estacoes(horaria)
    tabela_risco = risco.resumo(do_produto, periodo_painel, uf)

    hora = dia = None
    mostradas = avaliadas_mapa
    if modo == variaveis.HORA:
        mostradas = risco.horas_que_interessam(avaliadas_mapa) if so_alto else avaliadas_mapa
        if not mostradas:
            st.info(f"Nenhuma estação chegou ao {config.ROTULOS_RISCO[risco.NIVEL_ALTO].lower()} em hora nenhuma do "
                    "período. Desligue a caixa em Opções para ver todas as horas.")
        else:
            hora = linha_do_tempo("Quando", list(mostradas), "quando_risco",
                                  lambda marca: f"{marca.tz_convert(recorte.fuso):%d/%m %H:%M}",
                                  dia_de=lambda marca: marca.tz_convert(recorte.fuso).date())
    elif modo == variaveis.DIA:
        dia = linha_do_tempo("Dia", list(risco.por_dia(avaliadas_mapa)), "dia_risco", lambda data: f"{data:%d/%m/%Y}")
    if modo != variaveis.HORA or hora is not None:
        # O cartão e os números do que o mapa mostra: as estações do estado, sem as retiradas
        if modo == variaveis.HORA:
            na_hora = avaliadas_mapa[hora].estacoes
            niveis = na_hora.loc[na_hora["Estação"].isin(nomes_do_estado - fora), risco_fogo.COLUNA_NIVEL_HORA]
            estado = f"Na hora · {hora.tz_convert(recorte.fuso):%d/%m/%Y %H:%M}"
        elif modo == variaveis.DIA:
            do_dia = risco.estacoes_do_dia(avaliadas_mapa, dia)
            niveis = (do_dia.loc[do_dia["Estação"].isin(nomes_do_estado - fora), risco_fogo.COLUNA_NIVEL_HORA]
                      if not do_dia.empty else pd.Series(dtype=float))
            estado = f"Pior nível do dia · {dia:%d/%m/%Y}"
        else:
            niveis = (retiradas.retirar(tabela_risco, fora)[risco_fogo.COLUNA_NIVEL] if not tabela_risco.empty
                      else pd.Series(dtype=float))
            estado = (f"{mapa_do_periodo if vista == VISTAS_DO_MAPA[1] else 'Pior nível'} no período · "
                      f"{texto_do_periodo(intervalo)}")
        cartao.html(cartao_do_painel(f"Observado · {uf}", "Risco de Fogo", estado, False,
                                     f"{config.LIMIAR_TEMP_MAX:g} °C, {config.LIMIAR_UMIDADE_MIN:g} % e "
                                     f"{config.LIMIAR_RAJADA:g} km/h, hora a hora"))
        numeros = numeros_do_risco(niveis)
        if numeros:
            lugar_dos_numeros.html(numeros_do_painel(numeros, "Estações em cada nível", colunas=len(numeros)))
        if vista == VISTAS_DO_MAPA[0]:
            mapa_navegavel_do_risco(modo, hora, dia, avaliadas_mapa, completas, do_produto, nomes_do_estado, fora,
                                    detalhes, em_3d, uf, recorte, intervalo, imovel, info)
        else:
            boletim_do_risco(modo, hora, dia, mostradas, avaliadas_mapa, tabela_risco, nomes_do_estado, fora,
                             detalhes, mapa_do_periodo, uf, recorte, intervalo, periodo_painel, info)
    with embaixo:
        graficos_do_periodo_no_risco(tabela_risco, horaria, ordem, intervalo)


def graficos_do_periodo_no_risco(tabela_risco: pd.DataFrame, horaria: pd.DataFrame, ordem, intervalo: tuple) -> None:
    # No painel, embaixo do mapa, em qualquer modo e nas duas vistas
    st.subheader("Por estação, no período")
    st.caption("Da estação de maior risco para a de menor. As colunas são as mesmas da planilha que o `main.py` "
               "gera para o produto.")
    st.dataframe(coleta.arredondado(tabela_risco), width="stretch", hide_index=True, height=340)
    st.download_button("Baixar CSV", coleta.csv(tabela_risco),
                       file_name=f"risco_fogo_{intervalo[0]:%Y%m%d}_a_{intervalo[1]:%Y%m%d}.csv",
                       mime="text/csv", key="baixar_tabela_risco")

    st.subheader("Horas em cada nível")
    st.caption("Quantas horas cada estação passou em cada nível, no período inteiro. A ordem das estações é a "
               "mesma nos três gráficos, para dar para comparar.")
    st.altair_chart(barras_de_niveis(horaria, ordem), width="stretch")

    st.subheader("Calendário")
    st.caption("O pior nível de cada estação em cada dia. **Dia vazio, sem cor:** a estação não teve nenhuma hora "
               "com as três medidas (temperatura máxima, umidade mínima e rajada) — ficou sem transmitir, ou um dos "
               "sensores ficou sem dado. É diferente do **cinza**, em que ela mediu e nenhuma das condições valeu.")
    st.altair_chart(calendario_de_risco(horaria, ordem), width="stretch")

    st.subheader("Condições atendidas")
    dias_com_dado = sorted(horaria["dia"].unique())
    dia_condicoes = linha_do_tempo("Dia", dias_com_dado, "dia_condicoes", lambda data: f"{data:%d/%m/%Y}")
    st.caption("Quantas horas cada condição valeu naquele dia. É o gráfico que responde se o risco veio do calor, "
               "da secura ou do vento — o que o nível sozinho não diz.")
    st.altair_chart(condicoes_do_dia(horaria, dia_condicoes, ordem), width="stretch")


def boletim_do_risco(modo: str, hora, dia, mostradas: dict, avaliadas: dict, tabela_risco: pd.DataFrame,
                     nomes_do_estado: set[str], fora: set[str], detalhes: bool, mapa_do_periodo: str, uf: str,
                     recorte: config.Recorte, intervalo: tuple, periodo_painel: config.Periodo,
                     info: DeltaGenerator) -> None:
    # A vista do boletim da página Risco de Fogo: o PNG do mapa como o main.py desenha, com o menu de
    # baixar, que no hora a hora tem também o GIF da sequência. Desde 18/12/2026, com o mapa à esquerda
    # e o painel à direita: a imagem na caixa do mapa, e a legenda, o menu e o GIF em `info`, no painel
    if modo == variaveis.HORA:
        avaliada = avaliadas[hora]
        # As de apoio já entraram na grade; nos pontos e na contagem, só as do estado
        do_estado_na_hora = avaliada.estacoes[avaliada.estacoes["Estação"].isin(nomes_do_estado)]
        local = hora.tz_convert(recorte.fuso)
        png = mapa_de_risco(avaliada.grade, do_estado_na_hora, risco_fogo.COLUNA_NIVEL_HORA,
                            f"{local:%d/%m/%Y %H:%M}", detalhes, uf)
        if png is None:
            st.warning("Sem estações com as três medidas nessa hora.")
            return
        with st.container(key="caixa_do_mapa_risco"):
            st.image(png, width="stretch")
        quantas = (do_estado_na_hora[risco_fogo.COLUNA_NIVEL_HORA] == risco.NIVEL_ALTO).sum()
        info.caption(f"{len(do_estado_na_hora)} estações do estado com as três medidas · {quantas} no risco alto · "
                   "as três variáveis são interpoladas separadas e a regra é aplicada célula a célula.")
        # Com o nível e as condições de cada estação, como o mapa horário do main.py, mesmo com a caixa
        # do nível desligada na tela
        espec_hora = risco_fogo.espec_da_hora(local, uf)
        instantes = tuple(animacao.passos(list(mostradas)))
        gif = None
        with menu_de_baixar("risco", info):
            botao_do_png(png, "baixar_risco", f"Mapa_risco_fogo_{local:%Y%m%d_%H}h.png")
            botao_do_boletim("risco", f"{espec_hora.arquivo}_{local:%Y%m%d_%H}h.png",
                             desenho_de_classes(avaliada.grade, do_estado_na_hora, risco_fogo.COLUNA_NIVEL_HORA,
                                                espec_hora, uf, risco_fogo.indicadores_condicoes()))
            botao_do_geotiff("risco",
                             nome_do_geotiff(f"{espec_hora.arquivo}_{local:%Y%m%d_%H}h.png"),
                             geotiff_da_grade(avaliada.grade, uf, "Risco de fogo na hora",
                                              f"{local:%d/%m/%Y %H:%M}", mapas.CREDITO, METODO_DO_RISCO,
                                              classes=True),
                             AJUDA_DO_GEOTIFF_DO_RISCO)
            # Como nos Mapas: o "Gerar GIF" desenha ali mesmo e vira "Baixar GIF"
            if not st.session_state.get("gif_risco"):
                st.button("Gerar GIF", key="botao_gif_risco", help=f"{len(instantes)} quadros.",
                          on_click=lambda: st.session_state.update(gif_risco=True), **estilo_do_menu(ICONE_GIF))
            else:
                gif = gif_do_risco(instantes, detalhes, uf, mostradas, nomes_do_estado, tuple(sorted(fora)))
                if gif is not None:
                    st.download_button("Baixar GIF", gif, mime="image/gif", key="baixar_gif_risco",
                                       on_click="ignore", **estilo_do_menu(ICONE_GIF),
                                       file_name=f"Animacao_risco_fogo_{intervalo[0]:%Y%m%d}_a_"
                                                 f"{intervalo[1]:%Y%m%d}.gif")
        if gif is not None:
            info.image(gif, width="stretch")
            info.caption(f"{len(instantes)} quadros. {len(gif) / 1e6:.1f} MB.")
    elif modo == variaveis.DIA:
        dias = risco.por_dia(avaliadas)
        do_dia = risco.estacoes_do_dia(avaliadas, dia)
        do_dia = do_dia[do_dia["Estação"].isin(nomes_do_estado)]
        png = mapa_de_risco(dias[dia], do_dia, risco_fogo.COLUNA_NIVEL_HORA, f"{dia:%d/%m/%Y}", detalhes, uf)
        if png is None:
            st.warning("Sem estações com as três medidas nesse dia.")
            return
        with st.container(key="caixa_do_mapa_risco"):
            st.image(png, width="stretch")
        info.caption("O **pior** nível que cada lugar alcançou no dia — e não o de uma hora específica. Um dia é de "
                   "risco alto se houve uma hora em que as três condições valeram juntas.")
        espec_dia = risco_fogo.espec_nivel_maximo(uf, f"{dia:%d/%m/%Y}")
        with menu_de_baixar("risco_dia", info):
            botao_do_png(png, "baixar_risco_dia", f"Mapa_risco_fogo_{dia:%Y%m%d}.png")
            botao_do_boletim("risco_dia", f"{espec_dia.arquivo}_{dia:%Y%m%d}_interpolado.png",
                             desenho_de_classes(dias[dia], do_dia, risco_fogo.COLUNA_NIVEL_HORA, espec_dia, uf))
            botao_do_geotiff("risco_dia",
                             nome_do_geotiff(f"{espec_dia.arquivo}_{dia:%Y%m%d}_interpolado.png"),
                             geotiff_da_grade(dias[dia], uf, "Risco de fogo: pior nível do dia",
                                              f"{dia:%d/%m/%Y}", mapas.CREDITO, METODO_DO_RISCO, classes=True),
                             AJUDA_DO_GEOTIFF_DO_RISCO)
    else:
        # Os pontos dos mapas sem as retiradas; a tabela embaixo, com todas. Os nomes de arquivo são os
        # que o main.py daria a esses mapas, para o mesmo período
        pontos_risco = retiradas.retirar(tabela_risco, fora)
        sufixo = f"{periodo_painel.identificador}_interpolado.png"
        janela_risco = periodo_painel.descrever_janela(*periodo_painel.janela)
        periodo_escolhido = texto_do_periodo(intervalo)
        if mapa_do_periodo == MAPAS_DO_PERIODO_NO_RISCO[0]:
            pior = risco.pior_nivel(avaliadas)
            png = mapa_de_risco(pior, pontos_risco, risco_fogo.COLUNA_NIVEL, periodo_escolhido, detalhes, uf)
            if png is None:
                return
            with st.container(key="caixa_do_mapa_risco"):
                st.image(png, width="stretch")
            info.caption("O maior nível que cada lugar alcançou em alguma hora da janela.")
            espec_pior = risco_fogo.espec_nivel_maximo(uf, janela_risco)
            with menu_de_baixar("risco_periodo", info):
                botao_do_boletim("risco_periodo", f"{espec_pior.arquivo}_{sufixo}",
                                 desenho_de_classes(pior, pontos_risco, risco_fogo.COLUNA_NIVEL, espec_pior, uf))
                botao_do_geotiff("risco_periodo", nome_do_geotiff(f"{espec_pior.arquivo}_{sufixo}"),
                                 geotiff_da_grade(pior, uf, "Risco de fogo: pior nível do período", janela_risco,
                                                  mapas.CREDITO, METODO_DO_RISCO, classes=True),
                                 AJUDA_DO_GEOTIFF_DO_RISCO)
        else:
            exposicao = risco.horas_em_risco_alto(avaliadas)
            png_horas = mapa_de_horas_altas(exposicao, pontos_risco, periodo_escolhido, detalhes, uf)
            if png_horas is None:
                return
            with st.container(key="caixa_do_mapa_risco"):
                st.image(png_horas, width="stretch")
            info.caption(f"Em quantas horas cada lugar esteve no risco alto — no máximo {int(exposicao.max())} h em "
                       "alguma célula do estado.")
            espec_horas = risco_fogo.espec_horas_em_risco_alto(uf, janela_risco)
            with menu_de_baixar("risco_horas", info):
                botao_do_boletim("risco_horas", f"{espec_horas.arquivo}_{sufixo}",
                                 desenho_das_horas(exposicao, pontos_risco, espec_horas, uf))
                botao_do_geotiff("risco_horas",
                                 nome_do_geotiff(f"{espec_horas.arquivo}_{sufixo}"),
                                 geotiff_da_grade(exposicao, uf, "Horas em risco alto", janela_risco,
                                                  mapas.CREDITO, METODO_DO_RISCO, classes=False, unidade="h"),
                                 AJUDA_DO_GEOTIFF_DAS_HORAS)


# =====================================================
# MAPAS INTERATIVOS DA PREVISÃO
# =====================================================
# A vista navegável das páginas da previsão (veja PÁGINAS DA PREVISÃO): por dia ou hora a hora de um
# modelo, ou por semana do EC46. A superfície é a do modelo (a mesma bilinear do boletim), e não o
# IDW das estações: o número de qualquer ponto é o do modelo ali. No clique, o ponto, a estação ou o
# imóvel do CAR mostram os três modelos lado a lado; nas semanas, cada semana contra a normal da época
ESCOLHA_PREVISTA = "escolha_previsao_interativa"
POR_DIA, HORA_A_HORA, SEMANAS = "Por dia", "Hora a hora", "Semanas (EC46)"
GRANDEZAS_EM_RELEVO = ("Chuva", "Risco")   # as que ganham o 3D, como no observado
PADRAO_PREVISTO = {POR_DIA: "Temperatura máxima", HORA_A_HORA: "Temperatura", SEMANAS: "Anomalia da temperatura média"}
LEGENDA_DO_RISCO_PREVISTO = {POR_DIA: "Pior nível do dia", HORA_A_HORA: "Na hora"}
AJUDA_DOS_VALORES = "A previsão do mesmo modelo no ponto de cada estação."
DICA_DO_CLIQUE_PREVISTO = "Clique num ponto do mapa ou numa estação para ver os três modelos nele aqui."
CONTA_DO_PONTO = ("Cada modelo pela interpolação bilinear dos quatro pontos da grade dele em volta, a mesma conta que "
                  "pinta o mapa; o ICON vai só até o dia 7.")
CREDITO_DA_PREVISAO = ("Previsão: [Open-Meteo.com](https://open-meteo.com/), com dados do ECMWF, da NOAA e do DWD "
                       "([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).")


def numero_br(valor: float, casas: int, com_sinal: bool = False) -> str:
    return f"{valor:{'+' if com_sinal else ''}.{casas}f}".replace(".", ",")


def origem_da_grade(modelo: str, pontos_grade: pd.DataFrame) -> str:
    passo = previsao.espacamento(pontos_grade)
    km = passo * interativo.METROS_POR_GRAU / 1000
    return f"{openmeteo.NOMES[modelo]}, grade de {passo:g}° (~{km:.0f} km)".replace(".", ",")


def pontos_da_origem(origem: str, pontos_grade: pd.DataFrame) -> str:
    return f"{len(pontos_grade)} pontos da {origem.split(', ', 1)[1]}"   # "607 pontos da grade de 0,25° (~28 km)"


def aviso_da_grade(da_grade: str) -> None:
    st.caption("O mapa navegável se aproxima, se arrasta e responde ao clique. **Aproximar não deixa a previsão mais "
               f"precisa:** o modelo vê o estado em {da_grade}, e o que acontece entre eles fica de fora.")


@st.cache_data(show_spinner=False, max_entries=40)
def superficies_previstas(chave: tuple, _valores: pd.Series, _pontos: pd.DataFrame,
                          _direcoes: pd.Series | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray | None] | None:
    # A superfície do mapa em duas malhas, da mesma bilinear: a fina vira a imagem, e a do ponto dá o
    # número de cada célula (e o rumo, nos mapas com seta). `chave` diz de que mapa são os valores (o
    # modo, o modelo, a rodada, o mapa e o instante), que não entram na conta do cache
    malha, grade = malha_fina(previsao.UF), grade_do_ponto(previsao.UF)
    fina = previsao.superficie(_valores, _pontos, malha.lon, malha.lat)
    na_grade = previsao.superficie(_valores, _pontos, grade.lon, grade.lat)
    if fina is None or na_grade is None:
        return None
    graus = (previsao.rumo_na_grade(_valores, _direcoes, _pontos, grade.lon, grade.lat)
             if _direcoes is not None else None)
    return fina, na_grade, graus


@st.cache_data(show_spinner=False, max_entries=40)
def imagem_prevista(chave: tuple, paleta: str, niveis: tuple | None, _fina: np.ndarray, _medidas: pd.Series) -> str:
    return superficie.como_uri(superficie.png_da_grade(_fina, malha_fina(previsao.UF), paleta, niveis, _medidas))


@st.cache_data(show_spinner=False, max_entries=40)
def celulas_previstas(chave: tuple, nome: str, unidade: str, casas: int, origem: str, com_sinal: bool,
                      _campo: np.ndarray, _graus: np.ndarray | None) -> pd.DataFrame:
    return interativo.celulas_da_grade(grade_do_ponto(previsao.UF), _campo, nome, unidade, casas, origem, _graus,
                                       com_sinal)


@st.cache_data(show_spinner=False, max_entries=20)
def celulas_do_risco_previsto(modelo: str, rodada: datetime, dia: date, origem: str, _horaria: pd.DataFrame,
                              _pontos: pd.DataFrame) -> pd.DataFrame:
    # As três medidas de cada hora do dia em cada célula, para o balão trazer a pior hora
    grade = grade_do_ponto(previsao.UF)
    medidas = previsao.medidas_do_dia(_horaria, _pontos, dia, grade.lon, grade.lat, config.FUSO_MS)
    if medidas is None:
        return pd.DataFrame(columns=interativo.COLUNAS_DA_CAMADA + ["nivel", "valor", "borda"])
    horas, campos = medidas
    return interativo.celulas_do_risco_do_dia(grade, [f"{hora.tz_convert(config.FUSO_MS):%H:%M}" for hora in horas],
                                              campos, LEGENDA_DO_RISCO_PREVISTO[POR_DIA], origem)


@st.cache_data(show_spinner=False, max_entries=40)
def risco_da_hora_previsto(modelo: str, rodada: datetime, hora: pd.Timestamp, origem: str, _horaria: pd.DataFrame,
                           _pontos: pd.DataFrame) -> tuple[np.ndarray, pd.DataFrame] | None:
    # O nível de cada célula, para a imagem, e as células com as três medidas, para o balão
    grade = grade_do_ponto(previsao.UF)
    campos = previsao.risco_da_hora(_horaria, _pontos, hora, grade.lon, grade.lat)
    if campos is None:
        return None
    return (risco_fogo.contar_condicoes(*campos),
            interativo.celulas_do_risco_da_hora(grade, campos, LEGENDA_DO_RISCO_PREVISTO[HORA_A_HORA], origem))


@st.cache_data(show_spinner=False, max_entries=6)
def largos_do_risco_previsto(modelo: str, rodada: datetime, _horaria: pd.DataFrame) -> tuple[pd.DataFrame, ...]:
    return previsao.largos_do_risco(_horaria)


@st.cache_data(show_spinner=False, max_entries=24)
def por_hora_e_ponto_previsto(conjunto: str, modelo: str, rodada: datetime, coluna: str,
                              _horaria: pd.DataFrame) -> pd.DataFrame:
    return previsao.por_hora_e_ponto(_horaria, coluna)


def previsoes_dos_tres(pontos_grade: pd.DataFrame) -> list[pd.DataFrame]:
    # A grade dos três modelos, só quando alguém clica: o mapa pede um modelo só
    tabelas, avisos = previsao_dos_pontos("grade", pontos_grade, config.MODELOS_PREVISAO)
    for texto in avisos:
        st.warning(texto)
    return tabelas


def caixas_do_mapa(ajustavel: bool, com_relevo: bool, ajuda_dos_valores: str = AJUDA_DOS_VALORES,
                   rotulo_dos_valores: str = "Mostrar o valor de cada estação",
                   opcoes: DeltaGenerator | None = None, navegavel: bool = True) -> tuple[bool, ...]:
    # A linha de caixas sob os controles do mapa: os valores das estações, a escala e o 3D (este só
    # no navegável). Com `opcoes` (o menu "Opções" da página com o mapa ao lado), uma embaixo da outra
    # no menu, e o 3D desligado no boletim, como na Chuva do observado
    caixas = iter(st.columns(1 + ajustavel + com_relevo) if opcoes is None else [opcoes] * 3)
    with next(caixas):
        escritos = st.checkbox(rotulo_dos_valores, value=True, key="previsao_interativa_valores",
                               help=ajuda_dos_valores)
    ajustar = em_3d = False
    if ajustavel:
        with next(caixas):
            ajustar = st.checkbox("Ajustar a escala ao dado", value=False, key="previsao_interativa_ajustar",
                                  help="Desligada, a escala é a mesma dos mapas do observado: a mesma cor quer dizer "
                                       "o mesmo valor, previsto ou medido.")
    if com_relevo:
        with next(caixas):
            em_3d = st.checkbox("Relevo 3D", value=False, key="previsao_interativa_3d", disabled=not navegavel,
                                help=("Só no mapa navegável. " if opcoes is not None else "")
                                     + "O valor vira altura (o topo da escala sobe 100 km; no risco, um degrau por "
                                     "nível), e o mapa abre inclinado. Arraste com o botão direito para inclinar e "
                                     "girar.") and navegavel
    return escritos, ajustar, em_3d


def mapa_previsto_na_tela(imagem: str | None, pontos: pd.DataFrame, celulas: pd.DataFrame, relevo: pd.DataFrame | None,
                          imovel: car.Imovel | None, chave: str, risco: bool, classes: bool, escala: tuple | None,
                          paleta: str, unidade: str, texto: str, escritos: bool,
                          ao_lado: PainelDaPrevisao | None = None) -> tuple:
    # O mapa, a escala por cima dele e a legenda embaixo. Devolve o que está escolhido (o ponto ou a
    # estação clicada), que fica enquanto o instante, o mapa e o modelo mudam, até outro clique. No
    # risco, a célula clicada em ciano, como no observado: vermelho se confundiria com o risco alto
    # Com `ao_lado`, o mapa na altura que sobra no lado dele, e a legenda no painel
    escolhido = interativo.COR_DO_PONTO_ESCOLHIDO_NO_RISCO if risco else interativo.COR_DO_PONTO_ESCOLHIDO
    with nullcontext() if ao_lado is None else st.container(key=ao_lado.caixa):
        evento = st.pydeck_chart(mapa_interativo(imagem, pontos, previsao.UF, escritos, celulas, escolhido, relevo,
                                                 imovel),
                                 on_select="rerun", selection_mode="single-object", key=chave,
                                 height=ALTURA_MAPA if ao_lado is None else "stretch")
        if classes:
            escala_no_mapa("escala_previsao_interativa", legenda_do_risco(vertical=True))
        elif escala is not None:
            barra_no_mapa("escala_previsao_interativa", paleta, escala, unidade)
    (st if ao_lado is None else ao_lado.info).caption(texto)
    objetos = evento.selection.get("objects", {}) if evento is not None else {}
    celula_clicada = objetos.get("pontos") or objetos.get(PONTOS_NO_RELEVO)
    if objetos.get("estacoes"):
        st.session_state[ESCOLHA_PREVISTA] = ("estacao", objetos["estacoes"][0]["titulo"])
    elif celula_clicada:
        st.session_state[ESCOLHA_PREVISTA] = ("ponto", int(celula_clicada[0]["celula"]))
    return st.session_state.get(ESCOLHA_PREVISTA, (None, None))


def legenda_do_mapa(nome: str, quando: str, resumo: str, regra: str, conta: str, em_3d: bool) -> str:
    return (f"{nome}, {quando}: {resumo} · {regra}. A superfície {conta}. **Passe o mouse** em qualquer ponto para "
            "ler o valor do modelo ali, e **clique** para ver os três modelos no ponto, ou numa estação."
            + (" No relevo, **arraste com o botão direito** para inclinar e girar." if em_3d else ""))


def resumo_do_risco(no_estado: np.ndarray) -> str:
    # Uma classe que aparece em poucas células não some como "0%"
    partes = []
    for classe in range(len(config.CORES_RISCO) - 1, -1, -1):
        parte = (no_estado == classe).mean()
        if parte > 0:
            partes.append(f"{config.ROTULOS_RISCO[classe].replace('Risco ', '').capitalize()} em "
                          + (f"{parte:.0%}" if parte >= 0.005 else "menos de 1%"))
    return f"{' · '.join(partes)} do estado"


def cabecalho_do_ponto_previsto(ponto: pd.Series, lon: float, lat: float, linha: str) -> None:
    st.subheader(f"{ponto['titulo']} · {abs(lat):.2f}° S, {abs(lon):.2f}° O".replace(".", ","))
    st.markdown(linha)


def valor_da_celula(mapa, ponto: pd.Series) -> str:
    if mapa.risco in ("nivel", "hora"):
        return f"{config.ROTULOS_RISCO[int(ponto['nivel'])]} ({int(ponto['nivel'])} de 3)"
    if mapa.risco == "horas":
        return f"{int(ponto['valor'])} h"
    texto = f"{numero_br(ponto['valor'], mapa.decimais)} {mapa.unidade}"
    if pd.notna(ponto.get("graus")):
        texto += f", de {ponto['graus']:.0f}° ({interativo.rumo(ponto['graus'])})"
    return texto


def legenda_da_rodada(modelo: str, rodada: datetime) -> None:
    st.caption(f"**{openmeteo.NOMES[modelo]}**, rodada de {rodada:%d/%m %H} UTC. {CREDITO_DA_PREVISAO}")


# --- por dia ------------------------------------------------------------------------------
def dias_interativos(prevista: Prevista, mapa: previsao.MapaPrevisto, dia: date, hoje: date, escritos: bool,
                     ajustar: bool, em_3d: bool, estacoes: pd.DataFrame, imovel: car.Imovel | None,
                     metodo: chuva_calc.Metodo, ao_lado: PainelDaPrevisao) -> None:
    # A vista navegável de um mapa do dia, já escolhidos o mapa, o dia e as caixas, com o "Baixar" e o
    # clique no painel
    modelo, rodada, horaria = prevista.modelo, prevista.rodada, prevista.horaria
    pontos_grade, origem = prevista.pontos_grade, prevista.origem
    diaria_grade = diario_previsto("grade", modelo, rodada, horaria, metodo.nome)
    diaria_estacoes = dias_das_estacoes(prevista, metodo)

    grade, malha = grade_do_ponto(previsao.UF), malha_fina(previsao.UF)
    da_grade = pontos_da_origem(origem, pontos_grade)
    tabela_estacoes = previsao.nas_estacoes(diaria_estacoes, estacoes, mapa, dia, hoje, prevista.horaria_estacoes)
    da_estacao = tabela_estacoes.set_index("Estação")[mapa.nome]
    relevo = altura = None
    if mapa.risco:
        calculado = risco_na_grade_prevista(modelo, rodada, dia, _horaria=horaria, _pontos=pontos_grade)
        if calculado is None:
            st.info(f"O {openmeteo.NOMES[modelo]} não traz as três variáveis da regra para {previsao.nome_do_dia(dia)}.")
            return
        nivel, horas_alto = calculado
        celulas = celulas_do_risco_previsto(modelo, rodada, dia, origem, _horaria=horaria, _pontos=pontos_grade)
        no_estado = (nivel if mapa.risco == "nivel" else horas_alto)[grade.dentro]
        if mapa.risco == "nivel":
            pontos = interativo.pontos_de_risco(tabela_estacoes, mapa.nome, LEGENDA_DO_RISCO_PREVISTO[POR_DIA],
                                                interativo.MEDIDAS_PREVISTAS_DO_RISCO)
            imagem, niveis = interativo.imagem_de_classes(nivel, malha.dentro), None
            if em_3d:
                relevo, altura = interativo.relevo_de_classes(celulas), interativo.metros_por_nivel()
            resumo = resumo_do_risco(no_estado)
        else:
            pontos = interativo.pontos_de_valores(tabela_estacoes, mapa.nome, mapa.nome, "h", 0)
            escala = niveis_das_horas(horas_alto)
            niveis = tuple(float(valor) for valor in escala) if np.ndim(escala) else None
            medidas = pd.Series(no_estado.astype(float))
            imagem = superficie.como_uri(superficie.png_da_grade(interativo.na_malha_fina(horas_alto, malha.dentro.shape),
                                                                 malha, mapa.paleta, niveis, medidas))
            if em_3d:
                altura = interativo.metros_por_unidade(niveis, medidas)
                relevo = interativo.relevo(celulas, mapa.paleta, niveis, medidas, altura)
            resumo = f"0 a {int(no_estado.max())} h"
        conta = (f"sai das três medidas de cada hora nos {da_grade}, levadas a cada célula pela interpolação "
                 "bilinear, com a regra 30-30-30 aplicada célula a célula (no balão, a pior hora do dia, com ✔ e ✘ "
                 "em cada uma)")
        gravar = geotiff_do_risco_previsto(mapa, nivel, horas_alto, previsao.subtitulo_do_risco(dia), modelo, rodada)
        ajuda = AJUDA_DO_GEOTIFF_DO_RISCO if mapa.risco == "nivel" else AJUDA_DO_GEOTIFF_DAS_HORAS
    else:
        chave = ("dia", modelo, rodada, mapa.nome, dia, hoje, metodo.nome)
        valores = previsao.valores_do_dia(diaria_grade, mapa, dia, hoje)
        gravar = geotiff_previsto(valores, pontos_grade, mapa.nome, mapa.unidade,
                                  subtitulo_previsto(mapa, dia, hoje, metodo), metodo_previsto(modelo, rodada, pontos_grade))
        ajuda = AJUDA_DO_GEOTIFF
        calculadas = superficies_previstas(chave, _valores=valores, _pontos=pontos_grade,
                                           _direcoes=previsao.direcoes_do_dia(diaria_grade, dia) if mapa.setas else None)
        if calculadas is None:
            st.info(f"O {openmeteo.NOMES[modelo]} não traz {mapa.nome.lower()} para {previsao.nome_do_dia(dia)}.")
            return
        fina, na_grade, graus = calculadas
        escala = previsao.niveis(mapa, previsao.dias_somados(mapa, dia, hoje), ajustar)
        niveis = None if escala is None else tuple(float(nivel) for nivel in escala)
        celulas = celulas_previstas(chave, mapa.nome, mapa.unidade, mapa.decimais, origem, False, _campo=na_grade,
                                    _graus=graus)
        pontos = interativo.pontos_de_valores(tabela_estacoes, mapa.nome, mapa.nome, mapa.unidade, mapa.decimais)
        if mapa.setas and "Direção (°)" in tabela_estacoes:
            pontos = interativo.com_direcao(pontos, tabela_estacoes.set_index("Estação")["Direção (°)"])
        imagem = imagem_prevista(chave, mapa.paleta, niveis, _fina=fina, _medidas=valores.dropna())
        if em_3d:
            altura = interativo.metros_por_unidade(niveis, valores.dropna())
            relevo = interativo.relevo(celulas, mapa.paleta, niveis, valores.dropna(), altura)
        no_estado = na_grade[grade.dentro]
        resumo = (f"{numero_br(np.nanmin(no_estado), mapa.decimais)} a {numero_br(np.nanmax(no_estado), mapa.decimais)} "
                  f"{mapa.unidade} no estado")
        conta = (f"é a do próprio modelo, nos {da_grade} que cobrem o estado, levada ao mapa por interpolação "
                 "bilinear: não é IDW de estação")
    if em_3d:
        imagem = None
        pontos = pontos.assign(altura=pontos["Estação"].map(da_estacao).fillna(0).to_numpy(dtype=float) * altura)

    tipo, escolhida = mapa_previsto_na_tela(
        imagem, pontos, celulas, relevo, imovel, chave_do_mapa("mapa_previsto_interativo", em_3d, imovel),
        bool(mapa.risco), mapa.risco == "nivel", niveis, mapa.paleta, "horas" if mapa.risco else mapa.unidade,
        legenda_do_mapa(mapa.nome, previsao.nome_do_dia(dia), resumo, mapa.regra, conta, em_3d)
        + chuva_calc.nota_dos_dias(metodo), escritos, ao_lado)
    with menu_de_baixar("previsto_interativo_dia", ao_lado.info):
        botao_do_geotiff("previsto_interativo_dia",
                         nome_do_geotiff(boletim.nome_do_arquivo(mapa.titulo.replace(" — ", " "), previsao.UF,
                                                                 carimbo_previsto(modelo, rodada, mapa, dia, hoje,
                                                                                  metodo))),
                         gravar, ajuda)
    with ao_lado.info:
        if imovel is not None:
            paineis_dos_imoveis(imovel, celulas, previsao.UF, mapa.nome,
                                risco_na_tabela if mapa.risco == "nivel" else horas_na_tabela if mapa.risco == "horas"
                                else na_tabela(mapa.decimais, mapa.unidade),
                                lambda escolhido: painel_previsto_no_imovel(mapa, celulas, escolhido, pontos_grade,
                                                                            modelo, dia, hoje, metodo),
                                "imovel_do_grafico_previsto")
        if tipo is None and imovel is None:
            st.html(dica_do_painel(DICA_DO_CLIQUE_PREVISTO))
        if tipo == "ponto":
            painel_previsto_no_ponto(mapa, celulas, escolhida, pontos_grade, modelo, dia, hoje, metodo)
        elif tipo == "estacao" and escolhida in set(estacoes["Estação"]):
            painel_previsto_na_estacao(mapa, escolhida, estacoes, dia, hoje, metodo)


def _com_o_valor(mapa: previsao.MapaPrevisto, pedacos: list[pd.DataFrame]) -> pd.DataFrame:
    # Um dia por linha e modelo, com o número do mapa em "valor" (no risco, o nível ou as horas)
    coluna = {"nivel": "risco_max", "horas": "horas_risco_alto"}.get(mapa.risco, mapa.coluna)
    colunas = ["modelo", "dia_previsto", "valor", "risco_max", "horas_risco_alto"]
    tabela = pd.concat(pedacos, ignore_index=True) if pedacos else pd.DataFrame()
    if coluna not in tabela:
        return pd.DataFrame(columns=colunas)
    tabela = tabela.assign(valor=tabela[coluna]).dropna(subset=["valor"])
    for falta in ("risco_max", "horas_risco_alto"):
        if falta not in tabela:
            tabela[falta] = np.nan
    return tabela[colunas].sort_values(["modelo", "dia_previsto"], ignore_index=True)


def dias_no_ponto(mapa: previsao.MapaPrevisto, tabelas: list[pd.DataFrame], pontos_grade: pd.DataFrame, lons, lats,
                  hoje: date, metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> pd.DataFrame:
    # Os três modelos no ponto (ou nas células do imóvel), pela mesma bilinear que pinta o mapa
    pedacos = []
    for horaria in tabelas:
        modelo, rodada = horaria["modelo"].iloc[0], previsao.rodada_da(horaria)
        if mapa.risco:
            dias = previsao.risco_no_ponto(largos_do_risco_previsto(modelo, rodada, horaria), pontos_grade, lons,
                                           lats, hoje)
        else:
            serie = previsao.diario_no_ponto(diario_previsto("grade", modelo, rodada, horaria, metodo.nome),
                                             pontos_grade, lons, lats, mapa.coluna, hoje)
            dias = pd.DataFrame({"dia_previsto": serie.index, mapa.coluna: serie.to_numpy()})
        pedacos.append(dias.assign(modelo=modelo))
    return _com_o_valor(mapa, pedacos)


def dias_na_estacao(mapa: previsao.MapaPrevisto, tabelas: list[pd.DataFrame], codigo: str, hoje: date,
                    metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> pd.DataFrame:
    # A previsão de cada modelo no ponto da estação, a mesma da página Estações
    pedacos = []
    for horaria in tabelas:
        diaria = diario_previsto("estações", horaria["modelo"].iloc[0], previsao.rodada_da(horaria), horaria,
                                 metodo.nome)
        pedacos.append(diaria[(diaria["ponto"] == codigo) & (diaria["horas"] == 24) & (diaria["dia_previsto"] >= hoje)])
    return _com_o_valor(mapa, pedacos)


def graficos_previstos(mapa: previsao.MapaPrevisto, dias: pd.DataFrame) -> None:
    # Os gráficos da página Estações: barras na chuva e nas horas em risco alto, o calendário no
    # nível do risco e linhas nas outras
    if mapa.risco == "nivel":
        st.altair_chart(calendario_do_risco_previsto(dias), width="stretch")
        return
    longo = dias.assign(dt_local=pd.to_datetime(dias["dia_previsto"]).dt.tz_localize(config.FUSO_MS),
                        Modelo=dias["modelo"].map(openmeteo.NOMES))
    if mapa.risco == "horas":
        grafico = barras_da_chuva_prevista(longo, "Horas em risco alto", ".0f")
    elif mapa.grandeza == "Chuva":
        grafico = barras_da_chuva_prevista(longo)
    else:
        grandeza = previsao.GRANDEZAS.get(mapa.grandeza)
        linhas = longo.assign(Série=mapa.nome).rename(columns={"Modelo": "Estação"})[["dt_local", "Estação", "valor",
                                                                                    "Série"]]
        grafico = desenhar(linhas, f"{mapa.nome} ({mapa.unidade})", grandeza.zero_na_base if grandeza else False,
                           variaveis.DIA, mapa.decimais, cores=previsao.CORES)
    st.altair_chart(grafico, width="stretch")


def no_dia_escolhido(mapa: previsao.MapaPrevisto, dias: pd.DataFrame, dia: date, hoje: date) -> str:
    # O número de cada modelo no dia do mapa (na chuva acumulada, a soma até ele), na ordem das cores
    partes = []
    for modelo in config.MODELOS_PREVISAO:
        dele = dias[dias["modelo"] == modelo]
        if mapa.acumulado:
            janela = dele[dele["dia_previsto"] <= dia]
            if len(janela) != previsao.dias_somados(mapa, dia, hoje):
                continue
            valor = janela["valor"].sum()
        elif (dele["dia_previsto"] == dia).any():
            valor = dele.loc[dele["dia_previsto"] == dia, "valor"].iloc[0]
        else:
            continue
        if mapa.risco == "nivel":
            texto = config.ROTULOS_RISCO[int(valor)].lower()
        else:
            texto = f"{numero_br(valor, mapa.decimais)} {mapa.unidade}".strip()
        partes.append(f"{openmeteo.NOMES[modelo]} {texto}")
    if not partes:
        return ""
    quando = f"de hoje até {previsao.nome_do_dia(dia)}" if mapa.acumulado else f"em {previsao.nome_do_dia(dia)}"
    return f"**{mapa.nome} {quando}:** " + " · ".join(partes) + "."


def painel_previsto_no_ponto(mapa: previsao.MapaPrevisto, celulas: pd.DataFrame, celula: int,
                             pontos_grade: pd.DataFrame, modelo: str, dia: date, hoje: date,
                             metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
    clicado = ponto_clicado(celulas, celula, previsao.UF)
    if clicado is None:
        return
    ponto, lon, lat = clicado
    cabecalho_do_ponto_previsto(ponto, lon, lat, f"**No mapa ({openmeteo.NOMES[modelo]}, {previsao.nome_do_dia(dia)}):** "
                                                 f"{valor_da_celula(mapa, ponto)}")
    dias = dias_no_ponto(mapa, previsoes_dos_tres(pontos_grade), pontos_grade, lon, lat, hoje, metodo)
    if dias.empty:
        st.info(f"Nenhum modelo traz {mapa.nome.lower()} para esse ponto.")
        return
    graficos_previstos(mapa, dias)
    st.caption(" ".join(parte for parte in (no_dia_escolhido(mapa, dias, dia, hoje),
                                            f"Os três modelos no ponto, dia a dia. {CONTA_DO_PONTO}"
                                            f"{chuva_calc.nota_dos_dias(metodo)}") if parte))


def painel_previsto_na_estacao(mapa: previsao.MapaPrevisto, nome: str, estacoes: pd.DataFrame, dia: date,
                               hoje: date, metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
    codigo = str(estacoes.set_index("Estação").loc[nome, "CD_ESTACAO"])
    tabelas, avisos = previsao_dos_pontos("estações", openmeteo.pontos_das_estacoes(estacoes), config.MODELOS_PREVISAO)
    for texto in avisos:
        st.warning(texto)
    st.subheader(nome)
    dias = dias_na_estacao(mapa, tabelas, codigo, hoje, metodo)
    if dias.empty:
        st.info(f"Nenhum modelo traz {mapa.nome.lower()} para {nome}.")
        return
    graficos_previstos(mapa, dias)
    st.caption(" ".join(parte for parte in (no_dia_escolhido(mapa, dias, dia, hoje),
                                            "Os três modelos no ponto da estação, dia a dia, como na página Estações."
                                            + chuva_calc.nota_dos_dias(metodo))
                        if parte))


def painel_previsto_no_imovel(mapa: previsao.MapaPrevisto, celulas: pd.DataFrame, imovel: car.Imovel,
                              pontos_grade: pd.DataFrame, modelo: str, dia: date, hoje: date,
                              metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
    # Nas variáveis e na chuva, a média das células do imóvel; no risco, o pior delas, como no observado
    dele = celulas_dele(celulas, imovel, previsao.UF)
    if dele is None:
        return
    quando = f"{openmeteo.NOMES[modelo]}, {previsao.nome_do_dia(dia)}"
    if mapa.risco == "nivel":
        pior = int(dele["nivel"].max())
        linha = f"**{imovel.onde.capitalize()} ({quando}):** {config.ROTULOS_RISCO[pior]} ({pior} de 3)"
    elif mapa.risco == "horas":
        linha = f"**Horas em risco alto {imovel.onde} ({quando}):** {int(dele['valor'].max())} h"
    else:
        linha = f"**{mapa.nome} {imovel.onde} ({quando}):** {car.resumo(dele['valor'], mapa.decimais, mapa.unidade)}"
    pior_ou_media = "o pior" if mapa.risco else "a média"
    cabecalho_do_imovel(imovel, dele, linha, previsao.UF,
                        conta="Cada célula leva o valor do modelo, a mesma bilinear que pinta o mapa"
                              + (f"; o imóvel leva {pior_ou_media} delas." if len(dele) > 1 else "."))
    lons, lats = coordenadas_das_celulas(dele, previsao.UF)
    dias = dias_no_ponto(mapa, previsoes_dos_tres(pontos_grade), pontos_grade, lons, lats, hoje, metodo)
    if dias.empty:
        st.info(f"Nenhum modelo traz {mapa.nome.lower()} para o imóvel.")
        return
    graficos_previstos(mapa, dias)
    celulas_no_texto = f" ({pior_ou_media} das {len(dele)} células)" if len(dele) > 1 else ""
    st.caption(" ".join(parte for parte in (no_dia_escolhido(mapa, dias, dia, hoje),
                                            f"Os três modelos {imovel.onde}{celulas_no_texto}, dia a dia. "
                                            f"{CONTA_DO_PONTO}{chuva_calc.nota_dos_dias(metodo)}") if parte))


# --- hora a hora --------------------------------------------------------------------------
def horas_interativas(prevista: Prevista, mapa: previsao.MapaPrevisto, hora: pd.Timestamp, desde: pd.Timestamp,
                      escritos: bool, ajustar: bool, em_3d: bool, estacoes: pd.DataFrame,
                      imovel: car.Imovel | None, ao_lado: PainelDaPrevisao) -> None:
    # A vista navegável de um mapa da hora, já escolhidos o mapa, a hora e as caixas, com o "Baixar" e o
    # clique no painel
    modelo, rodada, horaria = prevista.modelo, prevista.rodada, prevista.horaria
    horaria_estacoes, pontos_grade, origem = prevista.horaria_estacoes, prevista.pontos_grade, prevista.origem

    grade, malha = grade_do_ponto(previsao.UF), malha_fina(previsao.UF)
    da_grade = pontos_da_origem(origem, pontos_grade)
    tabela_estacoes = previsao.nas_estacoes_na_hora(horaria_estacoes, estacoes, mapa, hora, com_condicoes=True)
    hora_local = hora.tz_convert(config.FUSO_MS)
    quando = f"Previsão para {hora_local:%d/%m/%Y %H:%M}"
    da_estacao = tabela_estacoes.set_index("Estação")[mapa.nome]
    relevo = altura = None
    if mapa.risco:
        calculado = risco_da_hora_previsto(modelo, rodada, hora, origem, _horaria=horaria, _pontos=pontos_grade)
        if calculado is None:
            st.info(f"O {openmeteo.NOMES[modelo]} não traz as três variáveis da regra para {previsao.nome_da_hora(hora)}.")
            return
        nivel, celulas = calculado
        pontos = interativo.pontos_de_risco(tabela_estacoes, mapa.nome, LEGENDA_DO_RISCO_PREVISTO[HORA_A_HORA],
                                            interativo.MEDIDAS_PREVISTAS_DO_RISCO)
        imagem, niveis = interativo.imagem_de_classes(nivel, malha.dentro), None
        if em_3d:
            relevo, altura = interativo.relevo_de_classes(celulas), interativo.metros_por_nivel()
        resumo = resumo_do_risco(nivel[grade.dentro])
        conta = (f"sai das três medidas da hora nos {da_grade}, levadas a cada célula pela interpolação bilinear, "
                 "com a regra 30-30-30 aplicada célula a célula (no balão, ✔ e ✘ em cada uma)")
        gravar = geotiff_da_grade(nivel, previsao.UF, mapa.titulo, quando, previsao.CREDITO,
                                  metodo_do_risco_previsto(modelo, rodada), classes=True)
        ajuda = AJUDA_DO_GEOTIFF_DO_RISCO
    else:
        chave = ("hora", modelo, rodada, mapa.nome, hora)
        valores = previsao.valores_da_hora(horaria, mapa.coluna, hora)
        gravar = geotiff_previsto(valores, pontos_grade, mapa.nome, mapa.unidade, quando,
                                  metodo_previsto(modelo, rodada, pontos_grade))
        ajuda = AJUDA_DO_GEOTIFF
        calculadas = superficies_previstas(chave, _valores=valores, _pontos=pontos_grade,
                                           _direcoes=previsao.valores_da_hora(horaria, "direcao", hora)
                                           if mapa.setas else None)
        if calculadas is None:
            st.info(f"O {openmeteo.NOMES[modelo]} não traz {mapa.nome.lower()} para {previsao.nome_da_hora(hora)}.")
            return
        fina, na_grade, graus = calculadas
        escala = previsao.niveis(mapa, ajustar=ajustar, horas=1.0)
        niveis = None if escala is None else tuple(float(nivel) for nivel in escala)
        celulas = celulas_previstas(chave, mapa.nome, mapa.unidade, mapa.decimais, origem, False, _campo=na_grade,
                                    _graus=graus)
        pontos = interativo.pontos_de_valores(tabela_estacoes, mapa.nome, mapa.nome, mapa.unidade, mapa.decimais)
        if mapa.setas and "Direção (°)" in tabela_estacoes:
            pontos = interativo.com_direcao(pontos, tabela_estacoes.set_index("Estação")["Direção (°)"])
        imagem = imagem_prevista(chave, mapa.paleta, niveis, _fina=fina, _medidas=valores.dropna())
        if em_3d:
            altura = interativo.metros_por_unidade(niveis, valores.dropna())
            relevo = interativo.relevo(celulas, mapa.paleta, niveis, valores.dropna(), altura)
        no_estado = na_grade[grade.dentro]
        resumo = (f"{numero_br(np.nanmin(no_estado), mapa.decimais)} a {numero_br(np.nanmax(no_estado), mapa.decimais)} "
                  f"{mapa.unidade} no estado")
        conta = (f"é a do próprio modelo, nos {da_grade} que cobrem o estado, levada ao mapa por interpolação "
                 "bilinear: não é IDW de estação")
    if em_3d:
        imagem = None
        pontos = pontos.assign(altura=pontos["Estação"].map(da_estacao).fillna(0).to_numpy(dtype=float) * altura)

    tipo, escolhida = mapa_previsto_na_tela(
        imagem, pontos, celulas, relevo, imovel, chave_do_mapa("mapa_previsto_interativo", em_3d, imovel),
        bool(mapa.risco), bool(mapa.risco), niveis, mapa.paleta, mapa.unidade,
        legenda_do_mapa(mapa.nome, previsao.nome_da_hora(hora), resumo, mapa.regra, conta, em_3d), escritos,
        ao_lado)
    carimbo = f"{openmeteo.NOMES[modelo]}_{hora_local:%Y%m%d_%H}h_rodada_{rodada:%Y%m%d_%H}UTC"
    with menu_de_baixar("previsto_interativo_hora", ao_lado.info):
        botao_do_geotiff("previsto_interativo_hora",
                         nome_do_geotiff(boletim.nome_do_arquivo(mapa.titulo.replace(" — ", " "), previsao.UF,
                                                                 carimbo)),
                         gravar, ajuda)
    with ao_lado.info:
        if imovel is not None:
            paineis_dos_imoveis(imovel, celulas, previsao.UF, mapa.nome,
                                risco_na_tabela if mapa.risco else na_tabela(mapa.decimais, mapa.unidade),
                                lambda escolhido: painel_horario_no_imovel(mapa, celulas, escolhido, pontos_grade,
                                                                           modelo, hora, desde),
                                "imovel_do_grafico_horario")
        if tipo is None and imovel is None:
            st.html(dica_do_painel(DICA_DO_CLIQUE_PREVISTO))
        if tipo == "ponto":
            painel_horario_no_ponto(mapa, celulas, escolhida, pontos_grade, modelo, hora, desde)
        elif tipo == "estacao" and escolhida in set(estacoes["Estação"]):
            painel_horario_na_estacao(mapa, escolhida, estacoes, hora, desde)


COLUNAS_DA_HORA = ["dt_local", "Estação", "valor"]   # "Estação" é o modelo, como na página Estações


def _serie_da_hora(serie: pd.Series, modelo: str, desde: pd.Timestamp) -> pd.DataFrame:
    serie = serie[serie.index >= desde].dropna()
    return pd.DataFrame({"dt_local": pd.DatetimeIndex(serie.index).tz_convert(config.FUSO_MS),
                         "Estação": openmeteo.NOMES[modelo], "valor": serie.to_numpy()})


def horas_no_ponto(coluna: str, tabelas: list[pd.DataFrame], pontos_grade: pd.DataFrame, lons, lats,
                   desde: pd.Timestamp) -> pd.DataFrame:
    # Os três modelos no ponto (ou na média das células do imóvel), hora a hora, pela bilinear do mapa
    pedacos = []
    for horaria in tabelas:
        modelo, rodada = horaria["modelo"].iloc[0], previsao.rodada_da(horaria)
        largo = por_hora_e_ponto_previsto("grade", modelo, rodada, coluna, horaria)
        pedacos.append(_serie_da_hora(previsao.horario_no_ponto(largo, pontos_grade, lons, lats), modelo, desde))
    return pd.concat(pedacos, ignore_index=True) if pedacos else pd.DataFrame(columns=COLUNAS_DA_HORA)


def horas_na_estacao(coluna: str, tabelas: list[pd.DataFrame], codigo: str, desde: pd.Timestamp) -> pd.DataFrame:
    pedacos = []
    for horaria in tabelas:
        modelo, rodada = horaria["modelo"].iloc[0], previsao.rodada_da(horaria)
        largo = por_hora_e_ponto_previsto("estações", modelo, rodada, coluna, horaria)
        if codigo in largo.columns:
            pedacos.append(_serie_da_hora(largo[codigo], modelo, desde))
    return pd.concat(pedacos, ignore_index=True) if pedacos else pd.DataFrame(columns=COLUNAS_DA_HORA)


def grafico_da_medida_prevista(longo: pd.DataFrame, nome: str, unidade: str, limiar: float,
                               hora_local: pd.Timestamp) -> alt.LayerChart:
    # Uma medida da regra nos três modelos, com o limiar dela tracejado e a hora do mapa em azul
    navegar = alt.selection_interval(bind="scales", encodings=["x"], zoom="wheel![event.shiftKey]")
    base = grafico(longo).encode(x=_eixo_do_tempo("dt_local"),
                                   color=alt.Color("Estação:N", title=None, legend=alt.Legend(orient="bottom"),
                                                   scale=_escala_das_cores(previsao.CORES, longo["Estação"])))
    titulo = f"{nome} ({unidade})"
    return alt.layer(
        base.mark_line(strokeWidth=1.6).encode(
            y=alt.Y("valor:Q", title=titulo, scale=alt.Scale(zero=False),
                    axis=alt.Axis(grid=True, gridOpacity=0.25, labelFontSize=FONTE_DOS_EIXOS))).add_params(navegar),
        base.mark_circle(size=18).encode(y="valor:Q", tooltip=[_quando_no_balao("dt_local"),
                                                               alt.Tooltip("Estação:N", title="Modelo"),
                                                               alt.Tooltip("valor:Q", title=titulo, format=".1f")]),
        grafico(pd.DataFrame({"limiar": [limiar]})).mark_rule(color=config.CORES_RISCO[-1], strokeDash=[5, 4])
        .encode(y="limiar:Q"),
        grafico(pd.DataFrame({"agora": [hora_local]})).mark_rule(color="#29b6f6", strokeWidth=2).encode(x="agora:T"),
    ).properties(height=ALTURA_GRAFICO_DO_RISCO)


def na_hora_escolhida(mapa: previsao.MapaPrevisto, por_medida: dict[str, pd.DataFrame], hora: pd.Timestamp) -> str:
    # O número de cada modelo na hora do mapa; no risco, o nível que as três medidas dão
    local = hora.tz_convert(config.FUSO_MS)
    partes = []
    for modelo in config.MODELOS_PREVISAO:
        nome = openmeteo.NOMES[modelo]
        na_hora = [longo.loc[(longo["Estação"] == nome) & (longo["dt_local"] == local), "valor"]
                   for longo in por_medida.values()]
        if any(valor.empty for valor in na_hora):
            continue
        if mapa.risco:
            nivel = int(risco_fogo.contar_condicoes(*(valor.iloc[0] for valor in na_hora)))
            partes.append(f"{nome} {config.ROTULOS_RISCO[nivel].lower()}")
        else:
            partes.append(f"{nome} {numero_br(na_hora[0].iloc[0], mapa.decimais)} {mapa.unidade}")
    return f"**{mapa.nome} em {previsao.nome_da_hora(hora)}:** " + " · ".join(partes) + "." if partes else ""


def graficos_da_hora(mapa: previsao.MapaPrevisto, medir, hora: pd.Timestamp, de_onde: str) -> None:
    # `medir(coluna)` dá a série de uma coluna nos três modelos. No risco, um gráfico por medida da regra
    if mapa.risco:
        por_medida = {coluna: medir(coluna) for coluna, *_ in interativo.MEDIDAS_PREVISTAS_DO_RISCO}
        if any(longo.empty for longo in por_medida.values()):
            st.info("Nenhum modelo traz as três medidas da regra para esse ponto.")
            return
        for coluna, nome, unidade, limiar, _ in interativo.MEDIDAS_PREVISTAS_DO_RISCO:
            st.altair_chart(grafico_da_medida_prevista(por_medida[coluna], nome, unidade, limiar,
                                                       hora.tz_convert(config.FUSO_MS)), width="stretch")
        explicacao = (f"A linha tracejada é o limiar de cada condição ({config.LIMIAR_TEMP_MAX:g} °C, "
                      f"{config.LIMIAR_UMIDADE_MIN:g} % e {config.LIMIAR_RAJADA:g} km/h); a azul, a hora do mapa. "
                      "Arraste o gráfico para deslocar, use **Shift + roda do mouse** para aproximar e passe o mouse "
                      "num ponto para ler o número.")
        navegar = ""
    else:
        por_medida = {mapa.coluna: medir(mapa.coluna)}
        longo = por_medida[mapa.coluna]
        if longo.empty:
            st.info(f"Nenhum modelo traz {mapa.nome.lower()} para esse ponto.")
            return
        grandeza = previsao.GRANDEZAS.get(mapa.grandeza)
        st.altair_chart(desenhar(longo.assign(Série=mapa.nome), f"{mapa.nome} ({mapa.unidade})",
                                 grandeza.zero_na_base if grandeza else False, variaveis.HORA, mapa.decimais,
                                 cores=previsao.CORES), width="stretch")
        explicacao, navegar = "", NAVEGAR_NO_GRAFICO
    st.caption(" ".join(parte for parte in (na_hora_escolhida(mapa, por_medida, hora), de_onde, explicacao) if parte)
               + navegar)


def painel_horario_no_ponto(mapa: previsao.MapaPrevisto, celulas: pd.DataFrame, celula: int,
                            pontos_grade: pd.DataFrame, modelo: str, hora: pd.Timestamp, desde: pd.Timestamp) -> None:
    clicado = ponto_clicado(celulas, celula, previsao.UF)
    if clicado is None:
        return
    ponto, lon, lat = clicado
    cabecalho_do_ponto_previsto(ponto, lon, lat, f"**No mapa ({openmeteo.NOMES[modelo]}, {previsao.nome_da_hora(hora)}):** "
                                                 f"{valor_da_celula(mapa, ponto)}")
    tabelas = previsoes_dos_tres(pontos_grade)
    graficos_da_hora(mapa, lambda coluna: horas_no_ponto(coluna, tabelas, pontos_grade, lon, lat, desde), hora,
                     f"Os três modelos no ponto, hora a hora. {CONTA_DO_PONTO}")


def painel_horario_na_estacao(mapa: previsao.MapaPrevisto, nome: str, estacoes: pd.DataFrame, hora: pd.Timestamp,
                              desde: pd.Timestamp) -> None:
    codigo = str(estacoes.set_index("Estação").loc[nome, "CD_ESTACAO"])
    tabelas, avisos = previsao_dos_pontos("estações", openmeteo.pontos_das_estacoes(estacoes), config.MODELOS_PREVISAO)
    for texto in avisos:
        st.warning(texto)
    st.subheader(nome)
    graficos_da_hora(mapa, lambda coluna: horas_na_estacao(coluna, tabelas, codigo, desde), hora,
                     "Os três modelos no ponto da estação, hora a hora, como na página Estações.")


def painel_horario_no_imovel(mapa: previsao.MapaPrevisto, celulas: pd.DataFrame, imovel: car.Imovel,
                             pontos_grade: pd.DataFrame, modelo: str, hora: pd.Timestamp, desde: pd.Timestamp) -> None:
    # Nas variáveis, a média das células do imóvel; no risco, as três medidas na célula de pior nível
    # (entre as de mesmo nível, a mais perto do centro do imóvel), como no observado
    dele = celulas_dele(celulas, imovel, previsao.UF)
    if dele is None:
        return
    quando = f"{openmeteo.NOMES[modelo]}, {previsao.nome_da_hora(hora)}"
    if mapa.risco:
        pior = int(dele["nivel"].max())
        com_o_pior = dele[dele["nivel"] == pior]
        escolhida = mais_perto_do_centro(com_o_pior, imovel)
        linha = f"**{imovel.onde.capitalize()} ({quando}):** {config.ROTULOS_RISCO[pior]} ({pior} de 3)"
        lons, lats = coordenadas_das_celulas(com_o_pior.loc[[escolhida.name]], previsao.UF)
        de_onde = ("As três medidas na célula " + ("do ponto" if imovel.ponto else "de pior nível do imóvel")
                   + ", hora a hora, nos três modelos.")
    else:
        linha = f"**{mapa.nome} {imovel.onde} ({quando}):** {car.resumo(dele['valor'], mapa.decimais, mapa.unidade)}"
        lons, lats = coordenadas_das_celulas(dele, previsao.UF)
        de_onde = (f"Os três modelos {imovel.onde}" + (f" (a média das {len(dele)} células)" if len(dele) > 1 else "")
                   + f", hora a hora. {CONTA_DO_PONTO}")
    cabecalho_do_imovel(imovel, dele, linha, previsao.UF,
                        conta="Cada célula leva o valor do modelo, a mesma bilinear que pinta o mapa"
                              + ("; o imóvel leva o pior nível delas." if mapa.risco and len(dele) > 1 else "."))
    tabelas = previsoes_dos_tres(pontos_grade)
    graficos_da_hora(mapa, lambda coluna: horas_no_ponto(coluna, tabelas, pontos_grade, lons, lats, desde), hora,
                     de_onde)


# --- semanas ------------------------------------------------------------------------------
def semanas_interativas(semanal: Semanal, mapa: previsao.MapaSemanal, semana: date, escritos: bool,
                        estacoes: pd.DataFrame, imovel: car.Imovel | None) -> None:
    # A vista navegável de um mapa da semana, já escolhidos o mapa, a semana e os valores
    rodada, semanal_grade, semanal_estacoes = semanal.rodada, semanal.grade, semanal.estacoes
    pontos_grade, origem = semanal.pontos_grade, semanal.origem
    da_grade = pontos_da_origem(origem, pontos_grade)

    chave = ("semana", rodada, mapa.nome, semana)
    valores = previsao.valores_da_semana(semanal_grade, mapa, semana)
    calculadas = superficies_previstas(chave, _valores=valores, _pontos=pontos_grade)
    if calculadas is None:
        st.info(f"O EC46 não traz {mapa.nome.lower()} para a semana de {previsao.nome_da_semana(semana)}.")
        return
    fina, na_grade, _ = calculadas
    escala = tuple(float(nivel) for nivel in mapa.niveis)
    celulas = celulas_previstas(chave, mapa.nome, mapa.unidade, mapa.decimais, origem, True, _campo=na_grade,
                                _graus=None)
    tabela_estacoes = previsao.nas_estacoes_na_semana(semanal_estacoes, estacoes, mapa, semana)
    pontos = interativo.pontos_de_valores(tabela_estacoes, mapa.titulo, mapa.nome, mapa.unidade, mapa.decimais,
                                          com_sinal=True)
    imagem = imagem_prevista(chave, mapa.paleta, escala, _fina=fina, _medidas=valores.dropna())
    no_estado = na_grade[grade_do_ponto(previsao.UF).dentro]
    texto = (f"{mapa.nome}, semana de {previsao.nome_da_semana(semana)}: de "
             f"{numero_br(np.nanmin(no_estado), mapa.decimais, True)} a "
             f"{numero_br(np.nanmax(no_estado), mapa.decimais, True)} {mapa.unidade} em relação ao normal · {mapa.regra}. A superfície é a do próprio EC46, nos {da_grade} que "
             "cobrem o estado, levada ao mapa por interpolação bilinear. **Passe o mouse** em qualquer ponto para ler a "
             "anomalia ali, e **clique** para ver, no ponto ou numa estação, cada semana contra a normal da época.")
    tipo, escolhida = mapa_previsto_na_tela(
        imagem, pontos, celulas, None, imovel, chave_do_mapa("mapa_semanal_interativo", imovel=imovel), False, False,
        escala, mapa.paleta, f"{mapa.unidade} em relação ao normal", texto, escritos)
    with menu_de_baixar("semanal_interativo"):
        botao_do_geotiff("semanal_interativo",
                         nome_do_geotiff(boletim.nome_do_arquivo(mapa.titulo, previsao.UF,
                                                                 previsao.carimbo_da_semana(rodada, semana))),
                         geotiff_semanal(mapa, valores, pontos_grade, semana, rodada))
    if imovel is not None:
        paineis_dos_imoveis(imovel, celulas, previsao.UF, mapa.nome,
                            lambda dele: f"{numero_br(dele['valor'].mean(), mapa.decimais, True)} {mapa.unidade}",
                            lambda escolhido: painel_semanal_no_imovel(mapa, celulas, escolhido, semanal_grade,
                                                                       pontos_grade, semana, rodada),
                            "imovel_do_grafico_semanal")
    if tipo == "ponto":
        painel_semanal_no_ponto(mapa, celulas, escolhida, semanal_grade, pontos_grade, semana, rodada)
    elif tipo == "estacao" and escolhida in set(estacoes["Estação"]):
        painel_semanal_na_estacao(mapa, escolhida, estacoes, semanal_estacoes, semana, rodada)


def grafico_semanal(mapa: previsao.MapaSemanal, tabela: pd.DataFrame, semana: date, de_onde: str) -> None:
    # O gráfico da página Semanas: cada semana prevista contra a normal da época, com a anomalia entre as duas
    if tabela.empty:
        st.info(f"O EC46 não traz {mapa.nome.lower()} para esse ponto.")
        return
    st.altair_chart(semana_contra_o_normal(tabela, previsao.PREVISTA_DA_ANOMALIA[mapa.coluna][1], mapa.unidade),
                    width="stretch")
    da_semana = tabela[tabela["semana"] == semana]
    resumo = ""
    if not da_semana.empty:
        linha = da_semana.iloc[0]
        resumo = (f"**Semana de {previsao.nome_da_semana(semana)}:** prevista {numero_br(linha['prevista'], 1)} "
                  f"{mapa.unidade}, normal {numero_br(linha['normal'], 1)} {mapa.unidade}, anomalia "
                  f"{numero_br(linha['anomalia'], 1, True)} {mapa.unidade}.")
    st.caption(" ".join(parte for parte in (
        resumo, de_onde, "A linha cinza tracejada é a normal da época, a do próprio modelo; a azul, a previsão do EC46 "
                         "(na chuva, o total da semana). A barra entre as duas é a anomalia, o número do mapa.")
        if parte))


def painel_semanal_no_ponto(mapa: previsao.MapaSemanal, celulas: pd.DataFrame, celula: int, semanal: pd.DataFrame,
                            pontos_grade: pd.DataFrame, semana: date, rodada: datetime) -> None:
    clicado = ponto_clicado(celulas, celula, previsao.UF)
    if clicado is None:
        return
    ponto, lon, lat = clicado
    cabecalho_do_ponto_previsto(ponto, lon, lat, f"**No mapa (EC46, semana de {previsao.nome_da_semana(semana)}):** "
                                                 f"{numero_br(ponto['valor'], mapa.decimais, True)} {mapa.unidade} em "
                                                 "relação ao normal")
    grafico_semanal(mapa, previsao.semana_no_ponto(semanal, pontos_grade, lon, lat, mapa, rodada), semana,
                    "No ponto, pela interpolação bilinear dos quatro pontos da grade do EC46 em volta, a mesma conta que "
                    "pinta o mapa.")


def painel_semanal_na_estacao(mapa: previsao.MapaSemanal, nome: str, estacoes: pd.DataFrame,
                              semanal_estacoes: pd.DataFrame, semana: date, rodada: datetime) -> None:
    codigo = str(estacoes.set_index("Estação").loc[nome, "CD_ESTACAO"])
    st.subheader(nome)
    grafico_semanal(mapa, previsao.semana_na_estacao(semanal_estacoes, codigo, mapa, rodada), semana,
                    "No ponto da estação, como na página Semanas.")


def painel_semanal_no_imovel(mapa: previsao.MapaSemanal, celulas: pd.DataFrame, imovel: car.Imovel,
                             semanal: pd.DataFrame, pontos_grade: pd.DataFrame, semana: date, rodada: datetime) -> None:
    dele = celulas_dele(celulas, imovel, previsao.UF)
    if dele is None:
        return
    media = numero_br(dele["valor"].mean(), mapa.decimais, True)
    faixa = (f" em média (de {numero_br(dele['valor'].min(), mapa.decimais, True)} a "
             f"{numero_br(dele['valor'].max(), mapa.decimais, True)} nas {len(dele)} células)" if len(dele) > 1 else "")
    cabecalho_do_imovel(imovel, dele, f"**{mapa.nome} {imovel.onde} (EC46, semana de {previsao.nome_da_semana(semana)}):** "
                                      f"{media} {mapa.unidade}{faixa}", previsao.UF,
                        conta="Cada célula leva o valor do EC46, a mesma bilinear que pinta o mapa"
                              + ("; o imóvel leva a média delas." if len(dele) > 1 else "."))
    lons, lats = coordenadas_das_celulas(dele, previsao.UF)
    grafico_semanal(mapa, previsao.semana_no_ponto(semanal, pontos_grade, lons, lats, mapa, rodada), semana,
                    f"{imovel.onde.capitalize()}" + (f", a média das {len(dele)} células" if len(dele) > 1 else "")
                    + ", pela interpolação bilinear da grade do EC46, a mesma conta que pinta o mapa.")


# =====================================================
# PÁGINAS DA PREVISÃO: MAPAS, CHUVA, RISCO DE FOGO E SEMANAS
# =====================================================
# Como no observado (veja PÁGINAS DO OBSERVADO), a pedido da equipe, que aprovou o observado em
# 24/11/2026: uma página por assunto, com o seletor "Mapa: Navegável | Boletim" e um mapa por vez.
# Até a v0.4.4 eram quatro páginas: Estações (os gráficos de uma estação), Mapas (os PNG do boletim,
# só por dia), Mapas interativos e Semanas. O modelo dos mapas fica na barra lateral e vale para as
# três páginas dos modelos de 14 dias; a Semanas é do EC46. Os gráficos de uma estação vêm embaixo
# do mapa, rolando a página: os das grandezas em Mapas, o da chuva em Chuva, o calendário do risco em
# Risco de Fogo e a semana contra o normal em Semanas. A estação e os modelos deles são os mesmos nas
# quatro páginas
MODOS_PREVISTOS = {POR_DIA: variaveis.DIA, HORA_A_HORA: variaveis.HORA}
# O mapa de cada agregação da página Chuva, nos nomes dos catálogos da previsão
CHUVA_PREVISTA = {"Acumulado": "Chuva acumulada", "Hora a hora": "Chuva na hora", "Por dia": "Chuva do dia"}
RISCO_DO_DIA = {MAPAS_DO_PERIODO_NO_RISCO[0]: "Risco de fogo", MAPAS_DO_PERIODO_NO_RISCO[1]: "Horas em risco alto"}
VER_AS_SEMANAS = ("Uma semana", "Todas as semanas")


def barra_da_previsao(aviso, com_modelo: bool = True) -> tuple[str, pd.DataFrame, car.Imovel | None]:
    # A barra lateral das quatro páginas: o modelo dos mapas (a Semanas é sempre do EC46), o mapa de
    # fundo e o imóvel do CAR, que valem para a vista navegável
    with st.sidebar:
        st.header("Filtros")
        modelo = config.MODELO_SEMANAS
        if com_modelo:
            st.session_state.setdefault("mapas_previstos_modelo", config.MODELOS_PREVISAO[0])
            modelo = st.radio("Modelo", list(config.MODELOS_PREVISAO), format_func=openmeteo.NOMES.get,
                              key="mapas_previstos_modelo",
                              help="O do mapa, um por vez. No clique num ponto ou numa estação do mapa navegável, os "
                                   "três aparecem lado a lado; os gráficos embaixo do mapa têm a escolha deles. O "
                                   "ECMWF e o GFS vão até o dia 14; o ICON, até o dia 7.")
        st.checkbox("Mapa de fundo", value=True, key="fundo_interativo",
                    help="No mapa navegável: países, cidades, estradas e rios, para ver além do estado. Vem da "
                         "internet: sem rede, o fundo some e o resto do mapa continua. Desligado, ficam só os "
                         "limites do estado e dos municípios.")
        imovel = imovel_da_barra()
    # A superfície é do Open-Meteo, mas os números sobre as estações precisam da lista do INMET
    try:
        estacoes = carregar_estacoes(previsao.UF).sort_values("Estação")
    except fonte.ErroFonte:
        sem_lista_de_estacoes(aviso, previsao.UF)
    return modelo, estacoes, imovel


def dia_previsto(prevista: Prevista, chave: str, metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> tuple[date, date] | None:
    # O dia do mapa e o de hoje. Trocando de modelo, o dia escolhido pode não existir no outro (o ICON
    # para no dia 7): fica o último que o modelo tem até ele, e não o primeiro, para quem olhava o fim
    # da semana. No INMET e na OMM, os dias do método, e hoje é o dia do método que está correndo
    diaria_grade = diario_previsto("grade", prevista.modelo, prevista.rodada, prevista.horaria, metodo.nome)
    hoje = pd.Timestamp.now(tz=metodo.relogio(config.FUSO_MS)).date()
    dias = previsao.dias_inteiros(diaria_grade, hoje)
    if not dias:
        st.warning(f"O {openmeteo.NOMES[prevista.modelo]} não trouxe nenhum dia inteiro de hoje em diante.")
        return None
    escolhido = st.session_state.get(chave)
    if escolhido not in dias:
        st.session_state[chave] = max((dia for dia in dias if escolhido and dia <= escolhido), default=dias[0])
    return st.select_slider("Dia", options=dias, format_func=previsao.nome_do_dia, key=chave), hoje


def hora_prevista(prevista: Prevista, chave: str) -> tuple[pd.Timestamp, pd.Timestamp, list] | None:
    # A hora do mapa, a de agora (de onde partem os gráficos do clique) e as horas que o modelo traz,
    # que são as do GIF. Como no dia, trocando de modelo fica a última hora que ele tem até a escolhida
    desde = pd.Timestamp.now(tz="UTC").floor("h")
    horas = previsao.horas_previstas(prevista.horaria, desde)
    if not horas:
        st.warning(f"O {openmeteo.NOMES[prevista.modelo]} não trouxe nenhuma hora de agora em diante.")
        return None
    escolhida = st.session_state.get(chave)
    if escolhida not in horas:
        st.session_state[chave] = max((uma for uma in horas if escolhida is not None and uma <= escolhida),
                                      default=horas[0])
    marcas = variaveis.marcas_dos_dias(horas, lambda marca: marca.tz_convert(config.FUSO_MS).date())
    st.html(_estilo_da_linha_do_tempo(chave, marcas))   # a linha do tempo, um risco em cada dia
    hora = st.select_slider("Hora", options=horas, format_func=previsao.nome_da_hora, key=chave)
    return hora, desde, horas


def quadro_previsto(ao_lado: PainelDaPrevisao, prevista: Prevista, mapa: previsao.MapaPrevisto, modo: str, escolha,
                    estacoes: pd.DataFrame, metodo: chuva_calc.Metodo) -> None:
    # O cartão e os números do painel: o mapa, o instante e a rodada, e a previsão do modelo no ponto
    # de cada estação, a mesma que o mapa escreve sobre elas: a maior, a menor e a média, ou, na
    # chuva, a maior e quantas estações passam de 1 mm, como na Chuva do observado; no risco,
    # quantas estações em cada nível, como no Risco de Fogo do observado, ou, nas horas em risco
    # alto, a que tem mais e quantas passam de uma hora
    detalhe = f"Rodada de {prevista.rodada:%d/%m %H} UTC" + (" · regra 30-30-30" if mapa.risco else "")
    if modo == variaveis.DIA:
        dia, hoje = escolha
        estado = (f"De hoje até {previsao.nome_do_dia(dia)}" if mapa.acumulado
                  else f"Pior nível do dia · {previsao.nome_do_dia(dia)}" if mapa.risco == "nivel"
                  else f"No dia · {previsao.nome_do_dia(dia)}")
        detalhe += f" · método {metodo.nome}" if metodo.em_utc else ""
        tabela = previsao.nas_estacoes(dias_das_estacoes(prevista, metodo), estacoes, mapa, dia, hoje)
    else:
        hora = escolha[0]
        estado = f"Na hora · {hora.tz_convert(config.FUSO_MS):%d/%m/%Y %H:%M}"
        tabela = previsao.nas_estacoes_na_hora(prevista.horaria_estacoes, estacoes, mapa, hora)
    ao_lado.cartao.html(cartao_do_painel(f"Previsão · {openmeteo.NOMES[prevista.modelo]}", mapa.nome, estado, False,
                                         detalhe))
    valores = tabela.set_index("Estação")[mapa.nome]
    titulo = "Previsto nas estações"
    if mapa.risco == "horas":
        numeros = numeros_das_horas_em_risco(valores)
    elif mapa.risco:
        numeros, titulo = numeros_do_risco(valores), "Previsto nas estações, por nível"
    elif mapa.grandeza == "Chuva":
        numeros = numeros_da_chuva(valores)
    else:
        numeros = numeros_da_variavel(mapa, valores)
    if numeros:
        ao_lado.numeros.html(numeros_do_painel(numeros, titulo, colunas=len(numeros)))


def mapa_previsto_escolhido(pagina: str, prevista: Prevista, mapa: previsao.MapaPrevisto, modo: str, vista: str,
                            estacoes: pd.DataFrame, imovel: car.Imovel | None, ao_lado: PainelDaPrevisao,
                            metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
    # O instante, as caixas e o mapa de um mapa já escolhido, nas duas vistas: o mesmo caminho nas três
    # páginas dos modelos de 14 dias, com o mapa à esquerda e o painel à direita. `pagina` separa o
    # instante de cada página; `metodo`, só na chuva. As caixas vão no menu "Opções" dos filtros, e no
    # painel o cartão, os números, a legenda, o "Baixar" e o clique, com a rodada e a conta da
    # superfície no fim
    escolha = (dia_previsto(prevista, f"dia_previsto_{pagina}", metodo) if modo == variaveis.DIA
               else hora_prevista(prevista, f"hora_prevista_{pagina}"))
    if escolha is None:
        return
    navegavel = vista == VISTAS_DO_MAPA[0]
    com_nivel = mapa.risco in ("nivel", "hora")
    textos = (("O nível previsto no ponto de cada estação, pelo mesmo modelo.", "Mostrar o nível de cada estação")
              if com_nivel else (AJUDA_DOS_VALORES, "Mostrar o valor de cada estação"))
    opcoes = ao_lado.filtros.popover("Opções", icon=":material/tune:", key=f"opcoes_{ao_lado.chave}")
    escritos, ajustar, em_3d = caixas_do_mapa(not mapa.risco, mapa.grandeza in GRANDEZAS_EM_RELEVO, *textos, opcoes,
                                              navegavel)
    quadro_previsto(ao_lado, prevista, mapa, modo, escolha, estacoes, metodo)
    if navegavel:
        if modo == variaveis.DIA:
            dia, hoje = escolha
            dias_interativos(prevista, mapa, dia, hoje, escritos, ajustar, em_3d, estacoes, imovel, metodo, ao_lado)
        else:
            hora, desde, _ = escolha
            horas_interativas(prevista, mapa, hora, desde, escritos, ajustar, em_3d, estacoes, imovel, ao_lado)
        with ao_lado.info:
            aviso_da_grade(pontos_da_origem(prevista.origem, prevista.pontos_grade))
            legenda_da_rodada(prevista.modelo, prevista.rodada)
        return

    # O "Desenhando o mapa" no painel: no lado do mapa, a mensagem (um elemento passageiro) pode deixar
    # uma régua repetida embaixo do mapa (veja boletim_da_variavel)
    if modo == variaveis.DIA:
        dia, hoje = escolha
        with ao_lado.info.spinner("Desenhando o mapa..."):
            painel_do_mapa_previsto(mapa, prevista.modelo, prevista.rodada, dia, hoje, escritos, ajustar,
                                    diario_previsto("grade", prevista.modelo, prevista.rodada, prevista.horaria,
                                                    metodo.nome),
                                    prevista.pontos_grade, dias_das_estacoes(prevista, metodo), estacoes,
                                    prevista.horaria, metodo, ao_lado)
    else:
        hora, _, horas = escolha
        with ao_lado.info.spinner("Desenhando o mapa..."):
            menu = boletim_horario_previsto(prevista, mapa, hora, escritos, ajustar, estacoes, ao_lado)
        if menu is not None:
            with ao_lado.info:
                painel_do_gif_previsto(menu, prevista, mapa, horas, escritos, estacoes)
    espacamento = f"{previsao.espacamento(prevista.pontos_grade):g}".replace(".", ",")
    with ao_lado.info:
        st.caption(f"A superfície é a do próprio modelo, nos {len(prevista.pontos_grade)} pontos da grade de "
                   f"{espacamento}° que cobrem o estado, levada à resolução do mapa por interpolação bilinear: "
                   "não é IDW de estação. Os números sobre as estações são a previsão do mesmo modelo no ponto "
                   "de cada uma, e são eles que entram no ranking do PNG do boletim.")
        legenda_da_rodada(prevista.modelo, prevista.rodada)


def boletim_horario_previsto(prevista: Prevista, mapa: previsao.MapaPrevisto, hora: pd.Timestamp, rotulos: bool,
                             ajustar: bool, estacoes: pd.DataFrame, ao_lado: PainelDaPrevisao) -> DeltaGenerator | None:
    # O PNG da hora no padrão do boletim do dia (criado na v0.4.5, pedido da equipe): a mesma superfície
    # bilinear do modelo e, nas estações, a previsão dele no ponto de cada uma. No risco, o nível da
    # hora; as condições de cada estação, que o boletim do observado desenha, não entram, como no do dia.
    # A imagem na caixa do mapa e o resto no painel, como no do dia (painel_do_mapa_previsto)
    texto, caixa = ao_lado.info, ao_lado.caixa
    modelo, rodada = prevista.modelo, prevista.rodada
    base = base_cartografica(previsao.UF)
    hora_local = hora.tz_convert(config.FUSO_MS)
    quando = f"Previsão para {hora_local:%d/%m/%Y %H:%M}"
    carimbo = f"{openmeteo.NOMES[modelo]}_{hora_local:%Y%m%d_%H}h_rodada_{rodada:%Y%m%d_%H}UTC"
    arquivo = mapa.titulo.replace(" — ", " ")   # sem o travessão no nome do arquivo
    pontos = previsao.nas_estacoes_na_hora(prevista.horaria_estacoes, estacoes, mapa, hora)
    gdf = _pontos_previstos(pontos, mapa.nome)
    if mapa.risco:
        # A grade das células do navegável é a mesma do boletim: o nível sai uma vez para os dois
        calculado = risco_da_hora_previsto(modelo, rodada, hora, prevista.origem, _horaria=prevista.horaria,
                                           _pontos=prevista.pontos_grade)
        if calculado is None:
            st.info(f"O {openmeteo.NOMES[modelo]} não traz as três variáveis da regra para "
                    f"{previsao.nome_da_hora(hora)}.")
            return None
        nivel = calculado[0]
        png = mapa_de_risco_previsto(("hora", modelo, rodada, hora), mapa.nome, rotulos, _grade=nivel,
                                     _estacoes=pontos)
        imagem_na_caixa(png, caixa)
        texto.caption(f"{resumo_do_risco(nivel[base.dentro_uf])} · {mapa.regra}.")
        espec = mapas.EspecClasses(boletim.titulo(mapa.titulo, previsao.UF), quando, "", config.CORES_RISCO,
                                   config.ROTULOS_RISCO, credito=previsao.CREDITO)
        desenhar = lambda: mapas.mapa_classes_interpolado(nivel, gdf, mapa.nome, espec, base)  # noqa: E731
        gravar = geotiff_da_grade(nivel, previsao.UF, mapa.titulo, quando, previsao.CREDITO,
                                  metodo_do_risco_previsto(modelo, rodada), classes=True)
        ajuda = AJUDA_DO_GEOTIFF_DO_RISCO
    else:
        valores = previsao.valores_da_hora(prevista.horaria, mapa.coluna, hora)
        grade = previsao.superficie(valores, prevista.pontos_grade, base.lon_grade, base.lat_grade)
        if grade is None:
            st.info(f"O {openmeteo.NOMES[modelo]} não traz {mapa.nome.lower()} para {previsao.nome_da_hora(hora)}.")
            return None
        niveis = previsao.niveis(mapa, ajustar=ajustar, horas=1.0)
        escala = None if niveis is None else tuple(float(nivel) for nivel in niveis)
        png = mapa_previsto(("hora", modelo, rodada, hora), mapa.nome, mapa.paleta, mapa.unidade, mapa.decimais,
                            mapa.setas, rotulos, escala, _grade=grade, _estacoes=pontos)
        imagem_na_caixa(png, caixa,
                        None if escala is None else barra_de_escala(mapa.paleta, escala, mapa.unidade))
        no_estado = grade[base.dentro_uf]
        texto.caption(f"{np.nanmin(no_estado):.{mapa.decimais}f} a {np.nanmax(no_estado):.{mapa.decimais}f} "
                      f"{mapa.unidade} · {mapa.regra}.")
        espec = boletim.espec(mapa.titulo, mapa.grandeza, mapa.unidade, mapa.paleta, mapa.decimais, previsao.UF,
                              quando, mapa.setas, credito=previsao.CREDITO, coluna=mapa.nome)
        desenhar = lambda: mapas.mapa_de_grade(grade, gdf, espec, base,  # noqa: E731
                                               niveis=list(escala) if escala else 20)
        gravar = geotiff_previsto(valores, prevista.pontos_grade, mapa.nome, mapa.unidade, quando,
                                  metodo_previsto(modelo, rodada, prevista.pontos_grade))
        ajuda = AJUDA_DO_GEOTIFF
    menu = menu_de_baixar(f"previsto_hora_{mapa.nome}", ao_lado.info)
    with menu:
        botao_do_png(png, f"baixar_previsto_hora_{mapa.nome}", f"Mapa_{arquivo.replace(' ', '_')}_{carimbo}.png")
        botao_do_boletim(f"previsto_hora_{mapa.nome}",
                         boletim.nome_do_arquivo(arquivo, previsao.UF, carimbo), desenhar)
        botao_do_geotiff(f"previsto_hora_{mapa.nome}",
                         nome_do_geotiff(boletim.nome_do_arquivo(arquivo, previsao.UF, carimbo)), gravar, ajuda)
    return menu


@st.cache_data(show_spinner=False, max_entries=3)
def gif_previsto(modelo: str, rodada: datetime, nome_do_mapa: str, horas: tuple, rotulos: bool,
                 _horaria: pd.DataFrame, _horaria_estacoes: pd.DataFrame, _pontos: pd.DataFrame,
                 _estacoes: pd.DataFrame) -> bytes | None:
    # A sequência das horas, com a escala de cores travada para todas, como o GIF do observado. Os
    # quadros não passam pelos caches dos mapas da tela: 72 quadros tirariam de lá os que estão na tela
    mapa = previsao.MAPAS_DA_HORA[nome_do_mapa]
    base, grade_risco = base_cartografica(previsao.UF), grade_do_ponto(previsao.UF)
    escala = None
    if not mapa.risco:
        niveis = previsao.niveis(mapa, horas=1.0)
        if niveis is None:
            todas = _horaria.loc[_horaria["hora_prevista_utc"].isin(horas), mapa.coluna].dropna()
            niveis = np.linspace(todas.min(), todas.max(), 21) if len(todas) and todas.max() > todas.min() else None
        escala = None if niveis is None else tuple(float(nivel) for nivel in niveis)
    barra = st.progress(0.0, text=f"Desenhando o GIF de {mapa.nome.lower()}")
    quadros = []
    for indice, hora in enumerate(horas, start=1):
        carimbo = animacao.carimbo(hora.tz_convert(config.FUSO_MS), por_dia=False)
        pontos = previsao.nas_estacoes_na_hora(_horaria_estacoes, _estacoes, mapa, hora)
        png = None
        if mapa.risco:
            campos = previsao.risco_da_hora(_horaria, _pontos, hora, grade_risco.lon, grade_risco.lat)
            if campos is not None:
                png = png_do_risco_previsto(mapa.nome, rotulos, risco_fogo.contar_condicoes(*campos), pontos, DPI_GIF)
        else:
            grade = previsao.superficie(previsao.valores_da_hora(_horaria, mapa.coluna, hora), _pontos,
                                        base.lon_grade, base.lat_grade)
            if grade is not None:
                png = png_previsto(mapa.nome, mapa.paleta, mapa.unidade, mapa.decimais, mapa.setas, rotulos, escala,
                                   grade, pontos, dpi=DPI_GIF)
        if png is not None:
            quadros.append((png, carimbo))
        barra.progress(indice / len(horas),
                       text=f"Desenhando o GIF de {mapa.nome.lower()} — quadro {indice} de {len(horas)}")
    barra.empty()
    return animacao.montar(quadros) if quadros else None


def painel_do_gif_previsto(menu: DeltaGenerator, prevista: Prevista, mapa: previsao.MapaPrevisto, horas: list,
                           rotulos: bool, estacoes: pd.DataFrame) -> None:
    # Como no observado: o "Gerar GIF" do menu desenha os quadros ali mesmo, com a barra de progresso, e
    # vira "Baixar GIF"; a animação aparece embaixo do mapa
    momentos = animacao.passos(horas)
    salto = animacao.intervalo(horas, momentos)
    passo = f"{salto} hora{'s' if salto > 1 else ''}"
    chave = f"gif_previsto_{mapa.nome}"
    with menu:
        if not st.session_state.get(chave):
            st.button("Gerar GIF", key=f"botao_{chave}", help=f"{len(momentos)} quadros, um a cada {passo}.",
                      on_click=lambda: st.session_state.update({chave: True}), **estilo_do_menu(ICONE_GIF))
            return
        gif = gif_previsto(prevista.modelo, prevista.rodada, mapa.nome, tuple(momentos), rotulos,
                           _horaria=prevista.horaria, _horaria_estacoes=prevista.horaria_estacoes,
                           _pontos=prevista.pontos_grade, _estacoes=estacoes)
        if gif is None:
            st.warning("Não houve dado suficiente para desenhar a sequência.")
            return
        primeira, ultima = (momento.tz_convert(config.FUSO_MS) for momento in (momentos[0], momentos[-1]))
        nome = mapa.titulo.replace(" — ", " ").replace(" ", "_").replace("/", "")
        st.download_button("Baixar GIF", gif, mime="image/gif", key=f"baixar_{chave}", on_click="ignore",
                           file_name=f"Animacao_{nome}_{openmeteo.NOMES[prevista.modelo]}_"
                                     f"{primeira:%Y%m%d_%H}h_a_{ultima:%Y%m%d_%H}h.gif",
                           **estilo_do_menu(ICONE_GIF))
    st.image(gif, width="stretch")
    st.caption(f"{len(momentos)} quadros, um a cada {passo}"
               + ("" if mapa.risco else ", com a escala de cores travada para a sequência inteira")
               + f". {len(gif) / 1e6:.1f} MB.")


# ----- os gráficos de uma estação, embaixo dos mapas -------------------------------------------
def escolha_da_estacao(estacoes: pd.DataFrame, estacao_tela, modelos_tela=None) -> tuple[str, list[str]]:
    # A estação (e os modelos) dos gráficos, iguais nas quatro páginas. A estação já vem escolhida: a
    # busca é das estações todas de uma vez, e escolher uma ou outra não muda o custo
    nomes = estacoes["Estação"].tolist()
    codigos = estacoes["CD_ESTACAO"].astype(str).tolist()
    if st.session_state.get("previsao_estacao") not in nomes:
        st.session_state["previsao_estacao"] = (nomes[codigos.index(previsao.ESTACAO_INICIAL)]
                                                if previsao.ESTACAO_INICIAL in codigos else nomes[0])
    nome = estacao_tela.selectbox("Estação", nomes, key="previsao_estacao",
                                  help="A previsão é a do ponto da estação: é o que permite comparar, depois, o "
                                       "previsto com o que ela mediu.")
    if modelos_tela is None:
        return nome, []
    st.session_state.setdefault("previsao_modelos", list(config.MODELOS_PREVISAO))
    modelos = modelos_tela.multiselect("Modelos", list(config.MODELOS_PREVISAO), format_func=openmeteo.NOMES.get,
                                       key="previsao_modelos",
                                       help="Cada modelo ganha a sua linha (ou barra), lado a lado. O ECMWF e o GFS vão "
                                            "até o dia 14; o ICON, até o dia 7.")
    return nome, modelos


def previsao_da_estacao(estacoes: pd.DataFrame, nome: str, modelos: list[str],
                        metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> tuple[str, pd.DataFrame] | None:
    if not modelos:
        st.info("Escolha ao menos um modelo acima.")
        return None
    tabelas, avisos = previsao_dos_pontos("estações", openmeteo.pontos_das_estacoes(estacoes), tuple(modelos))
    for texto in avisos:
        st.warning(texto)
    if not tabelas:
        return None
    codigo = str(estacoes.set_index("Estação").loc[nome, "CD_ESTACAO"])
    horaria = pd.concat([tabela[tabela["ponto"] == codigo] for tabela in tabelas], ignore_index=True)
    rodadas = " · ".join(f"{openmeteo.NOMES[modelo]} {rodada:%d/%m %H} UTC" for modelo, rodada
                         in horaria.groupby("modelo")["rodada_utc"].first().items())
    dia = (f"No método {metodo.nome}, o dia vai de {metodo.regra}" if metodo.em_utc
           else "O dia vai da 01:00 à 00:00 do dia seguinte, como no observado")
    st.caption(f"**Rodadas:** {rodadas}. Cada modelo é buscado de novo quando sai uma rodada dele, de 6 em 6 "
               f"horas. {dia}; no modo por dia entram só os dias inteiros. {CREDITO_DA_PREVISAO}")
    return codigo, horaria


def modo_dos_graficos() -> str:
    # Por dia de saída: catorze dias hora a hora são 336 pontos por linha
    st.session_state.setdefault("previsao_modo", "Por dia")
    return MODOS_GRAFICO[st.radio("Agregação", list(MODOS_GRAFICO), horizontal=True, key="previsao_modo")]


def grafico_da_grandeza_prevista(horaria: pd.DataFrame, grandeza: str, modo: str, desde: pd.Timestamp, nome: str,
                                 com_titulo: bool = True, relogio=None) -> None:
    # `relogio`: os dias do método da chuva, por dia (ver app/chuva.py)
    dados_grandeza = previsao.GRANDEZAS[grandeza]
    longo = previsao.series(horaria, grandeza, modo, desde, relogio=relogio)
    if longo.empty:
        st.warning(f"{grandeza}: nenhum modelo trouxe essa variável para {nome}.")
        return
    if com_titulo:
        st.subheader(grandeza)
    if grandeza == "Chuva" and modo == variaveis.DIA:
        grafico = barras_da_chuva_prevista(longo)
    else:
        grafico = desenhar(longo.rename(columns={"Modelo": "Estação"}), f"{grandeza} ({dados_grandeza.unidade})",
                           dados_grandeza.zero_na_base, modo, dados_grandeza.decimais, cores=previsao.CORES)
    st.altair_chart(grafico, width="stretch")
    regras = " · ".join(f"**{serie.nome}**: {serie.regra}" for serie in dados_grandeza.series[modo])
    if dados_grandeza.circular:
        regras += (". A direção ligada por linha engana: entre 350° e 10° o vento mal mudou, mas o traço desce o "
                   "gráfico inteiro.")
    if grandeza == "Chuva":
        totais = previsao.chuva_total(horaria, desde)
        regras += ". **Total previsto:** " + " · ".join(
            f"{linha.Modelo} {linha.chuva:.1f} mm até {linha.ate:%d/%m}" for linha in totais.itertuples())
    st.caption(regras)


def series_previstas(estacoes: pd.DataFrame) -> None:
    # Os gráficos da antiga página Estações, menos a chuva e o risco, que estão nas páginas deles. Desde
    # 18/12/2026 no painel ao lado do mapa, com as escolhas uma embaixo da outra
    st.subheader("Séries das estações")
    nome, modelos = escolha_da_estacao(estacoes, st, st)
    opcoes = [grandeza for grandeza in previsao.GRANDEZAS if grandeza != "Chuva"]
    # Uma grandeza que deixou de ser opção (a chuva, que até a v0.4.4 estava aqui) seria recusada pelo widget
    st.session_state["previsao_grandezas"] = [grandeza for grandeza in st.session_state.get("previsao_grandezas",
                                                                                             ["Temperatura"])
                                              if grandeza in opcoes]
    escolhidas = st.multiselect("Grandezas", opcoes, key="previsao_grandezas",
                                help="Cada grandeza ganha o seu gráfico, com os modelos lado a lado. A chuva e o "
                                     "risco de fogo estão nas páginas deles.")
    modo = modo_dos_graficos()
    dados = previsao_da_estacao(estacoes, nome, modelos)
    if dados is None:
        return
    codigo, horaria = dados
    if not escolhidas:
        st.info("Escolha ao menos uma grandeza acima.")
    desde = pd.Timestamp.now(tz=config.FUSO_MS).floor("h")
    # Na ordem do catálogo, e não na da escolha: a direção fica logo depois do vento
    for grandeza in [grandeza for grandeza in previsao.GRANDEZAS if grandeza in escolhidas]:
        grafico_da_grandeza_prevista(horaria, grandeza, modo, desde, nome)
    with st.expander("Ver e baixar a previsão diária desta estação"):
        visivel = previsao.planilha(horaria)
        st.caption("Um dia por linha e modelo, pela regra do observado. `horas` diz quantas horas o dia tem na "
                   "previsão: menos de 24 no primeiro, no último e no fim do ICON.")
        st.dataframe(coleta.arredondado(visivel), width="stretch", height=300, hide_index=True)
        st.download_button("Baixar CSV", coleta.csv(visivel),
                           file_name=f"previsao_{codigo}_{desde:%Y%m%d_%H}h.csv", mime="text/csv")


def chuva_prevista_na_estacao(estacoes: pd.DataFrame, metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
    # Desde 18/12/2026 no painel ao lado do mapa, com as escolhas uma embaixo da outra
    st.subheader("Chuva prevista na estação")
    nome, modelos = escolha_da_estacao(estacoes, st, st)
    modo = modo_dos_graficos()
    por_dia = modo == variaveis.DIA
    dados = previsao_da_estacao(estacoes, nome, modelos, metodo if por_dia else chuva_calc.LOCAL)
    if dados is None:
        return
    grafico_da_grandeza_prevista(dados[1], "Chuva", modo, pd.Timestamp.now(tz=config.FUSO_MS).floor("h"), nome,
                                 com_titulo=False, relogio=metodo.relogio(config.FUSO_MS) if por_dia else None)


def risco_previsto_na_estacao(estacoes: pd.DataFrame) -> None:
    # Desde 18/12/2026 no painel ao lado do mapa, com as escolhas uma embaixo da outra
    st.subheader("Risco previsto na estação")
    nome, modelos = escolha_da_estacao(estacoes, st, st)
    dados = previsao_da_estacao(estacoes, nome, modelos)
    if dados is None:
        return
    hoje = pd.Timestamp.now(tz=config.FUSO_MS).date()
    dias = previsao.diario_com_risco(dados[1])
    dias = dias[(dias["horas"] == 24) & (dias["dia_previsto"] >= hoje)].dropna(subset=["risco_max"])
    if dias.empty:
        st.warning(f"Nenhum modelo trouxe as três variáveis da regra para {nome}.")
        return
    st.altair_chart(calendario_do_risco_previsto(dias), width="stretch")
    # A conta da regra e a diferença para o medido estão no "Sobre", logo abaixo
    st.caption("O pior nível de cada dia pela regra 30-30-30, aplicada a cada hora prevista, como no produto. No "
               "balão, as horas em risco alto.")


# ----- MAPAS -----------------------------------------------------------------------------------
def pagina_mapas_previstos() -> None:
    # Desde 18/12/2026, com o mapa à esquerda e o painel à direita (mapa_e_painel), como as páginas do
    # observado: à esquerda, os controles, o dia ou a hora e o mapa; no painel, o cartão no lugar do
    # título, a previsão nas estações, a legenda e o "Baixar" do mapa, os três modelos no ponto clicado
    # e as séries das estações. O modelo continua na barra lateral, junto do mapa de fundo e do imóvel
    lado, painel = mapa_e_painel("mapas_previstos")
    with lado:
        corpo_dos_mapas_previstos(lado, painel)


def corpo_dos_mapas_previstos(lado: DeltaGenerator, painel: DeltaGenerator) -> None:
    filtros = filtros_do_mapa(lado, "mapas_previstos")
    cartao, aviso, numeros, info, embaixo = (painel.empty(), *(painel.container() for _ in range(4)))
    cartao.html(cartao_do_painel("Previsão · modelos", "Mapas da previsão", "Uma variável por vez", False))
    sem_token()
    modelo, estacoes, imovel = barra_da_previsao(aviso)
    st.html(ESTILO_BALAO)   # só estilo: o Streamlit não reserva espaço para ele
    rotulo_modo = filtros.segmented_control("Agregação", list(MODOS_PREVISTOS), default=POR_DIA,
                                            key="modo_previsto", width="content") or POR_DIA
    modo = MODOS_PREVISTOS[rotulo_modo]
    catalogo = previsao.MAPAS if modo == variaveis.DIA else previsao.MAPAS_DA_HORA
    # A chuva e o risco de fogo têm página própria
    nomes = [nome for nome, mapa in catalogo.items() if mapa.grandeza not in ("Chuva", "Risco")]
    nome = filtros.selectbox("Variável", nomes, index=nomes.index(PADRAO_PREVISTO[rotulo_modo]),
                             key=f"variavel_prevista_{modo}", width=280,
                             help="Uma por vez. A chuva e o risco de fogo estão nas páginas deles.")
    vista = filtros.segmented_control("Mapa", VISTAS_DO_MAPA, default=VISTAS_DO_MAPA[0], key="vista_prevista",
                                      width="content") or VISTAS_DO_MAPA[0]
    prevista = previsao_do_modelo(modelo, estacoes, aviso)
    mapa_previsto_escolhido(f"mapas_{modo}", prevista, catalogo[nome], modo, vista, estacoes, imovel,
                            ao_lado=PainelDaPrevisao("mapas_previstos", filtros, cartao, numeros, info))
    with embaixo:
        st.divider()
        series_previstas(estacoes)


# ----- CHUVA -----------------------------------------------------------------------------------
def pagina_chuva_prevista() -> None:
    # Desde 18/12/2026, com o mapa à esquerda e o painel à direita (mapa_e_painel), como a Mapas da
    # previsão: à esquerda, os controles, o dia ou a hora e o mapa; no painel, o cartão no lugar do
    # título, a maior chuva prevista nas estações e quantas passam de 1 mm, a legenda e o "Baixar" do
    # mapa, os três modelos no ponto clicado e o gráfico da estação
    lado, painel = mapa_e_painel("chuva_prevista")
    with lado:
        corpo_da_chuva_prevista(lado, painel)


def corpo_da_chuva_prevista(lado: DeltaGenerator, painel: DeltaGenerator) -> None:
    filtros = filtros_do_mapa(lado, "chuva_prevista")
    cartao, aviso, numeros, info, embaixo = (painel.empty(), *(painel.container() for _ in range(4)))
    cartao.html(cartao_do_painel("Previsão · modelos", "Chuva prevista", "ECMWF, GFS e ICON", False))
    sem_token()
    modelo, estacoes, imovel = barra_da_previsao(aviso)
    st.html(ESTILO_BALAO)   # só estilo: o Streamlit não reserva espaço para ele
    rotulo_modo = filtros.segmented_control(
        "Agregação", MODOS_DA_CHUVA, default=MODOS_DA_CHUVA[0], key="modo_chuva_prevista", width="content",
        help="Acumulado soma a chuva de hoje até o dia escolhido; por dia, a de cada dia; hora a hora, a de cada "
             "hora.") or MODOS_DA_CHUVA[0]
    nome_do_metodo = filtros.segmented_control(
        "Método", chuva_calc.METODOS_DO_DIA, default=chuva_calc.LOCAL.nome, key="metodo_chuva_prevista",
        width="content", format_func=lambda nome: previsao.UF if nome == chuva_calc.LOCAL.nome else nome,
        disabled=rotulo_modo == "Hora a hora",
        help=f"Onde o dia vira. **{previsao.UF}**: de 00:00 a 24:00 no horário do estado. **INMET**: de 12 a 12 UTC, "
             "com a data do fim. **OMM**: de 00 a 24 UTC. Hoje é o dia do método que está correndo. Na hora a hora, "
             "não muda nada.")
    metodo = (chuva_calc.METODOS.get(nome_do_metodo or "", chuva_calc.LOCAL) if rotulo_modo != "Hora a hora"
              else chuva_calc.LOCAL)
    vista = filtros.segmented_control("Mapa", VISTAS_DO_MAPA, default=VISTAS_DO_MAPA[0], key="vista_chuva_prevista",
                                      width="content") or VISTAS_DO_MAPA[0]
    modo = variaveis.HORA if rotulo_modo == "Hora a hora" else variaveis.DIA
    catalogo = previsao.MAPAS_DA_HORA if modo == variaveis.HORA else previsao.MAPAS
    prevista = previsao_do_modelo(modelo, estacoes, aviso)
    # O acumulado e o por dia andam no mesmo dia: trocar de um para o outro não muda o dia escolhido
    mapa_previsto_escolhido(f"chuva_{modo}", prevista, catalogo[CHUVA_PREVISTA[rotulo_modo]], modo, vista, estacoes,
                            imovel, PainelDaPrevisao("chuva_prevista", filtros, cartao, numeros, info), metodo)
    with embaixo:
        st.divider()
        chuva_prevista_na_estacao(estacoes, metodo)


# ----- RISCO DE FOGO ---------------------------------------------------------------------------
SOBRE_O_RISCO_PREVISTO = (
    f"Conta quantas das três condições valem **em cada hora prevista**: temperatura ≥ "
    f"{config.LIMIAR_TEMP_MAX:g} °C, umidade ≤ {config.LIMIAR_UMIDADE_MIN:g} % e rajada ≥ "
    f"{config.LIMIAR_RAJADA:g} km/h, como no observado. O modelo dá o valor da hora cheia, e a estação "
    "mede a máxima e a mínima dentro da hora: o risco previsto tende a sair um pouco abaixo do medido.")


def pagina_risco_previsto() -> None:
    # Desde 18/12/2026, com o mapa à esquerda e o painel à direita (mapa_e_painel), como a Chuva da
    # previsão: à esquerda, os controles, o dia ou a hora e o mapa; no painel, o cartão no lugar do
    # título, as estações em cada nível (ou, nas horas em risco alto, a que tem mais e quantas passam
    # de uma hora), a legenda e o "Baixar" do mapa, os três modelos no ponto clicado, o calendário da
    # estação e a regra, em "Sobre o risco de fogo previsto"
    lado, painel = mapa_e_painel("risco_previsto")
    with lado:
        corpo_do_risco_previsto(lado, painel)


def corpo_do_risco_previsto(lado: DeltaGenerator, painel: DeltaGenerator) -> None:
    filtros = filtros_do_mapa(lado, "risco_previsto")
    cartao, aviso, numeros, info, embaixo = (painel.empty(), *(painel.container() for _ in range(4)))
    cartao.html(cartao_do_painel("Previsão · modelos", "Risco de fogo previsto", "Regra 30-30-30, hora a hora",
                                 False))
    with painel.expander("Sobre o risco de fogo previsto", icon=":material/info:",
                         key="expansor_sobre_o_risco_previsto"):
        st.caption(SOBRE_O_RISCO_PREVISTO)
    sem_token()
    modelo, estacoes, imovel = barra_da_previsao(aviso)
    st.html(ESTILO_BALAO)   # só estilo: o Streamlit não reserva espaço para ele
    rotulo_modo = filtros.segmented_control("Agregação", list(MODOS_PREVISTOS), default=POR_DIA,
                                            key="modo_risco_previsto", width="content") or POR_DIA
    modo = MODOS_PREVISTOS[rotulo_modo]
    if modo == variaveis.DIA:
        do_dia = filtros.segmented_control(
            "Mapa do dia", MAPAS_DO_PERIODO_NO_RISCO, default=MAPAS_DO_PERIODO_NO_RISCO[0],
            key="mapa_do_dia_risco_previsto", width="content",
            help="O pior nível que cada lugar alcança no dia, ou em quantas horas dele as três condições valem "
                 "juntas.") or MAPAS_DO_PERIODO_NO_RISCO[0]
        mapa = previsao.MAPAS[RISCO_DO_DIA[do_dia]]
    else:
        mapa = previsao.MAPAS_DA_HORA["Risco de fogo"]
    vista = filtros.segmented_control("Mapa", VISTAS_DO_MAPA, default=VISTAS_DO_MAPA[0], key="vista_risco_previsto",
                                      width="content") or VISTAS_DO_MAPA[0]
    prevista = previsao_do_modelo(modelo, estacoes, aviso)
    mapa_previsto_escolhido(f"risco_{modo}", prevista, mapa, modo, vista, estacoes, imovel,
                            ao_lado=PainelDaPrevisao("risco_previsto", filtros, cartao, numeros, info))
    with embaixo:
        st.divider()
        risco_previsto_na_estacao(estacoes)


# ----- SEMANAS ---------------------------------------------------------------------------------
def semana_prevista(semanas: list, onde) -> date:
    if st.session_state.get("semanas_semana") not in semanas:
        st.session_state["semanas_semana"] = semanas[0]
    return onde.select_slider("Semana", options=semanas, format_func=previsao.nome_da_semana, key="semanas_semana")


def pagina_semanas() -> None:
    st.title("Previsão por semana (EC46)")
    aviso = st.container()
    sem_token()
    _, estacoes, imovel = barra_da_previsao(aviso, com_modelo=False)
    st.markdown(ESTILO_BALAO, unsafe_allow_html=True)
    variavel, vista_tela = st.columns([2, 1])
    nomes = list(previsao.MAPAS_SEMANAIS)
    mapa = previsao.MAPAS_SEMANAIS[variavel.selectbox(
        "Anomalia", nomes, index=nomes.index(PADRAO_PREVISTO[SEMANAS]), key="variavel_semanal",
        help="Uma por vez: quanto a semana deve ficar acima ou abaixo do normal.")]
    vista = vista_tela.segmented_control("Mapa", VISTAS_DO_MAPA, default=VISTAS_DO_MAPA[0],
                                         key="vista_semanal") or VISTAS_DO_MAPA[0]
    semanal = previsao_semanal(estacoes, aviso)
    semanas = previsao.semanas_inteiras(semanal.grade, semanal.rodada)
    if not semanas:
        st.warning("O EC46 não trouxe nenhuma semana inteira nesta rodada.")
        return
    navegavel = vista == VISTAS_DO_MAPA[0]
    # Todas as semanas lado a lado, só no boletim: comparar as semanas é o sentido do EC46
    todas = False
    if navegavel:
        semana = semana_prevista(semanas, st)
    else:
        ver_tela, semana_tela = st.columns([1.5, 2.5])
        todas = (ver_tela.segmented_control("Ver", VER_AS_SEMANAS, default=VER_AS_SEMANAS[0], key="semanas_ver",
                                            help="Todas as semanas mostra a anomalia escolhida, uma semana em cada "
                                                 "mapa: é como se vê a tendência mudar.")
                 == VER_AS_SEMANAS[1])
        semana = None if todas else semana_prevista(semanas, semana_tela)
    escritos, _, _ = caixas_do_mapa(False, False, "A anomalia do EC46 no ponto de cada estação.")
    st.info("**Os números destes mapas são desvios do normal, e não temperaturas ou chuvas.** −2,0 °C quer dizer uma "
            "semana 2 °C mais fria que o normal daquela época; +30 mm, 30 mm a mais de chuva que o normal da semana.")
    st.caption(f"**EC46**, a previsão estendida do ECMWF, na média dos membros; rodada de {semanal.rodada:%d/%m %H} "
               "UTC (sai uma por dia). **Anomalia** é a previsão da semana menos a normal do próprio modelo para a "
               "mesma época, tirada das reprevisões do ECMWF dos últimos anos: branco é o normal; azul, mais frio, e "
               "vermelho, mais quente; marrom, menos chuva, e verde, mais. Dá a tendência da semana, e não o tempo de "
               "um dia. A semana vai de segunda a domingo. Previsão: [Open-Meteo.com](https://open-meteo.com/), com "
               "dados do ECMWF ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).")
    if navegavel:
        aviso_da_grade(pontos_da_origem(semanal.origem, semanal.pontos_grade))
        semanas_interativas(semanal, mapa, semana, escritos, estacoes, imovel)
    else:
        paineis = ([(mapa, uma, f"{mapa.nome}, {previsao.nome_da_semana(uma)}") for uma in semanas] if todas
                   else [(mapa, semana, mapa.nome)])
        # Um mapa só vai no meio da tela, como nas outras páginas; todas as semanas, em linhas
        por_linha = min(len(paineis), MAPAS_POR_LINHA)
        with st.spinner("Desenhando os mapas..."):
            for primeiro in range(0, len(paineis), por_linha):
                colunas = st.columns(por_linha) if todas else [st.columns([1, 3, 1])[1]]
                for coluna_tela, (um_mapa, uma_semana, titulo) in zip(colunas, paineis[primeiro:primeiro + por_linha]):
                    with coluna_tela:
                        painel_do_mapa_semanal(um_mapa, semanal.rodada, uma_semana, escritos, semanal.grade,
                                               semanal.pontos_grade, semanal.estacoes, estacoes, titulo)
        espacamento = f"{previsao.espacamento(semanal.pontos_grade):g}".replace(".", ",")
        st.caption(f"A superfície é a do EC46 nos {len(semanal.pontos_grade)} pontos da grade de {espacamento}°, "
                   "levada à resolução do mapa por interpolação bilinear, como nos mapas dos dias. Os números sobre as "
                   "estações são a anomalia no ponto de cada uma, e são eles que entram no ranking do PNG do boletim.")
    st.divider()
    semana_na_estacao(estacoes, semanal)


def semana_na_estacao(estacoes: pd.DataFrame, semanal: Semanal) -> None:
    st.header("A semana contra o normal, na estação")
    estacao_tela, _ = st.columns([3, 2])
    nome, _ = escolha_da_estacao(estacoes, estacao_tela)
    codigo = str(estacoes.set_index("Estação").loc[nome, "CD_ESTACAO"])
    for coluna_tela, grandeza in zip(st.columns(2), previsao.SERIES_SEMANAIS):
        with coluna_tela:
            tabela = previsao.semana_contra_o_normal(semanal.estacoes, codigo, grandeza, semanal.rodada)
            if tabela.empty:
                st.info(f"O EC46 não trouxe {grandeza.lower()} para {nome}.")
            else:
                st.altair_chart(semana_contra_o_normal(tabela, grandeza), width="stretch")
    st.caption("A linha cinza tracejada é a **normal da época**: a do próprio modelo, tirada das reprevisões do ECMWF "
               "dos últimos anos para as mesmas semanas. A azul é a **previsão do EC46** para cada semana (na chuva, o "
               "total da semana). A barra entre as duas é a **anomalia**, o número dos mapas acima: o quanto a semana "
               "deve ficar acima ou abaixo do normal.")


@st.cache_data(ttl=3600, show_spinner=False)
def tabela_das_estacoes(uf: str) -> pd.DataFrame:
    # As estações do estado, numeradas, com o município, a altitude e desde quando operam. Lendo do
    # banco, os pluviômetros do CEMADEN em operação vêm depois, como nos mapas de chuva: o parado não
    # aparece em mapa nenhum
    municipios = base_cartografica(uf).municipios
    inmet = referencia.tabela_de_referencia(carregar_estacoes(uf), municipios)
    cadastro = estacoes_do_cemaden(uf)
    operantes = cadastro[cadastro["CD_SITUACAO"] == "Operante"]
    return referencia.com_o_cemaden(inmet, referencia.tabela_de_referencia(operantes, municipios, rede="CEMADEN"))


def mapa_das_estacoes(tabela: pd.DataFrame, destacadas: pd.Series, uf: str) -> pdk.Deck:
    # O mapa navegável com cada estação e o nome dela ao lado; as que a busca achou, em vermelho, e
    # os pluviômetros do CEMADEN em laranja, como nos Mapas interativos
    estado, municipios = contornos_interativos(uf)
    cores = {"INMET": [31, 78, 121, 225], "CEMADEN": [*interativo.COR_DO_CEMADEN, 235]}
    pontos = pd.DataFrame({
        "nome": tabela["Estação"], "rede": tabela["Rede"], "municipio": tabela["Município"].fillna("—"),
        "codigo": tabela["Código"],
        "altitude": tabela["Altitude (m)"].map(lambda metros: "—" if pd.isna(metros) else f"{metros} m"),
        "desde": tabela["Em operação desde"].fillna("—"),
        "Longitude": tabela["Longitude"], "Latitude": tabela["Latitude"],
        "cor": [[200, 30, 30, 235] if destacada else cores.get(rede, cores["INMET"])
                for destacada, rede in zip(destacadas, tabela["Rede"])],
    })
    nomes = camadas.rotulos(pontos, "nome", ["Longitude", "Latitude"], [11, 0], get_text_anchor="start",
                            get_alignment_baseline="center")
    pilha = [
        pdk.Layer("GeoJsonLayer", data=municipios, stroked=True, filled=False, get_line_color=[110, 110, 110, 140],
                  line_width_min_pixels=0.5),
        pdk.Layer("GeoJsonLayer", data=estado, stroked=True, filled=False, get_line_color=[40, 40, 40],
                  line_width_min_pixels=1.5),
        # O ponto fica do mesmo tamanho na tela em qualquer zoom (pedido da equipe, 24/11/2026): em metros,
        # sem teto, ele crescia ao aproximar e cobria os vizinhos, como os pluviômetros de Bonito. O nome
        # começa logo depois dele
        pdk.Layer("ScatterplotLayer", data=pontos, get_position=["Longitude", "Latitude"], get_fill_color="cor",
                  get_line_color=[255, 255, 255], stroked=True, line_width_min_pixels=1, get_radius=2500,
                  radius_min_pixels=5, radius_max_pixels=6, pickable=True),
        nomes,
    ]
    # O mapa ocupa três quintos da largura: com o zoom do mapa largo, o leste do estado ficaria de fora
    visao = visao_inicial(config.recorte_de(uf))
    visao["zoom"] = round(visao["zoom"] - 0.7, 1)
    # O fundo claro da Carto, como era o do Mapa Navegação: os nomes escuros se leem nele em qualquer tema
    balao = ("<b>{nome}</b><br/>Rede: {rede}<br/>Município: {municipio}<br/>Código: {codigo}<br/>"
             "Altitude: {altitude}<br/>Em operação desde: {desde}")
    return camadas.Deck(layers=pilha, map_style=pdk.map_styles.LIGHT, initial_view_state=pdk.ViewState(**visao),
                        tooltip=interativo.balao(balao))


def localizacao_das_estacoes(uf: str, filtros: DeltaGenerator, cartao, lugar_dos_numeros: DeltaGenerator,
                             info: DeltaGenerator) -> None:
    # Onde fica cada estação do INMET, e cada pluviômetro do CEMADEN (lendo do banco): o mapa, a lista
    # com busca e o PNG de referência. Os mapas das variáveis mostram números em pontos; para o
    # meteorologista é óbvio de quem é cada ponto, para o público não (pedido de uma colega da equipe,
    # 22/10/2026). Era uma página própria até a v0.4.4; desde a v0.4.5 é uma das variáveis da página
    # Mapas, só navegável. Só as em operação, que são as dos mapas. Desde 18/12/2026 a busca vai na
    # linha dos filtros, o mapa na altura que sobra e a lista no painel ao lado (info)
    aviso = st.container()
    try:
        tabela = tabela_das_estacoes(uf)
    except fonte.ErroFonte:
        sem_lista_de_estacoes(aviso, uf)
    do_cemaden = int((tabela["Rede"] == "CEMADEN").sum())
    do_inmet = len(tabela) - do_cemaden
    hoje = date.today()
    cartao.html(cartao_do_painel(f"Estações · {uf}", LOCALIZACAO, f"Em operação em {hoje:%d/%m/%Y}", False,
                                 "Os pontos dos mapas do painel"))
    lugar_dos_numeros.html(numeros_do_painel(
        [("INMET", inteiro_br(do_inmet), "estações automáticas")]
        + ([("CEMADEN", inteiro_br(do_cemaden), "pluviômetros")] if do_cemaden else []), "Em operação",
        colunas=2 if do_cemaden else 1))
    info.caption(f"As {do_inmet} estações automáticas do INMET em operação em {uf}"
               + (f", em azul, e os {do_cemaden} pluviômetros do CEMADEN em operação, em laranja" if do_cemaden else "")
               + ". São os pontos dos mapas do painel: o número que cada mapa mostra num ponto é o que aquela "
                 "estação mediu."
               + (" Os pluviômetros só medem chuva, e só entram nos mapas de chuva. "
                  f"Dados: {mapas.CREDITO_COM_CEMADEN}." if do_cemaden else ""))

    busca = filtros.text_input("Procurar", key="busca_estacoes", width=210, placeholder="estação, município, código",
                               help="O nome da estação, o município, o código ou a rede (ex.: Dourados, A702, "
                                    "CEMADEN). As achadas ficam em vermelho no mapa, e só elas na lista.")
    achadas = referencia.procurar(tabela, busca)
    procurando = bool(busca.strip())
    if procurando and not achadas.any():
        st.info(f"Nenhuma estação com \"{busca.strip()}\" no nome, no município ou no código.")

    with st.container(key="caixa_do_mapa_mapas"):
        st.pydeck_chart(mapa_das_estacoes(tabela, achadas & procurando, uf), height="stretch")
    info.caption("Passe o mouse numa estação para ver o município, o código e a altitude; aproxime o mapa para os "
                 "nomes deixarem de se cobrir. As que a busca achou ficam em vermelho. O mapa base vem do Carto, "
                 "fora da SEMADESC.")
    colunas = ["Nº", "Estação", "Rede", "Município", "Código", "Altitude (m)", "Em operação desde"]
    info.dataframe(tabela[achadas][colunas], hide_index=True, height=420,
                   column_config={"Estação": st.column_config.TextColumn(pinned=True)})

    # O PNG só é desenhado no clique, numa thread à parte: chega com a tabela e a base prontas
    base = base_cartografica(uf)
    if do_cemaden:
        titulo = f"Estações meteorológicas do INMET e pluviômetros do CEMADEN em {uf}"
        subtitulo = f"{do_inmet} estações automáticas e {do_cemaden} pluviômetros em operação em {hoje:%d/%m/%Y}"
        arquivo, credito = f"Mapa_Estacoes_INMET_CEMADEN_{uf}_{hoje:%Y%m%d}.png", mapas.CREDITO_COM_CEMADEN
    else:
        titulo = f"Estações meteorológicas do INMET em {uf}"
        subtitulo = f"{len(tabela)} estações automáticas em operação em {hoje:%d/%m/%Y}"
        arquivo, credito = f"Mapa_Estacoes_INMET_{uf}_{hoje:%Y%m%d}.png", mapas.CREDITO
    with menu_de_baixar("referencia", info):
        st.download_button("Mapa de referência (PNG)",
                           lambda: boletim.png(mapas.mapa_de_referencia(tabela, titulo, subtitulo, base,
                                                                        credito=credito)),
                           mime="image/png", key="baixar_referencia", on_click="ignore",
                           file_name=arquivo,
                           help="As estações numeradas no mapa, com a lista dos nomes ao lado, no padrão do boletim "
                                "(título e logos), em 300 dpi: para boletins, relatórios e apresentações.",
                           **estilo_do_menu(ICONE_BOLETIM))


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
ATUALIZACAO_DOS_RAIOS = 60     # segundos
ATRASO_ACEITO_DOS_RAIOS = timedelta(minutes=10)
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


def inteiro_br(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


# cache_data, e não cache_resource: cada chamada recebe a sua cópia. O contains_xy prepara a
# geometria nela mesma, e duas sessões fazendo isso no mesmo objeto ao mesmo tempo derrubavam o
# Python dentro do GEOS (o painel caiu assim ao reiniciar, em 24/11/2026)
@st.cache_data(show_spinner=False, max_entries=ESTADOS_NA_MEMORIA)
def contorno_do_estado(uf: str):
    return base_cartografica(uf).uf.geometry.union_all()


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


# Um quadro da linha do tempo do Agora quase não muda depois que passa (um arquivo atrasado entra em
# até 5 min); o dos últimos minutos muda de chave a cada minuto. Tocando de 5 em 5 min, as 24 h são
# 288 quadros, cada um com uma consulta pequena
@st.cache_data(ttl=300, show_spinner=False, max_entries=64)
def carregar_raios_do_quadro(inicio: datetime, fim: datetime) -> pd.DataFrame:
    return fonte.raios_da_caixa(inicio, fim)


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


# =====================================================
# OS RIOS (ANA)
# =====================================================
# A cota e a vazão das fluviométricas telemétricas da ANA (app/rios.py), as de MS e as dos vizinhos a
# até 100 km da divisa (pedido de 02/12/2026): o mapa com a tendência de cada estação, a tabela da
# situação e os gráficos das escolhidas. Só do banco, como os raios. Desde 16/12/2026, com a linha do
# tempo do Mapa de camadas (as datas início e fim, o passo e o play) no lugar do "Agora" e do "No fim do
# período", e com a janela da variação, de 1 h a 7 dias, no lugar das 24 h fixas
# O mapa de camadas lê para trás o bastante para a estação com a última leitura de até 6 h atrás ainda
# ter a de 24 h antes dela: a leitura mais nova no banco tem horas (em 02/12/2026, às 15:10 de MS, era a
# das 12:00), e com 27 h para trás 14 estações ficavam sem a variação
AGORA_DOS_RIOS = rios.PARA_TRAS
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


# A estação aberta na ficha do mapa de camadas: só ela, nos dias do gráfico
@st.cache_data(ttl=600, show_spinner=False, max_entries=20)
def carregar_um_rio(codigo: str, inicio: datetime, fim: datetime) -> pd.DataFrame:
    try:
        cadastro = fluviometricas()
        return rios.juntar(fonte.rio_ana(cadastro[cadastro["CD_ESTACAO"] == codigo], inicio, fim))
    except fonte.ErroFonte:
        return pd.DataFrame(columns=rios.COLUNAS_DAS_LEITURAS)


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


def legenda_dos_rios(contagem: dict[str, int], titulo: str = "A cota em 24 h", sobre_o_mapa: bool = True,
                     janela: pd.Timedelta = rios.VARIACAO) -> str:
    itens = [("rgb({}, {}, {})".format(*rios.CORES[nome]), f"{rios.nome_da_tendencia(nome, janela)} ({quantas})")
             for nome, quantas in contagem.items() if quantas]
    return camadas.legenda(itens, titulo, sobre_o_mapa=sobre_o_mapa)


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


# =====================================================
# CICOE: O MAPA DE CAMADAS
# =====================================================
# Os produtos do painel empilhados como camadas de um SIG (app/camadas.py), num grupo do menu só do
# CICOE, que pediu o mapa (pedido de 26/11/2026). Só MS: os raios e os relatos do CICOE são do estado.
# A janela de tempo vale para a chuva, a densidade de raios e os relatos; os raios recentes contam
# para trás a partir de agora. Com a data e hora escolhidas (pedido de 30/11/2026, para pesquisar um
# evento), tudo conta para trás a partir delas, e não de agora. As janelas são as de horas da página Chuva e os últimos 30 dias (pedido
# de 26/11/2026), que a conta trata como 720 h para trás, e não como o mês do calendário, como o
# "Mensal" da Chuva. A chave é o que a tela mostra; o valor, o rótulo que app/chuva.py entende
JANELAS_DAS_CAMADAS = {**{rotulo: rotulo for rotulo in chuva_calc.rotulos() if rotulo.endswith(" h")},
                       "30 dias": f"{30 * 24} h"}
# As variáveis do observado que viram camada (pedido de 26/11/2026), com a regra "do período" da página
# Mapas aplicada à janela: a maior das máximas horárias, a menor das mínimas, a maior rajada
VARIAVEIS_DAS_CAMADAS = {"temperatura_maxima": "Temperatura máxima", "umidade_minima": "Umidade mínima",
                         "rajada_maxima": "Rajada máxima"}
# As estações de cada variável (pedido de 30/11/2026), com o valor escrito ao lado do ponto: cada uma
# num lado, para não se cobrirem com as da chuva (em cima) quando várias estão ligadas
ESTACOES_DAS_VARIAVEIS = {f"estacoes_{chave}": chave for chave in VARIAVEIS_DAS_CAMADAS}
LADO_DO_VALOR = {"temperatura_maxima": [0, 18], "umidade_minima": [-40, 0], "rajada_maxima": [40, 0]}
# A variação da cota em 24 h, embaixo da fluviométrica: em cima fica a chuva, e há fluviométrica a 1 km
# de estação (em Aquidauana, em Porto Murtinho)
LADO_DOS_RIOS = [0, 18]
# A ficha da estação de rio clicada (pedido de 07/12/2026): a cota e a vazão hora a hora nos 7 dias até o
# quadro mostrado, ou na janela de tempo, se ela for maior (os 30 dias). Gráficos baixos, que cabem na
# coluna estreita ao lado do mapa
DIAS_DA_FICHA_DO_RIO = 7
ALTURA_DO_GRAFICO_DA_FICHA = 200
# As camadas que precisam das leituras das estações na janela
DAS_LEITURAS = {"chuva", "estacoes_chuva", "risco_de_fogo", *VARIAVEIS_DAS_CAMADAS, *ESTACOES_DAS_VARIAVEIS}
GRANDEZAS_DAS_CAMADAS = ["Chuva", "Temperatura", "Umidade", "Vento", "Risco de Fogo"]
# As gavetas das retiradas, no fim do painel à direita (veja mapa_e_painel): ali elas não flutuam como
# nas outras páginas, porque cobririam o cartão do alto
LEGENDA_DAS_ESTACOES = [("rgb({}, {}, {})".format(*interativo.COR_DA_ESTACAO[:3]), "Estação do INMET"),
                        ("rgb({}, {}, {})".format(*interativo.COR_DO_CEMADEN), "Pluviômetro do CEMADEN"),
                        ("rgb({}, {}, {})".format(*interativo.COR_DA_ANA), "Telemétrica da ANA")]
# A linha do tempo com play, como as da página Raios (pedido de 04/12/2026): da data início à data fim
# escolhidas, ou os 30 dias até agora (camadas.linha_do_tempo_escolhida, quadros_da_linha_do_tempo).
# Cada quadro mostra a janela de tempo inteira terminando nele, e o passo é de quanto a linha anda. As
# leituras da linha inteira vêm de uma vez (chuva_das_camadas): um quadro novo só recorta, interpola e
# desenha
RITMOS_DAS_CAMADAS = {"Lento": 3.0, "Normal": 2.0, "Rápido": 1.5}
PLAY_DAS_CAMADAS = Play(
    tocando="camadas_tocando", quando="quando_camadas", mostrado="camadas_mostrado", passo="passo_camadas",
    ritmo="ritmo_camadas", botao="play_camadas",
    passos={f"{horas} h": horas * 60 for horas in camadas.PASSOS_DA_LINHA_DO_TEMPO},
    ritmos={f"{horas} h": RITMOS_DAS_CAMADAS for horas in camadas.PASSOS_DA_LINHA_DO_TEMPO}, padrao="24 h",
    ajuda_do_passo="De quanto a linha do tempo anda de um quadro para o outro. Cada quadro mostra a janela de tempo "
                   "inteira terminando nele: com a janela de 24 h e o passo de 6 h, as 24 h até as 00:00, até as "
                   "06:00, até as 12:00... O último quadro é o do fim da data fim ou, sem ela, o de agora.",
    pelo_fim=True)


def _em_utc(momento) -> datetime:
    return pd.Timestamp(momento).tz_convert(config.FUSO_UTC).to_pydatetime()


def carga_das_camadas(inicio_da_linha: pd.Timestamp, fim_da_linha: pd.Timestamp,
                      rotulo: str) -> tuple[datetime, datetime]:
    # O trecho das leituras que vem do banco de uma vez: a janela do primeiro quadro da linha do tempo
    # (que termina depois do início dela), com a folga de 3 h de chuva_das_camadas, até a hora cheia do
    # último. Os 30 dias custam o mesmo que só 24 h (~1,5 s, quase tudo para abrir o cache de cada
    # estação), e a chave muda de hora em hora
    comeco, _ = chuva_calc.janela(inicio_da_linha.floor("h"), rotulo)
    return _em_utc(comeco - timedelta(hours=3)), _em_utc(fim_da_linha.floor("h"))


def carga_dos_rios(inicio_da_linha: pd.Timestamp, fim_da_linha: pd.Timestamp) -> tuple[datetime, datetime]:
    # Os rios da linha do tempo inteira, de uma vez, como a chuva (carga_das_camadas): o que a situação
    # do primeiro quadro precisa para trás dele até a hora cheia depois do último. Uns 2,4 s para as
    # ~250 mil leituras dos 30 dias (07/12/2026); a chave muda de hora em hora
    return _em_utc(inicio_da_linha.floor("h") - AGORA_DOS_RIOS), _em_utc(fim_da_linha.ceil("h"))


def chuva_das_camadas(rotulo: str, hora: pd.Timestamp, carga: tuple[datetime, datetime]) -> dict | None:
    # A chuva da janela até a última hora com leitura do INMET (a da hora cheia de agora pode ainda
    # não ter chegado): as estações do estado, as vizinhas, os pluviômetros do CEMADEN e as
    # telemétricas da ANA (pedido de 04/12/2026, como na página Chuva: as do estado, com o CEMADEN, são
    # "as outras redes", e as dos vizinhos seguram a borda com as vizinhas do INMET), sem as que a
    # equipe retirou dos mapas de chuva e, nas janelas de 96 h e 30 dias, sem as que a regra da chuva
    # tira (`pela_regra`, com o motivo) e a equipe não devolveu na gaveta (`automaticas`). As leituras
    # vêm da `carga` (carga_das_camadas), com cache, e a janela é recortada dela
    uf = config.UF
    comeco, _ = chuva_calc.janela(hora, rotulo)
    desde, fim = _em_utc(comeco - timedelta(hours=3)), _em_utc(hora)
    estacoes, vizinhas = carregar_estacoes(uf), estacoes_vizinhas(uf, avisar=False)
    da_carga, _ = carregar_leituras(tuple(estacoes["CD_ESTACAO"]), tuple(estacoes["Estação"]), *carga, uf,
                                    "Consultando a chuva")
    leituras = coleta.no_trecho(da_carga, desde, fim)
    if leituras.empty or chuva_calc.COLUNA not in leituras or leituras[chuva_calc.COLUNA].isna().all():
        return None
    apoio_da_carga, _ = carregar_leituras(tuple(vizinhas["CD_ESTACAO"]), tuple(vizinhas["Estação"]), *carga, uf,
                                          "Consultando a chuva das estações vizinhas")
    apoio = coleta.no_trecho(apoio_da_carga, desde, fim)
    ana_do_estado, ana_vizinhas = (coleta.no_trecho(dados, desde, fim) for dados in carregar_chuva_ana(*carga, uf))
    das_redes = juntas(coleta.no_trecho(carregar_chuva_cemaden(*carga, uf), desde, fim), ana_do_estado)
    apoio_da_chuva = juntas(apoio, ana_vizinhas)
    ate = leituras.loc[leituras[chuva_calc.COLUNA].notna(), "dt_local"].max()
    comeco, _ = chuva_calc.janela(ate, rotulo)
    pela_regra = (chuva_calc.invalidas([pd.concat([leituras, apoio_da_chuva], ignore_index=True), das_redes], comeco,
                                       ate, coordenadas_dos_mapas(uf))
                  if chuva_calc.validada(rotulo) else {})
    automaticas = chuva_calc.sem_as_devolvidas(pela_regra, devolvidas_da_chuva())
    fora = retiradas_da_variavel("Chuva") | set(automaticas)
    do_inmet, do_apoio, valores_das_redes = (retiradas.retirar(chuva_calc.acumulado(dados, ate, rotulo), fora)
                                             for dados in (leituras, apoio_da_chuva, das_redes))
    # As leituras inteiras do INMET ficam para as outras camadas (as variáveis e o risco), na mesma
    # janela: a ANA só tem a chuva
    return {"do_inmet": do_inmet, "apoio": do_apoio, "redes": valores_das_redes, "comeco": comeco, "ate": ate,
            "horas": chuva_calc.horas_da_janela(ate, rotulo), "fora": fora, "automaticas": automaticas,
            "pela_regra": pela_regra, "leituras": leituras,
            "leituras_apoio": apoio, "estacoes": estacoes, "vizinhas": vizinhas}


# Os serviços de fora (app/servicos.py). Uma falha do servidor não fica no cache: as funções com
# cache deixam o erro passar, e quem as chama o trata, para a próxima execução tentar de novo
@st.cache_data(ttl=86400, show_spinner=False, max_entries=10)
def _nomes_dos_tipos(chave: str) -> dict[str, str]:
    servico = servicos.por_chave(chave)
    return arcgis.dominio(servico.url, servico.campo_do_tipo)


def nomes_dos_tipos(chave: str) -> dict[str, str]:
    try:
        return _nomes_dos_tipos(chave)
    except arcgis.ErroArcgis:
        return {}


# Dez minutos, como o CEMADEN: um relato novo aparece no mapa em até dez minutos
@st.cache_data(ttl=600, show_spinner=False, max_entries=10)
def _pontos_do_servico(chave: str) -> pd.DataFrame:
    servico = servicos.por_chave(chave)
    pontos = arcgis.pontos(servico.url, servico.campos, servico.proibidos, id_do_ponto=servico.id_do_ponto)
    return servicos.pontos_do_servico(servico, pontos, nomes_dos_tipos(chave), config.recorte_de(config.UF).fuso)


def pontos_do_servico(chave: str) -> tuple[pd.DataFrame, str | None]:
    try:
        return _pontos_do_servico(chave), None
    except arcgis.ErroArcgis as erro:
        return pd.DataFrame(columns=servicos.COLUNAS_DOS_PONTOS), str(erro)


@st.cache_data(ttl=3600, show_spinner=False, max_entries=20)
def _foto_do_ponto(chave: str, objectid: int) -> bytes | None:
    return servicos.foto_sem_metadados(arcgis.primeira_foto(servicos.por_chave(chave).url, objectid))


def foto_do_ponto(chave: str, objectid: int) -> bytes | None:
    # Só a do ponto aberto, e só no clique
    try:
        return _foto_do_ponto(chave, objectid)
    except arcgis.ErroArcgis:
        return None


@st.cache_data(ttl=600, show_spinner=False, max_entries=30)
def condicoes_no_ponto(lon: float, lat: float, quando: str, fora: tuple[str, ...] = (),
                       fora_por_grandeza: tuple[tuple[str, tuple[str, ...]], ...] = ()) -> dict:
    # O tempo na hora da observação, para a ficha (servicos.ficha): as medidas interpoladas no ponto,
    # a leitura do INMET que cobre aquele horário na estação mais próxima (do estado ou vizinha), o
    # pluviômetro do CEMADEN mais próximo que tenha leitura, a até 50 km, e os flashes em volta nas horas
    # antes. `fora` são as estações retiradas dos mapas de chuva (as que estão em falha): a estação e o
    # pluviômetro mais próximos as pulam e vão aos seguintes. No interpolado, cada medida pula as da
    # lista da grandeza dela (`fora_por_grandeza`), como as camadas do mapa. Dez minutos de cache: num
    # relato de agora, a leitura da hora ainda pode chegar
    uf = config.UF
    fuso = config.recorte_de(uf).fuso
    hora = servicos.hora_da_leitura(quando, fuso)
    inicio, fim = _em_utc(hora - pd.Timedelta(hours=25)), _em_utc(hora)
    saida: dict = {}
    todas = pd.concat([carregar_estacoes(uf), estacoes_vizinhas(uf, avisar=False)],
                      ignore_index=True).drop_duplicates("CD_ESTACAO")
    estacoes = retiradas.retirar(todas, set(fora))
    for estacao, km in servicos.mais_perto(estacoes, lon, lat):
        leituras, _ = coleta.varias((estacao["CD_ESTACAO"],), (estacao["Estação"],), inicio, fim, fuso=fuso)
        linha = servicos.leitura_da_hora(leituras, hora)
        if linha is not None:
            rajada = linha.get("VEN_RAJ")
            saida["inmet"] = {"nome": estacao["Estação"], "codigo": estacao["CD_ESTACAO"], "km": km,
                              "leitura": linha["dt_local"], "temperatura": linha.get("TEM_INS"),
                              "umidade": linha.get("UMD_INS"),
                              "rajada": None if pd.isna(rajada) else float(rajada) * CONVERSOES["VEN_RAJ"],
                              "chuva_hora": servicos.chuva_ate(leituras, linha["dt_local"], 1),
                              "chuva_24h": servicos.chuva_ate(leituras, linha["dt_local"], 24)}
    todos_os_pluviometros = estacoes_do_cemaden(uf)
    cadastro_cemaden = todos_os_pluviometros[~todos_os_pluviometros["Estação"].isin(fora)]
    if not cadastro_cemaden.empty:
        saida["cemaden"] = None   # a ficha diz que não há pluviômetro com leitura perto
    for pluviometro, km in servicos.pluviometros_candidatos(cadastro_cemaden, lon, lat):
        try:
            coletados = fonte.chuva_cemaden(cadastro_cemaden.loc[[pluviometro.name]], inicio, fim, fuso)
        except fonte.ErroFonte:
            break
        do_cemaden = coleta.juntar_pluviometros(coletados, inicio, fim, fuso)
        if not do_cemaden.empty and do_cemaden[chuva_calc.COLUNA].notna().any():
            saida["cemaden"] = {"nome": pluviometro["Estação"], "km": km,
                                "chuva_hora": servicos.chuva_ate(do_cemaden, hora, 1),
                                "chuva_24h": servicos.chuva_ate(do_cemaden, hora, 24)}
            break
    # As medidas interpoladas no ponto, pelas mesmas estações e pela mesma conta da superfície do mapa
    saida["no_local"] = interpolado_no_ponto(lon, lat, hora, inicio, fim, todas, todos_os_pluviometros,
                                             dict(fora_por_grandeza))
    if fonte.tem_raios():
        try:
            por_celula, _ = carregar_raios_do_periodo(_em_utc(hora - pd.Timedelta(hours=servicos.HORAS_DOS_RAIOS)), fim)
            saida["raios"] = servicos.flashes_em_volta(raios.densidade(por_celula), lon, lat)
        except fonte.ErroFonte:
            pass
    return saida


# A grandeza da lista de estações retiradas de cada medida da ficha
GRANDEZA_DA_MEDIDA = {"temperatura": "Temperatura", "umidade": "Umidade", "rajada": "Vento", "chuva_hora": "Chuva",
                      "chuva_24h": "Chuva"}


def interpolado_no_ponto(lon: float, lat: float, hora: pd.Timestamp, inicio: datetime, fim: datetime,
                         estacoes: pd.DataFrame, cadastro_cemaden: pd.DataFrame, fora: dict[str, tuple]) -> dict:
    # As estações do estado e as vizinhas (`estacoes`), os pluviômetros do CEMADEN e as telemétricas da
    # ANA (as do estado e as dos vizinhos, só com a chuva), com a temperatura, a umidade e a rajada da
    # leitura mais recente até a `hora` que já chegou da maioria das estações
    # (servicos.hora_das_medidas) e a chuva na hora e nas 24 h até a `hora`, interpoladas no ponto
    # (servicos.no_local). Cada medida sai sem as estações da lista da grandeza dela em `fora`
    uf = config.UF
    fuso = config.recorte_de(uf).fuso
    leituras, _ = coleta.varias(tuple(estacoes["CD_ESTACAO"]), tuple(estacoes["Estação"]), inicio, fim, fuso=fuso)
    das_redes = juntas(carregar_chuva_cemaden(inicio, fim, uf), *carregar_chuva_ana(inicio, fim, uf))
    tabela = pd.DataFrame({"chuva_hora": pd.concat([chuva_calc.acumulado(dados, hora, "1 h")
                                                    for dados in (leituras, das_redes)]),
                           "chuva_24h": pd.concat([chuva_calc.acumulado(dados, hora, "24 h")
                                                   for dados in (leituras, das_redes)])})
    leitura = servicos.hora_das_medidas(leituras, hora)
    if leitura is not None:
        na_hora = leituras[leituras["dt_local"] == leitura].groupby("Estação").first()
        for coluna, original, fator in (("temperatura", "TEM_INS", 1), ("umidade", "UMD_INS", 1),
                                        ("rajada", "VEN_RAJ", CONVERSOES["VEN_RAJ"])):
            if original in na_hora:
                tabela = tabela.join((na_hora[original] * fator).rename(coluna), how="outer")
    for coluna in tabela.columns:
        tabela.loc[tabela.index.isin(fora.get(GRANDEZA_DA_MEDIDA[coluna], ())), coluna] = np.nan
    cadastro = (pd.concat([estacoes, cadastro_cemaden, estacoes_da_ana(uf)], ignore_index=True)
                .drop_duplicates("Estação"))
    pontos = (cadastro.set_index("Estação")[["VL_LONGITUDE", "VL_LATITUDE"]].astype(float)
              .rename(columns={"VL_LONGITUDE": "Longitude", "VL_LATITUDE": "Latitude"}).join(tabela, how="inner"))
    oeste, leste, sul, norte = config.recorte_de(uf).limites
    return {**servicos.no_local(pontos, lon, lat, ((oeste + leste) / 2, (sul + norte) / 2)), "leitura": leitura}


def ficha_do_ponto(servico: servicos.Servico, ponto: pd.Series, automaticas: tuple[str, ...] = ()) -> None:
    # `automaticas`: as que a regra da chuva tirou da janela do mapa, que a chuva da ficha também pula
    with st.spinner("Buscando o tempo na hora da observação e a foto..."):
        fora = tuple((grandeza, tuple(sorted(retiradas_da_variavel(grandeza)
                                             | (set(automaticas) if grandeza == "Chuva" else set()))))
                     for grandeza in sorted(set(GRANDEZA_DA_MEDIDA.values())))
        condicoes = (condicoes_no_ponto(float(ponto["longitude"]), float(ponto["latitude"]), ponto["quando"],
                                        dict(fora)["Chuva"], fora)
                     if ponto["quando"] else {})
        foto = foto_do_ponto(servico.chave, int(ponto["objectid"]))
    # A foto em cima da ficha (pedido de 30/11/2026)
    if foto:
        st.image(foto, caption=f"Foto anexada ao registro ({servico.credito})", width="stretch")
    st.html(servicos.ficha(servico, ponto, ponto["titulo"], condicoes))
    if st.button("Fechar a ficha", icon=":material/close:", key="fechar_ficha"):
        st.session_state.pop("ponto_aberto", None)
        st.rerun(scope="fragment")


def grafico_da_ficha(longo: pd.DataFrame, rotulo_y: str, casas: int, zero_na_base: bool) -> alt.Chart:
    # Uma linha só, sem legenda, para a coluna estreita da ficha; arrastar e Shift+roda, como nos outros
    navegar = alt.selection_interval(bind="scales", zoom="wheel![event.shiftKey]")
    eixo = dict(grid=True, gridOpacity=0.25, labelFontSize=12)
    return (grafico(longo).mark_line(strokeWidth=2, color="#" + "".join(f"{cor:02x}" for cor in camadas.COR_DOS_RIOS))
            .encode(x=alt.X("dt_local:T", title=None, axis=alt.Axis(**eixo, format="%d/%m", labelAngle=0, tickCount=4)),
                    y=alt.Y("valor:Q", title=rotulo_y, scale=alt.Scale(zero=zero_na_base), axis=alt.Axis(**eixo)),
                    tooltip=[alt.Tooltip("dt_local:T", title="Quando", format="%d/%m %H:%M"),
                             alt.Tooltip("valor:Q", title=rotulo_y, format=f".{casas}f")])
            .add_params(navegar).properties(height=ALTURA_DO_GRAFICO_DA_FICHA))


def ficha_do_rio(linha: pd.Series, ate: pd.Timestamp, periodo: timedelta) -> None:
    # A situação da estação, como no balão, e a cota e a vazão hora a hora no `periodo` até `ate`
    st.html(rios.ficha(linha))
    with st.spinner("Buscando as leituras da estação..."):
        leituras = carregar_um_rio(str(linha["CD_ESTACAO"]), _em_utc(ate - periodo), _em_utc(ate))
    for medida, casas, zero_na_base in ((rios.COTA, 0, False), (rios.VAZAO, 1, True)):
        longo = rios.serie(leituras, [linha["Estação"]], medida, variaveis.HORA)
        if longo.empty:
            st.caption(f"Sem {rios.SERIES[medida].split(' (')[0].lower()} nesses dias.")
            continue
        st.altair_chart(grafico_da_ficha(longo, rios.SERIES[medida], casas, zero_na_base), width="stretch")
    st.caption(f"Hora a hora, a média das leituras de cada hora, nos {periodo.days} dias até {ate:%d/%m %H:%M}. "
               "Arraste para deslocar e use **Shift + roda do mouse** para aproximar. Dados: ANA.")
    if st.button("Fechar a ficha", icon=":material/close:", key="fechar_ficha"):
        st.session_state.pop("ponto_aberto", None)
        st.rerun(scope="fragment")


def quadro_do_imovel_nas_camadas(imovel: car.Imovel, chuva: dict | None, legenda: str, quando: str, uf: str) -> None:
    # Embaixo do mapa, como nas outras páginas: a chuva da janela no imóvel, a média e a faixa das
    # células que ele toca, com o IDW das mesmas estações da superfície
    if chuva is None:
        st.info(f"**{imovel.titulo}**: sem chuva do INMET na janela, não há o que somar no imóvel.")
        return
    valores = pd.concat([chuva["do_inmet"], chuva["redes"]]).dropna()
    if len(valores) < config.MIN_ESTACOES_INTERPOLACAO:
        return
    celulas = celulas_do_ponto(valores, chuva["apoio"], "Chuva acumulada", quando, uf, nome=legenda)

    def quadro(escolhido: car.Imovel) -> None:
        dele = celulas_dele(celulas, escolhido, uf)
        if dele is not None:
            cabecalho_do_imovel(escolhido, dele, f"**{legenda} {escolhido.onde}, {quando}:** "
                                                 f"{car.resumo(dele['valor'], 1, 'mm')}",
                                uf, conta="Cada célula leva o IDW das estações, o mesmo que pinta o mapa.")

    paineis_dos_imoveis(imovel, celulas, uf, legenda, na_tabela(1, "mm"), quadro, "imovel_do_quadro_camadas",
                        com_grafico=False)


# No mapa de camadas, a seta ao passar o mouse e a mão só com o botão apertado, arrastando (pedido de
# 30/11/2026). O deck.gl põe o cursor no estilo do próprio canvas (a mão em todo o mapa, e o dedo em
# cima do que responde ao mouse); o !important passa por cima
CURSOR_DO_MAPA_DE_CAMADAS = """<style>
[class*="st-key-mapa_de_camadas"] canvas { cursor: default !important; }
[class*="st-key-mapa_de_camadas"] canvas:active { cursor: grabbing !important; }
</style>"""
# A tela cheia do Mapa de camadas (pedido de 14/12/2026), como a dos Raios (veja ESTILO_DA_TELA_CHEIA):
# com o mapa em tela cheia, a linha do tempo vai para o alto e as legendas, para o canto de baixo à
# esquerda. O sinal é o botão de sair da tela cheia dentro do próprio mapa: a de um gráfico ou de uma
# foto da ficha, ao lado, não traz nada junto. O expansor das legendas perde a borda, que a caixa já faz
# o papel, e rola só o corpo dele, se não couber: o título, que o recolhe, fica sempre à vista. A ficha
# do ponto clicado vai junto (pedido de 15/12/2026), numa caixa igual à direita, embaixo da linha do
# tempo, e as legendas deixam o lado dela livre
CAMADAS_NA_TELA_CHEIA = "body:has([class*='st-key-mapa_de_camadas'] button[aria-label='Close fullscreen'])"
LARGURA_DA_FICHA_NA_TELA_CHEIA = 360
ESTILO_DA_TELA_CHEIA_DAS_CAMADAS = f"""<style>
{CAMADAS_NA_TELA_CHEIA} .st-key-linha_do_tempo_camadas {{{LINHA_NA_TELA_CHEIA}}}
{CAMADAS_NA_TELA_CHEIA} .st-key-legendas_das_camadas {{
    position: fixed; left: 16px; bottom: 40px; width: auto !important; max-width: 70vw; {CAIXA_NA_TELA_CHEIA};
    padding: 0}}
{CAMADAS_NA_TELA_CHEIA} .st-key-ficha_das_camadas {{
    position: fixed; top: 108px; right: 72px; width: {LARGURA_DA_FICHA_NA_TELA_CHEIA}px !important;
    {CAIXA_NA_TELA_CHEIA}; padding: 0}}
{CAMADAS_NA_TELA_CHEIA}:has(.st-key-ficha_das_camadas) .st-key-legendas_das_camadas {{
    max-width: min(70vw, calc(100vw - {LARGURA_DA_FICHA_NA_TELA_CHEIA + 120}px))}}
{CAMADAS_NA_TELA_CHEIA} :is(.st-key-legendas_das_camadas, .st-key-ficha_das_camadas) details {{border: none}}
{CAMADAS_NA_TELA_CHEIA} .st-key-legendas_das_camadas [data-testid='stExpanderDetails'] {{
    max-height: 40vh; overflow-y: auto; padding: 4px 12px 10px}}
{CAMADAS_NA_TELA_CHEIA} .st-key-ficha_das_camadas [data-testid='stExpanderDetails'] {{
    max-height: calc(100vh - 200px); overflow-y: auto; padding: 4px 12px 10px}}
</style>"""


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


@dataclass
class QuadroDasCamadas:
    # O que um quadro do Mapa de camadas desenhou (montar_quadro, em corpo_das_camadas): as camadas do
    # deck.gl, de baixo para cima, a chuva da janela, as frases e as legendas embaixo do mapa, e os
    # pontos que abrem a ficha ao lado
    pecas: list
    chuva: dict | None
    automaticas: dict
    pela_regra: dict
    quando: str
    resumo: list[str]
    notas: list[str]
    avisos: list[str]
    legendas: dict[str, str]
    pontos_dos_servicos: dict[str, pd.DataFrame]
    rios_no_mapa: dict
    # Os números do quadro, nos cartões do painel à direita: (rótulo, valor em HTML, complemento)
    numeros: list[tuple[str, str, str]] = field(default_factory=list)


# Na Session State, o quadro seguinte do play do Mapa de camadas, montado de antemão, com a chave dele
QUADRO_SEGUINTE_DAS_CAMADAS = "quadro_seguinte_camadas"


def cartao_das_camadas(tempo_real: bool, agora: pd.Timestamp, escolha: str, quando: str) -> str:
    estado = ("Ao vivo · atualiza sozinho a cada minuto" if tempo_real
              else f"Quadro da linha do tempo · até {agora:%d/%m/%Y %H:%M}")
    return cartao_do_painel(f"CICOE · {config.NOME_UF}", "Mapa de camadas", estado, tempo_real,
                            f"Janela de {escolha}: {quando}")


def ficha_das_camadas(aberto: tuple | None, feito: QuadroDasCamadas, duracao: timedelta) -> bool:
    # A ficha do ponto clicado (um relato ou uma estação de rio), se ele está no quadro: some com a
    # camada desligada ou fora da janela. Diz se desenhou. Num expansor, como as legendas, para recolher
    # e liberar o mapa; na tela cheia, ele vira uma caixa à direita (pedido de 15/12/2026). A chave muda
    # com o ponto: a ficha de outro ponto abre aberta e do começo, mesmo com a anterior recolhida
    if not aberto:
        return False
    do_rio = aberto[0] == "rios"
    if do_rio:
        tabela = feito.rios_no_mapa.get("tabela")
        escolhido = tabela[tabela["Estação"] == aberto[1]] if tabela is not None else None
    else:
        pontos = feito.pontos_dos_servicos.get(aberto[0])
        escolhido = pontos[pontos["objectid"] == aberto[1]] if pontos is not None else None
    if escolhido is None or escolhido.empty:
        return False
    linha = escolhido.iloc[0]
    with st.container(key="ficha_das_camadas"):
        with st.expander(f"Ficha: {linha['Estação'] if do_rio else linha['titulo']}", expanded=True,
                         icon=":material/description:", key=f"expansor_da_ficha_{aberto[0]}_{aberto[1]}"):
            if do_rio:
                ficha_do_rio(linha, feito.rios_no_mapa["ate"], max(timedelta(days=DIAS_DA_FICHA_DO_RIO), duracao))
            else:
                ficha_do_ponto(servicos.por_chave(aberto[0]), linha, tuple(sorted(feito.automaticas)))
    return True


def corpo_das_camadas(com_raios: bool, catalogo: tuple[camadas.Camada, ...], imovel: car.Imovel | None,
                      passo: str, tocando: bool, ritmo: str) -> None:
    # Um fragmento feito na hora, em pagina_camadas: os filtros, a linha do tempo, as camadas, o mapa e
    # as legendas se refazem sozinhos a cada minuto, pelos raios recentes, ou a cada passo do play;
    # mexer neles refaz só este trecho. Cada camada só é carregada se estiver ligada
    # (camadas.montar). Pedidos de 26/11/2026: ao lado do mapa, só a ficha da ocorrência clicada;
    # embaixo, as legendas lado a lado. De 30/11/2026: os filtros numa linha só acima do mapa e, no
    # lugar do quadro de camadas, o botão "Camadas" com a lista (a alternativa C do protótipo). De
    # 16/12/2026, como o painel de clima da Aprosoja/MS: à esquerda, os filtros, a linha do tempo e o
    # mapa; à direita, o painel das informações, de cima para baixo: o cartão do quadro com os números,
    # a ficha, as legendas e o resto, e as gavetas das retiradas. Elas saem depois da chuva da janela
    # escolhida, com as que a regra da chuva tirar, mas o lugar delas é reservado aqui; no painel, elas
    # não flutuam como nas outras páginas (cobririam o cartão)
    uf = config.UF
    recorte = config.recorte_de(uf)
    st.html(CURSOR_DO_MAPA_DE_CAMADAS + ESTILO_DA_TELA_CHEIA_DAS_CAMADAS)
    lado, painel = mapa_e_painel("das_camadas")
    lugar_do_alto, lugar_da_ficha, lugar_do_resto = painel.container(), painel.container(), painel.container()
    lugar_da_gaveta = painel.container(key="retiradas_no_painel")
    filtros = filtros_do_mapa(lado, "das_camadas")
    inicio_tela = fim_tela = janela_tela = raios_tela = camadas_tela = filtros
    # As datas início e fim, os extremos da linha do tempo (pedido de 15/12/2026, para tocar em looping
    # só os dias de um evento). Vazias, são os 30 dias até agora, que anda sozinho a cada minuto; elas
    # mostram as datas desses extremos em cinza (mascara_das_datas)
    agora_da_tela = pd.Timestamp.now(tz=recorte.fuso)
    hoje = agora_da_tela.date()
    inicio_escolhido = inicio_tela.date_input(
        "Data início", value=None, max_value=hoje, format="DD/MM/YYYY", key="inicio_camadas", width=140,
        help="O começo da linha do tempo, à meia-noite. Vazia, ela começa 30 dias antes do fim. A linha do tempo vai "
             "até 30 dias.")
    fim_escolhido = fim_tela.date_input(
        "Data fim", value=None, max_value=hoje, format="DD/MM/YYYY", key="fim_camadas", width=140,
        help="O fim da linha do tempo, com o dia inteiro. Vazia ou hoje, ela vai até agora, e o mapa se atualiza "
             "sozinho a cada minuto.")
    linha = camadas.linha_do_tempo_escolhida(inicio_escolhido, fim_escolhido, agora_da_tela)
    # A data fim que vale sem ela é o último dia inteiro da linha do tempo: hoje, no tempo real
    ultimo_dia = hoje if linha.tempo_real else (linha.fim - timedelta(minutes=1)).date()
    lado.html(mascara_das_datas(None if inicio_escolhido else linha.inicio, None if fim_escolhido else ultimo_dia))
    escolha = janela_tela.selectbox(
        "Janela de tempo", list(JANELAS_DAS_CAMADAS), index=list(JANELAS_DAS_CAMADAS).index("24 h"),
        key="janela_camadas", width=140,
        help="A chuva" + (" e a densidade de raios contam" if com_raios else " conta")
             + " para trás a partir da última hora com leitura do INMET; os relatos do CICOE, a partir de agora, "
               "pela data e horário da observação. Num quadro de antes na linha do tempo, tudo conta a partir do "
               "fim dele. Os 30 dias são as últimas 720 h, e não o mês do calendário, como o Mensal da página "
               "Chuva. Na linha do tempo, cada quadro mostra a janela inteira terminando nele.")
    rotulo = JANELAS_DAS_CAMADAS[escolha]
    fim_da_tela, tempo_real_da_tela = linha.fim, linha.tempo_real
    janela_raios = None
    if com_raios:
        janela_raios = raios_tela.segmented_control(
            "Raios", raios.JANELAS_DO_AGORA, default=raios.JANELAS_DO_AGORA[-1],
            format_func=lambda minutos: f"{minutos} min", key="raios_camadas", width="content",
            help="Os flashes dos últimos minutos até o fim do quadro da linha do tempo (no último, sem a data fim, "
                 "até agora), com a cor pela idade.") or raios.JANELAS_DO_AGORA[-1]
    # O botão diz quantas estão ligadas antes de a lista ser desenhada: a conta vem do estado das
    # chaves (o clique já está nele quando o trecho se refaz) ou, na primeira vez, do catálogo
    ligadas = {camada.chave for camada in catalogo
               if not camada.sempre and st.session_state.get(f"camada_{camada.chave}", camada.ligada)}
    with camadas_tela.popover(f"Camadas · {len(ligadas)} ligada{'' if len(ligadas) == 1 else 's'}",
                              icon=":material/layers:", width="content",
                              help="Liga e desliga as camadas do mapa; os limites do estado e dos municípios ficam "
                                   "sempre. Os relatos, os raios, as estações e os rios ficam por cima das "
                                   "variáveis; entre as variáveis, a de cima na lista fica por cima no mapa."):
        # O mapa de fundo veio da linha dos filtros para cá (16/12/2026), para eles caberem numa linha só
        st.caption("**Fundo**")
        st.toggle(":material/public: Mapa de fundo", value=True, key="fundo_interativo",
                  help="Países, cidades, estradas e rios, da internet. Desligado, ficam só os limites do estado e dos "
                       "municípios.")
        for grupo, do_grupo in camadas.por_grupo(catalogo):
            st.caption(f"**{grupo}**")
            for camada in do_grupo:
                st.toggle(f":material/{camada.icone}: {camada.nome}", value=camada.ligada, key=f"camada_{camada.chave}")
    if linha.aviso:
        lado.warning(linha.aviso, icon=":material/date_range:")
    # A linha do tempo: o último quadro é o do fim da data fim, ou o agora, que anda a cada minuto (sem
    # os segundos, para a linha não mudar a cada passo do play, nem o começo dela, sem a data início);
    # os de antes são horas cheias, e neles tudo conta até o fim do quadro
    fim_da_linha, inicio_da_linha = fim_da_tela.floor("min"), linha.inicio.floor("min")
    quadros = camadas.quadros_da_linha_do_tempo(fim_da_linha, PLAY_DAS_CAMADAS.passos[passo] // 60, inicio_da_linha)
    duracao = timedelta(hours=chuva_calc.horas_da_janela(fim_da_linha, rotulo))
    with lado.container(key="linha_do_tempo_camadas"):
        quadro = linha_do_tempo_com_play(quadros, passo, tocando, ritmo, PLAY_DAS_CAMADAS,
                                         rotulo=lambda fim: f"{fim - duracao:%d/%m %H:%M} a {fim:%d/%m %H:%M}")
    agora, tempo_real = (fim_da_tela, tempo_real_da_tela) if quadro == quadros[-1] else (quadro, False)
    caixa_do_mapa = lado.container(key="caixa_do_mapa_das_camadas")
    pilha = camadas.empilhadas(ligadas, catalogo)
    produto, legenda_da_chuva = variaveis.por_nome("Chuva acumulada"), chuva_calc.legenda(escolha)

    def montar_quadro(agora: pd.Timestamp, tempo_real: bool) -> QuadroDasCamadas:
        # As camadas do quadro que termina em `agora` (no tempo real, o de agora mesmo), com as frases
        # e as legendas delas. Sem tela: o quadro da tela e, tocando, o seguinte (veja o fim deste
        # trecho) saem daqui do mesmo jeito
        hora = agora.floor("h")
        # Com o imóvel do CAR, a chuva vem mesmo com as camadas dela desligadas: o resumo do imóvel a usa
        chuva = (chuva_das_camadas(rotulo, hora, carga_das_camadas(inicio_da_linha, fim_da_linha, rotulo))
                 if ligadas & DAS_LEITURAS or imovel is not None else None)
        automaticas = chuva["automaticas"] if chuva is not None else {}
        pela_regra = chuva["pela_regra"] if chuva is not None else {}
        ate = chuva["ate"] if chuva is not None else hora
        comeco, _ = chuva_calc.janela(ate, rotulo)
        quando = f"{comeco:%d/%m %H:%M} a {ate:%d/%m %H:%M}"
        # O que cada camada desenhou (sob o mapa, de cima para baixo), as frases que vêm depois (o crédito
        # do CEMADEN, as estações retiradas), os avisos e a legenda de cada camada
        resumo, notas, avisos, legendas = [], [], [], {}
        # Os números dos cartões do painel, por camada (veja o fim deste trecho)
        numeros: dict[str, tuple[str, str, str]] = {}
        if ligadas & DAS_LEITURAS and chuva is None:
            avisos.append(f"Nenhuma estação do INMET mandou leitura na janela de {escolha}: o mapa sai sem as camadas "
                          "das estações.")
        if not tempo_real and janela_raios is not None and ligadas & {"densidade_raios", "raios_recentes"}:
            # Antes do começo da contagem dos raios no banco, as camadas deles saem vazias. A contagem dá a
            # primeira hora pelo fim dela
            try:
                primeira, _ = carregar_alcance_dos_raios()
            except fonte.ErroFonte:
                primeira = None
            if primeira is not None and comeco < primeira - timedelta(hours=1):
                comeco_dos_raios = primeira.tz_convert(recorte.fuso) - timedelta(hours=1)
                avisos.append(f"Os raios no banco começam em {comeco_dos_raios:%d/%m/%Y %H:%M}: antes disso, a densidade "
                              "e os raios ficam vazios.")

        def da_chuva(opacidade: float) -> list[pdk.Layer]:
            valores = pd.concat([chuva["do_inmet"], chuva["redes"]]).dropna()
            if len(valores) < config.MIN_ESTACOES_INTERPOLACAO:
                avisos.append(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram a chuva em {quando}.")
                return []
            niveis = niveis_da_escala(produto, chuva["horas"])
            if niveis is not None and len(niveis) <= mapas.MAX_CLASSES:
                legendas["chuva"] = camadas.legenda(camadas.itens_da_escala(niveis, produto.paleta, produto.unidade)[::-1],
                                                    f"{legenda_da_chuva} ({produto.unidade})")
            resumo.append(f"chuva de {quando} ({escolha}), de {estacoes_no_mapa(valores)}")
            notas.append(nota_das_retiradas(chuva["fora"], automaticas, pela_regra) + credito_das_redes(valores))
            imagem = camada_superficie(valores, produto.nome, quando, uf, niveis, chuva["apoio"])
            return [camadas.imagem(imagem, superficie.limites(recorte), id="chuva", opacidade=opacidade)]

        def das_estacoes(opacidade: float) -> list[pdk.Layer]:
            # As do INMET, os pluviômetros do CEMADEN em laranja e as telemétricas da ANA em roxo, como na
            # página Chuva
            do_inmet, das_redes = chuva["do_inmet"], chuva["redes"]
            pontos = interativo.pontos_de_valores(_com_coordenadas(do_inmet, produto.nome, uf), produto.nome,
                                                  legenda_da_chuva, produto.unidade, produto.decimais)
            pontos_cemaden, pontos_ana = (
                nos_pontos(_com_coordenadas(da_rede(das_redes, rede), produto.nome, uf), produto.nome, legenda_da_chuva,
                           produto.unidade, produto.decimais)
                for nos_pontos, rede in ((interativo.pontos_do_cemaden, "CEMADEN"), (interativo.pontos_da_ana, "ANA")))
            pontos, pontos_cemaden, pontos_ana = com_o_maior_do_grupo((pontos, do_inmet), (pontos_cemaden, das_redes),
                                                                      (pontos_ana, das_redes))
            # O número só onde choveu: com os raios por cima, os zeros encheriam o mapa (como no protótipo)
            escritas = pd.concat([pontos, pontos_cemaden, pontos_ana], ignore_index=True)
            choveu = escritas["Estação"].map(pd.concat([do_inmet, das_redes])).fillna(0).to_numpy(dtype=float) > 0
            legendas["estacoes_chuva"] = camadas.legenda(LEGENDA_DAS_ESTACOES, "Estações")
            redes = [camadas.pluviometros(tabela, id=id, cor=cor, opacidade=opacidade)
                     for tabela, id, cor in ((pontos_cemaden, "cemaden", interativo.COR_DO_CEMADEN),
                                             (pontos_ana, "ana", interativo.COR_DA_ANA))
                     if not tabela.empty]
            return [camadas.estacoes(pontos, opacidade=opacidade), *redes,
                    *camadas.rotulos_dos_valores(escritas[choveu], opacidade=opacidade, id="rotulos_chuva")]

        def na_janela(dados: pd.DataFrame) -> pd.DataFrame:
            if dados.empty:
                return dados
            return dados[(dados["dt_local"] > chuva["comeco"]) & (dados["dt_local"] <= chuva["ate"])]

        calculadas: dict[str, tuple] = {}

        def da_janela(chave: str) -> tuple:
            # A variável na janela, por estação (as do estado e as vizinhas), sem as da lista das retiradas
            # dela. A superfície e as estações da variável usam a mesma conta, feita uma vez
            if chave not in calculadas:
                variavel = variaveis.por_nome(VARIAVEIS_DAS_CAMADAS[chave])
                fora = retiradas_da_variavel(variavel.grandeza)
                valores, apoio = (retiradas.retirar(variaveis.por_estacao(variavel, na_janela(dados)), fora).dropna()
                                  for dados in (chuva["leituras"], chuva["leituras_apoio"]))
                calculadas[chave] = (variavel, fora, valores, apoio)
            return calculadas[chave]

        def resumo_da_variavel(variavel: variaveis.Produto, fora: set[str], valores: pd.Series) -> str:
            # A regra do catálogo, sem o que fala da seta da rajada: aqui não há seta
            return (f"{variavel.nome.lower()} de {quando} ({variavel.regra.split(';')[0]}), de {estacoes_no_mapa(valores)}"
                    + (f", sem {', '.join(sorted(fora))}" if fora else ""))

        def da_variavel(chave: str, opacidade: float) -> list[pdk.Layer]:
            # A superfície da variável na janela, com as vizinhas na borda. As estações com o valor vêm na
            # camada delas, em Referência (pedido de 30/11/2026)
            variavel, fora, valores, apoio = da_janela(chave)
            if len(valores) < config.MIN_ESTACOES_INTERPOLACAO:
                avisos.append(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram {variavel.nome.lower()} "
                              f"em {quando}.")
                return []
            niveis = niveis_da_escala(variavel, chuva["horas"])
            if niveis is not None:
                legendas[chave] = camadas.legenda(camadas.itens_da_faixa(niveis, variavel.paleta, variavel.unidade)[::-1],
                                                  f"{variavel.nome} ({variavel.unidade})")
            resumo.append(resumo_da_variavel(variavel, fora, valores))
            imagem = camada_superficie(valores, variavel.nome, quando, uf, niveis, apoio)
            return [camadas.imagem(imagem, superficie.limites(recorte), id=chave, opacidade=opacidade)]

        def das_estacoes_da_variavel(chave: str, opacidade: float) -> list[pdk.Layer]:
            # As estações do estado com o valor da variável na janela escrito ao lado (com a unidade, para
            # não se confundir com a chuva) e no balão
            variavel, fora, valores, _ = da_janela(chave)
            if valores.empty:
                avisos.append(f"Nenhuma estação mediu {variavel.nome.lower()} em {quando}.")
                return []
            if chave not in ligadas:   # sem a superfície, a frase da variável vem daqui
                resumo.append(resumo_da_variavel(variavel, fora, valores))
            if "estacoes_chuva" not in ligadas:
                legendas.setdefault("estacoes_chuva", camadas.legenda(LEGENDA_DAS_ESTACOES[:1], "Estações"))
            pontos = interativo.pontos_de_valores(_com_coordenadas(valores, variavel.nome, uf), variavel.nome,
                                                  f"{variavel.nome} ({escolha})", variavel.unidade, variavel.decimais)
            pontos["rotulo"] = pontos["rotulo"] + f" {variavel.unidade}"
            return [camadas.estacoes(pontos, id=f"estacoes_{chave}", opacidade=opacidade),
                    *camadas.rotulos_dos_valores(pontos, opacidade=opacidade, deslocamento=LADO_DO_VALOR[chave],
                                                 id=f"rotulos_{chave}")]

        def do_valor_no_ponto(_opacidade: float) -> list[pdk.Layer]:
            # O balão do valor interpolado no ponto do mouse, com uma linha para cada variável ligada (a
            # chuva primeiro), pela mesma conta e pelas mesmas estações da superfície dela
            tabelas = []
            if "chuva" in ligadas:
                valores = pd.concat([chuva["do_inmet"], chuva["redes"]]).dropna()
                if len(valores) >= config.MIN_ESTACOES_INTERPOLACAO:
                    tabelas.append(celulas_do_ponto(valores, chuva["apoio"], produto.nome, quando, uf,
                                                    nome=legenda_da_chuva))
            for chave in VARIAVEIS_DAS_CAMADAS:
                if chave in ligadas:
                    variavel, _, valores, apoio = da_janela(chave)
                    if len(valores) >= config.MIN_ESTACOES_INTERPOLACAO:
                        tabelas.append(celulas_do_ponto(valores, apoio, variavel.nome, quando, uf))
            tabelas = [tabela for tabela in tabelas if not tabela.empty]
            if not tabelas:
                return []
            return [camadas.grade_do_mouse(camadas.juntar_no_ponto(tabelas),
                                           camadas.quadrado(*grade_do_ponto(uf).meio_passo))]

        def do_risco(opacidade: float) -> list[pdk.Layer]:
            # A regra 30-30-30 hora a hora, como na página Risco de Fogo, com o pior nível da janela em cada
            # célula e em cada estação do estado. A avaliação tem cache (risco_avaliado)
            fora = retiradas_da_variavel("Risco de Fogo")
            leituras = retiradas.retirar(pd.concat([na_janela(chuva["leituras"]), na_janela(chuva["leituras_apoio"])],
                                                   ignore_index=True), fora)
            cadastro = retiradas.retirar(pd.concat([chuva["estacoes"], chuva["vizinhas"]], ignore_index=True), fora)
            _, avaliadas = risco_avaliado(leituras, cadastro, uf)
            if not avaliadas:
                avisos.append(f"Nenhuma hora de {quando} teve {config.MIN_ESTACOES_INTERPOLACAO} estações com a "
                              "temperatura, a umidade e a rajada: o mapa sai sem o risco de fogo.")
                return []
            do_estado = set(chuva["estacoes"]["Estação"])
            piores = (pd.concat([avaliada.estacoes for avaliada in avaliadas.values()], ignore_index=True)
                      .groupby(["Estação", "Latitude", "Longitude"], as_index=False)[risco_fogo.COLUNA_NIVEL_HORA].max())
            pontos = interativo.pontos_de_risco(piores[piores["Estação"].isin(do_estado)], risco_fogo.COLUNA_NIVEL_HORA,
                                                f"Pior nível ({escolha})")
            legendas["risco_de_fogo"] = camadas.legenda(list(zip(config.CORES_RISCO, config.ROTULOS_RISCO))[::-1],
                                                        "Risco de fogo (pior nível)")
            resumo.append(f"risco de fogo de {quando}: o pior nível das {inteiro_br(len(avaliadas))} horas avaliadas"
                          + (f", sem {', '.join(sorted(fora))}" if fora else ""))
            imagem = interativo.imagem_de_classes(risco.pior_nivel(avaliadas), malha_fina(uf).dentro)
            return [camadas.imagem(imagem, superficie.limites(recorte), id="risco_de_fogo", opacidade=opacidade),
                    camadas.estacoes(pontos, id="estacoes_risco", opacidade=opacidade)]

        def da_densidade(opacidade: float) -> list[pdk.Layer]:
            try:
                por_celula, _ = carregar_raios_do_periodo(_em_utc(comeco), _em_utc(ate))
            except fonte.ErroFonte as erro:
                avisos.append(f"Não foi possível ler a densidade de raios no banco ({erro}).")
                return []
            celulas = raios.celulas_do_mapa(por_celula)
            legendas["densidade_raios"] = camadas.legenda(
                list(zip(raios.CORES_DENSIDADE, raios.rotulos_das_classes()))[::-1],
                f"Densidade de raios ({raios.UNIDADE_DENSIDADE})")
            resumo.append(f"densidade de raios de {quando}, em {inteiro_br(len(celulas))} células de 0,1° com flash")
            return [camadas.quadradinhos(celulas, "densidade", opacidade)]

        def dos_raios_recentes(opacidade: float) -> list[pdk.Layer]:
            # Como o Agora da página Raios: um a um, e acima de raios.LIMITE_DE_PONTOS os mais velhos em
            # quadradinhos. Num quadro de antes na linha do tempo, ou no fim da data fim, os minutos contam
            # até o fim dele, e só eles vêm do banco, como num quadro do Agora
            try:
                if tempo_real:
                    minuto = datetime.now(config.FUSO_UTC)
                    flashes, ultimo, instante = carregar_raios_recentes(minuto.strftime("%Y%m%d%H%M"))
                else:
                    instante, ultimo = _em_utc(agora), None
                    flashes = carregar_raios_do_quadro(instante - timedelta(minutes=janela_raios), instante)
            except fonte.ErroFonte as erro:
                avisos.append(f"Não foi possível ler os raios no banco ({erro}).")
                return []
            if tempo_real and (ultimo is None or instante - ultimo > ATRASO_ACEITO_DOS_RAIOS):
                desde = (f"desde {ultimo.tz_convert(recorte.fuso):%d/%m %H:%M}" if ultimo is not None
                         else f"há mais de {raios.HORAS_DO_GRAFICO} h")
                avisos.append(f"O GLM não chega ao banco {desde}: os raios mostram o que chegou até lá.")
            legendas["raios_recentes"] = camadas.legenda(raios.rotulos_das_idades(),
                                                         f"Raios: {raios.LEGENDA_DO_TEMPO.lower()} desde o flash")
            pontos, resto = raios.um_a_um_e_o_resto(flashes, instante, janela_raios, recorte.fuso, ao_vivo=tempo_real)
            dos_minutos = (f"raios dos últimos {janela_raios} min" if tempo_real
                           else f"raios dos {janela_raios} min até {agora:%d/%m %H:%M}")
            numeros["raios_recentes"] = ("Raios", inteiro_br(len(pontos) + len(resto)),
                                         f"flashes nos {janela_raios} min até {agora:%H:%M}")
            resumo.append(f"{dos_minutos}: {inteiro_br(len(pontos) + len(resto))} flashes"
                          + (f", os {inteiro_br(len(resto))} mais velhos em quadradinhos" if not resto.empty else ""))
            pecas = camadas.flashes_por_tempo(pontos, opacidade, com_balao=not tocando)
            if not resto.empty:
                celulas = raios.celulas_da_janela(raios.em_celulas(resto, instante), instante, janela_raios, recorte.fuso,
                                                  ao_vivo=tempo_real)
                pecas = [camadas.quadradinhos(celulas, "raios_recentes_celulas", opacidade), *pecas]
            return pecas

        # A situação dos rios desenhada, para a ficha da estação clicada
        rios_no_mapa: dict = {}

        def dos_rios(opacidade: float, sem_usinas: bool = False) -> list[pdk.Layer]:
            # As fluviométricas da ANA na cor da tendência da cota nas 24 h até a última leitura de cada uma,
            # como o "Agora" da página Rios (pedido de 07/12/2026), com a variação escrita embaixo. No tempo
            # real, a mesma consulta da página, que fica no cache das duas; num quadro de antes, ou no fim
            # da data fim, a linha do tempo inteira vem de uma vez e cada quadro recorta a sua.
            # Sem as usinas, a mesma consulta e o mesmo desenho, só sem as estações delas
            chave, fora = ("rios_sem_usinas", " fora das usinas") if sem_usinas else ("rios", "")
            cadastro = fluviometricas()
            if sem_usinas:
                cadastro = cadastro[~cadastro["Estação"].map(rios.de_usina)].reset_index(drop=True)
            if tempo_real:
                ate_dos_rios = pd.Timestamp.now(tz=config.FUSO_UTC).floor("10min")
                leituras = carregar_rios(_em_utc(ate_dos_rios - AGORA_DOS_RIOS), _em_utc(ate_dos_rios))
            else:
                ate_dos_rios = agora
                leituras = rios.recortadas(carregar_rios(*carga_dos_rios(inicio_da_linha, fim_da_linha)), agora)
            ate_dos_rios = ate_dos_rios.tz_convert(recorte.fuso)
            tabela = rios.situacao(leituras, cadastro, ate_dos_rios)
            if tabela.empty:
                horas = AGORA_DOS_RIOS.total_seconds() / 3600
                avisos.append(f"Nenhuma fluviométrica da ANA{fora} mandou leitura nas {horas:.0f} h até "
                              f"{ate_dos_rios:%d/%m %H:%M}: o mapa sai sem os rios.")
                return []
            rios_no_mapa.update(tabela=tabela, ate=ate_dos_rios)
            legendas[chave] = legenda_dos_rios(rios.contagem(tabela), f"Rios{' sem as usinas' if sem_usinas else ''}: "
                                               "a cota em 24 h", sobre_o_mapa=False)
            resumo.append(f"rios: a cota de {inteiro_br(len(tabela))} fluviométricas da ANA{fora} nas 24 h até a "
                          f"última leitura antes de {ate_dos_rios:%d/%m %H:%M}")
            pontos = rios.pontos(tabela, "Variação")
            escritas = pontos[tabela["Variação (cm)"].notna().to_numpy()]
            escritas = escritas.assign(rotulo=escritas["rotulo"] + " cm")
            return [camadas.fluviometricas(pontos, opacidade),
                    *camadas.rotulos_dos_valores(escritas, opacidade=opacidade, deslocamento=LADO_DOS_RIOS,
                                                 id="rotulos_rios")]

        # Os pontos de cada serviço desenhado, para a ficha do que for clicado. A janela da barra lateral
        # vale também para eles, contada a partir de agora (ou do fim do quadro) pela data da
        # observação (pedido de 26/11/2026): um relato das 07:00 ficaria de fora da janela da chuva, que
        # termina na última hora do INMET
        pontos_dos_servicos: dict[str, pd.DataFrame] = {}
        inicio_dos_pontos, _ = chuva_calc.janela(agora, rotulo)
        desde_quando = (f"desde {inicio_dos_pontos:%d/%m %H:%M}" if tempo_real
                        else f"de {inicio_dos_pontos:%d/%m %H:%M} a {agora:%d/%m %H:%M}")

        def do_servico(servico: servicos.Servico, opacidade: float) -> list[pdk.Layer]:
            todos, erro = pontos_do_servico(servico.chave)
            if erro:
                avisos.append(f"{servico.nome}: {erro}. O mapa sai sem eles; a página tenta de novo no próximo minuto.")
                return []
            pontos = servicos.desde(todos, inicio_dos_pontos, None if tempo_real else agora)
            pontos_dos_servicos[servico.chave] = pontos
            numeros[servico.chave] = (servico.plural[:1].upper() + servico.plural[1:], inteiro_br(len(pontos)),
                                      f"na janela, de {inteiro_br(len(todos))} no serviço")
            legendas[servico.chave] = servicos.legenda_dos_tipos(servico, nomes_dos_tipos(servico.chave))
            resumo.append(f"{inteiro_br(len(pontos))} {servico.plural} observados {desde_quando} "
                          f"({inteiro_br(len(todos))} no serviço)")
            return [servicos.camada(servico, pontos, opacidade)] if not pontos.empty else []

        construtores = {"limites": lambda opacidade: camadas.limites(*limites_por_endereco(uf), opacidade=opacidade)}
        construtores |= {servico.chave: (lambda opacidade, servico=servico: do_servico(servico, opacidade))
                         for servico in servicos.SERVICOS}
        if chuva is not None:
            construtores |= {"chuva": da_chuva, "estacoes_chuva": das_estacoes, "risco_de_fogo": do_risco}
            construtores |= {chave: (lambda opacidade, chave=chave: da_variavel(chave, opacidade))
                             for chave in VARIAVEIS_DAS_CAMADAS}
            construtores |= {da_lista: (lambda opacidade, chave=chave: das_estacoes_da_variavel(chave, opacidade))
                             for da_lista, chave in ESTACOES_DAS_VARIAVEIS.items()}
            # A grade do valor no ponto só com o play parado: tocando, ninguém para o mouse num ponto, e
            # ela pesava um terço de cada quadro (0,9 MB, 11/12/2026)
            if not tocando:
                construtores["valor_no_ponto"] = do_valor_no_ponto
        if janela_raios is not None:
            construtores |= {"densidade_raios": da_densidade, "raios_recentes": dos_raios_recentes}
        if fonte.tem_ana():
            construtores["rios"] = dos_rios
            # Com as duas ligadas, a de todos os rios já traz as de fora das usinas: desenhá-las de novo
            # dobraria os pontos e os números. As duas desenham com os mesmos ids, e o clique abre a ficha
            if not any(camada.chave == "rios" for camada, _ in pilha):
                construtores["rios_sem_usinas"] = lambda opacidade: dos_rios(opacidade, sem_usinas=True)
        pecas = camadas.montar(pilha, construtores)
        # Os números da chuva, dos rios e das variáveis desenhadas, com o que as camadas já contaram: a
        # chuva sem as estações retiradas, como no mapa, e as variáveis só com as do estado
        if chuva is not None and ligadas & {"chuva", "estacoes_chuva"}:
            valores = pd.concat([chuva["do_inmet"], chuva["redes"]]).dropna()
            if not valores.empty:
                numeros["chuva"] = (f"Maior chuva ({escolha})",
                                    f"{numero_br(valores.max(), produto.decimais)} <small>{produto.unidade}</small>",
                                    str(valores.idxmax()))
                numeros["chuva_estacoes"] = ("Estações com chuva", inteiro_br(int((valores >= 1).sum())),
                                             f"de {inteiro_br(len(valores))}, com 1 mm ou mais")
        if rios_no_mapa:
            contagem = rios.contagem(rios_no_mapa["tabela"])
            numeros["rios"] = ("Rios subindo", inteiro_br(contagem[rios.SUBINDO]),
                               f"de {inteiro_br(len(rios_no_mapa['tabela']))} fluviométricas · "
                               f"{inteiro_br(contagem[rios.DESCENDO])} descendo")
        for chave, (variavel, _, valores, _) in calculadas.items():
            if not valores.empty:
                estacao = valores.idxmin() if chave == "umidade_minima" else valores.idxmax()
                numeros[chave] = (variavel.nome, f"{numero_br(valores[estacao], variavel.decimais)} "
                                                 f"<small>{variavel.unidade}</small>", str(estacao))
        ordem = [*(servico.chave for servico in servicos.SERVICOS), "raios_recentes", "chuva", "chuva_estacoes", "rios",
                 *VARIAVEIS_DAS_CAMADAS]
        return QuadroDasCamadas(pecas=pecas, chuva=chuva, automaticas=automaticas,
                                pela_regra=pela_regra, quando=quando, resumo=resumo, notas=notas, avisos=avisos,
                                legendas=legendas, pontos_dos_servicos=pontos_dos_servicos, rios_no_mapa=rios_no_mapa,
                                numeros=[numeros[chave] for chave in ordem if chave in numeros])

    def chave_do_quadro(agora: pd.Timestamp, tempo_real: bool) -> tuple:
        # Tudo o que montar_quadro lê: o quadro montado de antemão (veja o fim deste trecho) só vale se o
        # momento, as escolhas da página, as camadas, o imóvel e as estações retiradas ou devolvidas na
        # gaveta são os mesmos
        estado = st.session_state
        retiradas = tuple(sorted((grandeza, tuple(sorted(map(str, lista))))
                                 for grandeza, lista in estado.get("retiradas", {}).items()))
        return (agora, tempo_real, escolha, rotulo, inicio_da_linha, fim_da_linha, uf, tocando, janela_raios,
                tuple(pilha), frozenset(ligadas), imovel.chave if imovel is not None else None,
                frozenset(estado.get("devolvidas", set())), retiradas)

    pronto = st.session_state.pop(QUADRO_SEGUINTE_DAS_CAMADAS, None)
    feito = (pronto[1] if pronto is not None and pronto[0] == chave_do_quadro(agora, tempo_real)
             else montar_quadro(agora, tempo_real))
    chuva, automaticas, quando = feito.chuva, feito.automaticas, feito.quando
    with lugar_da_gaveta:
        gaveta_das_retiradas("camadas", GRANDEZAS_DAS_CAMADAS, carregar_estacoes(uf), estacoes_vizinhas(uf),
                             estacoes_do_cemaden(uf), feito.pela_regra, REGRA_DA_CHUVA_NO_CICOE,
                             cadastro_ana=estacoes_da_ana(uf), sem_pluviometro=ana_sem_pluviometro(uf))
    # O imóvel do CAR vai por cima de todas as camadas, fora da lista, e o mapa abre nele
    do_imovel = camadas_do_imovel(imovel) if imovel is not None else []
    visao = visao_inicial(recorte) if imovel is None else visao_do_imovel(imovel, False)
    deck = camadas.deck(feito.pecas + do_imovel, pdk.ViewState(**visao), st.session_state.get("fundo_interativo", True))
    # O que abre a ficha ao lado do mapa: os relatos e, com a camada dos rios, as estações dela
    o_que_clicar = " ou ".join(texto for texto, tem in (("num ícone de ocorrência", feito.pontos_dos_servicos),
                                                        ("numa estação de rio", feito.rios_no_mapa)) if tem)
    with caixa_do_mapa:
        # O mapa ocupa a caixa, que fica com o que sobra da altura da tela
        evento = st.pydeck_chart(deck, key=chave_do_mapa("mapa_de_camadas", imovel=imovel),
                                 height="stretch", on_select="rerun", selection_mode="single-object")
    with lugar_do_alto:
        st.html(cartao_das_camadas(tempo_real, agora, escolha, quando))
        if feito.numeros:
            st.html(numeros_do_painel(feito.numeros, "Neste quadro"))
    with lugar_do_resto:
        if feito.legendas:
            # Uma ao lado da outra, na ordem do catálogo, e quebrando a linha quando não cabem. Num expansor,
            # como as gavetas das retiradas, para recolher e liberar o mapa (pedido de 14/12/2026), aberto
            # de início; com a chave, ele fica como a pessoa o deixou enquanto o play passa os quadros
            with st.container(key="legendas_das_camadas"):
                st.expander("Legendas", expanded=True, icon=":material/legend_toggle:",
                            key="expansor_legendas_das_camadas").html(
                    '<div style="display:flex;flex-wrap:wrap;column-gap:2.5rem;row-gap:0.5rem;'
                    'align-items:flex-start">'
                    + "".join(feito.legendas[camada.chave] for camada in catalogo if camada.chave in feito.legendas)
                    + "</div>")
        for aviso in feito.avisos:
            st.warning(aviso)
        if imovel is not None:
            quadro_do_imovel_nas_camadas(imovel, chuva, legenda_da_chuva, quando, uf)
        with st.expander("O que está no mapa", icon=":material/info:", key="expansor_resumo_das_camadas"):
            st.caption((("No mapa: " + "; ".join(reversed(feito.resumo)) + ".") if feito.resumo
                        else "Nenhuma camada ligada.")
                       + "".join(feito.notas) + " **Passe o mouse** num ponto ou numa célula para ver o que ela tem"
                       + ((f"; **clique {o_que_clicar}** para abrir a ficha.") if o_que_clicar else "."))
            st.caption(f"Os produtos do painel como camadas de um SIG, em {config.NOME_UF}: ligue e desligue no botão "
                       "**Camadas**, acima do mapa. Ele se atualiza sozinho a cada minuto. A linha do tempo, logo acima "
                       "do mapa, vai da data início à data fim, até 30 dias; sem elas, são os 30 dias até agora. Cada "
                       "quadro mostra a janela de tempo inteira até ele, e o ▶ anda de passo em passo, em looping, até "
                       "você pausar."
                       + ("" if com_raios else " Os raios e os rios só vêm do banco: lendo das APIs, as camadas deles "
                                               "não aparecem."))
    # O ponto clicado fica aberto até outro clique num ponto de serviço ou o botão de fechar. A seleção
    # do mapa continua marcada depois de fechar a ficha: abre-se só quando ela muda, senão a ficha
    # fechada voltaria na execução seguinte. O clique se vê pela posição marcada em cada camada, e não
    # pelo ponto: quando os dados mudam (o play, a volta do minuto), o Streamlit troca o ponto marcado
    # pelo que ficou na mesma posição, sem clique nenhum, e a ficha pulava para outro relato ou outra
    # estação (visto em 15/12/2026, com a ficha na tela cheia)
    selecao = evento.selection if evento is not None else {}
    objetos = selecao.get("objects", {})
    marcado = sorted((camada, tuple(posicoes)) for camada, posicoes in selecao.get("indices", {}).items())
    clicado = next(((servico.chave, int(objetos[servico.chave][0]["objectid"])) for servico in servicos.SERVICOS
                    if objetos.get(servico.chave)), None)
    if clicado is None and objetos.get("rios"):
        clicado = ("rios", str(objetos["rios"][0]["Estação"]))
    if marcado != st.session_state.get("ponto_visto"):
        st.session_state["ponto_visto"] = marcado
        if clicado is not None:
            st.session_state["ponto_aberto"] = clicado
    with lugar_da_ficha:
        if not ficha_das_camadas(st.session_state.get("ponto_aberto"), feito, duracao) and o_que_clicar:
            st.html(dica_do_painel(f"Clique {o_que_clicar} no mapa para ver a ficha aqui."))
    # Tocando, o quadro seguinte se monta agora, com este já na tela, e fica na Session State: no passo
    # seguinte ele só se desenha. Montado na hora, um quadro mais pesado chegava atrasado e o seguinte,
    # colado (de 1,0 a 3,1 s entre um e outro no ritmo de 2 s, 11/12/2026). O último, no tempo real, é o
    # de agora mesmo e se monta na hora. Um erro aqui não apaga o quadro da tela: o seguinte se monta na
    # hora, e aí o mostra. Depois do último vem o primeiro (o play em looping), montado de antemão também
    seguinte = raios.parada_seguinte(quadros, quadro)
    if tocando and not (seguinte == quadros[-1] and tempo_real_da_tela):
        argumentos = (fim_da_tela, tempo_real_da_tela) if seguinte == quadros[-1] else (seguinte, False)
        try:
            st.session_state[QUADRO_SEGUINTE_DAS_CAMADAS] = (chave_do_quadro(*argumentos), montar_quadro(*argumentos))
        except Exception:  # noqa: BLE001
            pass


def pagina_camadas() -> None:
    # O título e a explicação ficam no painel à direita (16/12/2026): o cartão do alto e "O que está no
    # mapa"
    com_raios = fonte.tem_raios()
    # A mesma gaveta das outras páginas (pedido de 26/11/2026), com uma lista por grandeza das camadas:
    # a lista é da sessão e vale em todas as páginas; a ficha dos relatos pula as da lista da chuva. Ela
    # sai no corpo, que sabe a janela escolhida e as que a regra da chuva tirou
    # O imóvel do CAR, o mesmo das outras páginas (pedido de 26/11/2026): fica na barra lateral, fora
    # do trecho que se atualiza a cada minuto, porque o Streamlit não deixa esse trecho escrever nela
    with st.sidebar:
        imovel = imovel_da_barra()
    # Tocando, o corpo se refaz no ritmo do play; parado, a cada minuto (veja linha_do_tempo_com_play)
    estado = st.session_state
    passo = estado.get(PLAY_DAS_CAMADAS.passo) or PLAY_DAS_CAMADAS.padrao
    tocando = bool(estado.get(PLAY_DAS_CAMADAS.tocando))
    ritmo = estado.get(PLAY_DAS_CAMADAS.ritmo) or "Normal"
    corpo = st.fragment(corpo_das_camadas,
                        run_every=PLAY_DAS_CAMADAS.ritmos[passo][ritmo] if tocando else ATUALIZACAO_DOS_RAIOS)
    # Os raios e os rios vêm do banco: fonte.tem_raios e fonte.tem_ana dizem o mesmo
    corpo(com_raios, servicos.camadas_dos_servicos() + camadas.disponiveis(com_raios), imovel, passo, tocando, ritmo)


# O brasão do estado com o nome dele no topo da barra lateral, acima do menu das páginas (pedido de
# 14/12/2026, no lugar das logos do IMASUL e da SEMADESC). É o lado direito da logo da SEMADESC dos
# boletins (img/brasao_ms.png). Só o st.logo fica acima do menu, mas o maior tamanho dele é pequeno
# demais para o nome do estado se ler: o estilo o aumenta. Num cartão branco, porque as letras
# azul-escuras sumiriam no fundo do tema escuro. No meio da barra: o botão de recolhê-la fica solto no
# canto, sem empurrar o brasão. Com a barra recolhida, o canto da página mostra só o brasão. Vão
# reduzidos ao dobro do tamanho em que aparecem, para as telas de alta densidade
BRASAO = config.PASTA_IMG / "brasao_ms.png"
ALTURA_DO_BRASAO = 110          # px, com o nome do estado
ALTURA_DO_ICONE = 32            # px, só o brasão, com a barra recolhida
ESTILO_DO_BRASAO = f"""<style>
[data-testid="stSidebarHeader"] {{height: auto; align-items: flex-start; justify-content: center; position: relative}}
[data-testid="stSidebarCollapseButton"] {{position: absolute; top: 0; right: 0}}
[data-testid="stSidebarLogo"] {{height: {ALTURA_DO_BRASAO}px; max-width: none; padding: 6px 10px; border-radius: 8px;
    background: #fff; box-sizing: content-box}}
[data-testid="stHeaderLogo"] {{height: {ALTURA_DO_ICONE}px; max-width: none}}
</style>"""


@st.cache_data(show_spinner=False)
def brasao(altura: int, com_nome: bool) -> bytes:
    # O PNG no dobro de `altura`; sem o nome, só o brasão, que vai até a faixa vazia acima do nome
    with Image.open(BRASAO) as imagem:
        if not com_nome:
            imagem = imagem.crop(imagem.crop((0, 0, imagem.width, 300)).getbbox())
        largura = round(imagem.width * 2 * altura / imagem.height)
        reduzida = imagem.resize((largura, 2 * altura), Image.LANCZOS)
    buffer = io.BytesIO()
    reduzida.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def brasao_na_barra() -> None:
    st.logo(brasao(ALTURA_DO_BRASAO, True), size="large", icon_image=brasao(ALTURA_DO_ICONE, False))
    st.html(ESTILO_DO_BRASAO)


def zoom_dos_botoes() -> None:
    # O script que deixa os botões + e − dos mapas em meio nível (interativo.ZOOM_DOS_BOTOES), uma vez
    # por página, num contêiner escondido, com o invólucro dele: um script ocuparia uma linha vazia no
    # alto da página
    with st.container(key="zoom_dos_botoes"):
        st.html(interativo.ZOOM_DOS_BOTOES, unsafe_allow_javascript=True)


# A previsão não usa nenhum filtro do observado (estado, período, estações), e numa aba ela ficaria
# atrás deles; como página, ela só consulta o Open-Meteo quando alguém a abre. Desde a v0.4.5, uma
# página por assunto nos dois (veja PÁGINAS DO OBSERVADO e PÁGINAS DA PREVISÃO): no observado, o
# Painel, os Mapas interativos e a Localização das estações viraram Mapas, Chuva e Risco de Fogo; na
# previsão, as Estações, os Mapas e os Mapas interativos viraram Mapas, Chuva e Risco de Fogo
lembrar_filtros()
pagina = st.navigation({
    "Observado": [
        st.Page(pagina_mapas, title="Mapas", icon=":material/map:", default=True),
        st.Page(pagina_chuva, title="Chuva", icon=":material/rainy:", url_path="chuva"),
        st.Page(pagina_risco, title="Risco de Fogo", icon=":material/local_fire_department:", url_path="risco-de-fogo"),
        # Os raios só vêm do banco: no Streamlit Cloud, que lê as APIs, a página não aparece
        *([st.Page(pagina_raios, title="Raios", icon=":material/bolt:", url_path="raios")] if fonte.tem_raios() else []),
        # Os rios também: o coletor da ANA grava no banco
        *([st.Page(pagina_rios, title="Rios", icon=":material/water:", url_path="rios")] if fonte.tem_ana() else []),
    ],
    "Previsão (MS)": [
        st.Page(pagina_mapas_previstos, title="Mapas", icon=":material/map:", url_path="previsao-mapas"),
        st.Page(pagina_chuva_prevista, title="Chuva", icon=":material/rainy:", url_path="previsao-chuva"),
        st.Page(pagina_risco_previsto, title="Risco de Fogo", icon=":material/local_fire_department:",
                url_path="previsao-risco-de-fogo"),
        st.Page(pagina_semanas, title="Semanas", icon=":material/date_range:", url_path="previsao-semanas"),
    ],
    # Um grupo só do CICOE (pedido de 26/11/2026): o que ele pediu fica aqui, e não no observado. O
    # "(em desenvolvimento)" fica no nome enquanto a equipe mexe na página (pedido do mesmo dia)
    "CICOE (em desenvolvimento)": [
        st.Page(pagina_camadas, title="Mapa de camadas", icon=":material/layers:", url_path="cicoe-camadas"),
    ],
})
# Os avisos dos dias de raios que terminaram enquanto a página Raios recarregava inteira
for _texto, _icone in st.session_state.pop(AVISOS_DOS_RAIOS, []):
    st.toast(_texto, icon=_icone, duration="long")
# Os plays não voltam tocando: o dos raios fora da página Raios, o do mapa de camadas fora dele e o dos
# rios fora da página Rios
if getattr(pagina, "url_path", "") != "raios":
    st.session_state[TOCANDO_OS_RAIOS] = st.session_state[PLAY_DO_AGORA.tocando] = False
if getattr(pagina, "url_path", "") != "cicoe-camadas":
    st.session_state[PLAY_DAS_CAMADAS.tocando] = False
if getattr(pagina, "url_path", "") != "rios":
    st.session_state[PLAY_DOS_RIOS.tocando] = False
brasao_na_barra()
zoom_dos_botoes()
pagina.run()
# Embaixo da página, onde o trecho vazio não empurra nada; só para quem tem dia na fila
if st.session_state.get(PEDIDOS_DA_SESSAO):
    vigia_dos_pedidos_de_raios()
