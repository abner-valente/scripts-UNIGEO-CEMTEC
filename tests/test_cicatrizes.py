"""Testes do modulos/cicatrizes.py — sem rede nem credenciais.

O acesso ao serviço (`_consultar`) é trocado por respostas sintéticas, como o conftest faz com a
API do INMET. Assim as contas (variação, normalização, montagem da tabela e a paginação dos
eventos distintos) são conferidas com valores conhecidos.
"""
from datetime import date

import pytest

from modulos import cicatrizes


# ─────────────────────────────── contas puras ────────────────────────────────

def test_variacao_pct_cresce_e_cai():
    assert cicatrizes.variacao_pct(100, 150) == pytest.approx(50.0)
    assert cicatrizes.variacao_pct(100, 50) == pytest.approx(-50.0)
    assert cicatrizes.variacao_pct(100, 100) == 0.0


def test_variacao_pct_sem_base():
    # Sem base no período anterior: cresceu do zero -> +inf; continuou zero -> 0.
    assert cicatrizes.variacao_pct(0, 10) == float("inf")
    assert cicatrizes.variacao_pct(0, 0) == 0.0


def test_normalizar_bioma_acentos_e_caixa():
    assert cicatrizes.normalizar_bioma("CERRADO") == "Cerrado"
    assert cicatrizes.normalizar_bioma("Mata Atlantica") == "Mata Atlântica"
    assert cicatrizes.normalizar_bioma("  pantanal ") == "Pantanal"
    assert cicatrizes.normalizar_bioma("Mata Atlântica") == "Mata Atlântica"


def test_where_usa_timestamp_e_intervalo_fechado():
    where = cicatrizes._where(date(2026, 1, 1), date(2026, 9, 17))
    assert "goes_data >= TIMESTAMP '2026-01-01 00:00:00'" in where
    assert "goes_data <= TIMESTAMP '2026-09-17 23:59:59'" in where


# ─────────────────────── comparativo com serviço simulado ────────────────────

def _features_area(por_bioma: dict) -> dict:
    return {"features": [{"attributes": {cicatrizes.CAMPO_BIOMA: b, "area_sum": v}}
                         for b, v in por_bioma.items()]}


def _features_eventos(por_bioma: dict) -> dict:
    feicoes = []
    for bioma, n in por_bioma.items():
        for i in range(n):
            feicoes.append({"attributes": {cicatrizes.CAMPO_BIOMA: bioma,
                                           cicatrizes.CAMPO_EVENTO: f"{bioma[:2]}_{i}"}})
    return {"features": feicoes}


@pytest.fixture
def servico_simulado(monkeypatch):
    """Troca _consultar por respostas fixas, decididas pelo tipo de consulta e pelo ano no where.

    A grafia 'CERRADO' (maiúscula) confere a normalização dentro do comparativo.
    """
    area = {
        "2025": {"CERRADO": 100.0, "Pantanal": 50.0, "Mata Atlantica": 10.0},
        "2026": {"CERRADO": 50.0, "Pantanal": 150.0, "Mata Atlantica": 0.0},
    }
    eventos = {
        "2025": {"CERRADO": 4, "Pantanal": 2, "Mata Atlantica": 1},
        "2026": {"CERRADO": 2, "Pantanal": 3, "Mata Atlantica": 0},
    }

    def fake_consultar(parametros: dict) -> dict:
        ano = "2025" if "2025-" in parametros["where"] else "2026"
        # Área agrupa só por bioma; eventos agrupam por (bioma, caq).
        if parametros.get("groupByFieldsForStatistics") == cicatrizes.CAMPO_BIOMA:
            return _features_area(area[ano])
        return _features_eventos(eventos[ano])

    monkeypatch.setattr(cicatrizes, "_consultar", fake_consultar)


def test_comparativo_monta_a_tabela(servico_simulado):
    tabela = cicatrizes.comparativo((date(2025, 1, 1), date(2025, 9, 17)),
                                    (date(2026, 1, 1), date(2026, 9, 17)))

    # Índice na ordem canônica, com as grafias normalizadas.
    assert list(tabela.index) == ["Cerrado", "Pantanal", "Mata Atlântica"]

    assert tabela.loc["Cerrado", "area_anterior"] == 100.0
    assert tabela.loc["Cerrado", "area_atual"] == 50.0
    assert tabela.loc["Cerrado", "var_area"] == pytest.approx(-50.0)

    assert tabela.loc["Pantanal", "var_area"] == pytest.approx(200.0)    # 50 -> 150
    assert tabela.loc["Pantanal", "eventos_atual"] == 3
    assert tabela.loc["Pantanal", "var_eventos"] == pytest.approx(50.0)  # 2 -> 3

    # Mata Atlântica foi a 0 nos dois: queda de 100%.
    assert tabela.loc["Mata Atlântica", "area_atual"] == 0.0
    assert tabela.loc["Mata Atlântica", "var_area"] == pytest.approx(-100.0)
    assert tabela.loc["Mata Atlântica", "var_eventos"] == pytest.approx(-100.0)

    # Total de eventos distintos no estado (no simulado não há caq em dois biomas, então = soma).
    assert tabela.attrs["eventos_distintos_anterior"] == 7   # 4 + 2 + 1
    assert tabela.attrs["eventos_distintos_atual"] == 5      # 2 + 3 + 0


