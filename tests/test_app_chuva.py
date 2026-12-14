"""Chuva: acumulados que olham para trás do período e a cascata do boletim."""
from datetime import date, datetime

import pandas as pd
import pytest

from app import chuva

FUSO = "America/Campo_Grande"


def leituras(estacao: str, inicio: str, horas: int, milimetros) -> pd.DataFrame:
    marcas = pd.date_range(inicio, periods=horas, freq="h", tz=FUSO)
    return pd.DataFrame({"Estação": estacao, "dt_local": marcas, "CHUVA": milimetros})


def instante(texto: str) -> datetime:
    return pd.Timestamp(texto, tz=FUSO)


# =====================================================
# JANELAS
# =====================================================
def test_janela_de_horas_conta_para_tras_do_fim():
    comeco, fim = chuva.janela(instante("2026-09-25 00:00"), "24 h")
    assert f"{comeco:%d/%m %H:%M}" == "24/09 00:00"
    assert f"{fim:%d/%m %H:%M}" == "25/09 00:00"


def test_janela_mensal_comeca_no_primeiro_dia_do_mes():
    comeco, _ = chuva.janela(instante("2026-09-25 00:00"), chuva.MENSAL)
    assert f"{comeco:%d/%m %H:%M}" == "01/09 00:00"


def test_no_dia_1o_a_zero_hora_o_mensal_e_o_mes_que_acabou_de_fechar():
    comeco, fim = chuva.janela(instante("2026-10-01 00:00"), chuva.MENSAL)

    assert f"{comeco:%d/%m %H:%M} a {fim:%d/%m %H:%M}" == "01/09 00:00 a 01/10 00:00"
    assert chuva.horas_da_janela(instante("2026-10-01 00:00"), chuva.MENSAL) == 30 * 24
    assert f"{chuva.inicio_necessario(instante('2026-10-01 00:00')):%d/%m}" == "01/09"


def test_uma_hora_depois_o_mensal_ja_e_o_mes_novo():
    comeco, _ = chuva.janela(instante("2026-10-01 01:00"), chuva.MENSAL)
    assert f"{comeco:%d/%m %H:%M}" == "01/10 00:00"


def test_carga_necessaria_alcanca_o_comeco_do_mes():
    assert f"{chuva.inicio_necessario(instante('2026-09-25 00:00')):%d/%m}" == "01/09"


def test_no_comeco_do_mes_a_carga_vai_alem_dele():
    assert f"{chuva.inicio_necessario(instante('2026-10-02 00:00')):%d/%m}" == "28/09"


def test_a_carga_vai_um_dia_alem_para_os_metodos_do_inmet_e_da_omm():
    carga = chuva.inicio_da_carga(instante("2026-09-25 00:00"))

    assert f"{carga:%d/%m %H:%M}" == "31/08 00:00"
    # O dia 1º do INMET começa às 08:00 de 31/08 em MS; o da OMM, às 20:00
    assert carga <= chuva.comeco_do_dia(date(2026, 9, 1), chuva.INMET, FUSO)
    assert carga <= chuva.comeco_do_dia(date(2026, 9, 1), chuva.OMM, FUSO)


# =====================================================
# MÉTODOS: O DO ESTADO, O DO INMET E O DA OMM
# =====================================================
def utc(texto: str) -> pd.Timestamp:
    return pd.Timestamp(texto, tz="UTC")


def test_o_dia_de_cada_metodo():
    dia = date(2026, 12, 7)

    assert chuva.comeco_do_dia(dia, chuva.LOCAL, FUSO) == instante("2026-12-07 00:00")
    assert chuva.comeco_do_dia(dia, chuva.INMET, FUSO) == utc("2026-12-06 12:00")   # leva a data do fim
    assert chuva.comeco_do_dia(dia, chuva.OMM, FUSO) == utc("2026-12-07 00:00")


def chuva_de_07_12() -> pd.DataFrame:
    # Três chuvas no mesmo dia de MS: 5 mm às 07:00 (11 UTC), 3 mm às 09:00 (13 UTC) e 2 mm às 21:00
    # (01 UTC de 08/12)
    tabela = leituras("Bonito", "2026-12-06 01:00", 72, 0.0)
    for hora, milimetros in (("07:00", 5.0), ("09:00", 3.0), ("21:00", 2.0)):
        tabela.loc[tabela["dt_local"] == instante(f"2026-12-07 {hora}"), "CHUVA"] = milimetros
    return tabela


@pytest.mark.parametrize("metodo, esperado", [
    (chuva.LOCAL, {"07/12": 10.0}),
    (chuva.INMET, {"07/12": 5.0, "08/12": 5.0}),   # até as 12 UTC fica no dia 07/12; depois, no 08/12
    (chuva.OMM, {"07/12": 8.0, "08/12": 2.0}),     # as 21:00 de MS já são 01 UTC de 08/12
    (chuva.EM_UTC, {"07/12": 8.0, "08/12": 2.0}),  # o dia do UTC é o da OMM
])
def test_a_chuva_de_cada_dia_segue_o_metodo(metodo, esperado):
    barras = chuva.cascata(chuva.no_relogio(chuva_de_07_12(), metodo, FUSO), por_dia=True)

    passos = barras[barras["tipo"] == "passo"].set_index("Passo")["valor"]
    assert {passo: valor for passo, valor in passos.items() if valor} == esperado


def test_o_acumulado_de_24_h_do_inmet_vai_de_12_a_12_utc():
    fim = chuva.comeco_do_dia(date(2026, 12, 8), chuva.INMET, FUSO)   # 12 UTC de 07/12

    somas = chuva.acumulado(chuva_de_07_12(), fim, "24 h")

    assert fim == utc("2026-12-07 12:00")
    assert somas["Bonito"] == pytest.approx(5.0)


def test_o_mensal_do_inmet_fecha_as_12_utc_do_ultimo_dia():
    fim = utc("2026-11-30 12:00").tz_convert(chuva.INMET.relogio(FUSO))

    comeco, termino = chuva.janela(fim, chuva.MENSAL)

    assert (comeco, termino) == (utc("2026-10-31 12:00"), utc("2026-11-30 12:00"))


