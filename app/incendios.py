"""Página do Informativo de Incêndios (menu: Incêndios → Informativo).

Reúne, para o boletim de monitoramento de incêndios florestais de MS:
  1. a tabela comparativa de cicatrizes (área queimada e eventos por bioma);
  2. gráficos de área queimada (por mês, acumulada, por uso do solo e por município);
  3. o mapa das cicatrizes — próxima etapa;
  4. o mapa de previsão de chuva 96 h — próxima etapa;
  5. o resumo/atalho do risco de fogo — próxima etapa.

A tela fica aqui; as contas de cicatrizes estão em `modulos/cicatrizes.py`, testadas. Esta página é
**aditiva**: entra no menu por uma linha em `st.navigation`, no `explorador.py`, sem alterar nada
do que já existe no painel. A estética segue o padrão do painel (st.metric, st.dataframe e Altair).
"""
import io
from datetime import date, datetime, timezone

import altair as alt
import geopandas as gpd
import pandas as pd
import pydeck as pdk
import streamlit as st
from matplotlib import colormaps
from matplotlib.cm import ScalarMappable
from matplotlib.colors import BoundaryNorm, Normalize
from matplotlib.figure import Figure

from app import previsao
from modulos import certificados, cicatrizes, config, fonte, mapas, openmeteo

# Variação de fogo: queda é boa (verde), aumento é ruim (vermelho). As cores batem com o
# delta_color="inverse" das métricas, onde um valor negativo já aparece em verde.
COR_QUEDA = "#137333"
COR_AUMENTO = "#b42318"

# Cor de preenchimento dos polígonos por bioma (RGBA, semitransparente) no mapa.
CORES_BIOMA = {"Cerrado": [217, 119, 6, 150], "Pantanal": [30, 58, 138, 150],
               "Mata Atlântica": [19, 115, 51, 150]}

# Mapas base (estilos Carto, gratuitos e sem token). Nome exibido -> URL do estilo.
MAPAS_BASE = {
    "Claro": "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
    "Escuro": "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
    "Ruas": "https://basemaps.cartocdn.com/gl/voyager-gl-style/style.json",
}


def _legenda_biomas_html() -> str:
    """Legenda das cores por bioma, gerada do mesmo CORES_BIOMA do mapa (fica em sincronia).

    O pydeck não desenha legenda; esta vai à parte, embaixo do mapa. Sem cor de texto fixa, para
    se adaptar ao tema claro/escuro do painel.
    """
    itens = "".join(
        f'<span style="display:inline-flex;align-items:center;gap:6px;margin:0 6px">'
        f'<span style="width:14px;height:14px;border:1px solid #888;border-radius:2px;'
        f'background:rgb({r},{g},{b});display:inline-block"></span>{bioma}</span>'
        for bioma, (r, g, b, _a) in CORES_BIOMA.items())
    return ('<div style="display:flex;gap:10px;flex-wrap:wrap;justify-content:center;'
            f'font-size:13px;margin:6px 0 2px">{itens}</div>')


# ─────────────────────────────── períodos ────────────────────────────────

def _menos_um_ano(dia: date) -> date:
    """O mesmo dia no ano anterior (29/02 vira 28/02 quando o ano anterior não é bissexto)."""
    try:
        return dia.replace(year=dia.year - 1)
    except ValueError:
        return dia.replace(year=dia.year - 1, day=28)


def _periodos_ate_hoje() -> tuple[tuple[date, date], tuple[date, date]]:
    """Ano corrente de 1º/jan até hoje, contra 1º/jan até a mesma data do ano anterior."""
    hoje = date.today()
    atual = (date(hoje.year, 1, 1), hoje)
    anterior = (date(hoje.year - 1, 1, 1), _menos_um_ano(hoje))
    return anterior, atual


