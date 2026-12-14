"""Os mapas interativos do observado (pydeck): o que vai em cada camada, sem tela.

A conta é a dos mapas do boletim (o IDW e a regra 30-30-30 de modulos/); daqui sai só a forma de
mostrar: a superfície como imagem sobre o mapa, as estações como pontos com balão, os limites dos
municípios, e uma grade invisível que dá o valor interpolado em qualquer ponto do estado. Tudo
local: nenhuma camada pede mapa de fundo à internet.
"""
import io
import json
import math
from dataclasses import dataclass
from urllib.parse import quote

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from PIL import Image

from app import risco, superficie, variaveis
from modulos import calculos, config
from modulos.produtos import risco_fogo

OPACIDADE = 0.78
COR_DA_ESTACAO = [25, 25, 25, 215]   # nas variáveis contínuas o ponto é escuro: a cor é da superfície
# O quadrado da célula clicada, a 50% (a pedido da equipe). No risco, ciano: vermelho se confundiria
# com o risco alto
COR_DO_PONTO_ESCOLHIDO = [229, 57, 53]
COR_DO_PONTO_ESCOLHIDO_NO_RISCO = [0, 229, 255]
# Os pluviômetros do CEMADEN no mapa da chuva: laranja, que não se confunde com o azul da chuva nem com
# o ponto escuro do INMET
COR_DO_CEMADEN = [245, 124, 0]
# As telemétricas da ANA: roxo, pelo mesmo motivo, e longe do laranja do CEMADEN
COR_DA_ANA = [123, 31, 162]
# O que toda camada de estações leva: posição, cor, o texto sobre o ponto e o balão
COLUNAS_DOS_PONTOS = ["Estação", "Longitude", "Latitude", "cor", "rotulo", "titulo", "detalhe"]
# Um estilo de mapa sem fonte nenhuma, só a cor de fundo, num endereço "data:" que o navegador lê sem
# ir à rede. Sem estilo, o Streamlit põe o mapa de fundo da Carto, buscado na internet; e ele só aceita
# o estilo como endereço, e não como dicionário (visto em 15/10/2026)
ESTILO_SEM_FUNDO = "data:application/json," + quote(json.dumps(
    {"version": 8, "sources": {},
     "layers": [{"id": "fundo", "type": "background", "paint": {"background-color": "#eef0f2"}}]}))
COLUNA_DO_MUNICIPIO = "Municipio"   # a dos shapefiles simplificados de shp/
# O Streamlit escapa o HTML dos campos do balão (visto na 1.64): um "<br/>" vindo do dado aparece
# escrito. A quebra vai como "\n", e o modelo do balão, que não é escapado, a respeita com pre-line
QUEBRA = "\n"
# O balão, no estilo que a equipe escolheu (07/12/2026): escuro, com uma faixa à esquerda. No risco,
# a faixa tem a cor do nível, que vem no campo "borda" de cada objeto. Nas camadas sem esse campo, o
# Streamlit deixa o "{borda}" escrito no estilo, o navegador ignora a cor inválida, e a faixa fica
# na cor neutra
COR_DA_FAIXA = "#5b6573"
ESTILO_DO_BALAO = {"backgroundColor": "#1f2329", "color": "#e4e6ea", "padding": "0", "fontSize": "13px",
                   "lineHeight": "1.5", "maxWidth": "380px", "borderRadius": "0"}


def balao(corpo: str) -> dict:
    return {"html": f"<div style='padding: 8px 12px; border-left: 5px solid {COR_DA_FAIXA}; "
                    f"border-left-color: {{borda}}'>{corpo}</div>",
            "style": ESTILO_DO_BALAO}


BALAO = balao("<b style='color: #ffffff; font-size: 14px'>{titulo}</b>"
              "<div style='white-space: pre-line'>{detalhe}</div>")

# O zoom dos mapas navegáveis em passos menores (pedido de 14/12/2026). No padrão do deck.gl, um clique
# da roda do mouse aproximava 0,55 nível de uma vez, e os botões + e − do Streamlit, um nível inteiro (o
# mapa dobrava). Agora a roda anda ~0,32 nível por clique, deslizando, e os botões e as teclas + e −,
# meio nível. O deck.gl multiplica a escala do mapa por 2/(1 + e^(−|roda × velocidade|)), entre 1 e 2
VELOCIDADE_DA_RODA = 0.005      # a do deck.gl é 0,01
PASSO_DO_ZOOM = 0.5             # níveis, nos botões e no teclado
CONTROLE = {"scrollZoom": {"speed": VELOCIDADE_DA_RODA, "smooth": True},
            "keyboard": {"zoomSpeed": 2 ** PASSO_DO_ZOOM}}
LINHA_DA_RODA = 40              # px de cada "linha" de roda, para o deck.gl


def roda_do_passo(passo: float = PASSO_DO_ZOOM, velocidade: float = VELOCIDADE_DA_RODA) -> float:
    # Os px de roda que o deck.gl converte em `passo` níveis de zoom (passo < 1)
    return -math.log(2 / 2 ** passo - 1) / velocidade


