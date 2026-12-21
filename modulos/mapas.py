"""Mapas pontuais e interpolados (IDW) das variáveis meteorológicas."""
from dataclasses import dataclass, replace
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")  # gera os arquivos sem abrir janelas (permite rodar agendado)

import matplotlib.path as mpath
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import shapely
from matplotlib import colormaps
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patheffects import withStroke
from matplotlib.patches import Patch
from matplotlib.ticker import MaxNLocator

from . import calculos, config

# As cores das redes no mapa de referência das estações: o azul do INMET e o laranja do CEMADEN, o
# mesmo dos Mapas interativos
CORES_DAS_REDES = {"INMET": "#1f4e79", "CEMADEN": "#f57c00"}
NOMES_DAS_REDES = {"INMET": "Estação automática do INMET", "CEMADEN": "Pluviômetro do CEMADEN"}
# Embaixo do mapa do relatório, quando o agrupamento (EspecMapa.agrupar_km) tirou estações do desenho
AVISO_DO_GRUPO = "Estações a até {km:g} km umas das outras mostram só o maior valor."
# Acima disso a lista de níveis é uma faixa contínua, e não classes (como as da chuva)
MAX_CLASSES = 12
# De quem é o dado, numa linha miúda embaixo do mapa ("Dados: INMET/SEMADESC"). O título e o
# subtítulo dizem só o quê e quando: as instituições ficam no rodapé (pedido da equipe, 16/11/2026).
# A previsão troca pelo do Open-Meteo, cuja licença (CC BY 4.0) obriga o crédito.
CREDITO = "INMET/SEMADESC"
# O do mapa que tem estação do CEMADEN (decisão da equipe, 16/11/2026, no lugar da citação em inglês da PED)
CREDITO_COM_CEMADEN = "INMET/SEMADESC/CEMADEN"


def rede(nome) -> str:
    # De qual rede é a estação, pelo começo do nome nas listas que juntam as redes
    return next((rede for prefixo, rede in config.REDES_POR_PREFIXO.items() if str(nome).startswith(prefixo)), "INMET")


def sem_a_rede(nome) -> str:
    # O nome sem o "CEMADEN · " ou o "ANA · " da frente
    nome = str(nome)
    prefixo = next((prefixo for prefixo in config.REDES_POR_PREFIXO if nome.startswith(prefixo)), "")
    return nome.removeprefix(prefixo)


def credito(nomes) -> str:
    # O crédito com as redes que têm estação no mapa: "INMET/SEMADESC/CEMADEN/ANA" (a ANA desde 02/12/2026)
    presentes = {rede(nome) for nome in nomes if isinstance(nome, str)}
    return "/".join([CREDITO, *(rede for rede in config.REDES_POR_PREFIXO.values() if rede in presentes)])
# No mapa do círculo dos raios os logos vão para o canto de baixo à direita, sobre o oceano, e não em
# cima do Brasil (pedido da equipe, 24/11/2026): a esta distância da borda de baixo
MARGEM_DOS_LOGOS_EMBAIXO = 0.015


@dataclass(frozen=True)
class EspecMapa:
    tabela: str
    coluna: str
    titulo: str
    subtitulo: str
    arquivo: str
    cmap: str
    unidade: str
    ranking: str
    maiores: bool = True         # ranking dos maiores (True) ou dos menores (False)
    direcao_vento: bool = False  # desenha as setas de direção do vento
    decimais: int = 1            # casas decimais dos rótulos e do ranking (0 para contagens, como horas)
    credito: str = CREDITO
    ranking_absoluto: bool = False  # ranqueia pelo tamanho do valor, para cima ou para baixo (anomalias)
    com_sinal: bool = False         # escreve o + dos positivos: nas anomalias, o número é um desvio
    rodape: str = ""                # uma linha miúda embaixo do mapa (a citação que o CEMADEN pede)
    agrupar_km: float = 0.0         # nos mapas de chuva: estações a até isso mostram só o maior valor


@dataclass(frozen=True)
class EspecClasses:
    titulo: str
    subtitulo: str
    arquivo: str
    cores: list[str]
    rotulos: list[str]
    credito: str = CREDITO
    rodape: str = ""                # uma linha miúda embaixo do mapa (a citação que o CEMADEN pede)


@dataclass(frozen=True)
class Indicadores:
    colunas: list[str]  # colunas booleanas da tabela de estações
    rotulos: list[str]
    cores: list[str]
    titulo: str


# Pontos dos indicadores: distância entre posições e descida abaixo do rótulo (em graus) e área de cada ponto (pt²)
PASSO_INDICADORES = 0.08
DESCIDA_INDICADORES = 0.16
TAMANHO_INDICADORES = 30


@dataclass(frozen=True)
class Tela:
    rotulos: bool = False         # o valor escrito em cada estação
    barra_de_cores: bool = False
    escala_texto: float = 2.2     # sobre o corpo padrão (10 pt), para a barra de cores
    escala_rotulos: float = 1.5   # sobre o corpo do valor de cada estação


@dataclass
class BaseCartografica:
    uf: gpd.GeoDataFrame
    municipios: gpd.GeoDataFrame
    lon_grade: np.ndarray
    lat_grade: np.ndarray
    dentro_uf: np.ndarray    # máscara: pontos da grade dentro do estado, com margem de 2 células
    contorno_uf: mpath.Path  # contorno exato do estado, usado para recortar a superfície interpolada
    logos: list
    recorte: config.Recorte  # de que estado é tudo isto: viaja junto para ninguém precisar supor


