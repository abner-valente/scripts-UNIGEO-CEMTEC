"""Catálogo de variáveis: cada produto resume a janela do jeito que a equipe definiu."""
import numpy as np
import pandas as pd
import pytest

from app import variaveis


def leituras(estacao: str, inicio: str, horas: int, **colunas) -> pd.DataFrame:
    marcas = pd.date_range(inicio, periods=horas, freq="h", tz="America/Campo_Grande")
    return pd.DataFrame({"Estação": estacao, "dt_local": marcas, **colunas})


def um_dia(estacao: str = "Bonito", **colunas) -> pd.DataFrame:
    return leituras(estacao, "2026-09-17 01:00", 24, **colunas)


# =====================================================
# AS REGRAS DE CADA PRODUTO
# =====================================================
def test_a_maxima_do_dia_e_a_maior_horaria_e_nao_a_media_delas():
    horarias = [20.0] * 23 + [30.3]  # um dia morno com uma hora quente
    dia = um_dia(TEM_MAX=horarias)

    assert variaveis.calcular(variaveis.por_nome("Temperatura máxima"), dia) == pytest.approx(30.3)
    assert np.mean(horarias) == pytest.approx(20.4, abs=0.05)  # o que a tela mostrava antes


def test_a_minima_do_dia_e_a_menor_horaria():
    dia = um_dia(TEM_MIN=[18.0] * 23 + [11.5])
    assert variaveis.calcular(variaveis.por_nome("Temperatura mínima"), dia) == pytest.approx(11.5)


def test_a_media_do_dia_sai_das_leituras_da_hora_cheia():
    dia = um_dia(TEM_INS=[20.0] * 12 + [30.0] * 12, TEM_MAX=[40.0] * 24)
    assert variaveis.calcular(variaveis.por_nome("Temperatura média"), dia) == pytest.approx(25.0)


def test_a_media_da_hora_e_o_meio_dos_extremos():
    hora = leituras("Bonito", "2026-09-17 13:00", 1, TEM_MAX=[30.0], TEM_MIN=[20.0])
    media = variaveis.por_nome("Temperatura média da hora")
    assert variaveis.calcular(media, hora) == pytest.approx(25.0)


def test_umidade_do_mapa_e_a_menor_do_dia():
    dia = um_dia(UMD_MIN=[80.0] * 23 + [17.0])
    assert variaveis.calcular(variaveis.por_nome("Umidade mínima"), dia) == pytest.approx(17.0)


def test_rajada_do_dia_e_a_maior_rajada_horaria():
    dia = um_dia(VEN_RAJ=[10.0] * 23 + [83.9])
    assert variaveis.calcular(variaveis.por_nome("Rajada máxima"), dia) == pytest.approx(83.9)


def test_vento_medio_e_a_media_das_horarias():
    dia = um_dia(VEN_VEL=[10.0] * 12 + [20.0] * 12)
    assert variaveis.calcular(variaveis.por_nome("Vento médio"), dia) == pytest.approx(15.0)


def test_chuva_do_dia_soma_as_horas():
    dia = um_dia(CHUVA=[0.0] * 20 + [2.5, 10.0, 1.5, 0.0])
    assert variaveis.calcular(variaveis.por_nome("Chuva acumulada"), dia) == pytest.approx(14.0)


def test_chuva_acumulada_de_quem_nao_mediu_fica_sem_dado():
    acumulada = variaveis.por_nome("Chuva acumulada")
    tabela = pd.concat([um_dia("Juti", CHUVA=[np.nan] * 24),                          # só bateria
                        um_dia("Bonito", CHUVA=[np.nan] * 20 + [2.5, 10.0, 1.5, 0.0]),
                        um_dia("Corumba", CHUVA=[0.0] * 24)], ignore_index=True)

    valores = variaveis.por_estacao(acumulada, tabela)

    assert np.isnan(valores["Juti"])
    assert valores["Bonito"] == pytest.approx(14.0)   # a chuva parcial soma as horas que tem
    assert valores["Corumba"] == 0.0                  # e 0 mm medido continua 0 mm
    assert np.isnan(variaveis.calcular(acumulada, um_dia("Juti", CHUVA=[np.nan] * 24)))
    assert variaveis.no_tempo(acumulada, tabela, variaveis.DIA)["Juti"].isna().all()


