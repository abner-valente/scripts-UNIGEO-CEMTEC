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
    assert linha["Cota (cm)"] == 325.0 and linha["Variação (cm)"] == 24.0
    assert linha["Vazão (m³/s)"] == 450.0 and linha["Tendência"] == rios.SUBINDO
    assert (linha["Rio"], linha["Município"], linha["UF"], linha["CD_ESTACAO"]) == ("Rio Miranda", "Miranda", "MS",
                                                                                    "66945000")


def test_sem_leitura_a_ate_2_h_das_24_h_antes_nao_ha_variacao():
    # Só as últimas 21 h: a mais antiga fica a 3 h do instante de 24 h antes
    dados = leituras("Miranda", "2026-12-01 15:00", [300.0] * 22, passo="h")
    linha = rios.situacao(dados, cadastro(MIRANDA), FIM).iloc[0]

    assert pd.isna(linha["Variação (cm)"]) and linha["Tendência"] == rios.SEM_VARIACAO


def test_a_leitura_perdida_e_trocada_pela_mais_perto_das_24_h_antes():
    dados = leituras("Miranda", "2026-12-01 13:30", [280.0] + [290.0] * 22, passo="h")
    linha = rios.situacao(dados, cadastro(MIRANDA), FIM).iloc[0]

    assert linha["Variação (cm)"] == 10.0   # contra a das 13:30, a 2 h das 24 h antes da última (11:30)


# =====================================================
# AS JANELAS
# =====================================================
def oito_dias() -> pd.DataFrame:
    # De hora em hora, subindo 1 cm por hora, nos 8 dias até o fim
    return leituras("Miranda", "2026-11-24 12:00", [300.0 + hora for hora in range(8 * 24 + 1)], passo="h")


@pytest.mark.parametrize("janela, variacao", [("1 h", 1.0), ("6 h", 6.0), ("12 h", 12.0), ("24 h", 24.0),
                                              ("48 h", 48.0), ("72 h", 72.0), ("7 dias", 168.0)])
def test_a_variacao_e_contra_a_leitura_do_comeco_da_janela(janela, variacao):
    linha = rios.situacao(oito_dias(), cadastro(MIRANDA), FIM, rios.JANELAS[janela]).iloc[0]
    # Até 2 cm é estável, em qualquer janela: na de 1 h, o rio subiu 1 cm
    assert linha["Variação (cm)"] == variacao
    assert linha["Tendência"] == (rios.ESTAVEL if variacao <= rios.ESTAVEL_CM else rios.SUBINDO)


def test_a_folga_e_de_2_h_e_nas_janelas_curtas_um_quarto_delas():
    assert [rios.folga(rios.JANELAS[nome]) for nome in ("1 h", "6 h", "12 h", "7 dias")] == [
        pd.Timedelta(minutes=15), pd.Timedelta(minutes=90), pd.Timedelta(hours=2), pd.Timedelta(hours=2)]


def test_na_janela_de_1_h_a_leitura_a_mais_de_15_min_do_comeco_dela_nao_conta():
    hora = rios.JANELAS["1 h"]
    # A das 10:40 fica a 20 min das 11:00, e a das 11:50, a 50 min: sem a variação
    dados = pd.concat([leituras("Miranda", "2026-12-02 10:40", [300.0]),
                       leituras("Miranda", "2026-12-02 11:50", [305.0, 310.0], passo="10min")])
    linha = rios.situacao(dados, cadastro(MIRANDA), FIM, hora).iloc[0]
    assert pd.isna(linha["Variação (cm)"]) and linha["Tendência"] == rios.SEM_VARIACAO
    # A das 10:50, a 10 min, conta
    dados = pd.concat([leituras("Miranda", "2026-12-02 10:50", [300.0]), leituras("Miranda", "2026-12-02 12:00", [310.0])])
    assert rios.situacao(dados, cadastro(MIRANDA), FIM, hora).iloc[0]["Variação (cm)"] == 10.0


def test_na_janela_de_7_dias_a_situacao_recebe_os_7_dias_com_a_folga():
    semana = rios.JANELAS["7 dias"]
    recortadas = rios.recortadas(oito_dias(), FIM, semana)

    assert recortadas["dt_local"].min() == FIM - rios.para_tras(semana) + pd.Timedelta(hours=1)
    assert rios.para_tras(semana) == pd.Timedelta(days=7, hours=8)
    assert rios.situacao(recortadas, cadastro(MIRANDA), FIM, semana).iloc[0]["Variação (cm)"] == 168.0