def test_o_mensal_da_omm_fecha_as_00_utc_do_dia_1o():
    fim = utc("2026-12-01 00:00").tz_convert(chuva.OMM.relogio(FUSO))

    comeco, _ = chuva.janela(fim, chuva.MENSAL)

    assert comeco == utc("2026-11-01 00:00")


def test_o_periodo_do_inmet_comeca_as_12_utc_da_vespera():
    inicio = chuva.comeco_do_dia(date(2026, 12, 7), chuva.INMET, FUSO)
    fim = chuva.comeco_do_dia(date(2026, 12, 9), chuva.INMET, FUSO)

    somas = chuva.acumulado(chuva_de_07_12(), fim, chuva.PERIODO, inicio)

    assert somas["Bonito"] == pytest.approx(10.0)
    assert chuva.horas_da_janela(fim, chuva.PERIODO, inicio) == 48


@pytest.mark.parametrize("rotulo, hora_ms, fecha", [
    ("24 h", "08:00", True), ("24 h", "09:00", False),          # 12 UTC
    ("96 h", "08:00", True), (chuva.MENSAL, "08:00", True), (chuva.PERIODO, "20:00", False),
    ("12 h", "20:00", True), ("12 h", "02:00", False),          # 00 e 12 UTC
    ("6 h", "02:00", True), ("6 h", "05:00", False),            # 00, 06, 12 e 18 UTC
    ("3 h", "05:00", True), ("3 h", "06:00", False),            # 00, 03, 06... UTC
])
def test_as_janelas_do_inmet_fecham_em_horarios_fixos_em_utc(rotulo, hora_ms, fecha):
    assert chuva.fecha(instante(f"2026-12-07 {hora_ms}"), rotulo, chuva.INMET, FUSO) is fecha


def test_na_omm_as_de_um_dia_ou_mais_fecham_as_00_utc():
    assert chuva.fecha(instante("2026-12-07 20:00"), "24 h", chuva.OMM, FUSO)
    assert not chuva.fecha(instante("2026-12-07 08:00"), chuva.MENSAL, chuva.OMM, FUSO)
    assert chuva.fecha(instante("2026-12-07 08:00"), "12 h", chuva.OMM, FUSO)


def test_no_horario_do_estado_toda_hora_fecha():
    horas = list(pd.date_range("2026-12-07 01:00", periods=24, freq="h", tz=FUSO))

    assert chuva.fechamentos(horas, "24 h", chuva.LOCAL, FUSO) == horas
    assert [f"{hora:%H:%M}" for hora in chuva.fechamentos(horas, "6 h", chuva.INMET, FUSO)] == [
        "02:00", "08:00", "14:00", "20:00"]


def test_a_hora_na_tela_vai_em_utc_e_no_horario_do_estado():
    assert chuva.hora(utc("2026-12-07 12:00"), chuva.INMET, FUSO, "MS") == "07/12 12 UTC (08:00 MS)"
    assert chuva.hora(utc("2026-12-08 00:00"), chuva.OMM, FUSO, "MS") == "08/12 00 UTC (07/12 20:00 MS)"
    assert chuva.hora(utc("2026-12-07 12:00"), chuva.LOCAL, FUSO, "MS") == "07/12 08:00"
    assert chuva.hora(utc("2026-12-07 12:00"), chuva.INMET, FUSO, "MS", com_ano=True) == "07/12/2026 12 UTC (08:00 MS)"


def test_o_dia_na_tela_leva_o_comeco_e_o_fim_no_inmet_e_na_omm():
    dia = date(2026, 12, 7)

    assert chuva.dia_em_texto(dia, chuva.LOCAL, FUSO, "MS") == "07/12/2026"
    assert chuva.dia_em_texto(dia, chuva.INMET, FUSO, "MS") == (
        "07/12/2026 · INMET, de 06/12 12 UTC (08:00 MS) a 07/12 12 UTC (08:00 MS)")


def test_no_boletim_o_inmet_e_a_omm_vao_so_em_utc():
    assert chuva.janela_no_boletim(utc("2026-12-05 12:00"), utc("2026-12-06 12:00"), chuva.INMET) == (
        "05/12/2026 12 a 06/12/2026 12 UTC (INMET)")
    assert chuva.dia_no_boletim(date(2026, 12, 7), chuva.OMM, FUSO) == "07/12/2026 (OMM: 07/12 00 a 08/12 00 UTC)"


def test_no_horario_do_estado_as_leituras_nao_mudam():
    tabela = chuva_de_07_12()

    assert chuva.no_relogio(tabela, chuva.LOCAL, FUSO) is tabela


def test_a_rede_sem_leitura_passa_pelo_relogio_sem_erro():
    # No Cloud, o CEMADEN e a ANA vêm vazios, sem a data como data
    vazia = pd.DataFrame(columns=["Estação", "dt_local", "CHUVA"])

    assert chuva.no_relogio(vazia, chuva.INMET, FUSO).empty


# O método UTC (pedido de 14/12/2026): o dia da OMM, a janela terminando em qualquer hora, como no do
# estado, e as horas na tela em UTC
def test_no_utc_toda_hora_fecha_em_qualquer_janela():
    horas = list(pd.date_range("2026-12-07 01:00", periods=24, freq="h", tz=FUSO))

    for rotulo in ("3 h", "24 h", chuva.MENSAL, chuva.PERIODO):
        assert chuva.fechamentos(horas, rotulo, chuva.EM_UTC, FUSO) == horas
    assert chuva.EM_UTC.em_utc and not chuva.EM_UTC.fixo
    assert chuva.OMM.fixo and not chuva.LOCAL.em_utc