def test_radiacao_zera_o_ruido_negativo_antes_de_somar():
    dia = um_dia(RAD_GLO=[-3.5] * 12 + [1000.0] * 12)
    acumulada = variaveis.por_nome("Radiação acumulada")
    assert variaveis.calcular(acumulada, dia) == pytest.approx(12000.0)


# =====================================================
# MÉDIA COMPENSADA
# =====================================================
def test_compensada_usa_as_9h_e_as_21h_do_horario_de_ms():
    dia = um_dia(TEM_INS=[15.0] * 24, TEM_MAX=[30.0] * 24, TEM_MIN=[10.0] * 24)
    dia.loc[dia["dt_local"].dt.hour == 9, "TEM_INS"] = 20.0
    dia.loc[dia["dt_local"].dt.hour == 21, "TEM_INS"] = 25.0

    compensada = variaveis.por_nome("Temperatura média compensada")

    # (20 + 2*25 + 10 + 30) / 5
    assert variaveis.calcular(compensada, dia) == pytest.approx(22.0)


def test_compensada_sem_a_leitura_das_21h_fica_em_branco():
    dia = um_dia(TEM_INS=[15.0] * 24, TEM_MAX=[30.0] * 24, TEM_MIN=[10.0] * 24)
    dia.loc[dia["dt_local"].dt.hour == 21, "TEM_INS"] = np.nan

    assert np.isnan(variaveis.calcular(variaveis.por_nome("Temperatura média compensada"), dia))


def test_direcao_do_vento_nao_vira_mapa():
    direcao = variaveis.por_nome("Direção na hora")
    assert direcao.onde == (variaveis.GRAFICO,)
    assert direcao not in variaveis.disponiveis(variaveis.HORA, variaveis.MAPA)


def test_compensada_do_periodo_e_a_media_das_diarias():
    dois_dias = pd.concat([
        um_dia(TEM_INS=[20.0] * 24, TEM_MAX=[30.0] * 24, TEM_MIN=[10.0] * 24),
        leituras("Bonito", "2026-09-18 01:00", 24,
                 TEM_INS=[30.0] * 24, TEM_MAX=[40.0] * 24, TEM_MIN=[20.0] * 24)], ignore_index=True)

    compensada = variaveis.por_nome("Temperatura média compensada")

    # dia 17: (20 + 2*20 + 10 + 30)/5 = 20 ; dia 18: (30 + 2*30 + 20 + 40)/5 = 30
    assert variaveis.calcular(compensada, dois_dias) == pytest.approx(25.0)


def test_dia_incompleto_sai_da_media_do_periodo_em_vez_de_zera_la():
    completo = um_dia(TEM_INS=[20.0] * 24, TEM_MAX=[30.0] * 24, TEM_MIN=[10.0] * 24)
    furado = leituras("Bonito", "2026-09-18 01:00", 24,
                      TEM_INS=[30.0] * 24, TEM_MAX=[40.0] * 24, TEM_MIN=[20.0] * 24)
    furado.loc[furado["dt_local"].dt.hour == 9, "TEM_INS"] = np.nan

    valor = variaveis.calcular(variaveis.por_nome("Temperatura média compensada"),
                               pd.concat([completo, furado], ignore_index=True))

    assert valor == pytest.approx(20.0)  # só o dia 17 entrou


def test_a_media_do_periodo_e_a_compensada_e_nao_a_media_das_horas_cheias():
    do_periodo = {produto.nome for produto in variaveis.disponiveis(variaveis.PERIODO, variaveis.MAPA)}

    assert "Temperatura média compensada" in do_periodo
    assert "Temperatura média" not in do_periodo   # essa é do dia
    assert "Temperatura média" in {produto.nome
                                   for produto in variaveis.disponiveis(variaveis.DIA, variaveis.MAPA)}


def test_umidade_media_sai_da_hora_cheia_no_dia_e_no_periodo():
    media = variaveis.por_nome("Umidade média")
    assert media.colunas == ("UMD_INS",) and media.calculo == "media"
    assert media.modos == (variaveis.DIA, variaveis.PERIODO)
    assert variaveis.MAPA in media.onde