# Os botões + e − são do Streamlit, que não deixa mudar o passo deles: o script os intercepta antes e,
# no lugar, gira a roda no meio do mapa o bastante para meio nível. Em linhas, e não em px, porque o
# deck.gl divide os px pela densidade da tela no Firefox. Se o Streamlit mudar os botões, o script não
# os acha mais, e eles voltam ao nível inteiro
ZOOM_DOS_BOTOES = """<style>
[data-testid="stLayoutWrapper"]:has(> .st-key-zoom_dos_botoes), .st-key-zoom_dos_botoes {display: none}
</style>
<script>
(() => {
  if (window.zoomDosBotoes) return;
  window.zoomDosBotoes = true;
  addEventListener("click", (evento) => {
    const botao = evento.target.closest?.("[data-testid='stDeckGlJsonChartZoomButton'] button");
    const mais = botao?.classList.contains("mapboxgl-ctrl-zoom-in");
    if (!botao || (!mais && !botao.classList.contains("mapboxgl-ctrl-zoom-out"))) return;
    const tela = botao.closest("[data-testid='stDeckGlJsonChart']")?.querySelector("canvas#deckgl-overlay");
    if (!tela) return;
    evento.stopPropagation();
    evento.preventDefault();
    const caixa = tela.getBoundingClientRect();
    tela.dispatchEvent(new WheelEvent("wheel", {
      deltaY: (mais ? -1 : 1) * LINHAS, deltaMode: WheelEvent.DOM_DELTA_LINE, bubbles: true, cancelable: true,
      clientX: caixa.x + caixa.width / 2, clientY: caixa.y + caixa.height / 2}));
  }, true);
})();
</script>""".replace("LINHAS", f"{roda_do_passo() / LINHA_DA_RODA:.4f}")
# As três medidas da regra, na ordem de risco_fogo.condicoes_atendidas, com o limiar de cada uma
MEDIDAS_DO_RISCO = {
    "TEM_MAX": ("Temperatura máxima", "°C", config.LIMIAR_TEMP_MAX),
    "UMD_MIN": ("Umidade mínima", "%", config.LIMIAR_UMIDADE_MIN),
    "rajada_kmh": ("Rajada", "km/h", config.LIMIAR_RAJADA),
}
# As mesmas no formato das linhas do balão: a coluna, o nome, a unidade, o limiar e as casas
MEDIDAS_OBSERVADAS_DO_RISCO = tuple((coluna, nome, unidade, limiar, 0 if coluna == "UMD_MIN" else 1)
                                    for coluna, (nome, unidade, limiar) in MEDIDAS_DO_RISCO.items())
# As três na previsão: o modelo dá o valor da hora cheia, e não a máxima e a mínima dentro da hora,
# como a estação
MEDIDAS_PREVISTAS_DO_RISCO = (
    ("temperatura", "Temperatura", "°C", config.LIMIAR_TEMP_MAX, 1),
    ("umidade", "Umidade", "%", config.LIMIAR_UMIDADE_MIN, 0),
    ("rajada", "Rajada", "km/h", config.LIMIAR_RAJADA, 1),
)


def rgba(cor: str, alfa: int = 255) -> list[int]:
    cor = cor.lstrip("#")
    return [int(cor[i:i + 2], 16) for i in (0, 2, 4)] + [alfa]


def _como_uri(imagem: np.ndarray) -> str:
    arquivo = io.BytesIO()
    Image.fromarray(imagem, mode="RGBA").save(arquivo, format="PNG")
    return superficie.como_uri(arquivo.getvalue())


def na_malha_fina(grade: np.ndarray, forma: tuple[int, int]) -> np.ndarray:
    # A grade do cálculo (a dos produtos) levada à malha fina do mapa pelo vizinho mais próximo
    grade = np.asarray(grade, dtype=float)
    linhas = np.rint(np.linspace(0, grade.shape[0] - 1, forma[0])).astype(int)
    colunas = np.rint(np.linspace(0, grade.shape[1] - 1, forma[1])).astype(int)
    return grade[np.ix_(linhas, colunas)]


def imagem_de_classes(grade: np.ndarray, dentro_fino: np.ndarray, cores: list[str] = config.CORES_RISCO,
                      opacidade: float = OPACIDADE) -> str:
    # Sem inventar nível entre as classes; o recorte pelo estado é o da malha fina, sem degraus na divisa
    fina = na_malha_fina(grade, dentro_fino.shape)
    validos = dentro_fino & ~np.isnan(fina)
    paleta = np.array([rgba(cor, int(255 * opacidade)) for cor in cores], dtype=np.uint8)
    imagem = paleta[np.where(validos, fina, 0).astype(int).clip(0, len(cores) - 1)]
    imagem[~validos] = 0
    return _como_uri(np.flipud(imagem))   # a primeira linha da imagem é o norte; a grade começa no sul


def _numero(valor: float, casas: int = 1, com_sinal: bool = False) -> str:
    # Com sinal nas anomalias: +1,2 °C é uma semana mais quente que o normal
    return f"{valor:{'+' if com_sinal else ''}.{casas}f}".replace(".", ",")


def _numero_perto_do_limiar(valor: float, casas: int, limiar: float) -> str:
    # O valor interpolado arredondado em cima do limiar não diria de que lado ele está: 29,96 °C
    # sairia "30,0" ao lado de um ✘. Nesse caso vão mais casas, até ficar claro
    while casas < 3 and round(valor, casas) == limiar != valor:
        casas += 1
    return _numero(valor, casas)


def _condicao(medida: tuple, valor: float, atendida: bool) -> str:
    _, nome, unidade, limiar, casas = medida
    return f"{'✔' if atendida else '✘'} {nome}: {_numero_perto_do_limiar(valor, casas, limiar)} {unidade}"