def test_no_utc_a_hora_na_tela_vai_em_utc_com_a_do_estado_ao_lado():
    assert chuva.hora(instante("2026-12-08 09:00"), chuva.EM_UTC, FUSO, "MS") == "08/12 13 UTC (09:00 MS)"
    assert chuva.dia_em_texto(date(2026, 12, 7), chuva.EM_UTC, FUSO, "MS") == (
        "07/12/2026 · UTC, de 07/12 00 UTC (06/12 20:00 MS) a 08/12 00 UTC (07/12 20:00 MS)")


def test_no_utc_o_boletim_nao_repete_o_nome_do_metodo():
    assert chuva.janela_no_boletim(utc("2026-12-07 13:00"), utc("2026-12-08 13:00"), chuva.EM_UTC) == (
        "07/12/2026 13 a 08/12/2026 13 UTC")
    assert chuva.dia_no_boletim(date(2026, 12, 7), chuva.EM_UTC, FUSO) == "07/12/2026 (07/12 00 a 08/12 00 UTC)"


def test_no_utc_o_mensal_e_o_periodo_comecam_as_00_utc_e_terminam_em_qualquer_hora():
    fim = instante("2026-12-08 09:00").tz_convert(chuva.EM_UTC.relogio(FUSO))   # 13 UTC
    inicio = chuva.comeco_do_dia(date(2026, 12, 7), chuva.EM_UTC, FUSO)

    assert chuva.janela(fim, chuva.MENSAL)[0] == utc("2026-12-01 00:00")
    assert chuva.janela(fim, chuva.PERIODO, inicio)[0] == utc("2026-12-07 00:00")
    assert chuva.acumulado(chuva_de_07_12(), fim, chuva.PERIODO, inicio)["Bonito"] == pytest.approx(10.0)


def test_a_previsao_fica_com_os_metodos_do_dia():
    # Na previsão o método só diz onde o dia vira: o UTC seria a OMM repetida
    assert chuva.METODOS_DO_DIA == ["Local", "INMET", "OMM"]
    assert chuva.METODOS["UTC"] is chuva.EM_UTC


# =====================================================
# ACUMULADOS
# =====================================================
def test_acumulado_soma_so_as_horas_da_janela():
    # 48 horas de 1 mm, terminando às 00:00 de 25/09
    tabela = leituras("Bonito", "2026-09-23 01:00", 48, 1.0)

    somas = chuva.acumulado(tabela, instante("2026-09-25 00:00"), "24 h")

    assert somas["Bonito"] == pytest.approx(24.0)


def test_acumulado_de_quem_nao_mediu_chuva_fica_sem_dado():
    sem = float("nan")
    tabela = pd.concat([leituras("Juti", "2026-10-11 01:00", 24, sem),                    # só bateria
                        leituras("Bonito", "2026-10-11 01:00", 24, [sem] * 12 + [1.0] * 12),
                        leituras("Corumba", "2026-10-11 01:00", 24, 0.0)], ignore_index=True)

    somas = chuva.acumulado(tabela, instante("2026-10-12 00:00"), "24 h")

    assert pd.isna(somas["Juti"])
    assert somas["Bonito"] == pytest.approx(12.0)   # a chuva parcial soma as horas que tem
    assert somas["Corumba"] == 0.0                  # e 0 mm medido continua 0 mm


def test_acumulado_entra_a_leitura_do_fim_e_nao_a_do_inicio():
    tabela = leituras("Bonito", "2026-09-24 00:00", 25, [100.0] + [1.0] * 24)

    somas = chuva.acumulado(tabela, instante("2026-09-25 00:00"), "24 h")

    assert somas["Bonito"] == pytest.approx(24.0)  # os 100 mm das 00:00 ficam de fora


def test_acumulado_mensal_pega_o_mes_inteiro_ate_o_fim():
    tabela = leituras("Bonito", "2026-08-30 01:00", 24 * 10, 1.0)  # atravessa a virada do mês
    somas = chuva.acumulado(tabela, instante("2026-09-05 00:00"), chuva.MENSAL)
    assert somas["Bonito"] == pytest.approx(24 * 4)  # só os dias 1 a 4 de setembro


def test_acumulado_mensal_na_virada_soma_o_mes_que_fechou():
    tabela = leituras("Bonito", "2026-09-29 01:00", 48, 1.0)  # 29 e 30/09, até a leitura de 01/10 00:00
    somas = chuva.acumulado(tabela, instante("2026-10-01 00:00"), chuva.MENSAL)
    assert somas["Bonito"] == pytest.approx(48.0)


def test_avisa_quando_o_dado_carregado_nao_cobre_a_janela():
    tabela = leituras("Bonito", "2026-09-23 01:00", 48, 1.0)
    fim = instante("2026-09-25 00:00")

    assert chuva.cobre(tabela, fim, "24 h")
    assert not chuva.cobre(tabela, fim, "96 h")
    assert not chuva.cobre(tabela, fim, chuva.MENSAL)


def test_rotulos_saem_na_ordem_pedida():
    assert chuva.rotulos() == ["3 h", "6 h", "12 h", "24 h", "48 h", "72 h", "96 h", "Mensal", "Período"]


# =====================================================
# O PERÍODO DA BARRA LATERAL
# =====================================================
def test_o_periodo_vai_do_primeiro_dia_da_barra_lateral_ate_o_instante():
    comeco, fim = instante("2026-10-17 00:00"), instante("2026-11-04 00:00")
    assert chuva.janela(fim, chuva.PERIODO, comeco) == (comeco, fim)
    assert chuva.horas_da_janela(fim, chuva.PERIODO, comeco) == 18 * 24


def test_o_periodo_soma_o_que_passa_de_96_h_e_atravessa_a_virada_do_mes():
    # 17/10 a 03/11, 1 mm por hora: nem o mensal (só novembro) nem as 96 h chegam lá
    tabela = leituras("Bonito", "2026-10-15 01:00", 24 * 20, 1.0)
    comeco, fim = instante("2026-10-17 00:00"), instante("2026-11-04 00:00")

    assert chuva.acumulado(tabela, fim, chuva.PERIODO, comeco)["Bonito"] == pytest.approx(18 * 24)
    assert chuva.acumulado(tabela, fim, chuva.MENSAL)["Bonito"] == pytest.approx(3 * 24)
    assert chuva.acumulado(tabela, fim, "96 h")["Bonito"] == pytest.approx(96)