def _escolher_periodos():
    """Barra lateral do período: hoje (automático) ou um intervalo com comparação automática."""
    st.header("Período")
    modo = st.radio("Data de corte", ["Hoje (automático)", "Período personalizado"], key="inc_modo",
                    help="No automático, compara 1º/jan até hoje com o mesmo intervalo do ano "
                         "anterior. Recalcula sozinho a cada dia.")
    if modo.startswith("Hoje"):
        return _periodos_ate_hoje()

    hoje = date.today()
    intervalo = st.date_input("Período de análise", format="DD/MM/YYYY", max_value=hoje,
                              value=(date(hoje.year, 1, 1), hoje), key="inc_intervalo",
                              help="O sistema compara automaticamente com o mesmo intervalo do ano anterior.")
    if len(intervalo) != 2:
        st.info("Escolha a data inicial e a final.")
        st.stop()
    atual = (intervalo[0], intervalo[1])
    anterior = (_menos_um_ano(intervalo[0]), _menos_um_ano(intervalo[1]))
    st.caption(f"Comparando com {anterior[0]:%d/%m/%Y} – {anterior[1]:%d/%m/%Y}.")
    return anterior, atual


# ─────────────────────────────── consultas (cache) ───────────────────────────

@st.cache_data(ttl=3600, show_spinner="Consultando as cicatrizes do IMASUL…")
def _comparativo(anterior, atual):
    return cicatrizes.comparativo(anterior, atual)


@st.cache_data(ttl=3600, show_spinner="Montando os gráficos…")
def _area_mensal(anterior, atual):
    return cicatrizes.area_mensal(anterior, atual)


@st.cache_data(ttl=3600)
def _area_categoria(atual):
    return cicatrizes.area_por_categoria(*atual)


@st.cache_data(ttl=3600)
def _area_municipio(atual):
    return cicatrizes.area_por_municipio(*atual, top=12)


@st.cache_data(ttl=3600, show_spinner="Consultando os atos declaratórios do CBMMS…")
def _comparativo_atos(anterior, atual):
    return certificados.comparativo(anterior, atual)


# ─────────────────────────────── formatação ──────────────────────────────

def _fmt(valor: float, casas: int = 0) -> str:
    """Número no formato brasileiro: ponto nos milhares, vírgula nos decimais."""
    return f"{valor:,.{casas}f}".replace(",", "§").replace(".", ",").replace("§", ".")


def _data_br(epoch_ms) -> str:
    """Epoch em milissegundos (como o GeoJSON traz a data) → 'DD/MM/AAAA'."""
    try:
        return datetime.fromtimestamp(float(epoch_ms) / 1000, tz=timezone.utc).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return "—"


def _delta_pct(anterior: float, atual: float) -> str:
    """A variação como texto com sinal, para o delta das métricas (ex.: '-74,6%')."""
    pct = cicatrizes.variacao_pct(anterior, atual)
    return "novo" if pct == float("inf") else f"{pct:+.1f}%".replace(".", ",")


def _rotulo_var(pct: float) -> str:
    """A variação com seta, para a coluna da tabela (ex.: '▼ 74,6%')."""
    if pct == float("inf"):
        return "▲ —"
    seta = "▲" if pct >= 0 else "▼"
    return f"{seta} {_fmt(abs(pct), 1)}%"


def _cor_var(texto) -> str:
    """Estilo da célula de variação (fogo): verde para queda, vermelho para aumento."""
    if isinstance(texto, str) and texto.startswith("▲"):
        return f"color:{COR_AUMENTO};font-weight:700"
    if isinstance(texto, str) and texto.startswith("▼"):
        return f"color:{COR_QUEDA};font-weight:700"
    return ""


def _cor_var_prevencao(texto) -> str:
    """Estilo da célula de variação (prevenção): aumentar atos é bom (verde), cair é ruim (vermelho)."""
    if isinstance(texto, str) and texto.startswith("▲"):
        return f"color:{COR_QUEDA};font-weight:700"
    if isinstance(texto, str) and texto.startswith("▼"):
        return f"color:{COR_AUMENTO};font-weight:700"
    return ""


# ─────────────────────────────── seções ──────────────────────────────────