def test_eventos_distintos_paginam(monkeypatch):
    # groupBy devolve uma linha por (bioma, caq) distinto. Com a página em 2, a primeira resposta
    # cheia (2 combinações) obriga a buscar a próxima.
    monkeypatch.setattr(cicatrizes, "PAGINA_DISTINTOS", 2)
    paginas = [
        {"features": [{"attributes": {cicatrizes.CAMPO_BIOMA: "Cerrado", "n": 1}},
                      {"attributes": {cicatrizes.CAMPO_BIOMA: "Cerrado", "n": 1}}]},
        {"features": [{"attributes": {cicatrizes.CAMPO_BIOMA: "Cerrado", "n": 1}}]},
    ]
    chamadas = []

    def fake_consultar(parametros: dict) -> dict:
        chamadas.append(parametros["resultOffset"])
        return paginas[len(chamadas) - 1]

    monkeypatch.setattr(cicatrizes, "_consultar", fake_consultar)
    resultado = cicatrizes._eventos_por_bioma("1=1")

    assert resultado == {"Cerrado": 3}      # três combinações distintas
    assert chamadas == [0, 2]               # pediu a segunda página com offset 2


def test_eventos_conta_uma_linha_por_combinacao(monkeypatch):
    # O serviço já entrega uma linha por (bioma, caq) distinto (groupBy); o cliente só conta as
    # linhas por bioma, normalizando a grafia.
    def fake_consultar(parametros: dict) -> dict:
        return {"features": [
            {"attributes": {cicatrizes.CAMPO_BIOMA: "Pantanal", "n": 1}},
            {"attributes": {cicatrizes.CAMPO_BIOMA: "Pantanal", "n": 1}},
            {"attributes": {cicatrizes.CAMPO_BIOMA: "CERRADO", "n": 1}},
        ]}

    monkeypatch.setattr(cicatrizes, "_consultar", fake_consultar)
    assert cicatrizes._eventos_por_bioma("1=1") == {"Pantanal": 2, "Cerrado": 1}


# ───────────────── gráficos: por mês, categoria e município ──────────────────

def _features_campo(campo: str, dados: dict) -> dict:
    return {"features": [{"attributes": {campo: k, "area_sum": v}} for k, v in dados.items()]}


def test_area_por_mes_soma_grafias(monkeypatch):
    # "Julho" e "julho" são o mesmo mês; branco é ignorado.
    def fake(p):
        return _features_campo(cicatrizes.CAMPO_MES,
                               {"Julho": 10.0, "julho": 5.0, "Agosto": 3.0, " ": 1.0})
    monkeypatch.setattr(cicatrizes, "_consultar", fake)
    assert cicatrizes._area_por_mes("1=1") == {7: 15.0, 8: 3.0}


def test_area_mensal_dois_periodos(monkeypatch):
    def fake(p):
        ano = "2025" if "2025-" in p["where"] else "2026"
        dados = {"2025": {"Agosto": 100.0, "Setembro": 50.0}, "2026": {"Agosto": 40.0}}[ano]
        return _features_campo(cicatrizes.CAMPO_MES, dados)
    monkeypatch.setattr(cicatrizes, "_consultar", fake)
    df = cicatrizes.area_mensal((date(2025, 1, 1), date(2025, 12, 31)),
                                (date(2026, 1, 1), date(2026, 12, 31)))
    assert set(df["periodo"]) == {"2025", "2026"}
    assert list(df[df.periodo == "2025"].sort_values("mes")["mes"]) == [8, 9]
    assert df[(df.periodo == "2026") & (df.mes == 8)]["area"].iloc[0] == 40.0


def test_area_por_categoria_ordena_e_remove_branco(monkeypatch):
    def fake(p):
        return _features_campo(cicatrizes.CAMPO_CATEGORIA,
                               {"pastagem": 100.0, "soja": 50.0, " ": 5.0})
    monkeypatch.setattr(cicatrizes, "_consultar", fake)
    df = cicatrizes.area_por_categoria(date(2026, 1, 1), date(2026, 12, 31))
    assert list(df["categoria"]) == ["pastagem", "soja"]
    assert df.iloc[0]["area"] == 100.0


def test_area_por_municipio_top(monkeypatch):
    def fake(p):
        return _features_campo(cicatrizes.CAMPO_MUNICIPIO,
                               {"Corumba": 200.0, "Aquidauana": 50.0, "Coxim": 30.0})
    monkeypatch.setattr(cicatrizes, "_consultar", fake)
    df = cicatrizes.area_por_municipio(date(2026, 1, 1), date(2026, 12, 31), top=2)
    assert list(df["municipio"]) == ["Corumba", "Aquidauana"]
    assert len(df) == 2


def test_geometrias_acumula_e_usa_geojson(monkeypatch):
    chamadas = []

    def fake(parametros, formato="json"):
        chamadas.append(formato)
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"bioma": "Cerrado"},
             "geometry": {"type": "Polygon", "coordinates": []}},
            {"type": "Feature", "properties": {"bioma": "Pantanal"},
             "geometry": {"type": "Polygon", "coordinates": []}},
        ]}

    monkeypatch.setattr(cicatrizes, "_consultar", fake)
    fc = cicatrizes.geometrias(date(2026, 1, 1), date(2026, 12, 31))
    assert fc["type"] == "FeatureCollection"
    assert len(fc["features"]) == 2   # uma página (2 < 2000) e para
    assert chamadas == ["geojson"]    # pediu em formato GeoJSON