def test_o_periodo_entra_a_leitura_do_fim_e_nao_a_do_inicio():
    tabela = pd.concat([leituras("Bonito", "2026-10-17 00:00", 1, 50.0),     # fecha 16/10: fora
                        leituras("Bonito", "2026-10-17 01:00", 47, 1.0)])     # até 18/10 23:00
    soma = chuva.acumulado(tabela, instante("2026-10-18 23:00"), chuva.PERIODO, instante("2026-10-17 00:00"))
    assert soma["Bonito"] == pytest.approx(47.0)


def test_o_periodo_avisa_quando_a_carga_nao_alcanca_o_comeco():
    tabela = leituras("Bonito", "2026-10-31 01:00", 24 * 4, 1.0)
    fim = instante("2026-11-04 00:00")

    assert not chuva.cobre(tabela, fim, chuva.PERIODO, instante("2026-10-17 00:00"))
    assert chuva.cobre(tabela, fim, chuva.PERIODO, instante("2026-10-31 00:00"))


def test_sem_o_comeco_do_periodo_o_acumulado_dele_nao_tem_como_sair():
    with pytest.raises(ValueError):
        chuva.janela(instante("2026-11-04 00:00"), chuva.PERIODO)


def test_a_legenda_do_periodo_na_tela():
    assert chuva.legenda("24 h") == "Chuva 24 h"
    assert chuva.legenda(chuva.MENSAL) == "Chuva Mensal"
    assert chuva.legenda(chuva.PERIODO) == "Chuva do período"


# =====================================================
# A BARRA "ACUMULADO ATÉ"
# =====================================================
# O período de 07 a 08/12, com o último registro às 09:00 de 08/12
FINS = list(pd.date_range("2026-12-07 01:00", "2026-12-08 09:00", freq="h", tz=FUSO))
INICIO_07_12 = instante("2026-12-07 00:00")


def na_barra(escolhida, antes, rotulo="24 h", fins=FINS, metodo=chuva.LOCAL):
    comeco, fim = chuva.janela_na_barra(escolhida, antes, fins, rotulo, metodo, FUSO, INICIO_07_12)
    return f"{comeco:%d/%m %H:%M} a {fim:%d/%m %H:%M}"


@pytest.mark.parametrize("ultimo_do_periodo, esperado", [
    (date(2026, 12, 7), date(2026, 12, 8)),     # até ontem: vai até hoje
    (date(2026, 12, 8), date(2026, 12, 8)),     # até hoje, o padrão da barra lateral desde 09/12/2026
    (date(2026, 12, 6), date(2026, 12, 6)),     # um período mais antigo fica como está
    (date(2026, 11, 10), date(2026, 11, 10)),
])
def test_com_o_periodo_ate_ontem_a_barra_vai_ate_hoje(ultimo_do_periodo, esperado):
    assert chuva.ultimo_dia_da_barra(ultimo_do_periodo, date(2026, 12, 8)) == esperado


def test_as_cascatas_param_no_ultimo_registro_e_nao_no_fim_do_dia():
    # O INMET manda as horas de hoje que ainda não passaram, sem valor; o CEMADEN pode ter chegado depois
    inmet = leituras("Bonito", "2026-12-09 01:00", 24, [0.2] * 7 + [None] * 17)
    cemaden = leituras("CEMADEN Nioaque", "2026-12-09 01:00", 8, [0.0] * 8)
    fim_do_dia = instante("2026-12-10 00:00")

    assert f"{chuva.ate_o_ultimo_registro(fim_do_dia, inmet):%d/%m %H:%M}" == "09/12 07:00"
    assert f"{chuva.ate_o_ultimo_registro(fim_do_dia, inmet, cemaden):%d/%m %H:%M}" == "09/12 08:00"
    assert chuva.ate_o_ultimo_registro(instante("2026-12-09 05:00"), inmet) == instante("2026-12-09 05:00")
    assert chuva.ate_o_ultimo_registro(fim_do_dia, inmet.assign(CHUVA=None)) == fim_do_dia


def test_a_barra_abre_na_janela_que_termina_no_ultimo_registro():
    # O caso da equipe: 24 h até as 09:00 de hoje são de 09:00 de ontem a 09:00 de hoje
    assert na_barra(None, None) == "07/12 09:00 a 08/12 09:00"
    assert na_barra(None, None, chuva.MENSAL) == "01/12 00:00 a 08/12 09:00"
    assert na_barra(None, None, chuva.PERIODO) == "07/12 00:00 a 08/12 09:00"


def test_a_barra_comeca_no_comeco_da_primeira_janela_e_vai_ate_o_ultimo_registro():
    marcas = chuva.marcas_da_barra(FINS, "24 h", chuva.LOCAL, FUSO, INICIO_07_12)

    assert (marcas[0], marcas[-1]) == (instante("2026-12-06 01:00"), instante("2026-12-08 09:00"))
    assert chuva.marcas_da_barra(FINS, chuva.PERIODO, chuva.LOCAL, FUSO, INICIO_07_12)[0] == INICIO_07_12


def test_arrastando_o_fim_o_comeco_vai_junto():
    antes = (instante("2026-12-07 09:00"), instante("2026-12-08 09:00"), True, None)

    assert na_barra((antes[0], instante("2026-12-08 03:00")), antes) == "07/12 03:00 a 08/12 03:00"


def test_arrastando_o_comeco_o_fim_vai_junto_e_nao_passa_do_ultimo_registro():
    antes = (instante("2026-12-07 03:00"), instante("2026-12-08 03:00"), False, None)

    assert na_barra((instante("2026-12-06 20:00"), antes[1]), antes) == "06/12 20:00 a 07/12 20:00"
    assert na_barra((instante("2026-12-07 12:00"), antes[1]), antes) == "07/12 09:00 a 08/12 09:00"