def _secao_tabela(anterior, atual) -> bool:
    """Seção 1: a tabela comparativa de cicatrizes. Devolve False se faltou credencial/dado."""
    try:
        tabela = _comparativo(anterior, atual)
    except cicatrizes.ErroCicatrizes as erro:
        st.error(f"Não foi possível consultar as cicatrizes do IMASUL: {erro}")
        st.info("Preencha `ARCGIS_USUARIO` e `ARCGIS_SENHA` (ou `ARCGIS_TOKEN`) no `.env` "
                "do servidor ou nos Secrets do Streamlit Cloud, e recarregue.")
        return False

    ano_ant, ano_atu = anterior[0].year, atual[0].year
    st.subheader("Área queimada e eventos de fogo por bioma")

    area_ant, area_atu = tabela["area_anterior"].sum(), tabela["area_atual"].sum()
    ev_ant, ev_atu = int(tabela["eventos_anterior"].sum()), int(tabela["eventos_atual"].sum())
    col_area, col_ev = st.columns(2)
    col_area.metric(f"Área queimada em {ano_atu} (ha)", _fmt(area_atu),
                    delta=_delta_pct(area_ant, area_atu), delta_color="inverse",
                    help=f"Contra {_fmt(area_ant)} ha no mesmo período de {ano_ant}.")
    col_ev.metric(f"Eventos de fogo em {ano_atu}", _fmt(ev_atu),
                  delta=_delta_pct(ev_ant, ev_atu), delta_color="inverse",
                  help=f"Contra {_fmt(ev_ant)} no mesmo período de {ano_ant}.")

    col_a_ant, col_a_atu, col_va = f"Área {ano_ant} (ha)", f"Área {ano_atu} (ha)", "Δ Área"
    col_e_ant, col_e_atu, col_ve = f"Eventos {ano_ant}", f"Eventos {ano_atu}", "Δ Eventos"
    detalhe = pd.DataFrame({
        "Bioma": list(tabela.index),
        col_a_ant: [_fmt(tabela.loc[b, "area_anterior"]) for b in tabela.index],
        col_a_atu: [_fmt(tabela.loc[b, "area_atual"]) for b in tabela.index],
        col_va: [_rotulo_var(tabela.loc[b, "var_area"]) for b in tabela.index],
        col_e_ant: [_fmt(tabela.loc[b, "eventos_anterior"]) for b in tabela.index],
        col_e_atu: [_fmt(tabela.loc[b, "eventos_atual"]) for b in tabela.index],
        col_ve: [_rotulo_var(tabela.loc[b, "var_eventos"]) for b in tabela.index],
    })
    st.dataframe(detalhe.style.map(_cor_var, subset=[col_va, col_ve]),
                 hide_index=True, width="stretch")
    st.caption(
        f"Período de {atual[0]:%d/%m/%Y} a {atual[1]:%d/%m/%Y}, comparado ao mesmo período do "
        f"ano anterior ({anterior[0]:%d/%m/%Y} a {anterior[1]:%d/%m/%Y}). "
        "Fonte dos dados: IMASUL/UNIGEO.")
    return True