# =====================================================
# A SETA DA DIREÇÃO
# =====================================================
def test_a_seta_da_rajada_aponta_a_direcao_da_hora_da_rajada():
    dia = um_dia(VEN_RAJ=[10.0] * 23 + [80.0], VEN_DIR=[180.0] * 23 + [45.0])

    setas = variaveis.direcoes(variaveis.por_nome("Rajada máxima"), dia)

    assert setas["Bonito"] == pytest.approx(45.0)


def test_a_seta_do_vento_medio_e_a_resultante_e_nao_a_media_dos_angulos():
    dia = um_dia(VEN_VEL=[10.0] * 24, VEN_DIR=[0.0] * 12 + [180.0] * 12)

    assert np.isnan(variaveis.direcoes(variaveis.por_nome("Vento médio"), dia)["Bonito"])
    assert np.mean([0.0] * 12 + [180.0] * 12) == 90.0  # o que a média dos ângulos diria


def test_a_resultante_pesa_cada_hora_pela_velocidade():
    dia = um_dia(VEN_VEL=[1.0] * 12 + [20.0] * 12, VEN_DIR=[0.0] * 12 + [180.0] * 12)
    assert variaveis.direcoes(variaveis.por_nome("Vento médio"), dia)["Bonito"] == pytest.approx(180.0)


def test_a_resultante_atravessa_o_norte_sem_apontar_para_o_sul():
    dia = um_dia(VEN_VEL=[10.0] * 24, VEN_DIR=[350.0] * 12 + [10.0] * 12)
    assert variaveis.direcoes(variaveis.por_nome("Vento médio"), dia)["Bonito"] == pytest.approx(0.0)


def test_quem_nao_e_vento_nao_leva_seta():
    dia = um_dia(TEM_MAX=[20.0] * 24, VEN_DIR=[90.0] * 24)
    assert variaveis.direcoes(variaveis.por_nome("Temperatura máxima"), dia).empty


def test_sem_a_direcao_na_api_o_mapa_de_vento_sai_sem_setas():
    dia = um_dia(VEN_RAJ=[10.0] * 24)
    assert variaveis.direcoes(variaveis.por_nome("Rajada máxima"), dia).empty


def test_a_rajada_sem_direcao_e_a_mesma_rajada_sem_a_seta():
    # O mapa limpo para o público: o mesmo número da rajada, sem seta nem graus, na hora e no dia.
    dia = um_dia(VEN_RAJ=[10.0] * 23 + [80.0], VEN_DIR=[180.0] * 23 + [45.0])
    limpa, com_seta = variaveis.por_nome("Rajada s/ direção"), variaveis.por_nome("Rajada máxima")

    assert variaveis.calcular(limpa, dia) == variaveis.calcular(com_seta, dia) == pytest.approx(80.0)
    assert variaveis.direcoes(limpa, dia).empty
    ultima_hora = variaveis.recorte(dia, variaveis.HORA, variaveis.momentos(dia, variaveis.HORA)[-1])
    assert (variaveis.por_estacao(limpa, ultima_hora)["Bonito"]
            == variaveis.por_estacao(variaveis.por_nome("Rajada na hora"), ultima_hora)["Bonito"])
    assert all(limpa in variaveis.disponiveis(modo) for modo in (variaveis.HORA, variaveis.DIA, variaveis.PERIODO))
    assert limpa not in variaveis.disponiveis(variaveis.DIA, variaveis.GRAFICO)
    assert limpa.titulo == "Rajada máxima"   # o título do boletim, que o público lê


# =====================================================
# AGRUPAMENTOS
# =====================================================
def test_por_estacao_devolve_um_numero_por_estacao():
    tabela = pd.concat([um_dia("Bonito", TEM_MAX=[20.0] * 23 + [28.0]),
                        um_dia("Corumba", TEM_MAX=[30.0] * 23 + [39.0])], ignore_index=True)

    valores = variaveis.por_estacao(variaveis.por_nome("Temperatura máxima"), tabela)

    assert valores["Bonito"] == pytest.approx(28.0)
    assert valores["Corumba"] == pytest.approx(39.0)