def test_os_nomes_na_tela_dizem_a_janela():
    seis, semana = rios.JANELAS["6 h"], rios.JANELAS["7 dias"]
    assert rios.nome_da_tendencia(rios.SEM_VARIACAO, seis) == "Sem a leitura de 6 h antes"
    assert rios.nome_da_tendencia(rios.SEM_VARIACAO) == rios.SEM_VARIACAO
    assert rios.nome_da_tendencia(rios.SUBINDO, seis) == rios.SUBINDO
    assert rios.coluna_da_variacao(semana) == "Variação 7 dias (cm)" and rios.coluna_do_quadro(seis) == "Em 6 h"
    assert (rios.na_janela(seis), rios.na_janela(semana)) == ("nas 6 h", "nos 7 dias")


def test_as_leituras_vem_desde_os_tres_dias_do_quadro_ou_desde_o_comeco_da_janela_maior():
    assert rios.inicio_das_leituras(FIM, rios.JANELAS["6 h"]) == rios.inicio_do_quadro(FIM)
    assert rios.inicio_das_leituras(FIM, rios.JANELAS["7 dias"]) == FIM - rios.para_tras(rios.JANELAS["7 dias"])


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
    assert linha["Cota (cm)"] == 342.0 and linha["Variação (cm)"] == 24.0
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

    pontos = rios.pontos(tabela, "Variação")
    assert list(pontos.columns) == interativo.COLUNAS_DOS_PONTOS
    assert pontos.at[0, "cor"] == [*rios.CORES[rios.SUBINDO], 235]
    assert pontos.at[0, "rotulo"] == "+12"
    assert pontos.at[0, "detalhe"] == ("Rio Miranda · Miranda/MS\nSubindo\nCota: 312 cm (+12 cm em 24 h)\n"
                                       "Vazão: 450,4 m³/s\nÚltima leitura: 02/12 12:00")
    assert rios.pontos(tabela, "Cota").at[0, "rotulo"] == "312"
    assert rios.pontos(tabela, "Vazão").at[0, "rotulo"] == "450,4"


def test_o_balao_diz_a_janela_da_variacao():
    seis = rios.JANELAS["6 h"]
    tabela = rios.situacao(oito_dias(), cadastro(MIRANDA), FIM, seis)
    assert "Cota: 492 cm (+6 cm em 6 h)" in rios.pontos(tabela, "Variação", seis).at[0, "detalhe"]
    sem = rios.situacao(leituras("Miranda", "2026-12-02 11:00", [300.0]), cadastro(MIRANDA), FIM, seis)
    assert "\nSem a leitura de 6 h antes\n" in rios.pontos(sem, "Cota", seis).at[0, "detalhe"]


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


# =====================================================
# AS COTAS DE REFERÊNCIA
# =====================================================
def referencias(*linhas) -> pd.DataFrame:
    return pd.DataFrame([{"CD_ESTACAO": codigo, "NOME": nome, "RIO": rio, "ORDEM": ordem, "ESTIAGEM": estiagem,
                          "ALERTA": alerta, "EMERGENCIA": emergencia}
                         for codigo, nome, rio, ordem, estiagem, alerta, emergencia in linhas],
                        columns=["CD_ESTACAO", "NOME", "RIO", "ORDEM", "ESTIAGEM", "ALERTA", "EMERGENCIA"])


NAN = float("nan")
MIRANDA_NA_PLANILHA = ("66945000", "Miranda na planilha", "Rio Aquidauana/Miranda", 1, 123.0, 600.0, 700.0)
COXIM_NA_PLANILHA = ("66870000", None, None, 2, 350.0, 400.0, 500.0)


@pytest.mark.parametrize("cota, esperada", [(700.0, rios.EMERGENCIA), (699.9, rios.ALERTA), (600.0, rios.ALERTA),
                                            (124.0, rios.NORMAL), (123.0, rios.ESTIAGEM), (NAN, rios.SEM_LEITURA)])
def test_a_situacao_e_a_da_marca_que_a_cota_alcancou(cota, esperada):
    assert rios.situacao_da_cota(cota, 123.0, 600.0, 700.0) == esperada


def test_a_marca_que_falta_nao_conta():
    assert rios.situacao_da_cota(900.0, NAN, 600.0, NAN) == rios.ALERTA
    assert rios.situacao_da_cota(10.0, NAN, 600.0, NAN) == rios.NORMAL


