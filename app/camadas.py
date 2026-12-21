"""O mapa de camadas: os produtos do painel empilhados como num SIG, e as peças de pydeck que os mapas
navegáveis dividem.

Cada item do catálogo é uma ou mais camadas do deck.gl com um nome só na lista do botão "Camadas":
ligar e desligar valem para o item inteiro. A ordem e a opacidade são as do catálogo: a camada de cima
no catálogo fica por cima no mapa, como no painel de camadas do QGIS. As peças (os limites, as estações, a imagem da superfície, os quadradinhos dos raios) são as
mesmas dos Mapas, da Chuva e dos Raios: uma camada desenhada num lugar sai igual no outro.

Sem tela: o que é Streamlit fica no explorador.
"""
import hashlib
import html
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pydeck as pdk
from pydeck.bindings import json_tools

from app import interativo, superficie
from modulos import config

# Os rótulos dos mapas navegáveis (o número sobre cada estação, o nome no mapa das estações): caixa
# branca de cantos arredondados, borda fina e o texto em seminegrito, na fonte do painel. A equipe o
# escolheu entre seis estilos testados lado a lado (03/11/2026)
ESTILO_DOS_ROTULOS = dict(get_size=12, get_color=[20, 20, 20], background=True,
                          get_background_color=[255, 255, 255, 235], get_border_color=[60, 60, 60, 200],
                          get_border_width=1, background_padding=[4, 1, 4, 1], background_border_radius=4,
                          font_weight=600)
FONTE_DO_PAINEL = "'Source Sans Pro', Arial, sans-serif"
# O que no rótulo é texto puro, e não coluna do dado: passado no construtor, o pydeck o trataria como
# expressão ("@@=meters"), e o deck.gl o leria como função. Foi assim que os números em metros da chuva
# saíram com os 12 px de sempre de 24 a 26/11/2026, embolados atrás do maior do grupo
TEXTOS_PUROS_DO_ROTULO = ("size_units", "get_text_anchor", "get_alignment_baseline")
# Na chuva, o número de quem não é o maior do seu grupo de 15 km vai em metros: ~2 px com o estado
# inteiro na tela, escondido atrás do maior, e os 12 px de sempre a partir do zoom ~8,7, quando as
# estações do grupo já ficam a dezenas de px umas das outras
TAMANHO_DOS_ESCONDIDOS_M = 4000
COR_DOS_MUNICIPIOS = [70, 70, 70, 150]
# O contorno do estado vai em duas linhas, uma clara e larga por baixo de uma escura: no mapa de fundo
# escuro, a linha preta sozinha sumiria
BORDA_DO_ESTADO = [235, 235, 235, 220]
COR_DO_ESTADO = [25, 25, 25]
# Os quadradinhos dos raios: células de 0,1°, desenhadas a partir do centro
MEIA_CELULA_DOS_RAIOS = 0.5 / config.CELULAS_POR_GRAU_RAIOS
COLUNAS_DOS_QUADRADINHOS = ["Longitude", "Latitude", "cor", "titulo", "detalhe"]
COLUNAS_DOS_FLASHES = ["longitude", "latitude", "cor", "titulo", "detalhe"]


def _opacidade(opacidade: float | None) -> dict:
    # Sem opacidade, a camada sai como sempre saiu, sem a chave: a de 1 é o padrão do deck.gl
    return {} if opacidade is None else {"opacity": opacidade}


def quadrado(dx: float, dy: float | None = None) -> str:
    # O quadrado de cada célula sai do centro no navegador, para não mandar quatro cantos por célula.
    # `dx` e `dy` são meia célula, em graus de longitude e de latitude
    dy = dx if dy is None else dy
    return (f"[[Longitude - {dx:.6f}, Latitude - {dy:.6f}], [Longitude + {dx:.6f}, Latitude - {dy:.6f}], "
            f"[Longitude + {dx:.6f}, Latitude + {dy:.6f}], [Longitude - {dx:.6f}, Latitude + {dy:.6f}]]")