def _secao_atos(anterior, atual) -> None:
    """Seção: atos declaratórios em prevenção (ACCIF) por bioma, ao vivo da API do CBMMS.

    É a tabela de prevenção do boletim: quantidade de certificados florestais (atos de conformidade)
    emitidos no período, por bioma, contra o mesmo período do ano anterior. Aumentar é bom.
    """
    st.subheader("Atos declaratórios em prevenção por bioma")
    try:
        tabela = _comparativo_atos(anterior, atual)
    except certificados.ErroCertificados as erro:
        st.warning(f"Não foi possível consultar os atos declaratórios do CBMMS: {erro}")
        st.info("Preencha `CBMMS_API_KEY` no `.env` do servidor ou nos Secrets do Streamlit Cloud, "
                "e recarregue.")
        return

    ano_ant, ano_atu = anterior[0].year, atual[0].year
    # Total distinto de certificados (não dupla-conta multi-bioma); recuo para a soma por bioma.
    total_ant = int(tabela.attrs.get("total_anterior") or tabela["atos_anterior"].sum())
    total_atu = int(tabela.attrs.get("total_atual") or tabela["atos_atual"].sum())
    st.metric(f"Atos declaratórios em {ano_atu}", _fmt(total_atu),
              delta=_delta_pct(total_ant, total_atu),
              help=f"Contra {_fmt(total_ant)} no mesmo período de {ano_ant}. "
                   "Mais atos indica mais imóveis em conformidade com a prevenção. "
                   "Total de certificados distintos; a soma por bioma pode ser maior.")

    col_ant, col_atu, col_var = f"Atos {ano_ant}", f"Atos {ano_atu}", "Δ"
    detalhe = pd.DataFrame({
        "Bioma": list(tabela.index),
        col_ant: [_fmt(tabela.loc[b, "atos_anterior"]) for b in tabela.index],
        col_atu: [_fmt(tabela.loc[b, "atos_atual"]) for b in tabela.index],
        col_var: [_rotulo_var(tabela.loc[b, "var"]) for b in tabela.index],
    })
    st.dataframe(detalhe.style.map(_cor_var_prevencao, subset=[col_var]),
                 hide_index=True, width="stretch")
    st.caption(
        f"Período de {atual[0]:%d/%m/%Y} a {atual[1]:%d/%m/%Y}, comparado ao mesmo período do ano "
        f"anterior ({anterior[0]:%d/%m/%Y} a {anterior[1]:%d/%m/%Y}). Certificados florestais "
        "(atos declaratórios de conformidade, NT-45/CBMMS/2021) nas situações emitido e vencido; um "
        "certificado com mais de um bioma conta em cada um. Fonte dos dados: CBMMS.")


def _grafico_mensal(dados: pd.DataFrame) -> alt.Chart:
    """Barras de área queimada por mês, ano atual × anterior lado a lado."""
    return (alt.Chart(dados).mark_bar().encode(
        x=alt.X("mes_nome:N", title=None, sort=alt.EncodingSortField(field="mes", order="ascending")),
        xOffset=alt.XOffset("periodo:N"),
        y=alt.Y("area:Q", title="Área queimada (ha)", axis=alt.Axis(grid=True, gridOpacity=0.25)),
        color=alt.Color("periodo:N", title="Ano", legend=alt.Legend(orient="bottom")),
        tooltip=[alt.Tooltip("periodo:N", title="Ano"), alt.Tooltip("mes_nome:N", title="Mês"),
                 alt.Tooltip("area:Q", title="Área (ha)", format=",.0f")],
    ).properties(height=300))


def _grafico_acumulado(dados: pd.DataFrame) -> alt.Chart:
    """Linha da área queimada acumulada ao longo do ano, atual × anterior."""
    d = dados.sort_values(["periodo", "mes"]).copy()
    d["acumulado"] = d.groupby("periodo")["area"].cumsum()
    return (alt.Chart(d).mark_line(point=True, strokeWidth=2).encode(
        x=alt.X("mes_nome:N", title=None, sort=alt.EncodingSortField(field="mes", order="ascending")),
        y=alt.Y("acumulado:Q", title="Área acumulada (ha)", axis=alt.Axis(grid=True, gridOpacity=0.25)),
        color=alt.Color("periodo:N", title="Ano", legend=alt.Legend(orient="bottom")),
        tooltip=[alt.Tooltip("periodo:N", title="Ano"), alt.Tooltip("mes_nome:N", title="Mês"),
                 alt.Tooltip("acumulado:Q", title="Acumulado (ha)", format=",.0f")],
    ).properties(height=300))


def _grafico_ranking(dados: pd.DataFrame, campo: str, titulo_eixo: str) -> alt.Chart:
    """Barras horizontais (ranking) de área queimada por categoria ou município."""
    return (alt.Chart(dados).mark_bar(color="#b45309").encode(
        y=alt.Y(f"{campo}:N", title=None, sort="-x"),
        x=alt.X("area:Q", title="Área queimada (ha)", axis=alt.Axis(grid=True, gridOpacity=0.25)),
        tooltip=[alt.Tooltip(f"{campo}:N", title=titulo_eixo),
                 alt.Tooltip("area:Q", title="Área (ha)", format=",.0f")],
    ).properties(height=max(200, len(dados) * 30)))


