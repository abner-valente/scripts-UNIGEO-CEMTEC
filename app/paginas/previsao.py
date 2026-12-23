"""As páginas da previsão: Mapas, Chuva, Risco de Fogo e Semanas, com os modelos do Open-Meteo (ECMWF, GFS
e ICON até 14 dias, e as semanas do EC46) e o MONAN, do INPE, que o coletor da previsão guarda no banco.

Cada página tem o mapa navegável à esquerda e o painel à direita, por dia ou hora a hora, e o boletim em
PNG; o clique no mapa abre os gráficos do ponto, da estação ou do imóvel. O que elas dividem com as
páginas do observado vem do app/comum.py; as contas da previsão ficam no app/previsao.py.
"""
import io
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime

import altair as alt
import geopandas as gpd
import numpy as np
import pandas as pd
import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from app import animacao
from app import boletim
from app import car
from app import chuva as chuva_calc
from app import dados as coleta
from app import interativo
from app import previsao
from app import risco
from app import superficie
from app import variaveis
from app.comum import (AJUDA_DO_GEOTIFF, AJUDA_DO_GEOTIFF_DAS_HORAS, AJUDA_DO_GEOTIFF_DO_RISCO, ALTURA_GRAFICO,
                       ALTURA_GRAFICO_DO_RISCO, DPI_GIF, DPI_MAPA, ESTILO_BALAO, FONTE_DOS_EIXOS, FONTE_DOS_ROTULOS,
                       ICONE_GIF, MAPAS_DO_PERIODO_NO_RISCO, MODOS_DA_CHUVA, MODOS_GRAFICO, NAVEGAR_NO_GRAFICO,
                       PONTOS_NO_RELEVO, VISTAS_DO_MAPA, _eixo_do_tempo, _escala_das_cores, _estilo_da_linha_do_tempo,
                       _quando_no_balao, barra_de_escala, barra_no_mapa, base_cartografica, botao_do_boletim,
                       botao_do_geotiff, botao_do_png, cabecalho_do_imovel, carregar_estacoes, cartao_do_painel,
                       celulas_dele, chave_do_mapa, coordenadas_das_celulas, desenhar, dica_do_painel, escala_no_mapa,
                       estilo_do_menu, filtros_do_mapa, geotiff_da_grade, grade_do_geotiff, grade_do_ponto, grafico,
                       imagem_na_caixa, imovel_da_barra, inteiro_br, legenda_do_risco, mais_perto_do_centro, malha_fina,
                       mapa_e_painel, mapa_interativo, menu_de_baixar, na_tabela, niveis_das_horas, nome_do_geotiff,
                       numero_br, numeros_da_chuva, numeros_da_variavel, numeros_do_painel, numeros_do_risco,
                       paineis_dos_imoveis, ponto_clicado, risco_na_tabela, sem_lista_de_estacoes, sem_token)
from modulos import config, fonte, geotiff, mapas, openmeteo
from modulos.produtos import risco_fogo


MAPAS_POR_LINHA = 3  # acima disso cada mapa fica estreito demais para se lerem os valores
ALTURA_MAPA = 900


def geotiff_previsto(valores: pd.Series, pontos_grade: pd.DataFrame, nome: str, unidade: str, quando: str,
                     metodo: str, descricao: str | None = None, credito: str = previsao.CREDITO):
    # A superfície do modelo pela mesma bilinear dos mapas, calculada direto nos pixels
    def gravar() -> bytes:
        grade = grade_do_geotiff(previsao.UF)
        campo = previsao.superficie(valores, pontos_grade, grade.lon, grade.lat)
        return geotiff.gravar(np.full(grade.lon.shape, np.nan) if campo is None else campo, grade,
                              descricao or f"{nome} ({unidade})", unidade,
                              {"TITULO": nome, "QUANDO": quando, "FONTE": credito, "METODO": metodo})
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
    return geotiff_da_grade(nivel if do_nivel else horas_alto, previsao.UF, mapa.titulo, quando, previsao.credito(modelo),
                            metodo_do_risco_previsto(modelo, rodada), classes=do_nivel, unidade="" if do_nivel else "h")