def test_o_fim_arrastado_para_antes_do_periodo_para_na_primeira_hora():
    antes = (instante("2026-12-07 03:00"), instante("2026-12-08 03:00"), False, None)

    assert na_barra((antes[0], instante("2026-12-06 10:00")), antes) == "06/12 01:00 a 07/12 01:00"


def test_no_mensal_o_comeco_fica_preso_no_dia_1():
    antes = (instante("2026-12-01 00:00"), instante("2026-12-08 03:00"), False, None)

    assert na_barra((instante("2026-12-07 05:00"), antes[1]), antes, chuva.MENSAL) == "01/12 00:00 a 08/12 03:00"


# No do período, os dois marcadores andam livres dentro dele (pedido de 14/12/2026)
def livre(comeco: str):
    return (date(2026, 12, 7), instante(comeco))


def test_no_periodo_o_comeco_arrastado_fica_e_o_fim_nao_sai_do_lugar():
    antes = (INICIO_07_12, instante("2026-12-08 03:00"), False, None)

    assert na_barra((instante("2026-12-07 05:00"), antes[1]), antes, chuva.PERIODO) == "07/12 05:00 a 08/12 03:00"


def test_no_periodo_arrastando_o_fim_o_comeco_escolhido_fica():
    antes = (instante("2026-12-07 05:00"), instante("2026-12-08 03:00"), False, livre("2026-12-07 05:00"))

    assert na_barra((antes[0], instante("2026-12-08 06:00")), antes, chuva.PERIODO) == "07/12 05:00 a 08/12 06:00"
    assert na_barra(antes[:2], antes, chuva.PERIODO) == "07/12 05:00 a 08/12 03:00"


def test_no_periodo_com_o_fim_no_ultimo_registro_o_comeco_fica_quando_chega_a_hora_nova():
    antes = (instante("2026-12-07 05:00"), instante("2026-12-08 09:00"), True, livre("2026-12-07 05:00"))
    com_a_hora_nova = FINS + [instante("2026-12-08 10:00")]

    assert na_barra(antes[:2], antes, chuva.PERIODO, fins=com_a_hora_nova) == "07/12 05:00 a 08/12 10:00"


def test_no_periodo_o_comeco_nao_alcanca_o_fim():
    # Os marcadores encostados: o começo fica uma hora antes do fim
    antes = (instante("2026-12-07 05:00"), instante("2026-12-08 03:00"), False, livre("2026-12-07 05:00"))

    assert na_barra((antes[1], antes[1]), antes, chuva.PERIODO) == "08/12 02:00 a 08/12 03:00"
    assert na_barra((antes[0], antes[0]), antes, chuva.PERIODO) == "07/12 04:00 a 07/12 05:00"


def test_no_periodo_outro_periodo_na_barra_lateral_volta_o_comeco_ao_dele():
    antes = (instante("2026-12-07 05:00"), instante("2026-12-08 03:00"), False,
             (date(2026, 12, 1), instante("2026-12-07 05:00")))

    assert na_barra(antes[:2], antes, chuva.PERIODO) == "07/12 00:00 a 08/12 03:00"


def test_trocando_para_o_periodo_a_janela_comeca_no_comeco_dele():
    antes = (instante("2026-12-07 03:00"), instante("2026-12-08 03:00"), False, None)   # estava no de 24 h

    assert na_barra(antes[:2], antes, chuva.PERIODO) == "07/12 00:00 a 08/12 03:00"


def test_no_periodo_trocando_para_o_inmet_o_comeco_vai_a_virada_do_dia_dele():
    inicio_inmet = chuva.comeco_do_dia(date(2026, 12, 7), chuva.INMET, FUSO)   # 06/12 12 UTC: 08:00 em MS
    fins = [fim for fim in chuva.fechamentos(FINS, chuva.PERIODO, chuva.INMET, FUSO) if fim > inicio_inmet]
    antes = (instante("2026-12-07 10:00"), instante("2026-12-08 09:00"), True, livre("2026-12-07 10:00"))

    comeco, fim = chuva.janela_na_barra(antes[:2], antes, fins, chuva.PERIODO, chuva.INMET, FUSO, inicio_inmet)

    assert (comeco, fim) == (instante("2026-12-07 08:00"), instante("2026-12-08 08:00"))


def test_a_barra_so_lembra_o_comeco_escolhido_no_periodo():
    fim = instante("2026-12-08 09:00")

    assert chuva.lembranca_da_barra(instante("2026-12-07 05:00"), fim, FINS, chuva.PERIODO, INICIO_07_12) == (
        instante("2026-12-07 05:00"), fim, True, livre("2026-12-07 05:00"))
    assert chuva.lembranca_da_barra(INICIO_07_12, fim, FINS, chuva.PERIODO, INICIO_07_12)[3] is None
    assert chuva.lembranca_da_barra(instante("2026-12-07 09:00"), fim, FINS, "24 h", INICIO_07_12)[3] is None


def test_a_janela_que_estava_no_ultimo_registro_anda_com_ele():
    antes = (instante("2026-12-07 09:00"), instante("2026-12-08 09:00"), True, None)
    com_a_hora_nova = FINS + [instante("2026-12-08 10:00")]

    assert na_barra(antes[:2], antes, fins=com_a_hora_nova) == "07/12 10:00 a 08/12 10:00"


def test_a_janela_que_voltou_no_tempo_fica_onde_esta_quando_chega_a_hora_nova():
    antes = (instante("2026-12-07 03:00"), instante("2026-12-08 03:00"), False, None)
    com_a_hora_nova = FINS + [instante("2026-12-08 10:00")]

    assert na_barra(antes[:2], antes, fins=com_a_hora_nova) == "07/12 03:00 a 08/12 03:00"


def test_trocando_a_janela_o_fim_fica_e_o_comeco_muda():
    antes = (instante("2026-12-07 03:00"), instante("2026-12-08 03:00"), False, None)

    assert na_barra(antes[:2], antes, "96 h") == "04/12 03:00 a 08/12 03:00"