def test_a_estacao_com_marca_ganha_a_situacao_e_a_sem_leitura_recente_fica_sem_leitura():
    dados = pd.concat([leituras("Miranda", "2026-12-02 11:00", [705.0, 710.0], passo="h"),
                       leituras("Coxim", "2026-12-02 01:00", [420.0])])
    bonito = ("66900000", "Bonito", "Rio Miranda", "Bonito", "MS")
    dados = pd.concat([dados, leituras("Bonito", "2026-12-02 11:00", [100.0])])
    tabela = rios.com_referencia(rios.situacao(dados, cadastro(MIRANDA, COXIM, bonito), FIM),
                                 referencias(MIRANDA_NA_PLANILHA, COXIM_NA_PLANILHA))

    situacao = dict(zip(tabela["Estação"], tabela["Situação"]))
    assert situacao == {"Bonito": "", "Coxim": rios.SEM_LEITURA, "Miranda": rios.EMERGENCIA}
    assert list(tabela.columns) == rios.COLUNAS_COM_REFERENCIA
    miranda = tabela.set_index("Estação").loc["Miranda"]
    assert (miranda["Estiagem (cm)"], miranda["Alerta (cm)"], miranda["Emergência (cm)"]) == (123.0, 600.0, 700.0)
    assert rios.contagem_das_situacoes(tabela) == {rios.EMERGENCIA: 1, rios.ALERTA: 0, rios.ESTIAGEM: 0,
                                                   rios.NORMAL: 0, rios.SEM_LEITURA: 1}


def test_a_linha_sem_marca_nenhuma_nao_da_situacao():
    dados = leituras("Miranda", "2026-12-02 11:00", [705.0])
    tabela = rios.com_referencia(rios.situacao(dados, cadastro(MIRANDA), FIM),
                                 referencias(("66945000", None, None, None, NAN, NAN, NAN)))
    assert tabela["Situação"].tolist() == [""]


@pytest.mark.parametrize("cota, situacao, esperado", [
    (737.0, rios.EMERGENCIA, "37 cm acima da cota de emergência"),
    (700.0, rios.EMERGENCIA, "na cota de emergência"),
    (640.0, rios.ALERTA, "40 cm acima da cota de alerta; faltam 60 cm para a de emergência"),
    (100.0, rios.ESTIAGEM, "23 cm abaixo da cota de estiagem"),
    (339.0, rios.NORMAL, "faltam 261 cm para a cota de alerta"),
    (NAN, rios.SEM_LEITURA, ""),
])
def test_o_balao_e_a_faixa_dizem_quanto_a_cota_passou_e_quanto_falta(cota, situacao, esperado):
    assert rios.distancia(cota, situacao, 123.0, 600.0, 700.0) == esperado


def test_as_marcas_vem_escritas_sem_a_que_falta():
    assert rios.texto_das_marcas(123.0, 600.0, 700.0) == "Estiagem 123 · Alerta 600 · Emergência 700 cm"
    assert rios.texto_das_marcas(NAN, 600.0, NAN) == "Alerta 600 cm"


def test_o_simbolo_e_o_da_situacao_com_o_balao_na_cor_dela():
    dados = pd.concat([leituras("Miranda", "2026-12-01 12:00", [700.0] * 24 + [737.0], passo="h"),
                       leituras("Coxim", "2026-12-02 11:00", [420.0])])
    tabela = rios.com_referencia(rios.situacao(dados, cadastro(MIRANDA, COXIM), FIM),
                                 referencias(MIRANDA_NA_PLANILHA, COXIM_NA_PLANILHA))
    feitos = rios.simbolos(tabela, "Cota").set_index("Estação")

    assert list(feitos.reset_index().columns) == rios.COLUNAS_DOS_SIMBOLOS
    miranda, coxim = feitos.loc["Miranda"], feitos.loc["Coxim"]
    assert miranda["icone"]["url"] == rios.icone_do_simbolo(rios.EMERGENCIA) != coxim["icone"]["url"]
    assert (miranda["tamanho"], miranda["borda"], miranda["rotulo"]) == (34, "#d32f2f", "737")
    assert miranda["titulo"] == "Miranda"
    assert miranda["detalhe"].startswith("Emergência: 37 cm acima da cota de emergência\n"
                                         "Estiagem 123 · Alerta 600 · Emergência 700 cm\nRio Miranda")
    assert coxim["detalhe"].startswith("Alerta: 20 cm acima da cota de alerta; faltam 80 cm")


