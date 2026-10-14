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
from datetime import date, datetime, timezone

import altair as alt
import pandas as pd
import pydeck as pdk
import streamlit as st

from modulos import cicatrizes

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
    """Estilo da célula de variação: verde para queda, vermelho para aumento."""
    if isinstance(texto, str) and texto.startswith("▲"):
        return f"color:{COR_AUMENTO};font-weight:700"
    if isinstance(texto, str) and texto.startswith("▼"):
        return f"color:{COR_QUEDA};font-weight:700"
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

    nome_base = st.selectbox("Mapa base", list(MAPAS_BASE), key="inc_mapa_base")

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
    st.pydeck_chart(
        pdk.Deck(layers=[camada], initial_view_state=vista, map_style=MAPAS_BASE[nome_base],
                 tooltip={"html": "<b>Bioma:</b> {bioma}<br><b>Município:</b> {municipio}"
                                  "<br><b>Área:</b> {area_fmt} ha<br><b>Data:</b> {data_fmt}"}),
        width="stretch", height=520)
    st.caption(f"{len(feicoes)} cicatrizes no período, ao vivo do serviço do IMASUL — o mapa "
               "atualiza ao mudar o período. Clique num polígono para ver os detalhes. Base: Carto.")


def pagina_incendios() -> None:
    """A página do informativo de incêndios, servida pelo menu do painel."""
    st.title("Informativo de Incêndios — MS")

    with st.sidebar:
        anterior, atual = _escolher_periodos()

    if not _secao_tabela(anterior, atual):
        return

    st.divider()
    _secao_graficos(anterior, atual)

    st.divider()
    _secao_mapa(atual)

    # Próximas seções (em desenvolvimento, sem mexer no que já existe)
    st.divider()
    with st.expander("Previsão de chuva 96 h — em desenvolvimento"):
        st.info("Próxima etapa: o mapa de precipitação acumulada do Open-Meteo.")
    with st.expander("Risco de fogo — em desenvolvimento"):
        st.info("Próxima etapa: resumo e atalho para a página de risco de fogo já existente.")