def carregar_base(recorte: config.Recorte = config.RECORTE) -> BaseCartografica:
    oeste, leste, sul, norte = recorte.limites
    uf = gpd.read_file(recorte.shape_uf).to_crs("EPSG:4326")
    municipios = gpd.read_file(recorte.shape_mun).to_crs("EPSG:4326")
    lon_grade, lat_grade = calculos.criar_grade((oeste, leste, sul, norte), config.RESOLUCAO_GRADE)
    # A superfície é calculada um pouco além da divisa (2 células da grade) e depois recortada
    # exatamente pelo contorno do estado: a cor chega até a divisa, sem falhas em degrau.
    estado = uf.geometry.union_all()
    passo = max(leste - oeste, norte - sul) / (config.RESOLUCAO_GRADE - 1)
    dentro_uf = shapely.contains_xy(estado.buffer(2 * passo), lon_grade, lat_grade)

    logos = []
    for arquivo, retangulo in config.LOGOS:
        if arquivo.exists():
            logos.append((plt.imread(arquivo), retangulo))
        else:
            print(f"⚠️ Logo não encontrado: {arquivo}")
    return BaseCartografica(uf, municipios, lon_grade, lat_grade, dentro_uf,
                            _caminho_matplotlib(estado), logos, recorte)


def gerar_mapas(tabelas: dict[str, pd.DataFrame], especificacoes: list[EspecMapa], pasta: Path,
                identificador: str, recorte: config.Recorte = config.RECORTE,
                base: BaseCartografica | None = None,
                apoio: dict[str, pd.DataFrame] | None = None) -> None:
    if not tabelas:
        print("⚠️ Nenhum dado foi coletado. Os mapas não serão gerados.")
        return
    if base is None:
        try:
            base = carregar_base(recorte)
        except Exception as erro:
            print(f"⚠️ Não foi possível carregar os shapefiles: {erro}")
            return
    apoio = apoio or {}

    pasta.mkdir(parents=True, exist_ok=True)
    for espec in especificacoes:
        dados = _preparar_dados(tabelas.get(espec.tabela), espec)
        if dados is None:
            continue
        nome = f"{espec.arquivo}_{identificador}"
        vizinhas = _preparar_dados(apoio.get(espec.tabela), espec)
        if espec.direcao_vento:
            mapa_interpolado(dados, espec, base, pasta / f"{nome}.png", apoio=vizinhas)
        else:
            mapa_pontual(dados, espec, base, pasta / f"{nome}.png")
            mapa_interpolado(dados, espec, base, pasta / f"{nome}_interpolado.png", apoio=vizinhas)


def mapa_pontual(gdf: gpd.GeoDataFrame, espec: EspecMapa, base: BaseCartografica,
                 caminho: Path | None = None, tela: Tela | None = None) -> Figure:
    fig, ax = _nova_figura((12, 12))
    _desenhar_limites(ax, base)

    valores = gdf[espec.coluna]
    amplitude = valores.max() - valores.min()
    tamanho = (valores - valores.min()) / amplitude * 150 + 50 if amplitude else 100
    vmin, vmax = _faixa_de_cores(valores)
    com_barra = tela is None or tela.barra_de_cores
    gdf.plot(ax=ax, column=espec.coluna, cmap=espec.cmap, vmin=vmin, vmax=vmax, markersize=tamanho,
             edgecolor="black", linewidth=0.8, legend=com_barra,
             legend_kwds={"label": espec.unidade, "shrink": 0.75} if com_barra else None)

    if tela is None or tela.rotulos:
        _rotular(ax, gdf, valores.map(_formato(espec)), tamanho_fonte=_corpo_rotulo(8, tela), cor="black",
                 fundo="white", borda="none", opacidade=0.75, halo=tela is not None)
    if tela is None:
        _ranking(ax, gdf, espec, tamanho_fonte=10)
    return _finalizar(fig, ax, espec, base, caminho, tela)


def mapa_interpolado(gdf: gpd.GeoDataFrame, espec: EspecMapa, base: BaseCartografica,
                     caminho: Path | None = None, tela: Tela | None = None,
                     niveis=None, apoio=None) -> Figure | None:
    if len(gdf) < config.MIN_ESTACOES_INTERPOLACAO:
        print(f"⚠️ Poucas estações para interpolar '{espec.titulo}' "
              f"({len(gdf)}; mínimo {config.MIN_ESTACOES_INTERPOLACAO})")
        return None

    entrada = gdf if apoio is None or len(apoio) == 0 else pd.concat([gdf, apoio], ignore_index=True)
    grade = calculos.interpolar_idw(entrada["Longitude"], entrada["Latitude"], entrada[espec.coluna],
                                    base.lon_grade, base.lat_grade, config.IDW_VIZINHOS, config.IDW_POTENCIA)
    valores = gdf[espec.coluna]
    if niveis is None:
        if entrada is not gdf:
            # A escala é a da superfície que o estado faria sozinho. Uma vizinha pode levar a borda
            # além da faixa das estações de cá, e esticar a escala até lá muda a cor do mapa
            # inteiro sem o miolo ter mudado: em MS, em 29/09/2026, uma estação do lado de lá
            # levou a mínima de 18,3 para 16,4 °C, e um terço dos pixels mudou de cor. Presa na
            # faixa do estado, a borda que passar dela fica com a cor da ponta.
            so_estado = calculos.interpolar_idw(gdf["Longitude"], gdf["Latitude"], valores,
                                                base.lon_grade, base.lat_grade,
                                                config.IDW_VIZINHOS, config.IDW_POTENCIA)[base.dentro_uf]
            grade = np.clip(grade, so_estado.min(), so_estado.max())
        # Sem níveis dados, a escala se estica ao dado — como os relatórios sempre fizeram
        niveis = 20 if valores.max() > valores.min() else np.linspace(*_faixa_de_cores(valores), 11)
    return mapa_de_grade(grade, gdf, espec, base, caminho, niveis, tela)