def geotiff_semanal(mapa: previsao.MapaSemanal, valores: pd.Series, pontos_grade: pd.DataFrame, semana: date,
                    rodada: datetime):
    metodo = (f"EC46 (média dos membros), rodada de {rodada:%d/%m/%Y %H} UTC: o desvio em relação ao normal da época, "
              f"na grade de {passo_da_grade(pontos_grade)}, levado aos pixels por interpolação bilinear")
    return geotiff_previsto(valores, pontos_grade, mapa.titulo, mapa.unidade, previsao.subtitulo_da_semana(semana),
                            metodo, f"{mapa.titulo} ({mapa.unidade} em relação ao normal)")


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
        return fonte.rodadas_da_previsao(conjunto, fonte.modelos_da_previsao()), None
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


@st.cache_data(show_spinner=False)
def pontos_do_modelo(modelo: str) -> pd.DataFrame:
    # A grade de cada modelo: a do MONAN é a de 0,1° dele
    return fonte.pontos_da_grade(modelo)


def previsao_do_modelo(modelo: str, estacoes: pd.DataFrame, aviso) -> Prevista:
    # A grade do estado e o ponto de cada estação, de um modelo só: o do mapa
    pontos_grade = pontos_do_modelo(modelo)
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
        st.info(previsao.sem_valor(mapa, modelo, diaria_grade, dia, hoje))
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
                          credito=previsao.credito(modelo), coluna=mapa.nome)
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
                                          metodo_previsto(modelo, rodada, pontos_grade),
                                          credito=previsao.credito(modelo)))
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
                                   config.ROTULOS_RISCO, credito=previsao.credito(modelo))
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
                                credito=previsao.credito(modelo))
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


def horas_na_tabela(dele: pd.DataFrame) -> str:
    return f"{int(dele['valor'].max())} h"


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


# =====================================================
# MAPAS INTERATIVOS DA PREVISÃO
# =====================================================
# A vista navegável das páginas da previsão (veja PÁGINAS DA PREVISÃO): por dia ou hora a hora de um
# modelo, ou por semana do EC46. A superfície é a do modelo (a mesma bilinear do boletim), e não o
# IDW das estações: o número de qualquer ponto é o do modelo ali. No clique, o ponto, a estação ou o
# imóvel do CAR mostram todos os modelos lado a lado; nas semanas, cada semana contra a normal da época
ESCOLHA_PREVISTA = "escolha_previsao_interativa"
POR_DIA, HORA_A_HORA, SEMANAS = "Por dia", "Hora a hora", "Semanas (EC46)"
GRANDEZAS_EM_RELEVO = ("Chuva", "Risco")   # as que ganham o 3D, como no observado
PADRAO_PREVISTO = {POR_DIA: "Temperatura máxima", HORA_A_HORA: "Temperatura", SEMANAS: "Anomalia da temperatura média"}
LEGENDA_DO_RISCO_PREVISTO = {POR_DIA: "Pior nível do dia", HORA_A_HORA: "Na hora"}
AJUDA_DOS_VALORES = "A previsão do mesmo modelo no ponto de cada estação."
DICA_DO_CLIQUE_PREVISTO = "Clique num ponto do mapa ou numa estação para ver todos os modelos nele aqui."
CREDITO_DO_OPEN_METEO = ("Previsão: [Open-Meteo.com](https://open-meteo.com/), com dados do ECMWF, da NOAA e do DWD "
                         "([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).")
CREDITO_DO_MONAN = ("MONAN: o modelo do [INPE](https://www.gov.br/inpe/), lido do [servidor de dados do CPTEC]"
                    "(https://dataserver.cptec.inpe.br/dataserver_modelos/monan/).")
# O MONAN sai de 3 em 3 horas (às 02:00, 05:00... 23:00 de MS): as 8 saídas fecham o dia
NOTA_DO_MONAN = ("O MONAN sai de 3 em 3 horas e não dá a rajada: o dia dele são as 8 saídas das 02:00 às 23:00, e a "
                 "chuva do dia vai das 23:00 da véspera às 23:00. As horas de hoje de antes da rodada vêm da "
                 "rodada anterior dele.")