def test_no_metodo_do_inmet_o_fim_vai_ao_ultimo_fechamento_ate_ele():
    fins = chuva.fechamentos(FINS, "24 h", chuva.INMET, FUSO)   # as 12 UTC: 08:00 em MS
    antes = (instante("2026-12-06 09:00"), instante("2026-12-07 09:00"), False, None)

    assert na_barra(antes[:2], antes, fins=fins, metodo=chuva.INMET) == "06/12 08:00 a 07/12 08:00"
    assert na_barra(None, None, fins=fins, metodo=chuva.INMET) == "07/12 08:00 a 08/12 08:00"
    assert chuva.marcas_da_barra(fins, "24 h", chuva.INMET, FUSO)[0] == instante("2026-12-06 08:00")


# =====================================================
# CASCATA
# =====================================================
def test_cascata_empilha_cada_passo_no_acumulado_anterior():
    tabela = leituras("Bonito", "2026-09-24 01:00", 24, [0.0] * 21 + [2.0, 3.0, 5.0])

    barras = chuva.cascata(tabela, por_dia=False)

    passos = barras[barras["tipo"] == "passo"].sort_values("ordem")
    ultimos = passos.tail(3)
    assert list(ultimos["valor"]) == [2.0, 3.0, 5.0]
    assert list(ultimos["base"]) == [0.0, 2.0, 5.0]   # cada um começa onde o anterior parou
    assert list(ultimos["topo"]) == [2.0, 5.0, 10.0]


def test_cascata_termina_com_a_barra_de_total():
    tabela = leituras("Bonito", "2026-09-24 01:00", 24, 0.5)

    barras = chuva.cascata(tabela, por_dia=False)

    total = barras[barras["tipo"] == "total"].iloc[0]
    assert total["Passo"] == "Total"
    assert total["valor"] == pytest.approx(12.0)
    assert total["base"] == 0.0                      # a barra do total sai do chão
    assert total["ordem"] == barras["ordem"].max()   # e fica por último


def test_cascata_horaria_mostra_so_as_ultimas_24_horas():
    tabela = leituras("Bonito", "2026-09-18 01:00", 24 * 7, 1.0)

    barras = chuva.cascata(tabela, por_dia=False)

    assert len(barras[barras["tipo"] == "passo"]) == 24
    assert barras[barras["tipo"] == "total"].iloc[0]["valor"] == pytest.approx(24.0)


def test_cascata_diaria_usa_o_fechamento_do_dia_do_projeto():
    tabela = leituras("Bonito", "2026-09-18 01:00", 24 * 7, 1.0)

    barras = chuva.cascata(tabela, por_dia=True)
    passos = barras[barras["tipo"] == "passo"]

    assert len(passos) == 7
    assert list(passos["Passo"])[:2] == ["18/09", "19/09"]
    assert passos["valor"].iloc[0] == pytest.approx(24.0)


def test_cascata_separa_as_estacoes():
    tabela = pd.concat([leituras("Bonito", "2026-09-24 01:00", 24, 1.0),
                        leituras("Corumba", "2026-09-24 01:00", 24, 2.0)], ignore_index=True)

    barras = chuva.cascata(tabela, por_dia=False)
    totais = barras[barras["tipo"] == "total"].set_index("Estação")["valor"]

    assert totais["Bonito"] == pytest.approx(24.0)
    assert totais["Corumba"] == pytest.approx(48.0)


def test_sem_leituras_a_cascata_sai_vazia_e_nao_quebra():
    assert chuva.cascata(pd.DataFrame(), por_dia=True).empty


@pytest.mark.parametrize("por_dia", [False, True], ids=["horaria", "diaria"])
def test_cascata_deixa_fora_quem_nao_mediu_chuva(por_dia):
    tabela = pd.concat([leituras("Juti", "2026-10-11 01:00", 24, float("nan")),
                        leituras("Bonito", "2026-10-11 01:00", 24, 1.0)], ignore_index=True)

    barras = chuva.cascata(tabela, por_dia=por_dia)

    assert set(barras["Estação"]) == {"Bonito"}
    assert chuva.cascata(leituras("Juti", "2026-10-11 01:00", 24, float("nan")), por_dia=por_dia).empty


def test_cascata_de_quem_mediu_algumas_horas_soma_so_as_que_tem():
    tabela = leituras("Bonito", "2026-10-11 01:00", 24, [float("nan")] * 12 + [1.0] * 12)

    barras = chuva.cascata(tabela, por_dia=True)

    assert barras[barras["tipo"] == "total"]["valor"].iloc[0] == pytest.approx(12.0)


def test_a_cascata_do_estado_soma_as_estacoes_num_passo_so():
    tabela = pd.concat([leituras("Bonito", "2026-09-24 01:00", 3, [1.0, 2.0, 0.0]),
                        leituras("Corumba", "2026-09-24 01:00", 3, [10.0, 0.0, 5.0])],
                       ignore_index=True)

    barras = chuva.cascata_do_estado(tabela, por_dia=False)

    assert set(barras["Estação"]) == {chuva.TODO_O_ESTADO}
    passos = barras[barras["tipo"] == "passo"].set_index("Passo")["valor"]
    assert list(passos) == [11.0, 2.0, 5.0]        # cada hora, somadas as duas estações
    assert passos.index.tolist() == ["01:00", "02:00", "03:00"]


def test_a_cascata_do_estado_fecha_no_total_de_tudo_que_foi_medido():
    tabela = pd.concat([leituras("Bonito", "2026-09-24 01:00", 24, 1.0),
                        leituras("Corumba", "2026-09-24 01:00", 24, 2.0)], ignore_index=True)

    barras = chuva.cascata_do_estado(tabela, por_dia=False)
    passos = barras[barras["tipo"] == "passo"]
    total = barras[barras["tipo"] == "total"]

    assert len(total) == 1
    assert total["valor"].iloc[0] == pytest.approx(72.0)          # 24 h × (1 + 2) mm
    assert passos["topo"].iloc[-1] == pytest.approx(72.0)         # a última barra fecha no total
    assert total["valor"].iloc[0] == pytest.approx(tabela["CHUVA"].sum())