def imagem(uri: str | None, limites: list[float], id: str | None = None,
           opacidade: float | None = None) -> pdk.Layer:
    # A imagem entra depois de criada a camada: passada no construtor, o pydeck a trataria como
    # expressão a ser avaliada no navegador ("@@=data:image/png;...")
    camada = pdk.Layer("BitmapLayer", data=None, id=id, bounds=limites, **_opacidade(opacidade))
    camada.image = uri
    return camada


def municipios(contornos: dict | str, clicaveis: bool = False, opacidade: float | None = None) -> pdk.Layer:
    # `contornos`: o GeoJSON, ou o endereço de um arquivo com ele (arquivo_estatico), que o navegador
    # baixa uma vez
    # Clicáveis, eles levam um preenchimento quase transparente: é ele que responde ao mouse com o nome
    preenchimento = ({"filled": True, "get_fill_color": [255, 255, 255, 1], "pickable": True} if clicaveis
                     else {"filled": False})
    return pdk.Layer("GeoJsonLayer", data=contornos, id="municipios", stroked=True, get_line_color=COR_DOS_MUNICIPIOS,
                     line_width_min_pixels=0.6, **preenchimento, **_opacidade(opacidade))


def contorno_do_estado(estado: dict | str, opacidade: float | None = None) -> list[pdk.Layer]:
    return [pdk.Layer("GeoJsonLayer", data=estado, id="estado_borda", stroked=True, filled=False,
                      get_line_color=BORDA_DO_ESTADO, line_width_min_pixels=3.5, **_opacidade(opacidade)),
            pdk.Layer("GeoJsonLayer", data=estado, id="estado", stroked=True, filled=False,
                      get_line_color=COR_DO_ESTADO, line_width_min_pixels=1.6, **_opacidade(opacidade))]


def limites(estado: dict | str, contornos_dos_municipios: dict | str, clicaveis: bool = False,
            opacidade: float | None = None) -> list[pdk.Layer]:
    return [municipios(contornos_dos_municipios, clicaveis, opacidade), *contorno_do_estado(estado, opacidade)]


def rotulos(dados: pd.DataFrame, coluna: str, posicao: list[str], deslocamento: list[int], **extras) -> pdk.Layer:
    puros = {chave: extras.pop(chave) for chave in TEXTOS_PUROS_DO_ROTULO if chave in extras}
    camada = pdk.Layer("TextLayer", data=dados, get_position=posicao, get_text=coluna, get_pixel_offset=deslocamento,
                       **{**ESTILO_DOS_ROTULOS, **extras})
    # Como a imagem: passados no construtor, a fonte e os textos puros virariam expressões. Os
    # caracteres da fonte saem do próprio dado: no padrão, o deck.gl só desenha os do ASCII, e o "°" do
    # "°C" das estações da temperatura saía em branco (30/11/2026)
    camada.font_family = FONTE_DO_PAINEL
    camada.character_set = "auto"
    for chave, valor in puros.items():
        setattr(camada, chave, valor)
    return camada