def _secao_graficos(anterior, atual) -> None:
    """Seção 2: gráficos de área queimada (por mês, acumulada, uso do solo e município)."""
    try:
        mensal = _area_mensal(anterior, atual)
        categoria = _area_categoria(atual)
        municipio = _area_municipio(atual)
    except cicatrizes.ErroCicatrizes as erro:
        st.warning(f"Não foi possível carregar os gráficos: {erro}")
        return

    st.subheader("Área queimada por mês")
    if mensal.empty:
        st.info("Sem dados no período.")
    else:
        st.altair_chart(_grafico_mensal(mensal), width="stretch")
        st.caption("Barras lado a lado: o ano atual contra o mesmo mês do ano anterior. "
                   "O pico costuma vir na seca (ago–out).")

        st.subheader("Área acumulada no ano")
        st.altair_chart(_grafico_acumulado(mensal), width="stretch")
        st.caption("Soma corrida mês a mês: mostra se o ano está acima ou abaixo do anterior.")

    esquerda, direita = st.columns(2)
    with esquerda:
        st.subheader("Por uso do solo")
        if categoria.empty:
            st.info("Sem dados no período.")
        else:
            st.altair_chart(_grafico_ranking(categoria, "categoria", "Uso do solo"), width="stretch")
    with direita:
        st.subheader("Municípios mais atingidos")
        if municipio.empty:
            st.info("Sem dados no período.")
        else:
            st.altair_chart(_grafico_ranking(municipio, "municipio", "Município"), width="stretch")
    st.caption("Uso do solo e municípios: área queimada no período atual. Fonte: IMASUL/UNIGEO.")


@st.cache_data(ttl=3600, show_spinner="Carregando o mapa das cicatrizes…")
def _geometrias(atual):
    """Geometrias do período (GeoJSON do portal), guardadas por período no cache."""
    return cicatrizes.geometrias(*atual)


def _secao_mapa(atual) -> None:
    """Seção 3: o mapa das cicatrizes, puxado ao vivo do serviço do IMASUL (pydeck)."""
    st.subheader("Mapa das cicatrizes")
    try:
        colecao = _geometrias(atual)
    except cicatrizes.ErroCicatrizes as erro:
        st.warning(f"Não foi possível carregar o mapa: {erro}")
        return

    feicoes = colecao.get("features", [])
    if not feicoes:
        st.info("Sem cicatrizes no período.")
        return

    nome_base = st.selectbox("Mapa base", list(MAPAS_BASE),
                             index=list(MAPAS_BASE).index("Escuro"), key="inc_mapa_base")

    for feicao in feicoes:
        props = feicao.setdefault("properties", {})
        bioma = cicatrizes.normalizar_bioma(str(props.get("bioma", "")))
        props["bioma"] = bioma
        props["cor"] = CORES_BIOMA.get(bioma, [180, 83, 9, 150])
        props["area_fmt"] = _fmt(float(props.get("area_ha") or 0), 1)
        props["data_fmt"] = _data_br(props.get("goes_data"))

    camada = pdk.Layer("GeoJsonLayer", data=colecao, get_fill_color="properties.cor",
                       get_line_color=[90, 90, 90], line_width_min_pixels=0.3,
                       stroked=True, filled=True, pickable=True)
    vista = pdk.ViewState(latitude=-20.5, longitude=-54.5, zoom=5.2)
    # Mesma coluna central e tamanho do mapa de chuva, para os dois mapas ficarem iguais.
    _, meio, _ = st.columns([1, 2, 1])
    with meio:
        st.pydeck_chart(
            pdk.Deck(layers=[camada], initial_view_state=vista, map_style=MAPAS_BASE[nome_base],
                     tooltip={"html": "<b>Bioma:</b> {bioma}<br><b>Município:</b> {municipio}"
                                      "<br><b>Área:</b> {area_fmt} ha<br><b>Data:</b> {data_fmt}"}),
            width="stretch", height=400)
        st.markdown(_legenda_biomas_html(), unsafe_allow_html=True)
        st.caption(f"{len(feicoes)} cicatrizes no período, ao vivo do serviço do IMASUL — o mapa "
                   "atualiza ao mudar o período. Clique num polígono para ver os detalhes. Base: Carto.")