def test_a_cascata_do_estado_nao_e_a_media_nem_a_maxima():
    tabela = pd.concat([leituras("Bonito", "2026-09-24 01:00", 2, 1.0),
                        leituras("Corumba", "2026-09-24 01:00", 2, 9.0)], ignore_index=True)

    total = chuva.cascata_do_estado(tabela, por_dia=False)
    total = total[total["tipo"] == "total"]["valor"].iloc[0]

    assert total == pytest.approx(20.0)     # soma
    assert total != pytest.approx(10.0)     # não é a média das duas (5 mm × 2 h)
    assert total != pytest.approx(18.0)     # nem a mais molhada sozinha (9 mm × 2 h)


def test_sem_leituras_a_cascata_do_estado_sai_vazia_e_nao_quebra():
    vazia = chuva.cascata_do_estado(pd.DataFrame(), por_dia=True)

    assert vazia.empty
    # A tela decide o que mostrar por `vazia["valor"].sum()`: sem a coluna, seria KeyError em vez
    # do aviso de "não choveu".
    assert "valor" in vazia.columns and vazia["valor"].sum() == 0


# =====================================================
# A REGRA DA CHUVA
# =====================================================
INICIO, HORAS = "2026-11-24 01:00", 96
COMECO, FIM = instante("2026-11-24 00:00"), instante("2026-11-28 00:00")
# Estações a ~20-35 km umas das outras, perto de Campo Grande, uma a 1 km de A (os dois
# pluviômetros do CEMADEN em Nioaque), uma a ~80 km de A e uma longe de todas
LUGARES = pd.DataFrame([("A", -54.62, -20.47), ("B", -54.45, -20.40), ("C", -54.80, -20.55), ("D", -54.60, -20.70),
                        ("GEMEA", -54.625, -20.465), ("A_80_KM", -55.38, -20.47), ("LONGE", -57.65, -19.01)],
                       columns=["Estação", "Longitude", "Latitude"])


def rede(*estacoes) -> pd.DataFrame:
    return pd.concat(estacoes, ignore_index=True)


def com_buracos(estacao: str, faltando: int, milimetros=0.0, no_fim: bool = False) -> pd.DataFrame:
    tabela = leituras(estacao, INICIO, HORAS, milimetros)
    buracos = tabela.index[len(tabela) - faltando:] if no_fim else tabela.index[:faltando]
    tabela.loc[buracos, "CHUVA"] = None
    return tabela


def test_a_regra_vale_so_nas_janelas_de_96_h_do_mes_e_do_periodo():
    assert [rotulo for rotulo in chuva.rotulos() if chuva.validada(rotulo)] == ["96 h", chuva.MENSAL, chuva.PERIODO]
    assert chuva.validada("720 h")    # os 30 dias do CICOE


def test_o_zero_conta_como_leitura_e_o_vazio_como_falta():
    leituras_ = rede(com_buracos("A", 0), com_buracos("B", 20, 1.0), com_buracos("C", 0, 0.5))

    fracao = chuva.completude(leituras_, COMECO, FIM)

    assert fracao["A"] == 1.0                      # 96 horas de 0,0 mm
    assert fracao["B"] == pytest.approx(76 / 96)


def test_a_hora_que_a_maioria_ainda_nao_mandou_nao_conta():
    # A última hora só chegou de uma das quatro estações: ela não entra na conta de ninguém
    estacoes = [com_buracos(nome, 0, 1.0) for nome in "ABCD"]
    for tabela in estacoes[1:]:
        tabela.loc[tabela.index[-1], "CHUVA"] = None

    assert len(chuva.horas_entregues(rede(*estacoes), COMECO, FIM)) == 95
    assert set(chuva.completude(rede(*estacoes), COMECO, FIM)) == {1.0}


def test_sai_quem_mandou_menos_de_90_por_cento_das_horas():
    # 87 de 96 horas são 90,6%; 86, 89,6%, que sai como 89%
    leituras_ = rede(com_buracos("A", 9, 1.0), com_buracos("B", 10, 1.0, no_fim=True), com_buracos("C", 0, 1.0))

    assert chuva.invalidas([leituras_], COMECO, FIM, LUGARES) == {"B": "leitura em 89% das horas"}


def test_a_hora_que_quase_ninguem_mandou_nao_tira_ninguem():
    # As primeiras 30 horas só vieram de C: um buraco da rede, e não das estações
    leituras_ = rede(com_buracos("A", 30, 1.0), com_buracos("B", 30, 1.0), com_buracos("C", 0, 1.0))

    assert chuva.invalidas([leituras_], COMECO, FIM, LUGARES) == {}


def test_o_mensal_conta_as_horas_do_mes_ate_o_instante():
    leituras_ = rede(*(leituras(nome, "2026-11-01 01:00", 27 * 24, 0.2) for nome in "ABC"))
    leituras_ = leituras_[~((leituras_["Estação"] == "C") & (leituras_["dt_local"].dt.day <= 4))]

    fim = instante("2026-11-28 00:00")
    comeco, _ = chuva.janela(fim, chuva.MENSAL)

    assert chuva.invalidas([leituras_], comeco, fim, LUGARES) == {"C": "leitura em 85% das horas"}


def test_sai_o_zero_com_as_vizinhas_molhadas():
    leituras_ = rede(com_buracos("A", 0, 0.0), com_buracos("B", 0, 0.2), com_buracos("C", 0, 0.15),
                     com_buracos("D", 0, 0.0))

    motivos = chuva.invalidas([leituras_], COMECO, FIM, LUGARES)

    # As vizinhas de A somam 19,2, 14,4 e 0 mm: duas de três choveram. As de D são as mesmas três
    assert motivos == {"A": "0,0 mm, e 2 de 3 vizinhas a até 100 km choveram",
                       "D": "0,0 mm, e 2 de 3 vizinhas a até 100 km choveram"}