def rotulos_dos_valores(escritas: pd.DataFrame, posicao: list[str] | None = None, opacidade: float | None = None,
                        deslocamento: list[int] | None = None, id: str | None = None, **extras) -> list[pdk.Layer]:
    # O número sobre cada estação (a coluna "rotulo" de interativo.pontos_de_valores); `deslocamento`
    # o põe em outro lado do ponto, em pixels (em cima, se não vier). Com a coluna
    # "maior_do_grupo" (a chuva), quem não é o maior do seu grupo de 15 km vem antes, por baixo, com o
    # número em metros: cresce ao aproximar o mapa. O CollisionFilterExtension do deck.gl, que
    # esconderia os números que se encostam, apaga todos no Streamlit 1.64 (testado em 24/11/2026).
    # Sem `id`, o pydeck sorteia um a cada vez: num mapa que se refaz (o play do Mapa de camadas), o
    # deck.gl destrói e cria de novo a camada em vez de só trocar os números
    posicao = posicao or ["Longitude", "Latitude"]
    deslocamento = deslocamento or [0, -18]
    extras = {**_opacidade(opacidade), **extras}
    pilha = []
    if "maior_do_grupo" in escritas:
        maior = escritas["maior_do_grupo"].astype(bool)
        pilha.append(rotulos(escritas[~maior], "rotulo", posicao, deslocamento, get_size=TAMANHO_DOS_ESCONDIDOS_M,
                             size_units="meters", size_min_pixels=0, size_max_pixels=ESTILO_DOS_ROTULOS["get_size"],
                             **({"id": f"{id}_escondidos"} if id else {}), **extras))
        escritas = escritas[maior]
    pilha.append(rotulos(escritas, "rotulo", posicao, deslocamento, **({"id": id} if id else {}), **extras))
    return pilha


def estacoes(pontos: pd.DataFrame, posicao: list[str] | None = None, id: str = "estacoes",
             opacidade: float | None = None, **extras) -> pdk.Layer:
    # As estações do INMET (interativo.pontos_de_valores e pontos_de_risco): a cor vem com cada ponto
    return pdk.Layer("ScatterplotLayer", data=pontos, id=id, get_position=posicao or ["Longitude", "Latitude"],
                     get_fill_color="cor", get_line_color=[25, 25, 25], stroked=True, line_width_min_pixels=1,
                     get_radius=3000, radius_min_pixels=6, radius_max_pixels=14, pickable=True,
                     **_opacidade(opacidade), **extras)


def pluviometros(pontos: pd.DataFrame, posicao: list[str] | None = None, opacidade: float | None = None,
                 id: str = "cemaden", cor: list[int] = interativo.COR_DO_CEMADEN, **extras) -> pdk.Layer:
    # Os do CEMADEN (interativo.pontos_do_cemaden): menores que as estações do INMET e com a borda
    # laranja, porque Campo Grande tem quatro, a poucos km. Os da ANA (interativo.pontos_da_ana) vêm
    # do mesmo jeito, na camada "ana", em roxo
    return pdk.Layer("ScatterplotLayer", data=pontos, id=id, get_position=posicao or ["Longitude", "Latitude"],
                     get_fill_color="cor", get_line_color=cor, stroked=True,
                     line_width_min_pixels=2, get_radius=2000, radius_min_pixels=5, radius_max_pixels=10,
                     pickable=True, **_opacidade(opacidade), **extras)


# A borda azul separa a fluviométrica (o ponto na cor da tendência da cota, app/rios.py) das estações
# e dos pluviômetros
COR_DOS_RIOS = [21, 101, 192]


def fluviometricas(pontos: pd.DataFrame, opacidade: float | None = None) -> pdk.Layer:
    # As fluviométricas da ANA (rios.pontos): do tamanho das estações do INMET, com a borda azul
    return pdk.Layer("ScatterplotLayer", data=pontos, id="rios", get_position=["Longitude", "Latitude"],
                     get_fill_color="cor", get_line_color=COR_DOS_RIOS, stroked=True, line_width_min_pixels=2,
                     get_radius=3000, radius_min_pixels=6, radius_max_pixels=14, pickable=True,
                     **_opacidade(opacidade))


def simbolos(pontos: pd.DataFrame, id: str, opacidade: float | None = None) -> pdk.Layer:
    # Um ícone por ponto, com a imagem na coluna "icone" e a altura em pixels na "tamanho": os símbolos
    # da situação das fluviométricas com cota de referência (rios.simbolos)
    return pdk.Layer("IconLayer", data=pontos, id=id, get_position=["Longitude", "Latitude"], get_icon="icone",
                     get_size="tamanho", pickable=True, **_opacidade(opacidade))