def _borda(niveis) -> list[str]:
    return [config.CORES_RISCO[int(nivel)] for nivel in niveis]


def da_camada(celulas: pd.DataFrame) -> pd.DataFrame:
    # O que a grade do mouse leva ao navegador: COLUNAS_DA_CAMADA e, no risco, a cor da faixa do balão
    return celulas[COLUNAS_DA_CAMADA + (["borda"] if "borda" in celulas else [])]


def _detalhe_da_hora(linha: pd.Series, medidas: tuple) -> str:
    return QUEBRA.join(_condicao(medida, linha[medida[0]], linha[atendida])
                       for medida, atendida in zip(medidas, risco_fogo.COLUNAS_CONDICOES))


def pontos_de_risco(estacoes: pd.DataFrame, coluna: str, legenda: str,
                    medidas: tuple = MEDIDAS_OBSERVADAS_DO_RISCO) -> pd.DataFrame:
    # Uma linha por estação: a posição, a cor do nível e o texto do balão. Com as condições (hora a
    # hora, e por dia as da pior hora, com a hora) o balão traz as três medidas; no período, só o
    # nível, que junta horas de dias diferentes
    tabela = estacoes.dropna(subset=[coluna]).copy()
    if tabela.empty:
        return pd.DataFrame(columns=COLUNAS_DOS_PONTOS + ["borda"])
    niveis = tabela[coluna].astype(int)
    tabela["cor"] = [rgba(config.CORES_RISCO[nivel]) for nivel in niveis]
    tabela["rotulo"] = niveis.astype(str)
    tabela["titulo"] = tabela["Estação"]
    tabela["borda"] = _borda(niveis)
    com_condicoes = set(risco_fogo.COLUNAS_CONDICOES) | {medida[0] for medida in medidas} <= set(tabela.columns)
    com_hora = risco.COLUNA_DA_PIOR_HORA in tabela
    detalhes = []
    for nivel, (_, linha) in zip(niveis, tabela.iterrows()):
        texto = f"{legenda}: {config.ROTULOS_RISCO[nivel]}"
        if com_condicoes:
            texto += (f" ({nivel} de 3)" + (f", às {linha[risco.COLUNA_DA_PIOR_HORA]}" if com_hora else "")
                      + QUEBRA + _detalhe_da_hora(linha, medidas))
        detalhes.append(texto)
    tabela["detalhe"] = detalhes
    return tabela[COLUNAS_DOS_PONTOS + ["borda"]].reset_index(drop=True)


def pontos_de_valores(pontos: pd.DataFrame, coluna: str, legenda: str, unidade: str, casas: int,
                      com_sinal: bool = False) -> pd.DataFrame:
    # As variáveis contínuas (a chuva): o ponto escuro, o valor escrito sobre ele e no balão
    tabela = pontos.dropna(subset=[coluna]).copy()
    if tabela.empty:
        return pd.DataFrame(columns=COLUNAS_DOS_PONTOS)
    texto = tabela[coluna].map(lambda valor: _numero(valor, casas, com_sinal))
    tabela["cor"] = [COR_DA_ESTACAO] * len(tabela)
    tabela["rotulo"] = texto
    tabela["titulo"] = tabela["Estação"]
    tabela["detalhe"] = f"{legenda}: " + texto + f" {unidade}"
    return tabela[COLUNAS_DOS_PONTOS].reset_index(drop=True)


def pontos_do_cemaden(pontos: pd.DataFrame, coluna: str, legenda: str, unidade: str, casas: int) -> pd.DataFrame:
    # Os pluviômetros do CEMADEN no mapa da chuva: entram na superfície como as estações do INMET, e
    # o ponto é laranja para se ver de que rede cada um é
    return _pontos_da_rede(pontos, coluna, legenda, unidade, casas, COR_DO_CEMADEN, "Pluviômetro do CEMADEN")


def pontos_da_ana(pontos: pd.DataFrame, coluna: str, legenda: str, unidade: str, casas: int) -> pd.DataFrame:
    # As telemétricas da ANA no mapa da chuva, como as do CEMADEN, em roxo
    return _pontos_da_rede(pontos, coluna, legenda, unidade, casas, COR_DA_ANA, "Telemétrica da ANA")


def _pontos_da_rede(pontos: pd.DataFrame, coluna: str, legenda: str, unidade: str, casas: int, cor: list[int],
                    rede: str) -> pd.DataFrame:
    tabela = pontos_de_valores(pontos, coluna, legenda, unidade, casas)
    if tabela.empty:
        return tabela
    tabela["cor"] = [[*cor, 235]] * len(tabela)
    tabela["detalhe"] = tabela["detalhe"] + QUEBRA + rede
    return tabela


# Os contornos vão inteiros ao navegador a cada quadro, e no play do mapa de camadas eram ~10 dos ~12 MB
# do deck (04/12/2026). Com 4 casas decimais (~11 m), sem a altitude zero que o shapefile dos
# municípios traz e com o estado simplificado a ~30 m (de 18,9 mil para 8 mil vértices; os municípios
# já vêm simplificados a ~100 m de shp/), e o JSON compacto de camadas.Deck, ficam em ~1,1 MB
CASAS_DOS_CONTORNOS = 4
TOLERANCIA_DO_ESTADO = 0.0003