@st.cache_resource(show_spinner=False)
def _base_ms() -> mapas.BaseCartografica:
    """Base cartográfica de MS (contorno, grade, máscara), carregada uma vez."""
    return mapas.carregar_base(config.RECORTE)


@st.cache_data(ttl=86400, show_spinner=False)
def _estacoes_ms():
    """A lista de estações do INMET em MS (coordenadas), para os números sobre o mapa.

    A lista de estações do INMET é aberta (sem token). Vazia se a API não responder.
    """
    try:
        return fonte.estacoes(config.UF)
    except fonte.ErroFonte:
        return pd.DataFrame()


@st.cache_data(ttl=1800, show_spinner="Buscando a previsão de chuva (Open-Meteo)…")
def _previsao_diaria(modelo, rodada_iso):
    """A previsão diária do modelo na grade de MS e nas estações, guardada por rodada.

    Reaproveita o openmeteo.py da equipe (`buscar` + `diario`), a mesma base dos mapas da previsão.
    `rodada_iso` entra na chave do cache para a busca refazer quando o modelo muda de rodada.
    """
    pontos_grade = openmeteo.pontos_da_grade()
    diaria_grade = openmeteo.diario(openmeteo.buscar(pontos_grade, (modelo,), dias=5), config.FUSO_MS)
    estacoes = _estacoes_ms()
    if estacoes.empty:
        diaria_estacoes = pd.DataFrame()
    else:
        horaria = openmeteo.buscar(openmeteo.pontos_das_estacoes(estacoes), (modelo,), dias=5)
        diaria_estacoes = openmeteo.diario(horaria, config.FUSO_MS)
    return pontos_grade, diaria_grade, diaria_estacoes


def _pontos_previstos(pontos: pd.DataFrame, nome: str):
    """As estações com a previsão no ponto delas, prontas para o mapa; vazias se não houver.

    Reproduz o `_pontos_previstos` do explorador, para o mapa sair idêntico ao da previsão.
    """
    gdf = mapas.preparar_pontos(pontos, nome, nome)
    if gdf is None:
        colunas = ["Estação", "Latitude", "Longitude", nome, "Direção (°)"]
        gdf = gpd.GeoDataFrame(pd.DataFrame(columns=colunas),
                               geometry=gpd.points_from_xy([], []), crs="EPSG:4326")
    return gdf


def _barra_escala(paleta: str, niveis: tuple, unidade: str) -> bytes:
    """Régua horizontal de cores para ir embaixo do mapa (mesma ideia da do painel)."""
    so_acima = float(min(niveis)) > 0
    continua = len(niveis) > mapas.MAX_CLASSES
    norma = (Normalize(vmin=min(niveis), vmax=max(niveis)) if continua
             else BoundaryNorm(niveis, ncolors=256, extend="max" if so_acima else "both"))
    fig = Figure(figsize=(4.0, 0.62))
    eixo = fig.add_axes([0.02, 0.55, 0.96, 0.38])
    barra = fig.colorbar(ScalarMappable(norm=norma, cmap=colormaps[paleta]), cax=eixo,
                         orientation="horizontal", extend="max" if so_acima else "both",
                         ticks=None if continua else list(niveis))
    barra.set_label(unidade, color="#9a9a9a", size=8, labelpad=2)
    barra.ax.tick_params(colors="#9a9a9a", labelsize=7, length=2, pad=1)
    barra.outline.set_edgecolor("#9a9a9a")
    barra.outline.set_alpha(0.4)
    fig.patch.set_alpha(0)
    arquivo = io.BytesIO()
    fig.savefig(arquivo, format="png", dpi=150, bbox_inches="tight", transparent=True)
    return arquivo.getvalue()


