"""Rios: a situação das fluviométricas da ANA, os pontos do mapa e as séries dos gráficos."""
import pandas as pd
import pytest

from app import interativo, rios, variaveis

FUSO = "America/Campo_Grande"
FIM = pd.Timestamp("2026-12-02 12:00", tz=FUSO)


def cadastro(*linhas) -> pd.DataFrame:
    return pd.DataFrame([{"CD_ESTACAO": codigo, "Estação": nome, "RIO": rio, "MUNICIPIO": municipio, "SG_ESTADO": uf,
                          "VL_LATITUDE": -20.0, "VL_LONGITUDE": -55.0}
                         for codigo, nome, rio, municipio, uf in linhas])


def leituras(nome: str, inicio: str, cotas, vazoes=None, passo: str = "15min") -> pd.DataFrame:
    marcas = pd.date_range(inicio, periods=len(cotas), freq=passo, tz=FUSO)
    return pd.DataFrame({"Estação": nome, "dt_utc": marcas.tz_convert("UTC"), "dt_local": marcas,
                         rios.COTA: cotas, rios.VAZAO: vazoes if vazoes is not None else [float("nan")] * len(cotas)})


MIRANDA = ("66945000", "Miranda", "Rio Miranda", "Miranda", "MS")
COXIM = ("66870000", "Coxim", "Rio Taquari", "Coxim", "MS")


# =====================================================
# A TENDÊNCIA
# =====================================================
@pytest.mark.parametrize("variacao, esperada", [(2.0, rios.ESTAVEL), (-2.0, rios.ESTAVEL), (2.5, rios.SUBINDO),
                                                (-15.0, rios.DESCENDO), (float("nan"), rios.SEM_VARIACAO)])
def test_ate_2_cm_em_24_h_o_rio_esta_estavel(variacao, esperada):
    assert rios.tendencia(variacao, FIM - pd.Timedelta(hours=1), FIM) == esperada


def test_a_estacao_sem_leitura_nas_6_h_antes_do_fim_fica_sem_leitura_recente():
    assert rios.tendencia(30.0, FIM - pd.Timedelta(hours=6), FIM) == rios.SUBINDO
    assert rios.tendencia(30.0, FIM - pd.Timedelta(hours=6, minutes=15), FIM) == rios.SEM_LEITURA
    assert rios.tendencia(float("nan"), pd.NaT, FIM) == rios.SEM_LEITURA


# =====================================================
# A SITUAÇÃO
# =====================================================
def test_a_variacao_e_a_cota_da_ultima_leitura_menos_a_de_24_h_antes():
    # De hora em hora, de 300 a 324 cm em 24 h; a leitura depois do fim não conta
    dados = leituras("Miranda", "2026-12-01 11:00", [300.0 + hora for hora in range(27)], [450.0] * 27, passo="h")
    tabela = rios.situacao(dados, cadastro(MIRANDA), FIM)

    linha = tabela.iloc[0]
    assert linha["Última leitura"] == FIM
    assert linha["Cota (cm)"] == 325.0 and linha["Variação 24 h (cm)"] == 24.0
    assert linha["Vazão (m³/s)"] == 450.0 and linha["Tendência"] == rios.SUBINDO
    assert (linha["Rio"], linha["Município"], linha["UF"], linha["CD_ESTACAO"]) == ("Rio Miranda", "Miranda", "MS",
                                                                                    "66945000")


def test_sem_leitura_a_ate_2_h_das_24_h_antes_nao_ha_variacao():
    # Só as últimas 21 h: a mais antiga fica a 3 h do instante de 24 h antes
    dados = leituras("Miranda", "2026-12-01 15:00", [300.0] * 22, passo="h")
    linha = rios.situacao(dados, cadastro(MIRANDA), FIM).iloc[0]

    assert pd.isna(linha["Variação 24 h (cm)"]) and linha["Tendência"] == rios.SEM_VARIACAO


def test_a_leitura_perdida_e_trocada_pela_mais_perto_das_24_h_antes():
    dados = leituras("Miranda", "2026-12-01 13:30", [280.0] + [290.0] * 22, passo="h")
    linha = rios.situacao(dados, cadastro(MIRANDA), FIM).iloc[0]

    assert linha["Variação 24 h (cm)"] == 10.0   # contra a das 13:30, a 2 h das 24 h antes da última (11:30)


