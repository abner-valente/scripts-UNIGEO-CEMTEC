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
from datetime import date, datetime, timedelta, timezone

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
from modulos import certificados, cicatrizes, config, focos, fonte, mapas, openmeteo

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


def _janela_365(hoje: date) -> tuple[tuple[date, date], tuple[date, date]]:
    """Últimos 365 dias contra os 365 dias imediatamente anteriores (mesmo período do ano anterior).

    É a janela de comparação dos totais e tabelas (um número por janela): área, eventos, atos,
    áreas protegidas. Rola sozinha a cada dia.
    """
    atual = (hoje - timedelta(days=365), hoje)
    anterior = (hoje - timedelta(days=730), hoje - timedelta(days=365))
    return anterior, atual


def _ano_calendario(hoje: date) -> tuple[tuple[date, date], tuple[date, date]]:
    """Ano corrente de 1º/jan até hoje, contra 1º/jan até a mesma data do ano anterior.

    É a base dos gráficos de sazonalidade (mês a mês, Jan→Dez), onde uma janela rolante de dezembro
    a dezembro não encaixaria no eixo dos meses.
    """
    atual = (date(hoje.year, 1, 1), hoje)
    anterior = (date(hoje.year - 1, 1, 1), _menos_um_ano(hoje))
    return anterior, atual


def _escolher_periodos():
    """Barra lateral do período. Devolve dois pares (anterior, atual):

    - comp: janela de comparação dos totais/tabelas (no automático, os últimos 365 dias; no
      personalizado, o intervalo escolhido × o mesmo intervalo do ano anterior);
    - graf: janela dos gráficos de sazonalidade (no automático, por ano-calendário; no
      personalizado, igual ao comp).

    Retorno achatado: comp_anterior, comp_atual, graf_anterior, graf_atual.
    """
    st.header("Período")
    modo = st.radio("Comparação", ["Últimos 365 dias (automático)", "Período personalizado"],
                    key="inc_modo",
                    help="No automático, compara os últimos 365 dias com o mesmo período do ano "
                         "anterior. Os gráficos de mês a mês ficam por ano-calendário. Recalcula "
                         "sozinho a cada dia.")
    hoje = date.today()
    if modo.startswith("Últimos"):
        comp_ant, comp_atu = _janela_365(hoje)
        graf_ant, graf_atu = _ano_calendario(hoje)
        st.caption(f"Últimos 365 dias ({comp_atu[0]:%d/%m/%Y} – {comp_atu[1]:%d/%m/%Y}) × "
                   f"mesmo período do ano anterior.")
        return comp_ant, comp_atu, graf_ant, graf_atu

    intervalo = st.date_input("Período de análise", format="DD/MM/YYYY", max_value=hoje,
                              value=(date(hoje.year, 1, 1), hoje), key="inc_intervalo",
                              help="O sistema compara automaticamente com o mesmo intervalo do ano anterior.")
    if len(intervalo) != 2:
        st.info("Escolha a data inicial e a final.")
        st.stop()
    atual = (intervalo[0], intervalo[1])
    anterior = (_menos_um_ano(intervalo[0]), _menos_um_ano(intervalo[1]))
    st.caption(f"Comparando com {anterior[0]:%d/%m/%Y} – {anterior[1]:%d/%m/%Y}.")
    return anterior, atual, anterior, atual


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


@st.cache_data(ttl=3600, show_spinner="Consultando os focos de calor do INPE…")
def _focos_totais(anterior, atual):
    return focos.totais(anterior, atual)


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


def _legenda_periodo(anterior, atual, fonte: str) -> str:
    """Legenda padrão do período comparado, reusada pelas seções de totais/tabelas."""
    return (f"Período de {atual[0]:%d/%m/%Y} a {atual[1]:%d/%m/%Y}, comparado ao mesmo período do "
            f"ano anterior ({anterior[0]:%d/%m/%Y} a {anterior[1]:%d/%m/%Y}). {fonte}")