def conta_do_ponto() -> str:
    return ("Cada modelo pela interpolação bilinear dos quatro pontos da grade dele em volta, a mesma conta que "
            f"pinta o mapa; {previsao.alcance_dos_modelos(fonte.modelos_da_previsao())}.")


def credito_da_previsao(modelos) -> str:
    partes = [CREDITO_DO_OPEN_METEO] if any(modelo != previsao.MONAN for modelo in modelos) else []
    if previsao.MONAN in modelos:
        partes += [CREDITO_DO_MONAN, NOTA_DO_MONAN]
    return " ".join(partes)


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


def previsoes_dos_modelos(mapa: previsao.MapaPrevisto) -> list[pd.DataFrame]:
    # A grade de cada modelo, só quando alguém clica: o mapa pede um modelo só. No risco, só os que dão
    # a rajada
    tabelas = []
    for modelo in fonte.modelos_da_previsao():
        if mapa.risco and not previsao.tem_rajada(modelo):
            continue
        dele, avisos = previsao_dos_pontos("grade", pontos_do_modelo(modelo), (modelo,))
        tabelas += dele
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
            "ler o valor do modelo ali, e **clique** para ver todos os modelos no ponto, ou numa estação."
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
    st.caption(f"**{openmeteo.NOMES[modelo]}**, rodada de {rodada:%d/%m %H} UTC. {credito_da_previsao((modelo,))}")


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
                                  subtitulo_previsto(mapa, dia, hoje, metodo), metodo_previsto(modelo, rodada, pontos_grade),
                                  credito=previsao.credito(modelo))
        ajuda = AJUDA_DO_GEOTIFF
        calculadas = superficies_previstas(chave, _valores=valores, _pontos=pontos_grade,
                                           _direcoes=previsao.direcoes_do_dia(diaria_grade, dia) if mapa.setas else None)
        if calculadas is None:
            st.info(previsao.sem_valor(mapa, modelo, diaria_grade, dia, hoje))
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
                                lambda escolhido: painel_previsto_no_imovel(mapa, celulas, escolhido, modelo, dia,
                                                                            hoje, metodo),
                                "imovel_do_grafico_previsto")
        if tipo is None and imovel is None:
            st.html(dica_do_painel(DICA_DO_CLIQUE_PREVISTO))
        if tipo == "ponto":
            painel_previsto_no_ponto(mapa, celulas, escolhida, modelo, dia, hoje, metodo)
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