def quadradinhos(celulas: pd.DataFrame, id: str, opacidade: float | None = None) -> pdk.Layer:
    # As células de 0,1° dos raios (a densidade, e os flashes recentes quando são muitos), cada uma na
    # cor que vem com ela
    return pdk.Layer("PolygonLayer", data=celulas[COLUNAS_DOS_QUADRADINHOS], id=id,
                     get_polygon=quadrado(MEIA_CELULA_DOS_RAIOS), filled=True, stroked=False, get_fill_color="cor",
                     pickable=True, **_opacidade(opacidade))


ESTILO_DOS_FLASHES = dict(get_position=["longitude", "latitude"], get_line_color=[40, 40, 40, 200], stroked=True,
                          line_width_min_pixels=0.5, get_radius=1500, radius_min_pixels=2.5, radius_max_pixels=8,
                          pickable=True)


def grade_do_mouse(celulas: pd.DataFrame, quadrado: str) -> pdk.Layer:
    # A grade invisível que responde ao mouse com o balão de cada célula (juntar_no_ponto), como a do
    # mapa navegável da Chuva. Quase transparente, e não de todo: com alfa zero o deck.gl não a escolhe.
    # Sem id: o Streamlit guarda o clique pelo id da camada e, com algo escolhido, apaga para 40% as
    # outras camadas (as estações, os raios) até o clique seguinte. Sem id ele não acha a camada, e o
    # clique num ponto vazio do mapa não apaga nada (visto no código do Streamlit 1.64, em 30/11/2026)
    camada = pdk.Layer("PolygonLayer", data=interativo.da_camada(celulas), filled=True, stroked=False,
                       get_fill_color=[*interativo.COR_DO_PONTO_ESCOLHIDO, 2], opacity=0.5, pickable=True,
                       get_polygon=quadrado)
    camada.id = ""
    return camada


def juntar_no_ponto(tabelas: list[pd.DataFrame]) -> pd.DataFrame:
    # As células de várias variáveis (interativo.celulas_do_ponto, todas da mesma grade) num balão só:
    # a linha do valor interpolado de cada uma, na ordem dada, e a estação mais próxima da primeira
    base = tabelas[0].set_index("celula")
    partes = [tabela.set_index("celula")["detalhe"].reindex(base.index).str.split(interativo.QUEBRA)
              for tabela in tabelas]
    linhas = pd.concat([parte.str[0] for parte in partes] + [partes[0].str[-1]], axis=1)
    detalhe = linhas.apply(lambda linha: interativo.QUEBRA.join(texto for texto in linha if isinstance(texto, str)),
                           axis=1)
    return base.assign(detalhe=detalhe).reset_index()[interativo.COLUNAS_DA_CAMADA]


def flashes_por_tempo(pontos: pd.DataFrame, opacidade: float | None = None, com_balao: bool = True) -> list[pdk.Layer]:
    # Os flashes um a um (raios.pontos_por_idade), numa camada por cor (por faixa de tempo), com a cor
    # na camada e não em cada flash: os mapas dos raios vão inteiros ao navegador a cada minuto, e
    # assim pesam um terço a menos (6 mil flashes: de 1,6 para 1,0 MB). As faixas mais velhas primeiro,
    # para as mais novas ficarem por cima. Sem o balão (o play do Mapa de camadas, em que ninguém para
    # o mouse num flash), só a posição vai: o texto do balão é quase todo o peso de cada flash
    colunas = ([coluna for coluna in COLUNAS_DOS_FLASHES if coluna != "cor"] if com_balao
               else ["longitude", "latitude"])
    estilo = ESTILO_DOS_FLASHES if com_balao else {**ESTILO_DOS_FLASHES, "pickable": False}
    return [pdk.Layer("ScatterplotLayer", data=dela[colunas], id=f"flashes_{indice}", get_fill_color=list(cor),
                      **estilo, **_opacidade(opacidade))
            for indice, (cor, dela) in enumerate(pontos.groupby(pontos["cor"].map(tuple), sort=False))]