def test_no_tempo_diario_respeita_o_fechamento_do_dia():
    semana = leituras("Bonito", "2026-09-17 01:00", 24 * 7, TEM_MAX=np.arange(24.0 * 7))

    serie = variaveis.no_tempo(variaveis.por_nome("Temperatura máxima"), semana, variaveis.DIA)

    assert len(serie) == 7
    assert [f"{dia:%d/%m}" for dia in serie.index] == [f"{17 + n}/09" for n in range(7)]
    assert serie.iloc[0]["Bonito"] == pytest.approx(23.0)  # a maior das 24 primeiras horas


def test_no_tempo_horario_mantem_uma_linha_por_hora():
    dia = um_dia(TEM_MAX=np.arange(24.0))
    serie = variaveis.no_tempo(variaveis.por_nome("Temperatura máxima da hora"), dia, variaveis.HORA)
    assert len(serie) == 24


def test_a_mesma_regra_serve_ao_mapa_e_ao_grafico():
    dia = um_dia(TEM_MAX=[20.0] * 23 + [31.4])
    maxima = variaveis.por_nome("Temperatura máxima")

    no_mapa = variaveis.por_estacao(maxima, dia)["Bonito"]
    no_grafico = variaveis.no_tempo(maxima, dia, variaveis.DIA).iloc[0]["Bonito"]

    assert no_mapa == pytest.approx(no_grafico)


# =====================================================
# O CATÁLOGO EM SI
# =====================================================
def test_cada_modo_oferece_os_produtos_daquele_modo():
    for modo in (variaveis.HORA, variaveis.DIA, variaveis.PERIODO):
        for produto in variaveis.disponiveis(modo):
            assert modo in produto.modos


def test_nao_existe_soma_de_temperatura():
    calculos = {produto.calculo for produto in variaveis.PRODUTOS if produto.grandeza == "Temperatura"}
    assert "soma" not in calculos and "soma_sem_negativos" not in calculos


def test_todo_produto_tem_regra_calculo_conhecido_e_nome_unico():
    nomes = [produto.nome for produto in variaveis.PRODUTOS]
    assert len(nomes) == len(set(nomes))
    for produto in variaveis.PRODUTOS:
        assert produto.calculo in variaveis.CALCULOS
        assert produto.regra and produto.modos and produto.colunas and produto.onde


def test_grandezas_saem_na_ordem_do_catalogo_sem_repetir():
    assert variaveis.grandezas(variaveis.DIA) == ["Temperatura", "Umidade", "Pressão",
                                                  "Vento", "Radiação", "Chuva"]


def test_produto_desconhecido_avisa():
    with pytest.raises(KeyError):
        variaveis.por_nome("Temperatura do futuro")


# =====================================================
# RECORTE NO TEMPO (o deslizante do mapa)
# =====================================================
def test_momentos_do_modo_horario_sao_as_horas_da_janela():
    dia = um_dia(TEM_MAX=np.arange(24.0))
    assert len(variaveis.momentos(dia, variaveis.HORA)) == 24


def test_momentos_do_modo_diario_nao_inventam_um_oitavo_dia():
    semana = leituras("Bonito", "2026-09-17 01:00", 24 * 7, TEM_MAX=np.arange(24.0 * 7))
    dias = variaveis.momentos(semana, variaveis.DIA)
    assert [f"{dia:%d/%m}" for dia in dias] == [f"{17 + n}/09" for n in range(7)]


def test_o_periodo_inteiro_nao_tem_paradas():
    assert variaveis.momentos(um_dia(TEM_MAX=[1.0] * 24), variaveis.PERIODO) == []


def test_as_paradas_vao_ate_o_ultimo_registro_e_nao_ate_o_fim_do_dia():
    # O INMET manda as horas de hoje que ainda não passaram, sem valor; a hora vazia do meio fica
    temperaturas = [20.0, np.nan, 22.0, 23.0] + [np.nan] * 20
    hoje = leituras("Bonito", "2026-12-09 01:00", 24, TEM_INS=temperaturas)

    horas = variaveis.momentos(hoje, variaveis.HORA, ["TEM_INS"])

    assert [f"{hora:%H:%M}" for hora in horas] == ["01:00", "02:00", "03:00", "04:00"]
    assert len(variaveis.momentos(hoje, variaveis.HORA)) == 24
    assert [f"{dia:%d/%m}" for dia in variaveis.momentos(hoje, variaveis.DIA, ["TEM_INS"])] == ["09/12"]
    assert variaveis.momentos(hoje, variaveis.HORA, ["CHUVA"]) == []


