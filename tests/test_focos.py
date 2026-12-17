"""Testes do modulos/focos.py — sem rede nem credenciais.

O acesso ao serviço (`_consultar`) é trocado por respostas sintéticas, como nos demais testes.
Confere o filtro do satélite de referência, a contagem total e a contagem por bioma.
"""
from datetime import date

from modulos import focos


def test_where_filtra_satelite_de_referencia_e_datas():
    where = focos._where(date(2025, 1, 1), date(2025, 12, 31))
    assert "data_hora >= TIMESTAMP '2025-01-01 00:00:00'" in where
    assert "data_hora <= TIMESTAMP '2025-12-31 23:59:59'" in where
    assert "satelite = 'AQUA_M-T'" in where


def test_total_le_a_contagem(monkeypatch):
    monkeypatch.setattr(focos, "_consultar", lambda p: {"count": 1844})
    assert focos.total(date(2025, 1, 1), date(2025, 12, 31)) == 1844


def test_totais_devolve_os_dois_periodos(monkeypatch):
    def fake(parametros):
        return {"count": 13044 if "2024-" in parametros["where"] else 1844}

    monkeypatch.setattr(focos, "_consultar", fake)
    ant, atu = focos.totais((date(2024, 1, 1), date(2024, 12, 31)),
                            (date(2025, 1, 1), date(2025, 12, 31)))
    assert (ant, atu) == (13044, 1844)


def test_por_bioma_normaliza_e_conta(monkeypatch):
    def fake(parametros):
        assert parametros["groupByFieldsForStatistics"] == focos.CAMPO_BIOMA
        return {"features": [
            {"attributes": {focos.CAMPO_BIOMA: "CERRADO", "n": 1072}},
            {"attributes": {focos.CAMPO_BIOMA: "Mata Atlantica", "n": 283}},
            {"attributes": {focos.CAMPO_BIOMA: "Pantanal", "n": 489}},
        ]}

    monkeypatch.setattr(focos, "_consultar", fake)
    por = focos.por_bioma(date(2025, 1, 1), date(2025, 12, 31))
    assert por["Cerrado"] == 1072
    assert por["Mata Atlântica"] == 283          # acento normalizado
    assert sum(por.values()) == 1844             # soma por bioma = total (ponto não cruza bioma)