def _png_mapa_chuva(grade, base, escala, pontos, nome) -> bytes:
    """Desenha a superfície de chuva + os números das estações (mapas.mapa_de_grade, Blues)."""
    espec = mapas.EspecMapa(tabela="", coluna=nome, titulo=nome, subtitulo="",
                            arquivo="", cmap="Blues", unidade="Chuva (mm)", ranking="", decimais=1)
    figura = mapas.mapa_de_grade(grade, _pontos_previstos(pontos, nome), espec, base,
                                 niveis=list(escala) if escala else 20, tela=mapas.Tela(rotulos=True))
    arquivo = io.BytesIO()
    figura.savefig(arquivo, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    return arquivo.getvalue()


def _secao_chuva() -> None:
    """Seção 4: mapa da chuva acumulada prevista (~96 h), igual ao da previsão (com os números)."""
    st.subheader("Previsão de chuva — 96 h")
    modelo = st.selectbox("Modelo", list(config.MODELOS_PREVISAO), format_func=openmeteo.NOMES.get,
                          key="inc_modelo_chuva",
                          help="Chuva acumulada prevista para as próximas 96 h (4 dias). ECMWF é o padrão.")
    try:
        rodada = openmeteo.rodadas((modelo,))[modelo]
    except openmeteo.ErroOpenMeteo as erro:
        st.warning(f"Open-Meteo indisponível no momento: {erro}")
        return
    try:
        pontos_grade, diaria_grade, diaria_estacoes = _previsao_diaria(modelo, rodada.isoformat())
    except openmeteo.ErroOpenMeteo as erro:
        st.warning(f"Não foi possível buscar a previsão de chuva: {erro}")
        return

    base = _base_ms()
    mapa = previsao.MAPAS["Chuva acumulada"]
    hoje = pd.Timestamp.now(tz=config.FUSO_MS).date()
    dias = previsao.dias_inteiros(diaria_grade, hoje)
    if not dias:
        st.info(f"O {openmeteo.NOMES[modelo]} não trouxe dias inteiros de previsão.")
        return
    dia = dias[min(3, len(dias) - 1)]   # hoje + até 3 dias = ~96 h

    grade = previsao.superficie(previsao.valores_do_dia(diaria_grade, mapa, dia, hoje),
                                pontos_grade, base.lon_grade, base.lat_grade)
    if grade is None:
        st.info(f"O {openmeteo.NOMES[modelo]} não traz chuva acumulada para esse período.")
        return

    estacoes = _estacoes_ms()
    pontos = (previsao.nas_estacoes(diaria_estacoes, estacoes, mapa, dia, hoje)
              if not (estacoes.empty or diaria_estacoes.empty) else pd.DataFrame())
    niveis = previsao.niveis(mapa, previsao.dias_somados(mapa, dia, hoje))
    escala = None if niveis is None else tuple(float(n) for n in niveis)

    # Mesma coluna central e legenda fina dos mapas da previsão.
    _, meio, _ = st.columns([1, 2, 1])
    with meio:
        st.image(_png_mapa_chuva(grade, base, escala, pontos, mapa.nome), width="stretch")
        if escala is not None:
            st.image(_barra_escala("Blues", escala, "mm"), width="stretch")
        st.caption(f"Chuva acumulada prevista de {hoje:%d/%m} a {dia:%d/%m} ({openmeteo.NOMES[modelo]}, "
                   f"rodada de {rodada:%d/%m %H} UTC). Os números são a previsão no ponto de cada "
                   "estação. Fonte: Open-Meteo.com (dados do ECMWF, NOAA e DWD).")


def pagina_incendios() -> None:
    """A página do informativo de incêndios, servida pelo menu do painel."""
    st.title("Informativo de Incêndios — MS")

    with st.sidebar:
        anterior, atual = _escolher_periodos()

    if not _secao_tabela(anterior, atual):
        return

    st.divider()
    _secao_atos(anterior, atual)

    st.divider()
    _secao_graficos(anterior, atual)

    st.divider()
    _secao_mapa(atual)

    st.divider()
    _secao_chuva()

    # Próxima seção (em desenvolvimento, sem mexer no que já existe)
    st.divider()
    with st.expander("Risco de fogo — em desenvolvimento"):
        st.info("Próxima etapa: resumo e atalho para a página de risco de fogo já existente.")