def test_na_ultima_parada_a_linha_do_tempo_acompanha_o_registro_novo():
    ate_as_7 = variaveis.momentos(leituras("Bonito", "2026-12-09 01:00", 7, TEM_MAX=[1.0] * 7), variaveis.HORA)
    ate_as_8 = variaveis.momentos(leituras("Bonito", "2026-12-09 01:00", 8, TEM_MAX=[1.0] * 8), variaveis.HORA)

    assert variaveis.parada_da_linha(ate_as_7, None, None) == ate_as_7[-1]
    assert variaveis.parada_da_linha(ate_as_8, ate_as_7[-1], ate_as_7[-1]) == ate_as_8[-1]
    assert variaveis.parada_da_linha(ate_as_8, ate_as_7[2], ate_as_7[-1]) == ate_as_7[2]   # arrastou para trás
    outro_periodo = variaveis.momentos(leituras("Bonito", "2026-12-01 01:00", 5, TEM_MAX=[1.0] * 5), variaveis.HORA)
    assert variaveis.parada_da_linha(outro_periodo, ate_as_7[2], ate_as_8[-1]) == outro_periodo[-1]


def test_recorte_do_dia_pega_da_uma_da_manha_a_meia_noite_seguinte():
    dois_dias = leituras("Bonito", "2026-09-17 01:00", 48, TEM_MAX=np.arange(48.0))
    primeiro = variaveis.momentos(dois_dias, variaveis.DIA)[0]

    fatia = variaveis.recorte(dois_dias, variaveis.DIA, primeiro)

    assert len(fatia) == 24
    assert f"{fatia['dt_local'].min():%d/%m %H:%M}" == "17/09 01:00"
    assert f"{fatia['dt_local'].max():%d/%m %H:%M}" == "18/09 00:00"


def test_recorte_do_periodo_devolve_tudo():
    dia = um_dia(TEM_MAX=[1.0] * 24)
    assert len(variaveis.recorte(dia, variaveis.PERIODO)) == 24


# =====================================================
# RÓTULOS DA LEGENDA
# =====================================================
def test_rotulo_curto_nao_repete_a_grandeza():
    assert variaveis.rotulo_curto(variaveis.por_nome("Temperatura máxima da hora")) == "Máxima da hora"
    assert variaveis.rotulo_curto(variaveis.por_nome("Temperatura média compensada")) == "Média compensada"


def test_rotulo_que_ficaria_so_em_preposicao_mantem_o_nome_inteiro():
    assert variaveis.rotulo_curto(variaveis.por_nome("Chuva na hora")) == "Chuva na hora"


def test_rotulo_de_produto_que_nao_cita_a_grandeza_fica_igual():
    assert variaveis.rotulo_curto(variaveis.por_nome("Rajada máxima")) == "Rajada máxima"


def test_rotulos_curtos_nao_colidem_dentro_da_mesma_grandeza():
    for modo in (variaveis.HORA, variaveis.DIA):
        por_grandeza = {}
        for produto in variaveis.disponiveis(modo, variaveis.GRAFICO):
            por_grandeza.setdefault(produto.grandeza, []).append(variaveis.rotulo_curto(produto))
        for grandeza, rotulos in por_grandeza.items():
            assert len(rotulos) == len(set(rotulos)), f"{grandeza} em {modo}: {rotulos}"


# =====================================================
# ESCALA DE CORES
# =====================================================
def test_grandezas_com_faixa_fixa_nao_dependem_do_dado():
    assert variaveis.escala(variaveis.por_nome("Temperatura máxima")) == ("faixa", (0.0, 45.0))
    assert variaveis.escala(variaveis.por_nome("Umidade mínima")) == ("faixa", (0.0, 100.0))
    assert variaveis.escala(variaveis.por_nome("Rajada máxima")) == ("faixa", (0.0, 130.0))