def test_a_estacao_sem_leitura_fica_fora_e_a_ordem_e_a_do_rio_sem_acento():
    nomes = ["Miranda", "Coxim", "Bonito", "Água Limpa"]
    dados = pd.concat([leituras(nome, "2026-12-02 11:00", [300.0]) for nome in nomes])
    sem = ("1", "Aquidauana", "Rio Aquidauana", "Aquidauana", "MS")
    bonito = ("2", "Bonito", "Ribeirão Bonito", "Bonito", "MS")
    agua = ("3", "Água Limpa", "Ribeirão Água Limpa", "Bonito", "MS")
    tabela = rios.situacao(dados, cadastro(MIRANDA, sem, COXIM, bonito, agua), FIM)

    assert list(tabela["Estação"]) == ["Água Limpa", "Bonito", "Miranda", "Coxim"]
    assert list(tabela.columns) == rios.COLUNAS_DA_SITUACAO


def test_sem_nenhuma_leitura_a_situacao_vem_vazia_com_as_colunas():
    tabela = rios.situacao(pd.DataFrame(columns=rios.COLUNAS_DAS_LEITURAS), cadastro(MIRANDA), FIM)
    assert tabela.empty and list(tabela.columns) == rios.COLUNAS_DA_SITUACAO


def test_a_estacao_so_com_vazao_tem_a_ultima_leitura_e_nao_a_cota():
    dados = leituras("Miranda", "2026-12-02 11:00", [float("nan")] * 3, [400.0, 410.0, 420.0])
    linha = rios.situacao(dados, cadastro(MIRANDA), FIM).iloc[0]

    assert linha["Última leitura"] == pd.Timestamp("2026-12-02 11:30", tz=FUSO)
    assert pd.isna(linha["Cota (cm)"]) and linha["Vazão (m³/s)"] == 420.0 and linha["Tendência"] == rios.SEM_VARIACAO


def test_do_trecho_maior_a_situacao_recebe_so_as_leituras_de_que_precisa():
    # A linha do tempo do mapa de camadas: 3 dias de hora em hora, recortados para um quadro do meio
    dados = leituras("Miranda", "2026-11-30 00:00", [300.0 + hora for hora in range(73)], passo="h")
    quadro = pd.Timestamp("2026-12-01 18:00", tz=FUSO)

    recortadas = rios.recortadas(dados, quadro)

    assert recortadas["dt_local"].max() == quadro
    assert recortadas["dt_local"].min() == quadro - rios.PARA_TRAS + pd.Timedelta(hours=1)
    linha = rios.situacao(recortadas, cadastro(MIRANDA), quadro).iloc[0]
    assert linha["Cota (cm)"] == 342.0 and linha["Variação 24 h (cm)"] == 24.0
    assert rios.recortadas(dados.iloc[:0], quadro).empty


def test_a_contagem_vem_na_ordem_da_legenda():
    tabela = pd.DataFrame({"Tendência": [rios.DESCENDO, rios.SUBINDO, rios.DESCENDO]})
    assert rios.contagem(tabela) == {rios.SUBINDO: 1, rios.ESTAVEL: 0, rios.DESCENDO: 2, rios.SEM_VARIACAO: 0,
                                     rios.SEM_LEITURA: 0}


# =====================================================
# O MAPA
# =====================================================
def test_o_ponto_tem_a_cor_da_tendencia_o_valor_escolhido_e_tudo_no_balao():
    dados = leituras("Miranda", "2026-12-01 12:00", [300.0] + [312.0] * 2, [450.4] * 3, passo="12h")
    tabela = rios.situacao(dados, cadastro(MIRANDA), FIM)

    pontos = rios.pontos(tabela, "Variação 24 h")
    assert list(pontos.columns) == interativo.COLUNAS_DOS_PONTOS
    assert pontos.at[0, "cor"] == [*rios.CORES[rios.SUBINDO], 235]
    assert pontos.at[0, "rotulo"] == "+12"
    assert pontos.at[0, "detalhe"] == ("Rio Miranda · Miranda/MS\nSubindo\nCota: 312 cm (+12 cm em 24 h)\n"
                                       "Vazão: 450,4 m³/s\nÚltima leitura: 02/12 12:00")
    assert rios.pontos(tabela, "Cota").at[0, "rotulo"] == "312"
    assert rios.pontos(tabela, "Vazão").at[0, "rotulo"] == "450,4"


def test_sem_o_valor_o_ponto_escreve_um_traco():
    dados = leituras("Miranda", "2026-12-02 11:00", [300.0])
    pontos = rios.pontos(rios.situacao(dados, cadastro(MIRANDA), FIM), "Vazão")

    assert pontos.at[0, "rotulo"] == "—"
    assert "Vazão: — m³/s" in pontos.at[0, "detalhe"] and "em 24 h" not in pontos.at[0, "detalhe"]