# Categorias de área protegida nas cicatrizes do IMASUL (valor cru -> nome exibido).
AREAS_PROTEGIDAS = {"terra indigena": "Terras Indígenas", "UC": "Unidades de Conservação"}


def _area_da_categoria(df: pd.DataFrame, categoria: str) -> float:
    """A área (ha) de uma categoria no DataFrame de area_por_categoria; 0 se não houver."""
    linha = df[df["categoria"] == categoria]
    return float(linha["area"].iloc[0]) if not linha.empty else 0.0


# ─────────────────────────────── seções ──────────────────────────────────

# Ocorrências de incêndio em vegetação atendidas pelo CBMMS — números fixos do Boletim de Incêndios
# CEMTEC 2025 (ano calendário). O CBMMS ainda não expõe esse dado em API (a DTEL só publica os
# certificados florestais); trocar por um endpoint quando houver. São totais anuais, não a janela de
# 365 dias usada nos focos.
OCORRENCIAS_CBMMS_BOLETIM = {"2024": 5547, "2025": 4467}


def _secao_focos(anterior, atual) -> None:
    """Item 1 do boletim: focos de calor (todos os biomas) à esquerda; ocorrências do CBMMS à direita.

    Mesma métrica do boletim (quantidade, ano atual × anterior), mas no estilo nativo do painel
    (st.metric). Os focos vêm do INPE (satélite de referência AQUA_M-T) via IMASUL. A tabela de
    ocorrências fica reservada até definirmos a fonte.
    """
    esquerda, direita = st.columns(2)
    with esquerda:
        st.subheader("Focos de calor (todos os biomas)")
        try:
            total_ant, total_atu = _focos_totais(anterior, atual)
        except focos.ErroFocos as erro:
            st.warning(f"Não foi possível consultar os focos de calor do INPE: {erro}")
        else:
            col_ant, col_atu = st.columns(2)
            col_ant.metric("Ano anterior", _fmt(total_ant))
            col_atu.metric("Ano atual", _fmt(total_atu),
                           delta=_delta_pct(total_ant, total_atu), delta_color="inverse")
            st.caption(_legenda_periodo(
                anterior, atual,
                "Total do estado, satélite de referência AQUA_M-T. Fonte dos dados: INPE."))
    with direita:
        st.subheader("Ocorrências atendidas pelo CBMMS")
        val_ant = OCORRENCIAS_CBMMS_BOLETIM["2024"]
        val_atu = OCORRENCIAS_CBMMS_BOLETIM["2025"]
        col_ant, col_atu = st.columns(2)
        col_ant.metric("2024", _fmt(val_ant))
        col_atu.metric("2025", _fmt(val_atu),
                       delta=_delta_pct(val_ant, val_atu), delta_color="inverse")
        st.caption("Ocorrências de incêndio em vegetação atendidas pelo CBMMS, totais anuais "
                   "(2024 × 2025). Números fixos do Boletim de Incêndios CEMTEC 2025 — o CBMMS ainda "
                   "não publica esse dado em API. Fonte: Boletim CEMTEC / CBMMS.")