def test_pressao_fica_ajustada_ao_dado():
    assert variaveis.escala(variaveis.por_nome("Pressão média")) is None


def test_classe_da_chuva_muda_com_a_duracao_da_janela():
    chuva = variaveis.por_nome("Chuva acumulada")
    _, curta = variaveis.escala(chuva, horas_janela=24)
    _, longa = variaveis.escala(chuva, horas_janela=24 * 30)

    assert curta == variaveis.CLASSES_CHUVA_CURTA and longa == variaveis.CLASSES_CHUVA_LONGA
    assert max(curta) == 100 and max(longa) == 300  # o teto mensal é a máxima usual do estado


def test_a_chuva_nao_pinta_o_chao_da_escala():
    _, classes = variaveis.escala(variaveis.por_nome("Chuva na hora"), horas_janela=1)
    assert min(classes) > 0


def test_o_que_vem_escolhido_existe_no_catalogo():
    for modo, nomes in variaveis.PADRAO_MAPA.items():
        catalogo = {produto.nome for produto in variaveis.disponiveis(modo, variaveis.MAPA)}
        faltam = [nome for nome in nomes if nome not in catalogo]
        assert not faltam, f"{modo}: {faltam}"


def test_o_padrao_traz_temperatura_umidade_e_vento_em_toda_agregacao():
    assert set(variaveis.PADRAO_MAPA) == {variaveis.HORA, variaveis.DIA, variaveis.PERIODO}
    for modo, nomes in variaveis.PADRAO_MAPA.items():
        grandezas = {variaveis.por_nome(nome).grandeza for nome in nomes}
        assert grandezas == {"Temperatura", "Umidade", "Vento"}, f"{modo}: {grandezas}"


# =====================================================
# A LINHA DO TEMPO DO DESLIZANTE
# =====================================================
def test_a_linha_do_tempo_risca_a_virada_de_cada_dia():
    horas = list(pd.date_range("2026-10-06 22:00", "2026-10-08 02:00", freq="h", tz="America/Campo_Grande"))

    marcas = variaveis.marcas_dos_dias(horas)

    assert len(horas) == 29
    assert marcas == pytest.approx([100 * 2 / 28, 100 * 26 / 28])     # as 00:00 de 07/10 e de 08/10


def test_a_linha_do_tempo_dos_dias_risca_cada_dia():
    dias = list(pd.date_range("2026-10-01", "2026-10-05", freq="D").date)

    assert variaveis.marcas_dos_dias(dias) == pytest.approx([25.0, 50.0, 75.0, 100.0])


def test_a_linha_do_tempo_com_paradas_salteadas():
    horas = [pd.Timestamp(marca, tz="America/Campo_Grande")
             for marca in ("2026-10-06 14:00", "2026-10-06 15:00", "2026-10-08 13:00")]

    assert variaveis.marcas_dos_dias(horas) == pytest.approx([100.0])


def test_a_linha_do_tempo_vira_o_dia_no_fuso_do_estado():
    horas = list(pd.date_range("2026-10-07 02:00", "2026-10-07 06:00", freq="h", tz="UTC"))

    em_utc = variaveis.marcas_dos_dias(horas)
    em_ms = variaveis.marcas_dos_dias(horas, dia_de=lambda marca: marca.tz_convert("America/Campo_Grande").date())

    assert em_utc == []                       # tudo no mesmo dia UTC
    assert em_ms == pytest.approx([50.0])     # a das 04:00 UTC, que é 00:00 em MS


def test_num_periodo_longo_so_a_virada_do_mes_e_riscada():
    dias = list(pd.date_range("2026-07-15", "2026-10-15", freq="D").date)

    marcas = variaveis.marcas_dos_dias(dias)

    assert len(marcas) == 3                   # 01/08, 01/09 e 01/10
    assert marcas[0] == pytest.approx(100 * 17 / (len(dias) - 1))


@pytest.mark.parametrize("paradas", [[], [pd.Timestamp("2026-10-06")]])
def test_sem_paradas_bastantes_nao_ha_o_que_riscar(paradas):
    assert variaveis.marcas_dos_dias(paradas) == []