def arquivo_estatico(dados: dict, pasta: Path, prefixo: str) -> str:
    # O GeoJSON num arquivo da pasta servida pelo Streamlit (app/static, com server.enableStaticServing),
    # e o endereço dele para o `data` de uma camada: o mapa leva só o endereço, o navegador baixa o
    # arquivo uma vez e o deck.gl não refaz a camada enquanto o endereço for o mesmo. O nome leva um
    # pedaço do hash do conteúdo, para um contorno novo não pegar o arquivo velho do cache do navegador;
    # os de outro conteúdo com o mesmo prefixo saem. A escrita vai por um temporário, para nenhum
    # navegador baixar um arquivo pela metade
    texto = json.dumps(dados, separators=(",", ":"), default=json_tools.default_serialize)
    nome = f"{prefixo}_{hashlib.sha1(texto.encode()).hexdigest()[:12]}.json"
    caminho = pasta / nome
    if not caminho.exists():
        pasta.mkdir(parents=True, exist_ok=True)
        temporario = pasta / f"{nome}.{os.getpid()}.tmp"
        temporario.write_text(texto, encoding="utf-8")
        temporario.replace(caminho)
        for velho in pasta.glob(f"{prefixo}_*.json"):
            if velho.name != nome:
                velho.unlink(missing_ok=True)
    return f"app/static/{nome}"


class Deck(pdk.Deck):
    # O deck vai ao navegador como um texto JSON a cada vez que o mapa se refaz, e o do pydeck sai
    # indentado: cada número numa linha, atrás de dezenas de espaços. Nos contornos, a indentação era
    # dois terços do peso. Este é o mesmo JSON, sem os espaços. E com o zoom em passos menores
    # (interativo.CONTROLE), em todos os mapas navegáveis
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("views", [pdk.View(type="MapView", controller=interativo.CONTROLE)])
        super().__init__(*args, **kwargs)

    def to_json(self) -> str:
        return json.dumps(self, sort_keys=True, default=json_tools.default_serialize, separators=(",", ":"))


def deck(pilha: list[pdk.Layer], visao: pdk.ViewState, com_fundo: bool, balao: dict = interativo.BALAO) -> pdk.Deck:
    # Com o fundo, o da Carto, claro ou escuro como o tema (é o que o Streamlit põe com map_style=None):
    # países, cidades, estradas e rios, da internet. Sem ele, nada vem da rede
    if com_fundo:
        return Deck(layers=pilha, map_style=None, initial_view_state=visao, tooltip=balao)
    return Deck(layers=pilha, map_provider=None, map_style=interativo.ESTILO_SEM_FUNDO, initial_view_state=visao,
                tooltip=balao)


# =====================================================
# LEGENDAS
# =====================================================
def legenda(itens: list[tuple[str, str]], titulo: str, sobre_o_mapa: bool = False) -> str:
    # Uma linha por cor, na ordem dos itens. Por cima do mapa navegável (escala_no_mapa, no
    # explorador), em letras claras, no fundo escuro dele; ao lado do mapa, na cor do tema, e o
    # quadrinho com uma borda fina, para o branco aparecer
    if sobre_o_mapa:
        caixa, linha, quadrinho = "font-size:0.8rem;color:#e0e0e0", "margin-top:0.25rem", "margin-right:0.35rem"
    else:
        caixa, linha, quadrinho = ("font-size:0.85rem;margin-bottom:0.6rem", "margin-top:0.2rem",
                                   "margin-right:0.4rem;border:1px solid #8885")
    linhas = "".join(f'<span style="display:flex;align-items:center;{linha}">'
                     f'<span style="width:0.9rem;height:0.9rem;border-radius:2px;{quadrinho};'
                     f'background:{cor}"></span>{html.escape(rotulo)}</span>' for cor, rotulo in itens)
    return f'<div style="{caixa}"><b>{html.escape(titulo)}</b>{linhas}</div>'


def _br(valor: float) -> str:
    return f"{valor:g}".replace(".", ",")