def _secao_tabela(anterior, atual) -> bool:
    """Seção 1: a tabela comparativa de cicatrizes. Devolve False se faltou credencial/dado."""
    try:
        tabela = _comparativo(anterior, atual)
    except cicatrizes.ErroCicatrizes as erro:
        st.error(f"Não foi possível consultar as cicatrizes do IMASUL: {erro}")
        st.info("Preencha `ARCGIS_USUARIO` e `ARCGIS_SENHA` (ou `ARCGIS_TOKEN`) no `.env` "
                "do servidor ou nos Secrets do Streamlit Cloud, e recarregue.")
        return False

    st.subheader("Área queimada e eventos de fogo por bioma")

    area_ant, area_atu = tabela["area_anterior"].sum(), tabela["area_atual"].sum()
    # Eventos: total de caq distintos no estado (um evento que cruza bioma conta uma vez); recuo
    # para a soma por bioma caso os attrs não venham.
    ev_ant = int(tabela.attrs.get("eventos_distintos_anterior") or tabela["eventos_anterior"].sum())
    ev_atu = int(tabela.attrs.get("eventos_distintos_atual") or tabela["eventos_atual"].sum())
    col_area, col_ev = st.columns(2)
    col_area.metric("Área queimada no período (ha)", _fmt(area_atu),
                    delta=_delta_pct(area_ant, area_atu), delta_color="inverse",
                    help=f"Contra {_fmt(area_ant)} ha no mesmo período do ano anterior.")
    col_ev.metric("Eventos de fogo no período", _fmt(ev_atu),
                  delta=_delta_pct(ev_ant, ev_atu), delta_color="inverse",
                  help=f"Contra {_fmt(ev_ant)} no mesmo período do ano anterior.")

    col_a_ant, col_a_atu, col_va = "Área anterior (ha)", "Área atual (ha)", "Δ Área"
    col_e_ant, col_e_atu, col_ve = "Eventos anterior", "Eventos atual", "Δ Eventos"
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
    st.caption(_legenda_periodo(
        anterior, atual,
        "O total de eventos é a contagem de eventos de fogo (CAQ) distintos no estado; como um mesmo "
        "evento pode cruzar dois biomas, a soma dos biomas pode ser maior que o total. "
        "Fonte dos dados: IMASUL/UNIGEO."))
    return True


def _secao_areas_protegidas(anterior, atual) -> None:
    """Seção: área queimada em áreas protegidas (Terras Indígenas e Unidades de Conservação).

    Reproduz, com a nossa conexão, as páginas de áreas protegidas do boletim. A classificação vem do
    campo `categoria` das cicatrizes do IMASUL (fonte diferente do LASA usado no boletim anual, então
    os números divergem). Aumentar a área queimada é ruim (vermelho), como nas cicatrizes.
    """
    st.subheader("Áreas protegidas — área queimada")
    try:
        cat_ant = _area_categoria(anterior)
        cat_atu = _area_categoria(atual)
    except cicatrizes.ErroCicatrizes as erro:
        st.warning(f"Não foi possível carregar as áreas protegidas: {erro}")
        return

    linhas = []
    total_ant = total_atu = 0.0
    for bruto, nome in AREAS_PROTEGIDAS.items():
        a, b = _area_da_categoria(cat_ant, bruto), _area_da_categoria(cat_atu, bruto)
        total_ant += a
        total_atu += b
        linhas.append((nome, a, b))

    st.metric("Área queimada em áreas protegidas (ha)", _fmt(total_atu),
              delta=_delta_pct(total_ant, total_atu), delta_color="inverse",
              help="Terras Indígenas + Unidades de Conservação. "
                   f"Contra {_fmt(total_ant)} ha no mesmo período do ano anterior.")

    col_ant, col_atu, col_var = "Área anterior (ha)", "Área atual (ha)", "Δ"
    detalhe = pd.DataFrame({
        "Área protegida": [nome for nome, _, _ in linhas],
        col_ant: [_fmt(a) for _, a, _ in linhas],
        col_atu: [_fmt(b) for _, _, b in linhas],
        col_var: [_rotulo_var(cicatrizes.variacao_pct(a, b)) for _, a, b in linhas],
    })
    st.dataframe(detalhe.style.map(_cor_var, subset=[col_var]), hide_index=True, width="stretch")
    st.caption(_legenda_periodo(
        anterior, atual,
        "Área queimada classificada como Terra Indígena ou Unidade de Conservação nas cicatrizes do "
        "IMASUL. O boletim anual usa o LASA (e separa a Rede Amolar), então os valores diferem. "
        "Fonte dos dados: IMASUL/UNIGEO."))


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

    # Total distinto de certificados (não dupla-conta multi-bioma); recuo para a soma por bioma.
    total_ant = int(tabela.attrs.get("total_anterior") or tabela["atos_anterior"].sum())
    total_atu = int(tabela.attrs.get("total_atual") or tabela["atos_atual"].sum())
    st.metric("Certificados no período", _fmt(total_atu),
              delta=_delta_pct(total_ant, total_atu),
              help=f"Contra {_fmt(total_ant)} no mesmo período do ano anterior. "
                   "Mais atos indica mais imóveis em conformidade com a prevenção. "
                   "Total de certificados distintos; a soma por bioma pode ser maior.")

    col_ant, col_atu, col_var = "Certificados anterior", "Certificados atual", "Δ"
    detalhe = pd.DataFrame({
        "Bioma": list(tabela.index),
        col_ant: [_fmt(tabela.loc[b, "atos_anterior"]) for b in tabela.index],
        col_atu: [_fmt(tabela.loc[b, "atos_atual"]) for b in tabela.index],
        col_var: [_rotulo_var(tabela.loc[b, "var"]) for b in tabela.index],
    })
    st.dataframe(detalhe.style.map(_cor_var_prevencao, subset=[col_var]),
                 hide_index=True, width="stretch")
    st.caption(_legenda_periodo(
        anterior, atual,
        "Contagem de **certificados** florestais (atos declaratórios de conformidade, "
        "NT-45/CBMMS/2021) nas situações emitido e vencido; um certificado com mais de um bioma "
        "conta em cada um. Difere da contagem de **propriedades** do boletim anual do CEMTEC, e a "
        "série da API começa em 2025. Fonte dos dados: CBMMS."))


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


