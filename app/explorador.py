"""Explorador de séries temporais das estações automáticas do INMET, por estado.

Ferramenta de análise, separada dos produtos: aqui não se gera planilha nem mapa, se olha o dado
para entender tendências e conferir a qualidade da medição. Os produtos continuam sendo gerados
pelo main.py, e nada aqui altera o que eles produzem.

Para abrir:  streamlit run app/explorador.py
"""
import io
import sys
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from pathlib import Path

# O streamlit coloca a pasta do script no sys.path, e não a raiz do projeto
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import altair as alt
import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st
from streamlit.delta_generator import DeltaGenerator
from matplotlib.figure import Figure
from PIL import Image

from app import animacao
from app import boletim
from app import camadas
from app import car
from app import chuva as chuva_calc
from app import dados as coleta
from app import interativo
from app import qualidade
from app import referencia
from app import risco
from app import variaveis
from app.comum import (AJUDA_DO_GEOTIFF_DAS_HORAS, AJUDA_DO_GEOTIFF_DO_RISCO, ALTURA_GRAFICO_DO_RISCO, DPI_GIF,
                       DPI_MAPA, ESTILO_BALAO, FONTE_DOS_EIXOS, FONTE_DOS_ROTULOS, ICONE_BOLETIM, ICONE_ESTACOES,
                       ICONE_GIF, MAPAS_DO_PERIODO_NO_RISCO, MODOS_DA_CHUVA, MODOS_GRAFICO, NAVEGAR_NO_GRAFICO,
                       PONTOS_NO_RELEVO, VISTAS_DO_MAPA, _com_coordenadas, _eixo_do_tempo, _estilo_da_linha_do_tempo,
                       _quando_no_balao, ana_sem_pluviometro, barra_de_escala, barra_no_mapa, base_cartografica,
                       botao_do_boletim, botao_do_geotiff, botao_do_png, cabecalho_do_imovel, camada_superficie,
                       carregar_chuva_ana, carregar_chuva_cemaden, carregar_estacoes, carregar_leituras,
                       cartao_do_painel, celulas_dele, celulas_do_ponto, chave_do_mapa, com_o_maior_do_grupo,
                       como_do_estado, contornos_interativos, coordenadas_das_celulas, coordenadas_dos_mapas,
                       credito_das_redes, da_rede, desenhar, devolvidas_da_chuva, dica_do_painel, escala_no_mapa,
                       estacoes_da_ana, estacoes_do_cemaden, estacoes_no_mapa, estacoes_vizinhas, estilo_do_menu,
                       filtros_do_mapa, gaveta_das_retiradas, geotiff_da_grade, grade_do_geotiff, grade_do_ponto,
                       grafico, imagem_na_caixa, imovel_da_barra, inteiro_br, janela_do_periodo, juntas,
                       legenda_do_risco, mais_perto_do_centro, malha_fina, mapa_e_painel, mapa_interativo,
                       menu_de_baixar, na_tabela, niveis_da_escala, niveis_das_horas, nome_do_geotiff,
                       nota_das_retiradas, numeros_da_chuva, numeros_da_variavel, numeros_do_painel, numeros_do_risco,
                       paineis_dos_imoveis, ponto_clicado, retiradas_da_variavel, risco_avaliado, risco_na_tabela,
                       sem_lista_de_estacoes, sem_token, texto_do_periodo, visao_inicial)
from app.paginas.camadas import PLAY_DAS_CAMADAS, pagina_camadas
from app.paginas.previsao import pagina_chuva_prevista, pagina_mapas_previstos, pagina_risco_previsto, pagina_semanas
from app.paginas.raios import (AVISOS_DOS_RAIOS, PEDIDOS_DA_SESSAO, PLAY_DO_AGORA, TOCANDO_OS_RAIOS, pagina_raios,
                               vigia_dos_pedidos_de_raios)
from app.paginas.rios import PLAY_DOS_RIOS, pagina_rios
from modulos import config, fonte, geotiff, gpkg, mapas, paletas, retiradas
from modulos.produtos import risco_fogo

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
AJUDA_DAS_ESTACOES = ("Os pontos das estações que fizeram o mapa, com o valor de cada uma, em SIRGAS 2000 (EPSG:4674) "
                      "como o GeoTIFF: é pôr a camada sobre ele no QGIS ou no ArcGIS. Vêm também as estações dos "
                      "estados vizinhos, que firmam a borda (coluna uf). No QGIS a camada abre com os pontos pretos "
                      "de borda branca dos mapas; os rótulos com o valor já vêm prontos, é só ligá-los.")
METODO_DO_RISCO = ("Regra 30-30-30: temperatura, umidade e rajada das estações interpoladas separadas (IDW) na grade "
                   "dos produtos (~8 km), e a regra aplicada célula a célula; nos pixels, pelo vizinho mais próximo")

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


# Na gaveta da página Chuva, nas outras janelas, para ninguém procurar a seção da regra (pedido da
# equipe, 02/12/2026)
SEM_A_REGRA_DA_CHUVA = ("A regra da chuva, que tira sozinha a estação com falha, só roda nas janelas de 96 h, "
                        "mensal e do período.")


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


def nota_do_grupo(valores: pd.Series, nome: str, uf: str) -> str:
    # Sob o mapa de chuva da tela: quantas estações o agrupamento deixou sem ponto, por estarem perto
    # de uma com mais chuva
    pontos = _com_coordenadas(valores, nome, uf)
    sem_ponto = len(pontos) - len(mapas.o_maior_de_cada_grupo(pontos, nome, config.AGRUPAR_CHUVA_KM))
    return (f" Estações a até {config.AGRUPAR_CHUVA_KM:g} km umas das outras mostram só o maior valor "
            f"({sem_ponto} ficaram sem ponto)." if sem_ponto else "")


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


# =====================================================
# MAPAS INTERATIVOS (pydeck)
# =====================================================
def _navegar_e_apontar(campo: str) -> tuple[alt.Parameter, alt.Parameter]:
    return (alt.selection_interval(bind="scales", encodings=["x"], zoom="wheel![event.shiftKey]"),
            alt.selection_point(fields=[campo], nearest=True, on="pointerover", empty=False))


def _regua_do_instante(base: alt.Chart, apontar: alt.Parameter, balao: list) -> alt.Chart:
    return (base.mark_rule(color="#9a9a9a", strokeWidth=1)
            .encode(opacity=alt.condition(apontar, alt.value(0.5), alt.value(0)), tooltip=balao)
            .add_params(apontar))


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
LOCALIZACAO = "Localização das estações"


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
# A LOCALIZAÇÃO DAS ESTAÇÕES (PÁGINA MAPAS DO OBSERVADO)
# =====================================================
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
# O QUE VALE PARA TODAS AS PÁGINAS: OS FILTROS LEMBRADOS, O BRASÃO, O ZOOM E A NAVEGAÇÃO
# =====================================================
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