def test_sem_estacao_com_marca_nao_ha_simbolos():
    dados = leituras("Miranda", "2026-12-02 11:00", [705.0])
    tabela = rios.com_referencia(rios.situacao(dados, cadastro(MIRANDA), FIM), referencias())
    vazios = rios.simbolos(tabela, "Cota")
    assert vazios.empty and list(vazios.columns) == rios.COLUNAS_DOS_SIMBOLOS


@pytest.mark.parametrize("situacao", rios.SITUACOES)
def test_cada_situacao_tem_o_seu_simbolo(situacao):
    svg = rios.svg_do_simbolo(situacao)
    assert svg.startswith("<svg") and rios.CORES_DA_SITUACAO[situacao] in svg
    assert len({rios.svg_do_simbolo(nome) for nome in rios.SITUACOES}) == len(rios.SITUACOES)


def test_a_faixa_tem_uma_caixa_por_situacao_com_os_nomes_da_planilha_e_a_estacao_que_nao_mandou_nada():
    dados = leituras("Miranda", "2026-12-02 11:00", [737.0])
    sem = ("66810000", "São Francisco", "Rio Paraguai", 3, 346.0, 750.0, 830.0)
    tabela = rios.com_referencia(rios.situacao(dados, cadastro(MIRANDA, COXIM), FIM),
                                 referencias(MIRANDA_NA_PLANILHA, COXIM_NA_PLANILHA, sem))
    texto = rios.faixa(tabela, referencias(MIRANDA_NA_PLANILHA, COXIM_NA_PLANILHA, sem), cadastro(MIRANDA, COXIM))

    assert texto.count("border-left:6px") == len(rios.SITUACOES)
    assert "<b>Miranda na planilha</b> 737 cm" in texto and "(37 cm acima da cota de emergência)" in texto
    # Coxim não tem leitura no trecho, e São Francisco nem está no cadastro: as duas sem leitura
    assert "<b>Coxim</b>" in texto and "<b>São Francisco</b>" in texto


def test_o_quadro_tem_a_maxima_dos_tres_dias_antes_de_hoje_e_as_24_h_ate_a_ultima_leitura():
    # De hora em hora, de 29/11 às 00:00 até o fim (02/12 às 12:00), subindo 1 cm por hora a partir de 600
    horas = len(pd.date_range(pd.Timestamp("2026-11-29 00:00", tz=FUSO), FIM, freq="h"))
    dados = leituras("Miranda", "2026-11-29 00:00", [600.0 + numero for numero in range(horas)], passo="h")
    # Coxim: a das 23:45 de 30/11 é de 30/11, e a das 00:00 de 01/12, de 01/12. A última é das 09:00 de
    # 02/12, e as 24 h vão das 09:00 de 01/12 até ela: a das 10:00 de 01/12 entra, embora seja de antes
    # das 12:00 de 01/12 (24 h antes do fim)
    coxim = pd.concat([leituras("Coxim", "2026-11-30 23:45", [410.0, 450.0]),
                       leituras("Coxim", "2026-12-01 10:00", [430.0]), leituras("Coxim", "2026-12-02 09:00", [460.0])])
    dados = pd.concat([dados, coxim])
    tabela = rios.com_referencia(rios.situacao(dados, cadastro(MIRANDA, COXIM), FIM),
                                 referencias(MIRANDA_NA_PLANILHA, COXIM_NA_PLANILHA))
    feito = rios.quadro(dados, tabela, referencias(MIRANDA_NA_PLANILHA, COXIM_NA_PLANILHA),
                        cadastro(MIRANDA, COXIM), FIM)

    assert feito.columns.tolist() == ["Rio", "Estação", "Estiagem", "Alerta", "Emergência", "29/11", "30/11", "01/12",
                                      "Última", "Em 24 h", "Média", "Máx.", "Mín.", "Situação"]
    miranda = feito.iloc[0]
    assert (miranda["Rio"], miranda["Estação"]) == ("Rio Aquidauana/Miranda", "Miranda na planilha")
    assert (miranda["29/11"], miranda["30/11"], miranda["01/12"], miranda["Última"]) == (623.0, 647.0, 671.0, 684.0)
    # A mínima das 24 h é a cota com que o "Em 24 h" comparou: 684 − 24
    assert (miranda["Em 24 h"], miranda["Máx."], miranda["Mín."], miranda["Média"]) == ("↑ +24", 684.0, 660.0, 672.0)
    assert miranda["Situação"] == rios.ALERTA
    # Sem nome nem rio na planilha, os do cadastro
    coxim = feito.iloc[1]
    assert (coxim["Rio"], coxim["Estação"], coxim["30/11"], coxim["01/12"]) == ("Rio Taquari", "Coxim", 410.0, 450.0)
    assert pd.isna(coxim["29/11"]) and coxim["Última"] == 460.0 and coxim["Em 24 h"] == "↑ +30"
    assert (coxim["Máx."], coxim["Mín."], coxim["Média"], coxim["Situação"]) == (460.0, 430.0, 445.0, rios.ALERTA)


