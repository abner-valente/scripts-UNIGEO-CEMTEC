"""Testes do modulos/certificados.py — sem rede nem chave.

O acesso à API (`_consultar`) é trocado por respostas sintéticas, como o conftest faz com o INMET.
Assim as contas (extração por bioma, normalização, montagem do comparativo) e o tratamento da chave
são conferidos com valores conhecidos.
"""
from datetime import date

import pytest

from modulos import certificados


# ─────────────────────────────── chave / segredo ─────────────────────────────

def test_chave_ausente_levanta(monkeypatch):
    monkeypatch.delenv("CBMMS_API_KEY", raising=False)
    with pytest.raises(certificados.ErroCertificados):
        certificados._chave()


def test_sem_segredo_esconde_a_chave(monkeypatch):
    monkeypatch.setenv("CBMMS_API_KEY", "chave-secreta-123")
    texto = certificados._sem_segredo("falha usando chave-secreta-123 no header")
    assert "chave-secreta-123" not in texto
    assert "***" in texto


# ─────────────────────────────── contas puras ────────────────────────────────

def _resposta(por_bioma: dict, total: int | None = None) -> dict:
    return {"total": total if total is not None else sum(por_bioma.values()),
            "semBioma": 0,
            "porBioma": [{"bioma": b, "quantidade": q} for b, q in por_bioma.items()]}


def test_por_bioma_normaliza_e_soma_grafias():
    dados = _resposta({"CERRADO": 10, "Mata Atlantica": 2, "cerrado ": 5})
    por = certificados._por_bioma(dados)
    assert por["Cerrado"] == 15           # duas grafias de Cerrado somadas
    assert por["Mata Atlântica"] == 2     # acento normalizado


def test_por_bioma_resposta_vazia():
    assert certificados._por_bioma({"total": 0, "porBioma": []}) == {}


# ─────────────────────── comparativo com API simulada ────────────────────────

def test_comparativo_monta_tabela_e_variacao(monkeypatch):
    anterior = (date(2025, 1, 1), date(2025, 12, 9))
    atual = (date(2026, 1, 1), date(2026, 12, 9))

    def falso_consultar(inicio, fim, **_kwargs):
        if inicio.year == 2025:
            return _resposta({"Cerrado": 56, "Pantanal": 41, "Mata Atlântica": 1})
        return _resposta({"Cerrado": 121, "Pantanal": 95, "Mata Atlântica": 10})

    monkeypatch.setattr(certificados, "_consultar", falso_consultar)
    tabela = certificados.comparativo(anterior, atual)

    assert list(tabela.index) == list(certificados.BIOMAS)
    assert tabela.loc["Cerrado", "atos_anterior"] == 56
    assert tabela.loc["Cerrado", "atos_atual"] == 121
    assert tabela.loc["Cerrado", "var"] == pytest.approx((121 - 56) / 56 * 100)
    assert tabela.loc["Mata Atlântica", "var"] == pytest.approx((10 - 1) / 1 * 100)


def test_comparativo_bioma_ausente_vira_zero(monkeypatch):
    def falso_consultar(inicio, fim, **_kwargs):
        if inicio.year == 2025:
            return _resposta({})                       # ano anterior sem atos
        return _resposta({"Pantanal": 7})              # atual só com Pantanal

    monkeypatch.setattr(certificados, "_consultar", falso_consultar)
    tabela = certificados.comparativo((date(2025, 1, 1), date(2025, 6, 1)),
                                      (date(2026, 1, 1), date(2026, 6, 1)))
    assert tabela.loc["Cerrado", "atos_atual"] == 0
    assert tabela.loc["Cerrado", "atos_anterior"] == 0
    assert tabela.loc["Pantanal", "atos_anterior"] == 0
    assert tabela.loc["Pantanal", "atos_atual"] == 7
    assert tabela.loc["Pantanal", "var"] == float("inf")   # cresceu do zero