def itens_da_escala(niveis, paleta: str, unidade: str) -> list[tuple[str, str]]:
    # (cor, rótulo) de cada classe de uma superfície de escala fixa em classes (não numa faixa), do
    # menor para o maior, nas cores com que a superfície as pinta. Abaixo da primeira classe, quando
    # ela não começa no zero, o branco do seco (superficie.BRANCO_DO_SECO)
    niveis = [float(nivel) for nivel in niveis]
    meios = [(de + ate) / 2 for de, ate in zip(niveis[:-1], niveis[1:])] + [niveis[-1] + 1]
    pintura, _ = superficie.cores(np.asarray(meios), paleta, niveis, opacidade=1.0)
    rotulos_ = ([f"{_br(de)} a {_br(ate)} {unidade}" for de, ate in zip(niveis[:-1], niveis[1:])]
                + [f"acima de {_br(niveis[-1])} {unidade}"])
    itens = [(f"rgb({r},{g},{b})", rotulo) for (r, g, b, _), rotulo in zip(pintura.tolist(), rotulos_)]
    if niveis[0] > 0:
        itens.insert(0, ("rgb({},{},{})".format(*superficie.BRANCO_DO_SECO), f"abaixo de {_br(niveis[0])} {unidade}"))
    return itens


def itens_da_faixa(niveis, paleta: str, unidade: str, quantos: int = 6) -> list[tuple[str, str]]:
    # (cor, rótulo) de pontos igualmente espaçados de uma escala contínua (a temperatura, a umidade, o
    # vento), do menor para o maior, nas cores com que a superfície os pinta
    menor, maior = float(np.min(niveis)), float(np.max(niveis))
    valores = np.linspace(menor, maior, quantos)
    pintura, _ = superficie.cores(valores, paleta, np.asarray(niveis, dtype=float), opacidade=1.0)
    return [(f"rgb({r},{g},{b})", f"{_br(round(valor, 1))} {unidade}")
            for (r, g, b, _), valor in zip(pintura.tolist(), valores)]


# =====================================================
# O CATÁLOGO E A LISTA DE CAMADAS
# =====================================================
# A lista do botão "Camadas" (pedido de 30/11/2026, a alternativa C do protótipo) vem em três grupos.
# Eles só arrumam a lista: a ordem do mapa é a do catálogo
OCORRENCIAS, REFERENCIA, VARIAVEIS = "Ocorrências e raios", "Referência", "Variáveis"
GRUPOS = (OCORRENCIAS, REFERENCIA, VARIAVEIS)


@dataclass(frozen=True)
class Camada:
    chave: str
    nome: str            # o que a lista mostra
    opacidade: int = 100   # %
    ligada: bool = True
    do_banco: bool = False    # os raios e os rios só vêm do banco: com a fonte "apis", a camada não aparece
    grupo: str = VARIAVEIS
    icone: str = "layers"     # um Material Symbol, ao lado do nome na lista
    sempre: bool = False      # sempre no mapa, fora da lista (os limites, pedido de 30/11/2026)