def mapa_de_grade(grade, gdf, espec: EspecMapa, base: BaseCartografica, caminho: Path | None = None,
                  niveis=20, tela: Tela | None = None) -> Figure:
    fig, ax = _nova_figura((14, 12))
    # `extend` pinta o que passa das pontas com a cor do extremo. Sem isso, numa escala fixa, um
    # valor acima do teto sairia branco no mapa — como se não houvesse medição ali.
    extremos = "max" if _so_acima(niveis) else "both"
    # Classes desiguais (a chuva, as anomalias) levam uma cor por classe, pela ordem: pela régua do
    # valor, que é o padrão do contourf, as de 1 a 50 mm da chuva saíam quase brancas, enquanto a
    # barra da tela e o mapa navegável as pintam por classe, e o 0 das anomalias assimétricas não
    # caía no branco. Com níveis igualmente espaçados, os dois jeitos dão as mesmas cores, e os
    # mapas do main.py ficam como sempre foram.
    norma = (BoundaryNorm(niveis, ncolors=colormaps[espec.cmap].N, extend=extremos)
             if _classes_desiguais(niveis) else None)
    superficie = ax.contourf(base.lon_grade, base.lat_grade, _recortar(grade, base),
                             levels=niveis, cmap=espec.cmap, norm=norma, alpha=0.8,
                             extend=extremos if np.ndim(niveis) else "neither")
    superficie.set_clip_path(base.contorno_uf, transform=ax.transData)
    if tela is None or tela.barra_de_cores:
        barra = fig.colorbar(superficie, ax=ax, label=espec.unidade, shrink=0.75)
        if np.ndim(niveis) and len(niveis) > MAX_CLASSES:
            # Faixa fixa, a da tela: as marcas cairiam nos níveis, e 21 níveis de 0 a 45 °C dão
            # 6,75, 13,50... Números redondos, como na régua deitada da tela. Os relatórios do
            # main.py não passam por aqui — lá a escala se ajusta ao dado. Só as marcas dentro da
            # faixa: a barra prende as de fora na ponta, e o vento (0 a 130) ganhava um 140 no topo.
            marcas = MaxNLocator(nbins=10, steps=[1, 2, 2.5, 5, 10]).tick_values(niveis[0], niveis[-1])
            barra.set_ticks([marca for marca in marcas if niveis[0] <= marca <= niveis[-1]])
        elif _classes_desiguais(niveis):
            # Classes: uma marca em cada fronteira. Sozinho, o matplotlib pulava algumas das 12 da
            # anomalia de temperatura, e a barra marcava 4, 2, 0,5, -1: o 0,5 sem o -0,5. Níveis
            # iguais (os do main.py) seguem com as marcas que o matplotlib escolhe.
            barra.set_ticks(list(niveis))
        barra.set_label(espec.unidade, size=_corpo(tela))
        barra.ax.tick_params(labelsize=_corpo(tela))
    _desenhar_limites(ax, base)
    # Nos mapas de chuva, das estações muito perto umas das outras só a de mais chuva vai ao desenho:
    # o ponto, o número e o ranking. A superfície, acima, já saiu de todas
    agrupado = o_maior_de_cada_grupo(gdf, espec.coluna, espec.agrupar_km) if len(gdf) else gdf
    if len(agrupado) < len(gdf):
        aviso = AVISO_DO_GRUPO.format(km=espec.agrupar_km)
        espec = replace(espec, rodape=f"{espec.rodape}\n{aviso}" if espec.rodape else aviso)
    gdf = agrupado
    # A superfície da previsão vem do modelo, e não das estações: se a previsão delas falhar, o
    # mapa sai sem os pontos. O geopandas recusa desenhar uma tabela vazia.
    if len(gdf):
        gdf.plot(ax=ax, color="black", markersize=50, alpha=0.7, edgecolor="white", linewidth=1.5)

    rotulos = gdf[espec.coluna].map(_formato(espec))
    sufixos_ranking = None
    if espec.direcao_vento:
        _desenhar_setas_vento(ax, gdf, espec.coluna, tela)
        direcao = gdf["Direção (°)"]
        rotulos = rotulos + direcao.map(lambda d: "" if pd.isna(d) else f"\n{d:.0f}°")
        sufixos_ranking = direcao.map(lambda d: "" if pd.isna(d) else f" ({d:.0f}°)")

    if tela is None or tela.rotulos:
        _rotular(ax, gdf, rotulos, tamanho_fonte=_corpo_rotulo(9, tela), cor="white", fundo="black",
                 borda="white", opacidade=0.8, halo=tela is not None)
    if tela is None:
        _ranking(ax, gdf, espec, tamanho_fonte=9, sufixos=sufixos_ranking)
    return _finalizar(fig, ax, espec, base, caminho, tela)