def test_sai_o_zero_sem_vizinha_a_50_km_e_o_par_que_zera_junto():
    # Corumbá (Faz. Xaraes): a vizinha mais perto a 66 km. Nioaque: dois pluviômetros a 1 km, zerados
    sem_vizinha_perto = rede(com_buracos("A_80_KM", 0, 0.0), com_buracos("A", 0, 0.02), com_buracos("C", 0, 0.1))
    par = rede(com_buracos("A", 0, 0.0), com_buracos("GEMEA", 0, 0.0), com_buracos("B", 0, 0.5),
               com_buracos("C", 0, 0.1))

    assert chuva.invalidas([sem_vizinha_perto], COMECO, FIM, LUGARES) == {
        "A_80_KM": "0,0 mm, e 2 de 2 vizinhas a até 100 km choveram"}
    assert set(chuva.invalidas([par], COMECO, FIM, LUGARES)) == {"A", "GEMEA"}


def test_fica_o_zero_com_as_vizinhas_secas_ou_sem_vizinhas_que_bastem():
    # Em `secas`, B somou 0,5 mm (menos de 1 mm) e C, zero: nenhuma vizinha de A choveu
    secas = rede(com_buracos("A", 0, 0.0), com_buracos("B", 0, 0.005), com_buracos("C", 0, 0.0))
    so_uma = rede(com_buracos("A", 0, 0.0), com_buracos("B", 0, 1.0))
    longe = rede(com_buracos("LONGE", 0, 0.0), com_buracos("B", 0, 1.0), com_buracos("C", 0, 1.0))

    assert chuva.invalidas([secas], COMECO, FIM, LUGARES) == {}
    assert chuva.invalidas([so_uma], COMECO, FIM, LUGARES) == {}
    assert chuva.invalidas([longe], COMECO, FIM, LUGARES) == {}


def test_a_vizinha_que_caiu_pela_contagem_nao_vale_para_o_zero():
    leituras_ = rede(com_buracos("A", 0, 0.0), com_buracos("B", 40, 1.0), com_buracos("C", 40, 1.0, no_fim=True),
                     com_buracos("D", 0, 0.0))

    assert set(chuva.invalidas([leituras_], COMECO, FIM, LUGARES)) == {"B", "C"}


def test_as_redes_contam_as_horas_separadas_e_as_vizinhas_juntas():
    # O CEMADEN mandou só a metade das horas, as duas estações dele: na rede dele, isso é a regra
    # (a hora que ninguém mandou não conta); na distância, ele molha as vizinhas do INMET
    inmet = rede(com_buracos("A", 0, 0.0), com_buracos("D", 0, 0.0))
    cemaden = rede(com_buracos("B", 48, 0.5), com_buracos("C", 48, 0.5))

    assert chuva.invalidas([inmet, cemaden], COMECO, FIM, LUGARES) == {
        "A": "0,0 mm, e 2 de 3 vizinhas a até 100 km choveram",
        "D": "0,0 mm, e 2 de 3 vizinhas a até 100 km choveram"}


def test_uma_vizinha_com_chuva_em_tres_nao_basta():
    leituras_ = rede(com_buracos("A", 0, 0.0), com_buracos("B", 0, 0.5), com_buracos("C", 0, 0.0),
                     com_buracos("D", 0, 0.005))

    assert "A" not in chuva.invalidas([leituras_], COMECO, FIM, LUGARES)


def test_a_gaveta_separa_por_estado_e_por_rede():
    motivos = {"Lins": "leitura em 38% das horas", "Corumba (Faz. Xaraes)": "0,0 mm, e 5 de 5 vizinhas",
               "CEMADEN · Nioaque (G2)": "0,0 mm, e 11 de 12 vizinhas", "Cuiaba": "leitura em 84% das horas",
               "Aquidauana": "leitura em 70% das horas", "Sem cadastro": "leitura em 10% das horas"}
    cadastro = pd.DataFrame([("Lins", "SP", "INMET"), ("Corumba (Faz. Xaraes)", "MS", "INMET"),
                             ("CEMADEN · Nioaque (G2)", "MS", "CEMADEN"), ("Cuiaba", "MT", "INMET"),
                             ("Aquidauana", "MS", "INMET")], columns=["Estação", "SG_ESTADO", "rede"])

    grupos = chuva.por_estado_e_rede(motivos, cadastro, "MS")

    # O estado do painel primeiro, os outros pela sigla, e quem não está no cadastro no fim
    assert [estado for estado, _ in grupos] == ["MS", "MT", "SP", ""]
    assert grupos[0][1] == [("INMET", [("Aquidauana", "leitura em 70% das horas"),
                                       ("Corumba (Faz. Xaraes)", "0,0 mm, e 5 de 5 vizinhas")]),
                            ("CEMADEN", [("CEMADEN · Nioaque (G2)", "0,0 mm, e 11 de 12 vizinhas")])]
    assert grupos[-1][1] == [("INMET", [("Sem cadastro", "leitura em 10% das horas")])]


def test_a_devolvida_na_gaveta_volta_ao_mapa():
    pela_regra = {"Lins": "leitura em 38% das horas", "CEMADEN · Nioaque (G2)": "0,0 mm, e 11 de 12 vizinhas",
                  "ANA · Jupiá": "leitura em 70% das horas"}

    # A devolvida sai da lista das que a regra tira; a que a regra não tirou nesta janela não muda nada
    assert chuva.sem_as_devolvidas(pela_regra, {"CEMADEN · Nioaque (G2)", "Dourados"}) == {
        "Lins": "leitura em 38% das horas", "ANA · Jupiá": "leitura em 70% das horas"}
    assert chuva.sem_as_devolvidas(pela_regra, set()) == pela_regra
    assert chuva.sem_as_devolvidas({}, {"Lins"}) == {}


def test_sem_leitura_na_janela_ninguem_sai():
    assert chuva.invalidas([leituras("A", INICIO, 0, []), pd.DataFrame(columns=["Estação", "dt_local"])],
                           COMECO, FIM, LUGARES) == {}