def dias_no_ponto(mapa: previsao.MapaPrevisto, tabelas: list[pd.DataFrame], lons, lats, hoje: date,
                  metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> pd.DataFrame:
    # Todos os modelos no ponto (ou nas células do imóvel), pela mesma bilinear que pinta o mapa, cada
    # um na grade dele
    pedacos = []
    for horaria in tabelas:
        modelo, rodada = horaria["modelo"].iloc[0], previsao.rodada_da(horaria)
        pontos_grade = pontos_do_modelo(modelo)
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
    for modelo in fonte.modelos_da_previsao():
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


def painel_previsto_no_ponto(mapa: previsao.MapaPrevisto, celulas: pd.DataFrame, celula: int, modelo: str, dia: date,
                             hoje: date, metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
    clicado = ponto_clicado(celulas, celula, previsao.UF)
    if clicado is None:
        return
    ponto, lon, lat = clicado
    cabecalho_do_ponto_previsto(ponto, lon, lat, f"**No mapa ({openmeteo.NOMES[modelo]}, {previsao.nome_do_dia(dia)}):** "
                                                 f"{valor_da_celula(mapa, ponto)}")
    dias = dias_no_ponto(mapa, previsoes_dos_modelos(mapa), lon, lat, hoje, metodo)
    if dias.empty:
        st.info(f"Nenhum modelo traz {mapa.nome.lower()} para esse ponto.")
        return
    graficos_previstos(mapa, dias)
    st.caption(" ".join(parte for parte in (no_dia_escolhido(mapa, dias, dia, hoje),
                                            f"Os modelos no ponto, dia a dia. {conta_do_ponto()}"
                                            f"{chuva_calc.nota_dos_dias(metodo)}") if parte))


def painel_previsto_na_estacao(mapa: previsao.MapaPrevisto, nome: str, estacoes: pd.DataFrame, dia: date,
                               hoje: date, metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
    codigo = str(estacoes.set_index("Estação").loc[nome, "CD_ESTACAO"])
    tabelas, avisos = previsao_dos_pontos("estações", openmeteo.pontos_das_estacoes(estacoes),
                                          fonte.modelos_da_previsao())
    for texto in avisos:
        st.warning(texto)
    st.subheader(nome)
    dias = dias_na_estacao(mapa, tabelas, codigo, hoje, metodo)
    if dias.empty:
        st.info(f"Nenhum modelo traz {mapa.nome.lower()} para {nome}.")
        return
    graficos_previstos(mapa, dias)
    st.caption(" ".join(parte for parte in (no_dia_escolhido(mapa, dias, dia, hoje),
                                            "Os modelos no ponto da estação, dia a dia, como na página Estações."
                                            + chuva_calc.nota_dos_dias(metodo))
                        if parte))


def painel_previsto_no_imovel(mapa: previsao.MapaPrevisto, celulas: pd.DataFrame, imovel: car.Imovel, modelo: str,
                              dia: date, hoje: date, metodo: chuva_calc.Metodo = chuva_calc.LOCAL) -> None:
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
    dias = dias_no_ponto(mapa, previsoes_dos_modelos(mapa), lons, lats, hoje, metodo)
    if dias.empty:
        st.info(f"Nenhum modelo traz {mapa.nome.lower()} para o imóvel.")
        return
    graficos_previstos(mapa, dias)
    celulas_no_texto = f" ({pior_ou_media} das {len(dele)} células)" if len(dele) > 1 else ""
    st.caption(" ".join(parte for parte in (no_dia_escolhido(mapa, dias, dia, hoje),
                                            f"Os modelos {imovel.onde}{celulas_no_texto}, dia a dia. "
                                            f"{conta_do_ponto()}{chuva_calc.nota_dos_dias(metodo)}") if parte))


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
        gravar = geotiff_da_grade(nivel, previsao.UF, mapa.titulo, quando, previsao.credito(modelo),
                                  metodo_do_risco_previsto(modelo, rodada), classes=True)
        ajuda = AJUDA_DO_GEOTIFF_DO_RISCO
    else:
        chave = ("hora", modelo, rodada, mapa.nome, hora)
        valores = previsao.valores_da_hora(horaria, mapa.coluna, hora)
        gravar = geotiff_previsto(valores, pontos_grade, mapa.nome, mapa.unidade, quando,
                                  metodo_previsto(modelo, rodada, pontos_grade), credito=previsao.credito(modelo))
        ajuda = AJUDA_DO_GEOTIFF
        calculadas = superficies_previstas(chave, _valores=valores, _pontos=pontos_grade,
                                           _direcoes=previsao.valores_da_hora(horaria, "direcao", hora)
                                           if mapa.setas else None)
        if calculadas is None:
            st.info(f"O {openmeteo.NOMES[modelo]} não traz {mapa.nome.lower()} para {previsao.nome_da_hora(hora)}.")
            return
        fina, na_grade, graus = calculadas
        escala = previsao.niveis(mapa, ajustar=ajustar, horas=float(previsao.passo(modelo)))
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
                                lambda escolhido: painel_horario_no_imovel(mapa, celulas, escolhido, modelo, hora,
                                                                           desde),
                                "imovel_do_grafico_horario")
        if tipo is None and imovel is None:
            st.html(dica_do_painel(DICA_DO_CLIQUE_PREVISTO))
        if tipo == "ponto":
            painel_horario_no_ponto(mapa, celulas, escolhida, modelo, hora, desde)
        elif tipo == "estacao" and escolhida in set(estacoes["Estação"]):
            painel_horario_na_estacao(mapa, escolhida, estacoes, hora, desde)


COLUNAS_DA_HORA = ["dt_local", "Estação", "valor"]   # "Estação" é o modelo, como na página Estações


def _serie_da_hora(serie: pd.Series, modelo: str, desde: pd.Timestamp) -> pd.DataFrame:
    serie = serie[serie.index >= desde].dropna()
    return pd.DataFrame({"dt_local": pd.DatetimeIndex(serie.index).tz_convert(config.FUSO_MS),
                         "Estação": openmeteo.NOMES[modelo], "valor": serie.to_numpy()})


def horas_no_ponto(coluna: str, tabelas: list[pd.DataFrame], lons, lats, desde: pd.Timestamp) -> pd.DataFrame:
    # Todos os modelos no ponto (ou na média das células do imóvel), hora a hora, pela bilinear do mapa,
    # cada um na grade dele
    pedacos = []
    for horaria in tabelas:
        modelo, rodada = horaria["modelo"].iloc[0], previsao.rodada_da(horaria)
        largo = por_hora_e_ponto_previsto("grade", modelo, rodada, coluna, horaria)
        pedacos.append(_serie_da_hora(previsao.horario_no_ponto(largo, pontos_do_modelo(modelo), lons, lats), modelo,
                                      desde))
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
    # Uma medida da regra em todos os modelos, com o limiar dela tracejado e a hora do mapa em azul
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
    for modelo in fonte.modelos_da_previsao():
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
    # `medir(coluna)` dá a série de uma coluna em todos os modelos. No risco, um gráfico por medida da regra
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
        if mapa.coluna == "chuva" and (longo["Estação"] == openmeteo.NOMES[previsao.MONAN]).any():
            explicacao = "No MONAN, cada ponto é a chuva das 3 horas que terminam ali."
    st.caption(" ".join(parte for parte in (na_hora_escolhida(mapa, por_medida, hora), de_onde, explicacao) if parte)
               + navegar)


def painel_horario_no_ponto(mapa: previsao.MapaPrevisto, celulas: pd.DataFrame, celula: int, modelo: str,
                            hora: pd.Timestamp, desde: pd.Timestamp) -> None:
    clicado = ponto_clicado(celulas, celula, previsao.UF)
    if clicado is None:
        return
    ponto, lon, lat = clicado
    cabecalho_do_ponto_previsto(ponto, lon, lat, f"**No mapa ({openmeteo.NOMES[modelo]}, {previsao.nome_da_hora(hora)}):** "
                                                 f"{valor_da_celula(mapa, ponto)}")
    tabelas = previsoes_dos_modelos(mapa)
    graficos_da_hora(mapa, lambda coluna: horas_no_ponto(coluna, tabelas, lon, lat, desde), hora,
                     f"Os modelos no ponto, hora a hora. {conta_do_ponto()}")


def painel_horario_na_estacao(mapa: previsao.MapaPrevisto, nome: str, estacoes: pd.DataFrame, hora: pd.Timestamp,
                              desde: pd.Timestamp) -> None:
    codigo = str(estacoes.set_index("Estação").loc[nome, "CD_ESTACAO"])
    tabelas, avisos = previsao_dos_pontos("estações", openmeteo.pontos_das_estacoes(estacoes),
                                          fonte.modelos_da_previsao())
    for texto in avisos:
        st.warning(texto)
    st.subheader(nome)
    graficos_da_hora(mapa, lambda coluna: horas_na_estacao(coluna, tabelas, codigo, desde), hora,
                     "Os modelos no ponto da estação, hora a hora, como na página Estações.")


def painel_horario_no_imovel(mapa: previsao.MapaPrevisto, celulas: pd.DataFrame, imovel: car.Imovel, modelo: str,
                             hora: pd.Timestamp, desde: pd.Timestamp) -> None:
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
                   + ", hora a hora, em todos os modelos.")
    else:
        linha = f"**{mapa.nome} {imovel.onde} ({quando}):** {car.resumo(dele['valor'], mapa.decimais, mapa.unidade)}"
        lons, lats = coordenadas_das_celulas(dele, previsao.UF)
        de_onde = (f"Os modelos {imovel.onde}" + (f" (a média das {len(dele)} células)" if len(dele) > 1 else "")
                   + f", hora a hora. {conta_do_ponto()}")
    cabecalho_do_imovel(imovel, dele, linha, previsao.UF,
                        conta="Cada célula leva o valor do modelo, a mesma bilinear que pinta o mapa"
                              + ("; o imóvel leva o pior nível delas." if mapa.risco and len(dele) > 1 else "."))
    tabelas = previsoes_dos_modelos(mapa)
    graficos_da_hora(mapa, lambda coluna: horas_no_ponto(coluna, tabelas, lons, lats, desde), hora, de_onde)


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
# Como no observado (veja PÁGINAS DO OBSERVADO, em app/paginas/observado.py), a pedido da equipe, que
# aprovou o observado em 24/11/2026: uma página por assunto, com o seletor "Mapa: Navegável | Boletim" e
# um mapa por vez.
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


def barra_da_previsao(aviso, com_modelo: bool = True,
                      no_risco: bool = False) -> tuple[str, pd.DataFrame, car.Imovel | None]:
    # A barra lateral das quatro páginas: o modelo dos mapas (a Semanas é sempre do EC46), o mapa de
    # fundo e o imóvel do CAR, que valem para a vista navegável. No risco, só os modelos com rajada:
    # o MONAN fica de fora, e quem vinha nele cai no primeiro
    with st.sidebar:
        st.header("Filtros")
        modelo = config.MODELO_SEMANAS
        if com_modelo:
            todos = fonte.modelos_da_previsao()
            modelos = [modelo for modelo in todos if previsao.tem_rajada(modelo) or not no_risco]
            if st.session_state.get("mapas_previstos_modelo") not in modelos:
                st.session_state["mapas_previstos_modelo"] = modelos[0]
            sem_risco = [openmeteo.NOMES[modelo] for modelo in todos if modelo not in modelos]
            modelo = st.radio("Modelo", modelos, format_func=openmeteo.NOMES.get, key="mapas_previstos_modelo",
                              help="O do mapa, um por vez. No clique num ponto ou numa estação do mapa navegável, "
                                   "todos aparecem lado a lado; os gráficos embaixo do mapa têm a escolha deles. "
                                   f"{previsao.alcance_dos_modelos(modelos, maiuscula=True)}."
                                   + (f" O {' e o '.join(sem_risco)} não entra no risco: não dá a rajada, uma das "
                                      "três condições." if sem_risco else ""))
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
    mapa = previsao.do_modelo(mapa, prevista.modelo)   # a chuva de 3 em 3 horas do MONAN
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
                                   config.ROTULOS_RISCO, credito=previsao.credito(modelo))
        desenhar = lambda: mapas.mapa_classes_interpolado(nivel, gdf, mapa.nome, espec, base)  # noqa: E731
        gravar = geotiff_da_grade(nivel, previsao.UF, mapa.titulo, quando, previsao.credito(modelo),
                                  metodo_do_risco_previsto(modelo, rodada), classes=True)
        ajuda = AJUDA_DO_GEOTIFF_DO_RISCO
    else:
        valores = previsao.valores_da_hora(prevista.horaria, mapa.coluna, hora)
        grade = previsao.superficie(valores, prevista.pontos_grade, base.lon_grade, base.lat_grade)
        if grade is None:
            st.info(f"O {openmeteo.NOMES[modelo]} não traz {mapa.nome.lower()} para {previsao.nome_da_hora(hora)}.")
            return None
        niveis = previsao.niveis(mapa, ajustar=ajustar, horas=float(previsao.passo(modelo)))
        escala = None if niveis is None else tuple(float(nivel) for nivel in niveis)
        png = mapa_previsto(("hora", modelo, rodada, hora), mapa.nome, mapa.paleta, mapa.unidade, mapa.decimais,
                            mapa.setas, rotulos, escala, _grade=grade, _estacoes=pontos)
        imagem_na_caixa(png, caixa,
                        None if escala is None else barra_de_escala(mapa.paleta, escala, mapa.unidade))
        no_estado = grade[base.dentro_uf]
        texto.caption(f"{np.nanmin(no_estado):.{mapa.decimais}f} a {np.nanmax(no_estado):.{mapa.decimais}f} "
                      f"{mapa.unidade} · {mapa.regra}.")
        espec = boletim.espec(mapa.titulo, mapa.grandeza, mapa.unidade, mapa.paleta, mapa.decimais, previsao.UF,
                              quando, mapa.setas, credito=previsao.credito(modelo), coluna=mapa.nome)
        desenhar = lambda: mapas.mapa_de_grade(grade, gdf, espec, base,  # noqa: E731
                                               niveis=list(escala) if escala else 20)
        gravar = geotiff_previsto(valores, prevista.pontos_grade, mapa.nome, mapa.unidade, quando,
                                  metodo_previsto(modelo, rodada, prevista.pontos_grade),
                                  credito=previsao.credito(modelo))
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
    mapa = previsao.mapa_da_hora(nome_do_mapa, modelo)
    base, grade_risco = base_cartografica(previsao.UF), grade_do_ponto(previsao.UF)
    escala = None
    if not mapa.risco:
        niveis = previsao.niveis(mapa, horas=float(previsao.passo(modelo)))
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
    # As horas entre dois quadros: o salto entre as saídas do modelo vezes as horas entre elas (o MONAN
    # sai de 3 em 3)
    salto = animacao.intervalo(horas, momentos) * previsao.passo(prevista.modelo)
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
    todos = list(fonte.modelos_da_previsao())
    st.session_state["previsao_modelos"] = [modelo for modelo in st.session_state.get("previsao_modelos", todos)
                                            if modelo in todos]
    modelos = modelos_tela.multiselect("Modelos", todos, format_func=openmeteo.NOMES.get, key="previsao_modelos",
                                       help="Cada modelo ganha a sua linha (ou barra), lado a lado. "
                                            f"{previsao.alcance_dos_modelos(todos, maiuscula=True)}.")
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
               f"horas. {dia}; no modo por dia entram só os dias inteiros. {credito_da_previsao(modelos)}")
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
    if modo == variaveis.HORA and (horaria["modelo"] == previsao.MONAN).any():
        regras += (". O MONAN sai de 3 em 3 horas" + (": a chuva dele é a das 3 horas que terminam ali"
                                                     if grandeza == "Chuva" else ""))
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
    dados = previsao_da_estacao(estacoes, nome, [modelo for modelo in modelos if previsao.tem_rajada(modelo)])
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
    sem_rajada = [openmeteo.NOMES[modelo] for modelo in modelos if not previsao.tem_rajada(modelo)]
    st.caption("O pior nível de cada dia pela regra 30-30-30, aplicada a cada hora prevista, como no produto. No "
               "balão, as horas em risco alto."
               + (f" O {' e o '.join(sem_rajada)} fica de fora: não dá a rajada, uma das três condições."
                  if sem_rajada else ""))