def _secao_graficos(graf_anterior, graf_atual, comp_atual) -> None:
    """Seção 2: gráficos de área queimada.

    Os gráficos de sazonalidade (mês a mês e acumulada) usam a janela por ano-calendário
    (graf_*, Jan→Dez), para o eixo dos meses fazer sentido. Os rankings (uso do solo e município)
    usam a janela de comparação (comp_atual, os últimos 365 dias) — a mesma dos totais da página.
    """
    try:
        mensal = _area_mensal(graf_anterior, graf_atual)
        categoria = _area_categoria(comp_atual)
        municipio = _area_municipio(comp_atual)
    except cicatrizes.ErroCicatrizes as erro:
        st.warning(f"Não foi possível carregar os gráficos: {erro}")
        return

    st.subheader("Área queimada por mês")
    if mensal.empty:
        st.info("Sem dados no período.")
    else:
        st.altair_chart(_grafico_mensal(mensal), width="stretch")
        st.caption("Barras lado a lado: o ano atual contra o mesmo mês do ano anterior (por "
                   "ano-calendário). O pico costuma vir na seca (ago–out). Fonte dos dados: IMASUL/UNIGEO.")

        st.subheader("Área acumulada no ano")
        st.altair_chart(_grafico_acumulado(mensal), width="stretch")
        st.caption("Soma corrida mês a mês (por ano-calendário): mostra se o ano está acima ou "
                   "abaixo do anterior. Fonte dos dados: IMASUL/UNIGEO.")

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
    st.caption("Uso do solo e municípios: área queimada na janela de comparação (últimos 365 dias "
               "no modo automático). Fonte: IMASUL/UNIGEO.")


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
        comp_ant, comp_atu, graf_ant, graf_atu = _escolher_periodos()

    _secao_focos(comp_ant, comp_atu)

    st.divider()
    if not _secao_tabela(comp_ant, comp_atu):
        return

    st.divider()
    _secao_areas_protegidas(comp_ant, comp_atu)

    st.divider()
    _secao_atos(comp_ant, comp_atu)

    st.divider()
    _secao_graficos(graf_ant, graf_atu, comp_atu)

    st.divider()
    _secao_mapa(comp_atu)

    st.divider()
    _secao_chuva()

    # Próxima seção (em desenvolvimento, sem mexer no que já existe)
    st.divider()
    with st.expander("Risco de fogo — em desenvolvimento"):
        st.info("Próxima etapa: resumo e atalho para a página de risco de fogo já existente.")