def mapa_classes_pontual(gdf, coluna: str, espec: EspecClasses, base: BaseCartografica,
                         caminho: Path | None = None, tela: Tela | None = None) -> Figure:
    fig, ax = _nova_figura((12, 12))
    _desenhar_limites(ax, base)

    classes = _classes(gdf[coluna], espec)
    # Marcador grande e rótulo sem caixa: aqui a cor é a informação, e uma caixa de fundo a cobriria
    ax.scatter(gdf.geometry.x, gdf.geometry.y, c=[espec.cores[classe] for classe in classes],
               s=520, edgecolor="black", linewidth=1.0, zorder=5)
    _rotular(ax, gdf, classes.map(str), tamanho_fonte=_corpo_rotulo(11, tela), cor="black",
             fundo="none", borda="none", opacidade=1.0)
    _legenda_classes(ax, espec, classes)
    return _finalizar(fig, ax, espec, base, caminho, tela)


def mapa_de_referencia(tabela: pd.DataFrame, titulo: str, subtitulo: str, base: BaseCartografica,
                       caminho: Path | None = None, rodape: str = "", credito: str = CREDITO) -> Figure:
    # As estações numeradas no mapa, e a lista dos números com os nomes ao lado.
    # É a referência para quem não lida com as estações todo dia. Numa imagem parada, os nomes
    # escritos no mapa se atropelariam onde as estações ficam juntas (o sul de MS); o número é curto e
    # cabe. `tabela` traz o "Nº", a "Estação" e as coordenadas, na ordem da lista, e pode trazer a
    # "Rede" (INMET ou CEMADEN), que dá a cor do ponto e, com as duas redes, a legenda
    fig = Figure(figsize=(19, 12))
    fig.patch.set_facecolor("white")
    partes = fig.add_gridspec(1, 2, width_ratios=[2.1, 1.2])
    ax, lista = fig.add_subplot(partes[0]), fig.add_subplot(partes[1])
    ax.set_facecolor("white")
    _desenhar_limites(ax, base)
    redes = tabela["Rede"] if "Rede" in tabela else pd.Series("INMET", index=tabela.index)
    cores = redes.map(CORES_DAS_REDES).fillna(CORES_DAS_REDES["INMET"])
    for rede in dict.fromkeys(redes):
        dela = redes == rede
        ax.scatter(tabela.loc[dela, "Longitude"], tabela.loc[dela, "Latitude"], s=190 if rede == "INMET" else 150,
                   color=CORES_DAS_REDES.get(rede, CORES_DAS_REDES["INMET"]), edgecolor="white", linewidth=1.0,
                   zorder=5, label=NOMES_DAS_REDES.get(rede, rede))
    if redes.nunique() > 1:
        ax.legend(loc="lower left", fontsize=10, framealpha=0.9)
    for numero, longitude, latitude in zip(tabela["Nº"], tabela["Longitude"], tabela["Latitude"]):
        ax.text(longitude, latitude, str(numero), ha="center", va="center", fontsize=6.5, color="white",
                weight="bold", zorder=6)

    # A lista em duas colunas, de cima para baixo: o número à direita de uma margem, o nome depois
    lista.axis("off")
    por_coluna = -(-len(tabela) // 2)
    passo = 0.96 / max(por_coluna, 1)
    lista.text(0.0, 1.0, "ESTAÇÕES", fontsize=11, weight="bold", va="bottom", transform=lista.transAxes)
    for indice, (numero, nome, cor) in enumerate(zip(tabela["Nº"], tabela["Estação"], cores)):
        coluna, linha = divmod(indice, por_coluna)
        x, y = coluna * 0.5, 0.975 - linha * passo
        lista.text(x + 0.05, y, str(numero), ha="right", va="top", fontsize=9, weight="bold",
                   color=cor, transform=lista.transAxes)
        lista.text(x + 0.07, y, nome, ha="left", va="top", fontsize=9, transform=lista.transAxes)

    espec = EspecClasses(titulo, subtitulo, "", [], [], credito=credito, rodape=rodape)
    return _finalizar(fig, ax, espec, base, caminho)


def mapa_classes_interpolado(grade, gdf, coluna: str, espec: EspecClasses, base: BaseCartografica,
                             caminho: Path | None = None, indicadores: Indicadores | None = None,
                             tela: Tela | None = None) -> Figure:
    fig, ax = _nova_figura((14, 12))
    # Uma faixa por classe: as fronteiras ficam no meio do caminho entre dois níveis inteiros
    limites = np.arange(len(espec.cores) + 1) - 0.5
    superficie = ax.contourf(base.lon_grade, base.lat_grade, _recortar(grade, base),
                             levels=limites, colors=espec.cores, alpha=0.85)
    superficie.set_clip_path(base.contorno_uf, transform=ax.transData)
    _desenhar_limites(ax, base)
    if len(gdf):   # o risco previsto vem do modelo: sem a previsão das estações, sai sem os pontos
        gdf.plot(ax=ax, color="black", markersize=50, alpha=0.7, edgecolor="white", linewidth=1.5)

    classes = _classes(gdf[coluna], espec)
    if tela is None or tela.rotulos:
        # Na tela o nível de cada estação entra junto com os outros valores, pela mesma caixa:
        # 62 dígitos num mapa do tamanho de uma coluna cobrem a superfície que eles explicam.
        _rotular(ax, gdf, classes.map(str), tamanho_fonte=_corpo_rotulo(9, tela), cor="white",
                 fundo="black", borda="white", opacidade=0.8, halo=tela is not None)
    _legenda_classes(ax, espec, classes)
    if indicadores is not None:
        _desenhar_indicadores(ax, gdf, indicadores)
    return _finalizar(fig, ax, espec, base, caminho, tela)


def mapa_de_celulas(lon_bordas: np.ndarray, lat_bordas: np.ndarray, valores: np.ndarray, espec: EspecMapa,
                    base: BaseCartografica, niveis: list[float], cores: list[str], caminho: Path | None = None,
                    tela: Tela | None = None) -> Figure:
    # Uma grade já contada célula a célula (a densidade de raios), sem interpolar: cada célula com a
    # cor da sua classe, e a que tem zero sem cor. Recortada pelo contorno do estado, como as outras
    fig, ax = _nova_figura((14, 12))
    # O que passa do último nível sai com a cor da última classe (o "over" da paleta)
    norma = BoundaryNorm(niveis, ncolors=len(cores))
    paleta = ListedColormap(cores).with_extremes(over=cores[-1])
    celulas = ax.pcolormesh(lon_bordas, lat_bordas, np.ma.masked_less_equal(valores, 0), cmap=paleta, norm=norma,
                            alpha=0.9, shading="flat")
    celulas.set_clip_path(base.contorno_uf, transform=ax.transData)
    if tela is None or tela.barra_de_cores:
        barra = fig.colorbar(celulas, ax=ax, shrink=0.75, extend="max")
        barra.set_ticks(niveis)
        barra.set_ticklabels([f"{nivel:g}".replace(".", ",") for nivel in niveis])
        barra.set_label(espec.unidade, size=_corpo(tela))
        barra.ax.tick_params(labelsize=_corpo(tela))
    _desenhar_limites(ax, base)
    return _finalizar(fig, ax, espec, base, caminho, tela)


def mapa_de_municipios(municipios: gpd.GeoDataFrame, espec: EspecMapa, base: BaseCartografica,
                       legenda: list[tuple[str, str]], ranking: str = "", caminho: Path | None = None,
                       tela: Tela | None = None) -> Figure:
    # Um valor por município (os raios do período): cada um na cor da coluna "cor" (hex; o sem cor
    # fica em branco) e o texto da coluna "rotulo" escrito no ponto (lon_rotulo, lat_rotulo), com a
    # legenda das classes (cor, rótulo) e, no boletim, o quadro do ranking no canto de baixo à direita
    fig, ax = _nova_figura((14, 12))
    pintados = municipios[municipios["cor"].notna()]
    if len(pintados):
        pintados.plot(ax=ax, color=pintados["cor"].tolist(), alpha=0.9, linewidth=0)
    _desenhar_limites(ax, base)
    corpo = _corpo_rotulo(6.5, tela)
    contorno = [withStroke(linewidth=max(2.0, corpo / 3), foreground="white")]
    for linha in municipios.itertuples():
        ax.text(linha.lon_rotulo, linha.lat_rotulo, linha.rotulo, ha="center", va="center", fontsize=corpo,
                fontweight="bold", color="#1a1a1a", zorder=7, path_effects=contorno)
    # Na tela, a legenda (com a letra maior) vai fora do mapa, à direita: dentro dele, em qualquer
    # canto, ela cobria municípios. No boletim ela cabe no canto de baixo à esquerda, fora de MS
    entradas = [Patch(facecolor=cor, edgecolor="#555555", label=rotulo) for cor, rotulo in legenda]
    if tela is None:
        ax.legend(handles=entradas, loc="lower left", title=espec.unidade, fontsize=10, title_fontsize=10,
                  framealpha=0.9)
    else:
        letra = 10 * tela.escala_texto * 0.7
        ax.legend(handles=entradas, loc="center left", bbox_to_anchor=(1.0, 0.5), title=espec.unidade,
                  fontsize=letra, title_fontsize=letra, frameon=False)
    if ranking and tela is None:
        ax.text(0.97, 0.04, ranking, transform=ax.transAxes, ha="right", va="bottom", fontsize=10, weight="bold",
                bbox=dict(boxstyle="round,pad=0.5", facecolor="white", edgecolor="black", alpha=0.9))
    return _finalizar(fig, ax, espec, base, caminho, tela)


def carregar_brasil_e_vizinhos() -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    # Os estados do Brasil e os países em volta (ferramentas/brasil_e_vizinhos.py), para os mapas largos
    return (gpd.read_file(config.SHAPE_BRASIL_E_VIZINHOS, layer="estados"),
            gpd.read_file(config.SHAPE_BRASIL_E_VIZINHOS, layer="paises"))


def mapa_do_circulo(flashes: pd.DataFrame, idades: list[tuple[int, str]], rotulos: list[str], espec: EspecMapa,
                    base: BaseCartografica, regiao: tuple[gpd.GeoDataFrame, gpd.GeoDataFrame], aneis: pd.DataFrame,
                    centro: tuple[float, float], nome_do_centro: str, limites: tuple[float, float, float, float],
                    legenda: str = "Tempo", com_municipios: bool = True, caminho: Path | None = None,
                    tela: Tela | None = None) -> Figure:
    # Os flashes recentes num círculo em volta de um centro (os raios até 1.500 km de Campo Grande),
    # um ponto por flash na cor do tempo, o mais novo por cima, com os anéis de distância e os
    # municípios do estado da base (os dois opcionais), os estados do Brasil e os países em volta.
    # `flashes` tem longitude, latitude e idade (minutos); `limites` é oeste, leste, sul, norte do quadro
    fig, ax = _nova_figura((14, 14))
    estados, paises = regiao
    paises.boundary.plot(ax=ax, linewidth=0.8, color="#7a7a7a")
    estados.boundary.plot(ax=ax, linewidth=0.5, color="#a0a0a0")
    if com_municipios:
        base.municipios.boundary.plot(ax=ax, linewidth=0.3, color="gray")
    base.uf.boundary.plot(ax=ax, linewidth=1.8, color="black")
    contorno = [withStroke(linewidth=3, foreground="white")]
    for anel in aneis.itertuples():
        caminho_do_anel = np.asarray(anel.caminho)
        ultimo = anel.Index == len(aneis) - 1
        ax.plot(caminho_do_anel[:, 0], caminho_do_anel[:, 1], color="#4d4d4d", linewidth=1.3 if ultimo else 0.8,
                linestyle="-" if ultimo else "--", zorder=3)
        ax.text(anel.lon_rotulo, anel.lat_rotulo + 0.35, anel.rotulo, ha="center", va="bottom",
                fontsize=_corpo(tela) * 0.9, color="#333333", zorder=6, path_effects=contorno)
    # Com os logos embaixo à direita (só no do relatório: na tela eles não saem), a legenda fica acima deles
    _, topo_dos_logos = _logos_embaixo(base) if tela is None else (0.0, 0.0)
    _flashes_por_tempo(ax, flashes, idades, rotulos, legenda, 3 if tela is None else 7, tela,
                       acima_de=topo_dos_logos + MARGEM_DOS_LOGOS_EMBAIXO if topo_dos_logos else 0.0)
    ax.plot(*centro, marker="*", color="black", markeredgecolor="white", markersize=14, zorder=7)
    ax.text(centro[0] + 0.4, centro[1] + 0.3, nome_do_centro, fontsize=_corpo(tela), weight="bold", zorder=7,
            path_effects=contorno)
    ax.set_aspect(1 / np.cos(np.radians(centro[1])))
    return _finalizar(fig, ax, espec, base, caminho, tela, limites=limites, logos_embaixo=True)


def mapa_de_flashes(flashes: pd.DataFrame, idades: list[tuple[int, str]], rotulos: list[str], espec: EspecMapa,
                    base: BaseCartografica, legenda: str = "Tempo", caminho: Path | None = None,
                    tela: Tela | None = None) -> Figure:
    # Os flashes recentes no quadro do estado (o Agora com o alcance do estado), um ponto por flash na
    # cor do tempo, sobre os municípios, como os outros mapas do boletim. Só os de dentro do quadro: a
    # contagem da legenda é a do que aparece
    oeste, leste, sul, norte = base.recorte.limites
    no_quadro = flashes["longitude"].between(oeste, leste) & flashes["latitude"].between(sul, norte)
    fig, ax = _nova_figura((14, 12))
    _desenhar_limites(ax, base)
    _flashes_por_tempo(ax, flashes[no_quadro], idades, rotulos, legenda, 9 if tela is None else 20, tela)
    return _finalizar(fig, ax, espec, base, caminho, tela)


def _flashes_por_tempo(ax, flashes: pd.DataFrame, idades: list[tuple[int, str]], rotulos: list[str], legenda: str,
                       tamanho: float, tela: Tela | None, acima_de: float = 0.0) -> None:
    # Um ponto por flash na cor da sua faixa de tempo, do mais velho ao mais novo (o mais novo fica por
    # cima), e a legenda com quantos flashes há em cada faixa: no canto de baixo à direita, ou, com
    # `acima_de` (fração da altura do mapa), logo acima disso
    marcas, anterior = [], 0
    for (limite, cor), rotulo in zip(idades, rotulos):
        da_faixa = flashes[(flashes["idade"] >= anterior) & (flashes["idade"] < limite)]
        marcas.append((da_faixa, cor, f"{rotulo} ({len(da_faixa):,})".replace(",", ".")))
        anterior = limite
    for da_faixa, cor, _ in reversed(marcas):
        ax.scatter(da_faixa["longitude"], da_faixa["latitude"], s=tamanho, color=cor, linewidths=0, zorder=4,
                   rasterized=True)
    marcas_da_legenda = [Line2D([0], [0], marker="o", linestyle="", color=cor, markersize=9, label=texto)
                         for _, cor, texto in marcas]
    ax.legend(handles=marcas_da_legenda, loc="lower right", title=legenda, fontsize=_corpo(tela),
              title_fontsize=_corpo(tela), framealpha=0.9,
              **({"bbox_to_anchor": (1.0, acima_de)} if acima_de else {}))


def _logos_embaixo(base: BaseCartografica) -> tuple[float, float]:
    # Quanto descer os logos para o canto de baixo (mantendo o arranjo deles) e onde fica o topo deles
    # depois disso, em fração da altura do mapa
    if not base.logos:
        return 0.0, 0.0
    descida = min(retangulo[1] for _, retangulo in base.logos) - MARGEM_DOS_LOGOS_EMBAIXO
    return descida, max(retangulo[1] + retangulo[3] for _, retangulo in base.logos) - descida


# =====================================================
# ELEMENTOS COMUNS DOS MAPAS
# =====================================================
def o_maior_de_cada_grupo(pontos: pd.DataFrame, coluna: str, km: float) -> pd.DataFrame:
    # Das estações a até `km` umas das outras (calculos.grupos_de_vizinhas), só a de maior valor, no
    # lugar dela. As linhas ficam na ordem em que vieram
    if km <= 0 or len(pontos) < 2:
        return pontos
    grupo = calculos.grupos_de_vizinhas(pontos["Longitude"], pontos["Latitude"], km)
    maiores = pd.Series(pontos[coluna].to_numpy(dtype=float)).groupby(grupo).idxmax()
    return pontos.iloc[sorted(maiores)]


def preparar_pontos(tabela: pd.DataFrame | None, coluna: str, descricao: str = "") -> gpd.GeoDataFrame | None:
    if tabela is None or tabela.empty:
        print(f"⚠️ Sem dados para o mapa: {descricao}")
        return None
    dados = tabela.dropna(subset=[coluna, "Latitude", "Longitude"])
    if dados.empty:
        print(f"⚠️ Sem valores para o mapa: {descricao}")
        return None
    return gpd.GeoDataFrame(dados, geometry=gpd.points_from_xy(dados["Longitude"], dados["Latitude"]),
                            crs="EPSG:4326")


def _preparar_dados(tabela: pd.DataFrame | None, espec: EspecMapa) -> gpd.GeoDataFrame | None:
    return preparar_pontos(tabela, espec.coluna, espec.titulo)


def _recortar(grade, base: BaseCartografica):
    return np.ma.masked_where(~base.dentro_uf, grade)


def _classes(valores: pd.Series, espec: EspecClasses) -> pd.Series:
    return valores.astype(int).clip(0, len(espec.cores) - 1)


def _legenda_classes(ax, espec: EspecClasses, classes: pd.Series) -> None:
    entradas = [
        Patch(facecolor=cor, edgecolor="black", label=f"{rotulo} — {int((classes == indice).sum())} estações")
        for indice, (cor, rotulo) in enumerate(zip(espec.cores, espec.rotulos))
    ]
    ax.legend(handles=entradas, loc="lower left", fontsize=10, framealpha=0.9)


def _desenhar_indicadores(ax, gdf, indicadores: Indicadores) -> None:
    quantidade = len(indicadores.colunas)
    for posicao, (coluna, cor) in enumerate(zip(indicadores.colunas, indicadores.cores)):
        marcadas = gdf[gdf[coluna].astype(bool)]
        deslocamento = (posicao - (quantidade - 1) / 2) * PASSO_INDICADORES
        ax.scatter(marcadas.geometry.x + deslocamento, marcadas.geometry.y - DESCIDA_INDICADORES,
                   s=TAMANHO_INDICADORES, color=cor, linewidths=0, zorder=8)

    legenda_existente = ax.get_legend()
    if legenda_existente is not None:
        ax.add_artist(legenda_existente)  # sem isso, a legenda nova substituiria a das classes
    entradas = [Line2D([], [], linestyle="", marker="o", markersize=8, markerfacecolor=cor, markeredgewidth=0,
                       label=rotulo) for rotulo, cor in zip(indicadores.rotulos, indicadores.cores)]
    ax.legend(handles=entradas, loc="lower right", fontsize=10, title=indicadores.titulo, title_fontsize=10,
              framealpha=0.9)


def _formato(espec: EspecMapa):
    sinal = "+" if getattr(espec, "com_sinal", False) else ""
    return f"{{:{sinal}.{espec.decimais}f}}".format


def _classes_desiguais(niveis) -> bool:
    if not np.ndim(niveis) or len(niveis) > MAX_CLASSES:
        return False
    larguras = np.diff(np.asarray(niveis, dtype=float))
    return not np.allclose(larguras, larguras[0])


def _so_acima(niveis) -> bool:
    return bool(np.ndim(niveis)) and float(np.min(niveis)) > 0


def _faixa_de_cores(valores: pd.Series) -> tuple[float, float]:
    vmin, vmax = float(valores.min()), float(valores.max())
    return (vmin, vmax) if vmax > vmin else (vmin, vmin + 1.0)


def _caminho_matplotlib(geometria) -> mpath.Path:
    aneis = []
    for poligono in getattr(geometria, "geoms", [geometria]):
        aneis += [poligono.exterior, *poligono.interiors]
    return mpath.Path.make_compound_path(*(mpath.Path(np.asarray(anel.coords)[:, :2], closed=True) for anel in aneis))


def _nova_figura(tamanho: tuple[float, float]):
    # Figure direto, e não plt.subplots: o pyplot guarda as figuras num estado global, que num
    # servidor com várias pessoas ao mesmo tempo vaza memória e pode embaralhar dois desenhos.
    # Sem esse registro, a figura é liberada sozinha quando ninguém mais precisa dela.
    fig = Figure(figsize=tamanho)
    ax = fig.add_subplot()
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")
    return fig, ax


def _desenhar_limites(ax, base: BaseCartografica) -> None:
    base.municipios.boundary.plot(ax=ax, linewidth=0.35, color="gray")
    base.uf.boundary.plot(ax=ax, linewidth=1.8, color="black")


def _rotular(ax, gdf, textos, tamanho_fonte, cor, fundo, borda, opacidade, halo=False) -> None:
    contorno = [withStroke(linewidth=max(2.0, tamanho_fonte / 3), foreground=fundo)] if halo else None
    caixa = (None if halo else
             dict(boxstyle="round,pad=0.15", facecolor=fundo, edgecolor=borda, alpha=opacidade))
    for (_, linha), texto in zip(gdf.iterrows(), textos):
        ax.text(linha.geometry.x, linha.geometry.y, texto, ha="center", va="center",
                fontsize=tamanho_fonte, fontweight="bold", color=cor, zorder=7,
                bbox=caixa, path_effects=contorno)


def _ranking(ax, gdf, espec: EspecMapa, tamanho_fonte, sufixos=None) -> None:
    if getattr(espec, "ranking_absoluto", False):
        extremos = gdf.loc[gdf[espec.coluna].abs().nlargest(5).index]
    else:
        extremos = gdf.nlargest(5, espec.coluna) if espec.maiores else gdf.nsmallest(5, espec.coluna)
    texto = f"{espec.ranking}:\n"
    for indice, linha in extremos.iterrows():
        sufixo = sufixos[indice] if sufixos is not None else ""
        # Sem o "CEMADEN · " (e o "ANA · "): o nome longo alargava o quadro por cima do mapa, e o crédito
        # já diz a rede
        nome = sem_a_rede(linha["Estação"])
        texto += f"{nome}: {_formato(espec)(linha[espec.coluna])}{sufixo}\n"
    ax.text(0.97, 0.04, texto, transform=ax.transAxes, ha="right", va="bottom",
            fontsize=tamanho_fonte, weight="bold",
            bbox=dict(boxstyle="round,pad=0.5", facecolor="white", edgecolor="black", alpha=0.9))


def _desenhar_setas_vento(ax, gdf, coluna: str, tela: "Tela | None" = None) -> None:
    for _, linha in gdf[gdf["Direção (°)"].notna()].iterrows():
        angulo = np.radians(linha["Direção (°)"])
        comprimento = 0.4 * min(linha[coluna] / 50.0, 1.5)
        ax.arrow(linha.geometry.x, linha.geometry.y, -np.sin(angulo) * comprimento, -np.cos(angulo) * comprimento,
                 head_width=0.08, head_length=0.12, fc="red", ec="red", linewidth=2, alpha=0.8, zorder=6)
    legenda = Line2D([0], [0], color="red", linewidth=2, marker=">", markersize=10, alpha=0.8,
                     label="Direção do vento (comprimento ∝ velocidade)")
    ax.legend(handles=[legenda], loc="lower left", fontsize=_corpo(tela))


def _corpo(tela: "Tela | None") -> float:
    return 10 * (tela.escala_texto if tela else 1)


def _corpo_rotulo(tamanho: float, tela: "Tela | None") -> float:
    return tamanho * (tela.escala_rotulos if tela else 1)


def _finalizar(fig, ax, espec, base: BaseCartografica, caminho: Path | None,
               tela: "Tela | None" = None, limites: tuple[float, float, float, float] | None = None,
               logos_embaixo: bool = False) -> Figure:
    if tela is None:
        # O título e o subtítulo dizem o quê e quando; de quem é o dado vai numa linha miúda embaixo
        # do mapa, à direita (até a 0.3.7, o crédito do INMET ia no fim do subtítulo). O rodapé da
        # espec (a citação do CEMADEN, o aviso do agrupamento) vem nas linhas de baixo
        ax.set_title(f"{espec.titulo}\n{espec.subtitulo}", fontsize=16, weight="bold", pad=20)
        linhas = [f"Dados: {espec.credito}"] + ([espec.rodape] if getattr(espec, "rodape", "") else [])
        ax.annotate("\n".join(linhas), xy=(1, 0), xycoords="axes fraction", xytext=(0, -30),
                    textcoords="offset points", ha="right", va="top", fontsize=9, color="#555555")
    # O enquadramento vem da base, e não do módulo: é a base que sabe de que recorte ela é. Os mapas
    # largos (o círculo dos raios) trazem o seu
    oeste, leste, sul, norte = limites if limites is not None else base.recorte.limites
    ax.set_xlim(oeste, leste)
    ax.set_ylim(sul, norte)
    if tela is None:
        ax.set_xlabel("Longitude")
        ax.set_ylabel("Latitude")
    else:
        # Sem a grade de latitude e longitude: numa miniatura ela toma a borda do desenho inteira
        # e não se lê. Quem precisa de coordenada está olhando o mapa do relatório.
        ax.set_axis_off()

    # Logos posicionados pela moldura do mapa: mesmo lugar e proporção em qualquer tamanho de figura. Em
    # cima à direita, ou (logos_embaixo) no canto de baixo à direita, no mesmo arranjo
    descida = _logos_embaixo(base)[0] if logos_embaixo else 0.0
    for imagem, retangulo in (base.logos if tela is None else []):
        x, y, largura, altura = retangulo
        eixo_logo = ax.inset_axes([x, y - descida, largura, altura], zorder=10)
        eixo_logo.imshow(imagem)
        eixo_logo.set_anchor("NE")
        eixo_logo.axis("off")

    fig.tight_layout(rect=[0, 0, 1, 0.93] if tela is None else None)
    if caminho is not None:
        fig.savefig(caminho, dpi=config.DPI, bbox_inches="tight", facecolor="white", edgecolor="none")
        print(f"🗺️ Mapa salvo: {caminho.name}")
    return fig