def test_na_janela_de_7_dias_o_quadro_compara_e_resume_os_7_dias():
    semana = rios.JANELAS["7 dias"]
    dados = oito_dias()
    tabela = rios.com_referencia(rios.situacao(dados, cadastro(MIRANDA), FIM, semana), referencias(MIRANDA_NA_PLANILHA))
    feito = rios.quadro(dados, tabela, referencias(MIRANDA_NA_PLANILHA), cadastro(MIRANDA), FIM, semana)

    assert "Em 7 dias" in feito.columns and "Em 24 h" not in feito.columns
    miranda = feito.iloc[0]
    # Às 12:00 de 02/12, a última é 492; 7 dias antes, 324
    assert (miranda["Última"], miranda["Em 7 dias"]) == (492.0, "↑ +168")
    assert (miranda["Máx."], miranda["Mín."], miranda["Média"]) == (492.0, 324.0, 408.0)
    # Os três dias continuam os máximos de cada dia
    assert (miranda["29/11"], miranda["30/11"], miranda["01/12"]) == (431.0, 455.0, 479.0)


@pytest.mark.parametrize("ate, dias", [("2026-12-02 06:50", ["29/11", "30/11", "01/12"]),
                                       ("2026-12-02 00:00", ["29/11", "30/11", "01/12"]),
                                       ("2026-12-01 23:59", ["28/11", "29/11", "30/11"])])
def test_os_dias_do_quadro_sao_os_tres_antes_de_hoje(ate, dias):
    assert [f"{dia:%d/%m}" for dia in rios.dias_do_quadro(pd.Timestamp(ate, tz=FUSO))] == dias


def test_o_quadro_pede_as_leituras_desde_as_00_00_do_primeiro_dia():
    inicio = rios.inicio_do_quadro(pd.Timestamp("2026-12-02 06:50", tz=FUSO))
    assert inicio < pd.Timestamp("2026-11-29 00:00", tz=FUSO) < inicio + pd.Timedelta(minutes=15)


def test_a_estacao_da_planilha_sem_leitura_entra_no_quadro_com_tracos():
    tabela = rios.com_referencia(rios.situacao(leituras("Coxim", "2026-12-02 11:00", [420.0]), cadastro(COXIM), FIM),
                                 referencias(COXIM_NA_PLANILHA))
    feito = rios.quadro(leituras("Coxim", "2026-12-02 11:00", [420.0]).iloc[0:0], tabela.iloc[0:0],
                        referencias(MIRANDA_NA_PLANILHA), cadastro(MIRANDA), FIM)
    linha = feito.iloc[0]
    assert linha["Situação"] == rios.SEM_LEITURA and linha["Em 24 h"] == "—"
    assert feito[["29/11", "30/11", "01/12", "Última", "Média", "Máx.", "Mín."]].isna().all(axis=None)


def test_a_celula_do_quadro_tem_a_cor_da_marca_que_a_cota_alcancou():
    feito = pd.DataFrame([{"Rio": "R", "Estação": "E", "Estiagem": 123.0, "Alerta": 600.0, "Emergência": 700.0,
                           "30/11": 100.0, "01/12": 650.0, "02/12": 720.0, "Última": NAN, "Em 24 h": "—",
                           "Média": 700.0, "Máx.": 720.0, "Mín.": 650.0, "Situação": rios.EMERGENCIA}])
    estilos = rios.estilos_do_quadro(feito).iloc[0]

    assert "#8d5b3c" in estilos["30/11"] and "#ffc107" in estilos["01/12"] and "#d32f2f" in estilos["02/12"]
    assert "#d32f2f" in estilos["Situação"]
    assert estilos["Última"] == estilos["Média"] == estilos["Alerta"] == ""