# ----- MAPAS -----------------------------------------------------------------------------------
def pagina_mapas_previstos() -> None:
    # Desde 18/12/2026, com o mapa à esquerda e o painel à direita (mapa_e_painel), como as páginas do
    # observado: à esquerda, os controles, o dia ou a hora e o mapa; no painel, o cartão no lugar do
    # título, a previsão nas estações, a legenda e o "Baixar" do mapa, todos os modelos no ponto clicado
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
    # mapa, todos os modelos no ponto clicado e o gráfico da estação
    lado, painel = mapa_e_painel("chuva_prevista")
    with lado:
        corpo_da_chuva_prevista(lado, painel)


def corpo_da_chuva_prevista(lado: DeltaGenerator, painel: DeltaGenerator) -> None:
    filtros = filtros_do_mapa(lado, "chuva_prevista")
    cartao, aviso, numeros, info, embaixo = (painel.empty(), *(painel.container() for _ in range(4)))
    cartao.html(cartao_do_painel("Previsão · modelos", "Chuva prevista",
                                 previsao.nomes_dos_modelos(fonte.modelos_da_previsao()), False))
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
    # de uma hora), a legenda e o "Baixar" do mapa, todos os modelos no ponto clicado, o calendário da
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
    modelo, estacoes, imovel = barra_da_previsao(aviso, no_risco=True)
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