def leve(contornos: gpd.GeoSeries, tolerancia: float = 0.0) -> gpd.GeoSeries:
    geometrias = shapely.force_2d(np.asarray(contornos))
    if tolerancia:
        geometrias = shapely.simplify(geometrias, tolerancia, preserve_topology=True)
    return gpd.GeoSeries(shapely.transform(geometrias, lambda xy: np.round(xy, CASAS_DOS_CONTORNOS)),
                         index=contornos.index, crs=contornos.crs)


def estado(base) -> dict:
    return gpd.GeoDataFrame(geometry=leve(base.uf.geometry, TOLERANCIA_DO_ESTADO)).__geo_interface__


def municipios(base) -> dict:
    # Os limites, com o nome no balão (os mesmos campos do balão das estações)
    return gpd.GeoDataFrame({"titulo": base.municipios[COLUNA_DO_MUNICIPIO], "detalhe": "Município"},
                            geometry=leve(base.municipios.geometry)).__geo_interface__


RUMOS = ["N", "NE", "L", "SE", "S", "SO", "O", "NO"]


def rumo(graus: float) -> str:
    return RUMOS[int((graus % 360 + 22.5) // 45) % 8]


def com_direcao(pontos: pd.DataFrame, direcoes: pd.Series) -> pd.DataFrame:
    # O vento leva a direção: no balão, de onde ele sopra; na seta, para onde vai. A seta é o
    # caractere "↑" (o norte), e o TextLayer gira no sentido anti-horário
    tabela = pontos.copy()
    graus = tabela["Estação"].map(direcoes)
    tabela["angulo"] = -((graus + 180) % 360)
    tabela["detalhe"] = [detalhe + (f"{QUEBRA}de {direcao:.0f}° ({rumo(direcao)})" if pd.notna(direcao) else "")
                         for detalhe, direcao in zip(tabela["detalhe"], graus)]
    return tabela


# =====================================================
# O VALOR EM QUALQUER PONTO DO ESTADO
# =====================================================
# A grade que responde ao mouse é a dos produtos (cerca de 8 km em MS). A superfície desenhada é
# mais fina, mas uma célula por pixel pesaria demais no navegador: o ponto lido é o centro da
# célula, e o número é o IDW das estações ali, o mesmo que pinta o mapa
COLUNAS_DA_CAMADA = ["celula", "Longitude", "Latitude", "titulo", "detalhe"]


@dataclass(frozen=True)
class GradeDoPonto:
    lon: np.ndarray
    lat: np.ndarray
    dentro: np.ndarray
    municipio: np.ndarray
    meio_passo: tuple[float, float]   # meia célula, em graus de longitude e de latitude

    @property
    def centro(self) -> tuple[float, float]:
        # O mesmo da superfície (as duas grades cobrem o mesmo recorte): é ele que fixa a projeção
        # do IDW, e com ele o número do ponto bate com a cor do mapa
        return float(np.mean(self.lon)), float(np.mean(self.lat))


def grade_do_ponto(base, resolucao: int = config.RESOLUCAO_GRADE) -> GradeDoPonto:
    recorte = base.recorte
    lon, lat = calculos.criar_grade(recorte.limites, resolucao)
    municipio = np.full(lon.shape, "", dtype=object)
    for nome, forma in zip(base.municipios[COLUNA_DO_MUNICIPIO], base.municipios.geometry):
        municipio[shapely.contains_xy(forma, lon, lat)] = nome
    oeste, leste, sul, norte = recorte.limites
    meio_passo = ((leste - oeste) / (resolucao - 1) / 2, (norte - sul) / (resolucao - 1) / 2)
    return GradeDoPonto(lon, lat, shapely.contains_xy(base.uf.geometry.union_all(), lon, lat),
                        municipio, meio_passo)


def direcao_interpolada(entrada: pd.DataFrame, coluna: str, direcoes: pd.Series, lon_grade, lat_grade) -> np.ndarray:
    # O rumo não se interpola como número: entre 350° e 10° a média daria 180°, o rumo oposto. Vão
    # para o IDW as componentes leste e norte do vento de cada estação, e o rumo sai delas
    com_rumo = entrada.assign(_graus=entrada["Estação"].map(direcoes)).dropna(subset=["_graus", coluna])
    if com_rumo.empty:
        return np.full(np.shape(lon_grade), np.nan)
    radianos = np.deg2rad(com_rumo["_graus"].to_numpy(dtype=float))
    leste, norte = (calculos.interpolar_idw(com_rumo["Longitude"], com_rumo["Latitude"],
                                            com_rumo[coluna].to_numpy(dtype=float) * componente(radianos),
                                            lon_grade, lat_grade, config.IDW_VIZINHOS, config.IDW_POTENCIA)
                    for componente in (np.sin, np.cos))
    graus = np.degrees(np.arctan2(leste, norte)) % 360
    return np.where(np.hypot(leste, norte) < 1e-9, np.nan, graus)


def texto_do_ponto(nome: str, valor: float, unidade: str, casas: int, graus: float,
                   mais_proxima: str, km: float) -> str:
    texto = f"{nome}: {_numero(valor, casas)} {unidade} (interpolado)"
    if pd.notna(graus):
        texto += f"{QUEBRA}de {graus:.0f}° ({rumo(graus)})"
    return texto + f"{QUEBRA}Estação mais próxima: {mais_proxima}, a {km:.0f} km"


def celulas_do_ponto(grade: GradeDoPonto, entrada: pd.DataFrame, coluna: str, unidade: str, casas: int,
                     direcoes: pd.Series | None = None) -> pd.DataFrame:
    # Uma linha por célula dentro do estado, com o valor e o texto do balão. Ficam também os números
    # soltos, para o painel do clique: a camada leva ao navegador só COLUNAS_DA_CAMADA
    entrada = entrada.dropna(subset=[coluna])
    if entrada.empty:
        return pd.DataFrame(columns=COLUNAS_DA_CAMADA + ["valor", "graus", "mais_proxima", "km"])
    lons, lats = entrada["Longitude"].to_numpy(dtype=float), entrada["Latitude"].to_numpy(dtype=float)
    dentro = np.flatnonzero(grade.dentro)

    def no_estado(matriz):
        return np.ravel(matriz)[dentro]

    valores = no_estado(calculos.interpolar_idw(lons, lats, entrada[coluna].to_numpy(dtype=float),
                                                grade.lon, grade.lat, config.IDW_VIZINHOS, config.IDW_POTENCIA))
    indices, distancias = (no_estado(matriz) for matriz in calculos.mais_proxima(lons, lats, grade.lon, grade.lat))
    graus = (no_estado(direcao_interpolada(entrada, coluna, direcoes, grade.lon, grade.lat))
             if direcoes is not None and not direcoes.empty else np.full(len(dentro), np.nan))
    nomes = entrada["Estação"].to_numpy()[indices]
    return pd.DataFrame({
        "celula": dentro,
        "Longitude": np.round(no_estado(grade.lon), 4),
        "Latitude": np.round(no_estado(grade.lat), 4),
        "titulo": [municipio or "Ponto no mapa" for municipio in no_estado(grade.municipio)],
        "detalhe": [texto_do_ponto(coluna, valor, unidade, casas, grau, nome, km)
                    for valor, grau, nome, km in zip(valores, graus, nomes, distancias)],
        "valor": valores, "graus": graus, "mais_proxima": nomes, "km": distancias,
    })


def _no_estado(grade: GradeDoPonto, matriz) -> np.ndarray:
    return np.ravel(matriz)[np.flatnonzero(grade.dentro)]


def _celulas(grade: GradeDoPonto, detalhes: list[str], **colunas) -> pd.DataFrame:
    return pd.DataFrame({
        "celula": np.flatnonzero(grade.dentro),
        "Longitude": np.round(_no_estado(grade, grade.lon), 4),
        "Latitude": np.round(_no_estado(grade, grade.lat), 4),
        "titulo": [municipio or "Ponto no mapa" for municipio in _no_estado(grade, grade.municipio)],
        "detalhe": detalhes, **colunas,
    })


def celulas_da_grade(grade: GradeDoPonto, campo: np.ndarray, nome: str, unidade: str, casas: int, origem: str,
                     graus: np.ndarray | None = None, com_sinal: bool = False) -> pd.DataFrame:
    # Na previsão o valor de cada célula já vem pronto, da superfície do modelo (a mesma que pinta o
    # mapa), e não do IDW das estações. `origem` diz de onde ele vem: o modelo e a grade dele
    valores = _no_estado(grade, campo)
    graus = _no_estado(grade, graus) if graus is not None else np.full(len(valores), np.nan)
    detalhes = []
    for valor, grau in zip(valores, graus):
        texto = (f"{nome}: {_numero(valor, casas, com_sinal)} {unidade}" if pd.notna(valor)
                 else f"{nome}: sem valor")
        if pd.notna(grau):
            texto += f"{QUEBRA}de {grau:.0f}° ({rumo(grau)})"
        detalhes.append(texto + QUEBRA + origem)
    return _celulas(grade, detalhes, valor=valores, graus=graus)


def _linhas_do_dia(medidas: list[np.ndarray], horas: list[str], legenda: str, definicoes: tuple,
                   sufixo: str) -> tuple[list[list[str]], np.ndarray, np.ndarray]:
    # As linhas do balão de cada célula num mapa por dia: o pior nível, com a hora em que ele veio e
    # as três medidas dela (risco.pior_hora_das_celulas), e as horas em risco alto. `medidas` são as
    # três de cada hora, (horas, células), e `horas` o rótulo de cada uma
    indice, nivel, *no_pior = risco.pior_hora_das_celulas(*medidas)
    atendidas = risco_fogo.condicoes_atendidas(*no_pior)
    altas = (risco_fogo.contar_condicoes(*medidas) == risco_fogo.NIVEL_ALTO).sum(axis=0)
    linhas = []
    for celula, valor in enumerate(nivel):
        linhas.append([f"{legenda}: {config.ROTULOS_RISCO[valor]} ({valor} de 3{sufixo}), às {horas[indice[celula]]}",
                       *(_condicao(definicao, medida[celula], atendida[celula])
                         for definicao, medida, atendida in zip(definicoes, no_pior, atendidas)),
                       f"Horas em risco alto: {int(altas[celula])}"])
    return linhas, nivel, altas


def celulas_do_risco_do_dia(grade: GradeDoPonto, horas: list[str], campos: list[np.ndarray], legenda: str,
                            origem: str) -> pd.DataFrame:
    # O risco previsto de um dia em cada célula, nos dois mapas (o pior nível e as horas em risco
    # alto): o pior nível, a hora dele com as três medidas, com ✔ e ✘, e as horas em risco alto.
    # `campos` são a temperatura, a umidade e a rajada de cada hora na grade, (horas, linhas, colunas)
    medidas = [np.asarray(campo)[:, grade.dentro] for campo in campos]
    linhas, nivel, altas = _linhas_do_dia(medidas, horas, legenda, MEDIDAS_PREVISTAS_DO_RISCO, "")
    return _celulas(grade, [QUEBRA.join(linha + [origem]) for linha in linhas], nivel=nivel,
                    valor=altas.astype(float), borda=_borda(nivel))


def celulas_do_risco_da_hora(grade: GradeDoPonto, campos: list[np.ndarray], legenda: str, origem: str) -> pd.DataFrame:
    # O risco previsto numa hora: o nível de cada célula e as três medidas que o deram, com ✔ e ✘, como
    # no balão do observado. Os ✔ somam o nível
    medidas = [_no_estado(grade, campo) for campo in campos]
    atendidas = risco_fogo.condicoes_atendidas(*medidas)
    niveis = sum(atendida.astype(int) for atendida in atendidas)
    detalhes = []
    for indice, nivel in enumerate(niveis):
        linhas = [f"{legenda}: {config.ROTULOS_RISCO[nivel]} ({nivel} de 3, interpolado)"]
        linhas += [_condicao(definicao, medida[indice], atendida[indice])
                   for definicao, medida, atendida in zip(MEDIDAS_PREVISTAS_DO_RISCO, medidas, atendidas)]
        detalhes.append(QUEBRA.join(linhas + [origem]))
    return _celulas(grade, detalhes, nivel=niveis, valor=niveis.astype(float), borda=_borda(niveis))


# O relevo (o mapa em 3D): cada célula da grade do ponto vira um bloco com a altura do valor,
# pintado como a superfície. O topo da escala sobe 100 km, um oitavo da largura de MS: é a altura
# do protótipo que a equipe escolheu (a chuva do mês, com 300 mm no topo)
ALTURA_DO_TETO = 100_000
OPACIDADE_DO_RELEVO = 0.92
METROS_POR_GRAU = 111_319.5   # no equador; o grau de longitude encolhe com o cosseno da latitude
COLUNAS_DO_RELEVO = ["Longitude", "Latitude", "cor", "altura"]


def metros_por_unidade(niveis, medidas: pd.Series) -> float:
    # Com a escala fixa, o topo dela: 20 mm têm a mesma altura em qualquer instante, como têm a
    # mesma cor. Ajustada ao dado, o maior valor medido
    teto = float(np.max(niveis)) if niveis is not None else float(medidas.max())
    return ALTURA_DO_TETO / teto if teto > 0 else 0.0


def lado_do_bloco(grade: GradeDoPonto) -> float:
    # O bloco é um quadrado em metros, e a célula é em graus: o grau de longitude encolhe para o
    # sul. O lado cobre a célula no norte do recorte, onde ela é mais larga, para não abrir fresta
    # entre os blocos; no sul eles se sobrepõem um pouco, sem que se veja
    dx, dy = grade.meio_passo
    norte = float(np.max(grade.lat))
    return 2 * max(dx * np.cos(np.radians(norte)), dy) * METROS_POR_GRAU


def relevo(celulas: pd.DataFrame, paleta: str, niveis, medidas: pd.Series, por_unidade: float) -> pd.DataFrame:
    # Uma linha por célula, na ordem de `celulas`: a cor da superfície e a altura. Abaixo da
    # primeira classe a célula fica no chão, branca, como no mapa plano
    valores = celulas["valor"].to_numpy(dtype=float)
    pintura, vazio = superficie.cores(valores, paleta, niveis, medidas, OPACIDADE_DO_RELEVO)
    pintada = ~np.isnan(valores)
    sobe = pintada if vazio is None else pintada & ~vazio
    return pd.DataFrame({
        "Longitude": celulas["Longitude"].to_numpy(), "Latitude": celulas["Latitude"].to_numpy(),
        "cor": pintura.tolist(), "altura": np.where(sobe, np.nan_to_num(valores) * por_unidade, 0.0),
        "pintada": pintada})


def metros_por_nivel(cores: list[str] = config.CORES_RISCO) -> float:
    # Nas classes (o risco), um degrau por nível, com o mais alto no topo
    return ALTURA_DO_TETO / (len(cores) - 1)


def relevo_de_classes(celulas: pd.DataFrame, cores: list[str] = config.CORES_RISCO) -> pd.DataFrame:
    # O mesmo formato de `relevo`, com a altura e a cor do nível de cada célula. O nível 0 fica no
    # chão, mas pintado, como no mapa plano
    nivel = celulas["nivel"].to_numpy(dtype=int)
    paleta = [rgba(cor, int(255 * OPACIDADE_DO_RELEVO)) for cor in cores]
    return pd.DataFrame({
        "Longitude": celulas["Longitude"].to_numpy(), "Latitude": celulas["Latitude"].to_numpy(),
        "cor": [paleta[valor] for valor in nivel], "altura": nivel * metros_por_nivel(cores),
        "pintada": np.ones(len(nivel), dtype=bool)})


def celulas_do_risco(grade: GradeDoPonto, niveis: np.ndarray, legenda: str, estacoes: pd.DataFrame,
                     com_medidas: bool, horas_alto: np.ndarray | None = None,
                     por_hora: pd.DataFrame | None = None) -> pd.DataFrame:
    # O nível de cada célula é o que pinta o mapa. Hora a hora, o balão traz as três medidas
    # interpoladas que o deram: as mesmas estações e o mesmo IDW de risco_fogo.grade_da_hora, então
    # os ✔ somam o nível. Por dia, `por_hora` são as estações de cada hora do dia (a hora local na
    # coluna "hora"), e o balão traz as três medidas da pior hora, refeitas do mesmo jeito, com as
    # horas em risco alto. No período o nível junta horas de dias diferentes, e no lugar das medidas
    # vão só as horas em risco alto
    dentro = np.flatnonzero(grade.dentro)
    if estacoes.empty or len(dentro) == 0:
        return pd.DataFrame(columns=COLUNAS_DA_CAMADA + ["nivel", "mais_proxima", "km", "borda"])
    lons, lats = estacoes["Longitude"].to_numpy(dtype=float), estacoes["Latitude"].to_numpy(dtype=float)

    def no_estado(matriz):
        return np.ravel(matriz)[dentro]

    def medidas_de(pontos: pd.DataFrame) -> list[np.ndarray]:
        return [no_estado(calculos.interpolar_idw(pontos["Longitude"].to_numpy(dtype=float),
                                                  pontos["Latitude"].to_numpy(dtype=float),
                                                  pontos[coluna].to_numpy(dtype=float), grade.lon, grade.lat,
                                                  config.IDW_VIZINHOS, config.IDW_POTENCIA))
                for coluna in MEDIDAS_DO_RISCO]

    nivel = no_estado(niveis).astype(int)
    if por_hora is not None and not por_hora.empty:
        rotulos, das_horas = [], []
        for hora, da_hora in por_hora.groupby("hora", sort=True):
            rotulos.append(f"{hora:%H:%M}")
            das_horas.append(medidas_de(da_hora))
        linhas, _, _ = _linhas_do_dia([np.stack(serie) for serie in zip(*das_horas)], rotulos, legenda,
                                      MEDIDAS_OBSERVADAS_DO_RISCO, ", interpolado")
    else:
        linhas = [[f"{legenda}: {config.ROTULOS_RISCO[valor]} ({valor} de 3, interpolado)"] for valor in nivel]
        if com_medidas:
            campos = medidas_de(estacoes)
            for definicao, campo, atendida in zip(MEDIDAS_OBSERVADAS_DO_RISCO, campos,
                                                  risco_fogo.condicoes_atendidas(*campos)):
                for linha, valor, valeu in zip(linhas, campo, atendida):
                    linha.append(_condicao(definicao, valor, valeu))
        if horas_alto is not None:
            for linha, horas in zip(linhas, no_estado(horas_alto)):
                linha.append(f"Horas em risco alto: {int(horas)}")
    indices, distancias = (no_estado(matriz) for matriz in calculos.mais_proxima(lons, lats, grade.lon, grade.lat))
    nomes = estacoes["Estação"].to_numpy()[indices]
    for linha, nome, km in zip(linhas, nomes, distancias):
        linha.append(f"Estação mais próxima: {nome}, a {km:.0f} km")
    return pd.DataFrame({
        "celula": dentro,
        "Longitude": np.round(no_estado(grade.lon), 4),
        "Latitude": np.round(no_estado(grade.lat), 4),
        "titulo": [municipio or "Ponto no mapa" for municipio in no_estado(grade.municipio)],
        "detalhe": [QUEBRA.join(linha) for linha in linhas],
        "nivel": nivel, "mais_proxima": nomes, "km": distancias, "borda": _borda(nivel),
    })


def serie_do_ponto(produto, leituras: pd.DataFrame, coordenadas: pd.DataFrame, lon: float, lat: float,
                   modo: str, centro: tuple[float, float]) -> pd.DataFrame:
    # A variável do mapa no ponto, hora a hora ou dia a dia: a cada instante, o IDW das estações que
    # mediram. Com menos de MIN_ESTACOES_INTERPOLACAO, o instante fica sem valor, como no mapa. Com
    # vários pontos (as células de um imóvel do CAR), a média deles a cada instante
    vazia = pd.DataFrame(columns=["quando", "valor"])
    largo = variaveis.no_tempo(produto, leituras, modo)
    posicoes = coordenadas.drop_duplicates("Estação").set_index("Estação")[["Longitude", "Latitude"]]
    if largo.empty:
        return vazia
    largo = largo[[estacao for estacao in largo.columns if estacao in posicoes.index]]
    if largo.shape[1] == 0:
        return vazia
    medidas = largo.to_numpy(dtype=float)
    valores = np.mean([calculos.idw_no_tempo(posicoes.loc[largo.columns, "Longitude"],
                                             posicoes.loc[largo.columns, "Latitude"], medidas, x, y, centro,
                                             config.IDW_VIZINHOS, config.IDW_POTENCIA)
                       for x, y in zip(np.atleast_1d(lon), np.atleast_1d(lat))], axis=0)
    valores[largo.notna().sum(axis=1).to_numpy() < config.MIN_ESTACOES_INTERPOLACAO] = np.nan
    quando = pd.to_datetime(largo.index)
    if quando.tz is not None:
        quando = quando.tz_localize(None)
    return pd.DataFrame({"quando": quando, "valor": valores}).dropna().reset_index(drop=True)


def serie_do_risco_no_ponto(avaliadas: dict, lon: float, lat: float, centro: tuple[float, float],
                            fuso) -> pd.DataFrame:
    # As três medidas da regra no ponto, hora a hora: a cada hora avaliada, o IDW das estações que
    # mediram as três, como na superfície. O formato é o da série da estação, para o mesmo gráfico
    vazia = pd.DataFrame(columns=["dt_local", "Medida", "valor", "limiar", "Condição"])
    if not avaliadas:
        return vazia
    horas = sorted(avaliadas)
    longo = pd.concat([avaliada.estacoes.assign(_hora=hora) for hora, avaliada in avaliadas.items()],
                      ignore_index=True)
    posicoes = longo.drop_duplicates("Estação").set_index("Estação")[["Longitude", "Latitude"]]
    campos = []
    for coluna in MEDIDAS_DO_RISCO:
        largo = longo.groupby(["_hora", "Estação"])[coluna].first().unstack("Estação").reindex(horas)
        campos.append(calculos.idw_no_tempo(posicoes.loc[largo.columns, "Longitude"],
                                            posicoes.loc[largo.columns, "Latitude"], largo.to_numpy(dtype=float),
                                            lon, lat, centro, config.IDW_VIZINHOS, config.IDW_POTENCIA))
    dt_local = pd.DatetimeIndex(horas).tz_convert(fuso).tz_localize(None)
    return pd.concat([pd.DataFrame({"dt_local": dt_local, "Medida": f"{rotulo} ({unidade})", "valor": campo,
                                    "limiar": limiar, "Condição": np.where(atendida, "atendida", "não")})
                      for (rotulo, unidade, limiar), campo, atendida
                      in zip(MEDIDAS_DO_RISCO.values(), campos, risco_fogo.condicoes_atendidas(*campos))],
                     ignore_index=True)


def serie_da_variavel(produto, leituras: pd.DataFrame, nome: str, modo: str) -> pd.DataFrame:
    # A variável do mapa numa estação, hora a hora ou dia a dia, pela regra do produto
    largo = variaveis.no_tempo(produto, leituras, modo)
    if largo.empty or nome not in largo:
        return pd.DataFrame(columns=["quando", "valor"])
    serie = largo[nome].dropna()
    quando = pd.to_datetime(serie.index)
    if quando.tz is not None:
        quando = quando.tz_localize(None)
    return pd.DataFrame({"quando": quando, "valor": serie.to_numpy(dtype=float)})


def serie_da_chuva(leituras: pd.DataFrame, nome: str, de, ate, por_dia: bool) -> pd.DataFrame:
    # A chuva de uma estação em (de, ate], por hora ou por dia (a leitura da 00h fecha o dia
    # anterior, como no resto do projeto), com o acumulado ao longo da janela
    dela = leituras[(leituras["Estação"] == nome) & (leituras["dt_local"] > de) & (leituras["dt_local"] <= ate)]
    if dela.empty or "CHUVA" not in dela:
        return pd.DataFrame(columns=["quando", "chuva", "acumulado"])
    if por_dia:
        quando = (dela["dt_local"] - pd.Timedelta(hours=1)).dt.date.map(pd.Timestamp)
    else:
        quando = dela["dt_local"].dt.tz_localize(None)
    somas = dela.groupby(quando.to_numpy(), sort=True)["CHUVA"].sum(min_count=1)
    return pd.DataFrame({"quando": somas.index, "chuva": somas.to_numpy(),
                         "acumulado": somas.fillna(0).cumsum().to_numpy()})


def serie_da_chuva_no_ponto(leituras: pd.DataFrame, coordenadas: pd.DataFrame, lon: float, lat: float, de, ate,
                            por_dia: bool, centro: tuple[float, float]) -> pd.DataFrame:
    # A chuva num ponto em (de, ate], por hora ou por dia, com o acumulado: a cada hora (ou dia), o IDW
    # das estações que mediram (com vários pontos, a média deles, como em serie_do_ponto). O mapa
    # interpola o total de cada estação; quando alguma deixou de mandar horas, a soma das horas
    # interpoladas sai um pouco diferente dele
    janela = leituras[(leituras["dt_local"] > de) & (leituras["dt_local"] <= ate)]
    produto, modo = ((variaveis.por_nome("Chuva acumulada"), variaveis.DIA) if por_dia
                     else (variaveis.por_nome("Chuva na hora"), variaveis.HORA))
    serie = serie_do_ponto(produto, janela, coordenadas, lon, lat, modo, centro)
    return pd.DataFrame({"quando": serie["quando"], "chuva": serie["valor"].astype(float),
                         "acumulado": serie["valor"].astype(float).cumsum()})


def serie_da_estacao(completas: list, nome: str, fuso) -> pd.DataFrame:
    # As três medidas da regra, hora a hora, no formato longo dos gráficos, com o limiar de cada uma
    for estacao, leituras in completas:
        if estacao["Estação"] != nome:
            continue
        atendidas = risco_fogo.condicoes_atendidas(*(leituras[coluna] for coluna in MEDIDAS_DO_RISCO))
        partes = []
        for (coluna, (rotulo, unidade, limiar)), atendida in zip(MEDIDAS_DO_RISCO.items(), atendidas):
            valores = leituras[coluna]
            partes.append(pd.DataFrame({"dt_local": leituras["dt_utc"].dt.tz_convert(fuso).dt.tz_localize(None),
                                        "Medida": f"{rotulo} ({unidade})", "valor": valores.to_numpy(),
                                        "limiar": limiar, "Condição": np.where(atendida, "atendida", "não")}))
        return pd.concat(partes, ignore_index=True)
    return pd.DataFrame(columns=["dt_local", "Medida", "valor", "limiar", "Condição"])