# Na ordem do mapa, de cima para baixo: o que é ponto por cima, o que é superfície por baixo, como se
# empilha num SIG. A densidade de raios a 80% deixa ver a chuva por baixo. As variáveis do observado e
# o risco de fogo (pedido de 26/11/2026) ficam acima da chuva: ligados, aparecem por cima dela. Abrem
# desligados, com a densidade de raios (a seleção da equipe, 27/11/2026). As estações de cada variável
# (pedido de 30/11/2026) escrevem o valor dela, como as da chuva; os limites ficam sempre no mapa
CATALOGO = (
    Camada("raios_recentes", "Raios da última hora", do_banco=True, grupo=OCORRENCIAS, icone="bolt"),
    Camada("estacoes_chuva", "Estações (chuva)", grupo=REFERENCIA, icone="location_on"),
    Camada("estacoes_temperatura_maxima", "Estações (temperatura máxima)", ligada=False, grupo=REFERENCIA,
           icone="location_on"),
    Camada("estacoes_umidade_minima", "Estações (umidade mínima)", ligada=False, grupo=REFERENCIA,
           icone="location_on"),
    Camada("estacoes_rajada_maxima", "Estações (rajada máxima)", ligada=False, grupo=REFERENCIA, icone="location_on"),
    # As fluviométricas da ANA com a tendência da cota, como na página Rios (pedido de 07/12/2026)
    Camada("rios", "Rios (cota em 24 h)", ligada=False, do_banco=True, grupo=REFERENCIA, icone="water"),
    # As mesmas sem as das usinas (rios.de_usina), quatro de cada cinco, cujos números enchiam o mapa
    # (pedido de 14/12/2026)
    Camada("rios_sem_usinas", "Rios sem as usinas (cota em 24 h)", ligada=False, do_banco=True, grupo=REFERENCIA,
           icone="water"),
    Camada("limites", "Limites (estado e municípios)", grupo=REFERENCIA, icone="border_outer", sempre=True),
    Camada("densidade_raios", "Densidade de raios", opacidade=80, ligada=False, do_banco=True, grupo=OCORRENCIAS,
           icone="grid_on"),
    # Por cima das variáveis e por baixo do resto: o balão do valor interpolado de cada variável ligada
    # no ponto do mouse (pedido de 30/11/2026)
    Camada("valor_no_ponto", "Valor no ponto (mouse)", grupo=REFERENCIA, icone="arrow_selector_tool"),
    Camada("temperatura_maxima", "Temperatura máxima", ligada=False, icone="thermostat"),
    Camada("umidade_minima", "Umidade mínima", ligada=False, icone="humidity_low"),
    Camada("rajada_maxima", "Rajada máxima", ligada=False, icone="air"),
    Camada("risco_de_fogo", "Risco de fogo (pior nível)", ligada=False, icone="local_fire_department"),
    Camada("chuva", "Chuva acumulada", icone="rainy"),
)


def disponiveis(com_o_banco: bool, catalogo: tuple[Camada, ...] = CATALOGO) -> tuple[Camada, ...]:
    return tuple(camada for camada in catalogo if com_o_banco or not camada.do_banco)


# A linha do tempo do mapa (pedido de 04/12/2026): até 30 dias, com a janela de tempo inteira
# terminando em cada quadro, andando de 1, 3, 6 ou 24 h (os de 12 e 48 h da primeira versão confundiam)
DIAS_DA_LINHA_DO_TEMPO = 30
PASSOS_DA_LINHA_DO_TEMPO = (1, 3, 6, 24)


@dataclass(frozen=True)
class LinhaDoTempo:
    inicio: pd.Timestamp
    fim: pd.Timestamp
    tempo_real: bool      # o fim é agora, e o mapa anda com ele
    aviso: str = ""       # por que a linha do tempo não ficou nas datas escolhidas


def _meia_noite(dia, fuso) -> pd.Timestamp:
    # Antes de 2019 MS tinha horário de verão, que começava à meia-noite: a hora que não existiu vai
    # para a seguinte
    return pd.Timestamp(dia).tz_localize(fuso, nonexistent="shift_forward", ambiguous=False)