def test_sem_estacoes_os_pontos_vem_vazios_com_as_colunas():
    vazios = rios.pontos(pd.DataFrame(columns=rios.COLUNAS_DA_SITUACAO), "Cota")
    assert vazios.empty and list(vazios.columns) == interativo.COLUNAS_DOS_PONTOS


# =====================================================
# AS SÉRIES E O RESTO
# =====================================================
# =====================================================
# A FICHA DO MAPA DE CAMADAS
# =====================================================
def test_a_ficha_tem_a_estacao_a_tendencia_na_cor_do_ponto_e_os_numeros():
    dados = leituras("Miranda", "2026-12-01 11:00", [300.0 + hora for hora in range(26)], [450.0] * 26, passo="h")
    linha = rios.situacao(dados, cadastro(MIRANDA), FIM).iloc[0]

    ficha = rios.ficha(linha)

    assert "Miranda" in ficha and "Rio Miranda · Miranda/MS" in ficha
    assert "background:rgb(229, 57, 53); color:white\">Subindo" in ficha
    assert "<b>325 cm</b>" in ficha and "<b>+24 cm</b>" in ficha and "<b>450,0 m³/s</b>" in ficha
    assert "<b>02/12 12:00</b>" in ficha and "Código na ANA: 66945000" in ficha
    assert "Estação de usina" not in ficha


def test_a_ficha_avisa_da_usina_escapa_o_nome_e_poe_traco_no_que_falta():
    usina = ("64000000", "PCH <Ponte> Alta", None, None, "PR")
    dados = leituras("PCH <Ponte> Alta", "2026-12-02 11:00", [900.0, 901.0])
    linha = rios.situacao(dados, cadastro(usina), FIM).iloc[0]

    ficha = rios.ficha(linha)

    assert "PCH &lt;Ponte&gt; Alta" in ficha and "<Ponte>" not in ficha
    assert "Estação de usina" in ficha
    # Sem a leitura de 24 h antes: a etiqueta cinza-clara leva a letra escura, e a variação, o traço
    assert "color:#1a1a1a\">Sem a leitura de 24 h antes" in ficha
    assert "<b>—</b>" in ficha and "<b>901 cm</b>" in ficha


def test_hora_a_hora_a_media_vai_para_a_hora_cheia_do_fim_e_por_dia_a_do_dia():
    dados = pd.concat([leituras("Miranda", "2026-12-01 13:15", [100.0, 102.0, 104.0, 106.0, 108.0]),
                       leituras("Coxim", "2026-12-01 13:15", [50.0] * 5)])

    hora = rios.serie(dados, ["Miranda"], rios.COTA, variaveis.HORA)
    assert list(hora.columns) == ["dt_local", "Estação", "Série", "valor"]
    assert [f"{marca:%H:%M}" for marca in hora["dt_local"]] == ["14:00", "15:00"]
    assert list(hora["valor"]) == [103.0, 108.0] and set(hora["Série"]) == {"Cota (cm)"}

    dia = rios.serie(dados, ["Miranda", "Coxim"], rios.COTA, variaveis.DIA)
    assert sorted(zip(dia["Estação"], dia["valor"])) == [("Coxim", 50.0), ("Miranda", 104.0)]


def test_a_serie_sem_a_medida_vem_vazia():
    dados = leituras("Miranda", "2026-12-01 13:15", [100.0])
    assert rios.serie(dados, ["Miranda"], rios.VAZAO, variaveis.HORA).empty


def test_as_leituras_de_cada_estacao_se_juntam_com_o_nome():
    estacao = pd.Series({"Estação": "Miranda"})
    dados = leituras("x", "2026-12-01 13:15", [100.0]).drop(columns=["Estação"])

    juntas = rios.juntar([(estacao, dados)])
    assert list(juntas.columns) == rios.COLUNAS_DAS_LEITURAS and list(juntas["Estação"]) == ["Miranda"]
    assert rios.juntar([]).empty and list(rios.juntar([]).columns) == rios.COLUNAS_DAS_LEITURAS


@pytest.mark.parametrize("nome, da_usina", [("Sonora (PCH Santa Gabriela Montante 2)", True),
                                            ("UHE São Simão Barramento", True),
                                            ("Chapadão do Sul (CGH Chapadão Montante)", True),
                                            ("Miranda", False), ("Corumbá (Porto da Manga)", False),
                                            ("Uchoa (Fazenda Pchama)", False)])
def test_a_estacao_da_usina_se_reconhece_pelo_nome(nome, da_usina):
    assert rios.de_usina(nome) == da_usina