def linha_do_tempo_escolhida(inicio, fim, agora: pd.Timestamp,
                             dias: int = DIAS_DA_LINHA_DO_TEMPO) -> LinhaDoTempo:
    # Da data início à data fim escolhidas (pedido de 15/12/2026, no lugar da data e hora de 30/11), em
    # dias inteiros no relógio do estado: da meia-noite do início à meia-noite depois do fim. Sem a data
    # fim, ou com um fim que ainda não acabou (hoje), até agora, no tempo real; sem a data início, os
    # `dias` até o fim. Mais longa que `dias`, a linha fica nos `dias` a partir do início; com o início
    # depois do fim, nos `dias` até o fim
    limite = pd.Timedelta(days=dias)
    comeco = _meia_noite(inicio, agora.tz) if inicio is not None else None
    termino = _meia_noite(pd.Timestamp(fim) + pd.Timedelta(days=1), agora.tz) if fim is not None else agora
    aviso = ""
    if comeco is not None and comeco >= min(termino, agora):
        aviso = (f"A data início ({inicio:%d/%m/%Y}) é depois da data fim: a linha do tempo ficou nos {dias} dias "
                 "até a data fim.")
        comeco = None
    if comeco is not None and termino - comeco > limite:
        termino = comeco + limite
        aviso = (f"A linha do tempo vai até {dias} dias: com a data início em {inicio:%d/%m/%Y}, ela termina em "
                 f"{termino:%d/%m/%Y %H:%M}.")
    tempo_real = termino >= agora
    if tempo_real:
        termino = agora
    return LinhaDoTempo(comeco if comeco is not None else termino - limite, termino, tempo_real, aviso)


def quadros_da_linha_do_tempo(fim: pd.Timestamp, horas: int, inicio: pd.Timestamp | None = None,
                              dias: int = DIAS_DA_LINHA_DO_TEMPO) -> list[pd.Timestamp]:
    # O fim de cada quadro: as horas do relógio do estado múltiplas do passo depois do `inicio` (sem
    # ele, nos últimos `dias`) até o `fim` (de 6 em 6 h, a meia-noite, as 06:00, as 12:00 e as 18:00; de
    # 24 em 24 h, a meia-noite) e, por último, o próprio `fim`. O primeiro é o que termina depois do
    # início: do dia 13 a hoje, de 24 em 24 h com a janela de 24 h, o dia 13, o 14 e hoje até agora. Os
    # quadros não mudam com o passar das horas, e a carga deles fica no cache; só o último anda com o
    # agora. Antes de 2019, a hora que o horário de verão pulou vai para a seguinte, como em _meia_noite
    relogio = fim.tz_localize(None)
    comeco = inicio.tz_localize(None) if inicio is not None else relogio - pd.Timedelta(days=dias)
    passo = f"{horas}h"
    marcas = pd.date_range(comeco.floor(passo) + pd.Timedelta(hours=horas), relogio.floor(passo), freq=passo)
    quadros = [marca.tz_localize(fim.tz, nonexistent="shift_forward", ambiguous=False) for marca in marcas]
    if not quadros or quadros[-1] != fim:
        quadros.append(fim)
    return quadros


def por_grupo(catalogo: tuple[Camada, ...] = CATALOGO) -> list[tuple[str, list[Camada]]]:
    # A lista do botão: os grupos na ordem de GRUPOS e, em cada um, as camadas na ordem do catálogo,
    # sem as que ficam sempre no mapa. Grupo sem camada (os raios, lendo das APIs) não aparece
    return [(grupo, dele) for grupo in GRUPOS
            if (dele := [camada for camada in catalogo if camada.grupo == grupo and not camada.sempre])]


def empilhadas(ligadas, catalogo: tuple[Camada, ...] = CATALOGO) -> list[tuple[Camada, float]]:
    # As camadas ligadas (pela chave) e as que ficam sempre no mapa, de baixo para cima (a ordem em que
    # o deck.gl desenha: a de cima no catálogo por último, por cima de todas), com a opacidade do
    # catálogo, de 0 a 1
    marcadas = [camada for camada in catalogo if camada.chave in set(ligadas) or camada.sempre]
    return [(camada, camada.opacidade / 100) for camada in reversed(marcadas)]


def montar(pilha: list[tuple[Camada, float]],
           construtores: dict[str, Callable[[float], list[pdk.Layer]]]) -> list[pdk.Layer]:
    # As camadas do deck.gl, de baixo para cima. Cada construtor recebe a opacidade e só é chamado se
    # a camada dele está ligada: o dado de uma camada desligada nem é carregado
    return [peca for camada, opacidade in pilha if camada.chave in construtores
            for peca in construtores[camada.chave](opacidade)]
