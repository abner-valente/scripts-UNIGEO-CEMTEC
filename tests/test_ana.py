"""Acesso ao HidroWebService da ANA, com as respostas HTTP simuladas."""
from datetime import date, datetime

import pandas as pd
import pytest
import requests

from modulos import ana, config

IDENT, SENHA = "12345678900", "senha-secreta"
TOKEN, OUTRO = "cabecalho.carga.assinatura", "e2c015aa60e3a458b312bdf3b049061c"
LOGIN = {"status": "OK", "code": 200, "message": "Sucesso",
         "items": {"sucesso": True, "token": OUTRO, "validade": "Tue Dec 01 15:55:07 GMT-03:00 2026",
                   "tokenautenticacao": TOKEN, "respostaautenticacao": "Sucesso"}}


def leitura(codigo="66825000", hora="2026-11-24 15:00:00.0", chuva="0.00", cota="395.00", vazao="815.15",
            situacao="0"):
    return {"codigoestacao": codigo, "Data_Hora_Medicao": hora, "Data_Atualizacao": "2026-11-25 12:23:16.93",
            "Chuva_Adotada": chuva, "Chuva_Adotada_Status": None if chuva is None else situacao,
            "Cota_Adotada": cota, "Cota_Adotada_Status": None if cota is None else situacao,
            "Vazao_Adotada": vazao, "Vazao_Adotada_Status": None if vazao is None else situacao}


def ok(itens, mensagem="Sucesso"):
    return RespostaFalsa({"status": "OK", "code": 200, "message": mensagem, "items": itens})


# Como a ANA manda o inventário (conferido em 01/12/2026), com só os campos que o cliente lê
def estacao(codigo, nome, tipo="Fluviometrica", telemetrica="1", rio="RIO PARAGUAI", lat="-19.0019", lon="-57.5953"):
    return {"codigoestacao": codigo, "Estacao_Nome": nome, "Tipo_Estacao": tipo, "UF_Estacao": "MS",
            "Municipio_Nome": "LADÁRIO", "Rio_Nome": rio, "Bacia_Nome": "RIO PARANÁ",
            "Sub_Bacia_Nome": "RIOS PARAGUAI,SÃO LOURENÇO E .", "Latitude": lat, "Longitude": lon, "Altitude": None,
            "Area_Drenagem": "478000.0" if tipo == "Fluviometrica" else None,
            "Operadora_Sigla": "SGB-CPRM", "Responsavel_Sigla": "ANA", "Operando": "1",
            "Tipo_Estacao_Telemetrica": telemetrica, "Data_Periodo_Telemetrica_Inicio": "1996-04-01 00:00:00.0",
            "Data_Ultima_Atualizacao": "2026-04-07 00:00:00.0"}


class RespostaFalsa:
    def __init__(self, conteudo=None, status_code=200, texto=""):
        self.conteudo, self.status_code, self.text = conteudo, status_code, texto

    def json(self):
        if self.conteudo is None:
            raise ValueError("não é JSON")
        return self.conteudo


class ANA:
    # Uma ANA falsa: o login devolve os tokens, e cada consulta, a próxima resposta da fila
    def __init__(self, monkeypatch, *respostas, logins=None):
        self.respostas, self.fila_de_logins = list(respostas), list(logins or [])
        self.logins, self.consultas = [], []
        monkeypatch.setattr(requests.Session, "get", self.get)

    def get(self, url, timeout, headers, params=None):
        if url.endswith("/OAUth/v1"):
            self.logins.append(headers)
            resposta = self.fila_de_logins.pop(0) if self.fila_de_logins else RespostaFalsa(LOGIN)
        else:
            self.consultas.append((url, params, headers))
            resposta = self.respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


@pytest.fixture(autouse=True)
def esperas(monkeypatch):
    monkeypatch.setattr(config, "ANA_IDENTIFICADOR", IDENT)
    monkeypatch.setattr(config, "ANA_SENHA", SENHA)
    monkeypatch.setattr(config, "INTERVALO_ANA", 0.0)
    monkeypatch.setattr(ana, "_ESTADO", {"sessao": None, "token": "", "outro_token": "", "obtido_em": 0.0,
                                         "ultima_consulta": float("-inf")})
    esperas = []
    monkeypatch.setattr(ana.time, "sleep", esperas.append)
    return esperas


def test_as_leituras_vao_com_o_token_no_authorization_e_os_parametros_com_os_nomes_da_ana(monkeypatch):
    servico = ANA(monkeypatch, ok([leitura()]))

    tabela = ana.leituras(["66825000", "67100000"], date(2026, 12, 1), dias=7)

    url, parametros, cabecalho = servico.consultas[0]
    assert url == f"{config.URL_ANA}/HidroinfoanaSerieTelemetricaAdotada/v2"
    assert cabecalho == {"Authorization": f"Bearer {TOKEN}"}
    assert parametros == {"Codigos_Estacoes": "66825000,67100000", "Tipo Filtro Data": "DATA_LEITURA",
                          "Data de Busca (yyyy-MM-dd)": "2026-12-01", "Range Intervalo de busca": "DIAS_7"}
    assert servico.logins == [{"Identificador": IDENT, "Senha": SENHA}]
    assert list(tabela.columns) == ana.COLUNAS_DAS_LEITURAS


def test_a_hora_de_brasilia_vira_utc():
    tabela = ana.ler_leituras([leitura(hora="2026-11-24 15:00:00.0")])

    assert tabela.loc[0, "leitura_utc"] == pd.Timestamp("2026-11-24 18:00", tz="UTC")


def test_no_horario_de_verao_a_diferenca_e_de_duas_horas_e_a_hora_repetida_fica_a_padrao():
    # Em 16/10/2016 o relógio pulou da meia-noite para a 01:00; em 19/02/2017 voltou da meia-noite
    # para as 23:00 do dia 18, e a ANA manda a hora repetida uma vez só
    tabela = ana.ler_leituras([leitura(hora="2016-10-16 01:00:00.0"), leitura(hora="2017-02-18 23:30:00.0"),
                               leitura(hora="2017-02-18 22:30:00.0")])

    assert tabela["leitura_utc"].tolist() == [pd.Timestamp("2016-10-16 03:00", tz="UTC"),
                                              pd.Timestamp("2017-02-19 00:30", tz="UTC"),
                                              pd.Timestamp("2017-02-19 02:30", tz="UTC")]


def test_as_medidas_viram_numero_arredondado_e_a_que_a_estacao_nao_mede_fica_vazia():
    tabela = ana.ler_leituras([leitura(chuva="13.999999999999998", cota="95.00", vazao=None, situacao="1")])

    assert tabela.loc[0, ["chuva", "cota"]].tolist() == [14.0, 95.0]
    assert pd.isna(tabela.loc[0, "vazao"])
    assert tabela.loc[0, ["chuva_situacao", "cota_situacao"]].tolist() == [1, 1]
    assert pd.isna(tabela.loc[0, "vazao_situacao"])


def test_a_leitura_repetida_fica_uma_so_e_a_tabela_sai_em_ordem():
    tabela = ana.ler_leituras([leitura("67100000", "2026-11-24 15:15:00.0"), leitura("66825000"),
                               leitura("66825000", chuva="0.20")])

    assert tabela["codigo"].tolist() == [66825000, 67100000]
    assert tabela.loc[0, "chuva"] == 0.2


def test_a_situacao_da_medida_que_nao_veio_fica_vazia():
    item = leitura(vazao=None)
    item["Vazao_Adotada_Status"] = "0"   # como a ANA manda

    tabela = ana.ler_leituras([item])

    assert pd.isna(tabela.loc[0, "vazao_situacao"]) and tabela.loc[0, "cota_situacao"] == 0


def test_a_leitura_sem_medida_nenhuma_fica_de_fora():
    tabela = ana.ler_leituras([leitura(hora="2026-11-24 15:00:00.0"),
                               leitura(hora="2026-11-24 15:15:00.0", chuva=None, cota=None, vazao=None)])

    assert tabela["leitura_utc"].dt.strftime("%H:%M").tolist() == ["18:00"]


def test_a_consulta_sem_registro_volta_vazia(monkeypatch):
    ANA(monkeypatch, ok([], "Não houve retorno de registros. Verifique!"))

    tabela = ana.leituras(["66870000"], date(1980, 1, 31))

    assert tabela.empty and list(tabela.columns) == ana.COLUNAS_DAS_LEITURAS


def test_as_atualizadas_pedem_pela_data_da_atualizacao_no_dia_de_brasilia(monkeypatch):
    servico = ANA(monkeypatch, ok([leitura()]))

    # 23:30 de 01/12 em Campo Grande já é 00:30 de 02/12 em Brasília
    ana.atualizadas(["66825000"], 2, agora=datetime(2026, 12, 1, 23, 30, tzinfo=config.recorte_de("MS").fuso))

    _, parametros, _ = servico.consultas[0]
    assert parametros["Tipo Filtro Data"] == "DATA_ULTIMA_ATUALIZACAO"
    assert parametros["Range Intervalo de busca"] == "HORA_2"
    assert parametros["Data de Busca (yyyy-MM-dd)"] == "2026-12-02"


@pytest.mark.parametrize("pedido", [lambda: ana.leituras([], date(2026, 12, 1)),
                                    lambda: ana.leituras([str(c) for c in range(11)], date(2026, 12, 1)),
                                    lambda: ana.leituras(["66825000"], date(2026, 12, 1), dias=10),
                                    lambda: ana.atualizadas(["66825000"], 25)])
def test_o_pedido_que_a_ana_recusaria_nem_sai(monkeypatch, pedido):
    servico = ANA(monkeypatch)

    with pytest.raises(ValueError):
        pedido()
    assert servico.consultas == [] and servico.logins == []


def test_o_token_vale_para_as_consultas_seguintes_e_e_renovado_antes_das_duas_horas(monkeypatch):
    relogio = {"agora": 0.0}
    monkeypatch.setattr(ana.time, "monotonic", lambda: relogio["agora"])
    servico = ANA(monkeypatch, ok([]), ok([]), ok([]))

    ana.leituras(["66825000"], date(2026, 12, 1))
    ana.leituras(["66825000"], date(2026, 11, 1))
    assert len(servico.logins) == 1
    relogio["agora"] = config.VALIDADE_TOKEN_ANA + 1
    ana.leituras(["66825000"], date(2026, 10, 1))
    assert len(servico.logins) == 2


def test_o_token_recusado_e_renovado_uma_vez(monkeypatch):
    servico = ANA(monkeypatch, RespostaFalsa(status_code=401, texto="Unauthorized"), ok([leitura()]))

    assert len(ana.leituras(["66825000"], date(2026, 12, 1))) == 1
    assert len(servico.logins) == 2


def test_recusado_de_novo_depois_do_login_novo_vira_erro(monkeypatch):
    ANA(monkeypatch, RespostaFalsa(status_code=401, texto="Unauthorized"),
        RespostaFalsa(status_code=401, texto="Unauthorized"))

    with pytest.raises(ana.ErroANA, match="HTTP 401"):
        ana.leituras(["66825000"], date(2026, 12, 1))


def test_o_erro_do_pedido_traz_a_mensagem_da_ana_sem_tentar_de_novo(monkeypatch, esperas):
    servico = ANA(monkeypatch, RespostaFalsa({"status": "NOT_ACCEPTABLE", "code": 406, "items": None,
                                              "message": "Permitido até no Máximo 10 Estações por Requisição. Verifique!"},
                                             status_code=406))

    with pytest.raises(ana.ErroANA, match="Máximo 10 Estações"):
        ana.leituras(["66825000"], date(2026, 12, 1))
    assert len(servico.consultas) == 1 and esperas == []


def test_a_falha_passageira_e_repetida_com_a_espera_dobrando(monkeypatch, esperas):
    # Como em 01/12/2026: um 504 depois de 30 s, a página de erro do gateway, um 503 e a resposta
    servico = ANA(monkeypatch, RespostaFalsa(status_code=504, texto="<html>Gateway Timeout</html>"),
                  RespostaFalsa(status_code=200, texto="<html>manutenção</html>"),
                  requests.ConnectionError("conexão recusada"), ok([leitura()]))

    assert len(ana.leituras(["66825000"], date(2026, 12, 1))) == 1
    assert len(servico.consultas) == 4
    assert esperas == [15, 30, 60]


def test_a_falha_que_nao_passa_vira_erro_depois_das_tentativas(monkeypatch, esperas):
    ANA(monkeypatch, *[RespostaFalsa(status_code=503, texto="Service Unavailable")] * config.TENTATIVAS_ANA)

    with pytest.raises(ana.ErroANA, match=f"HTTP 503 \\(depois de {config.TENTATIVAS_ANA} tentativas\\)"):
        ana.leituras(["66825000"], date(2026, 12, 1))
    assert len(esperas) == config.TENTATIVAS_ANA - 1


def test_o_login_fora_do_ar_tambem_e_repetido(monkeypatch, esperas):
    servico = ANA(monkeypatch, ok([]), logins=[RespostaFalsa(status_code=504, texto="<html>Gateway</html>")])

    ana.leituras(["66825000"], date(2026, 12, 1))

    assert len(servico.logins) == 2 and esperas == [15]


def test_o_login_recusado_vira_erro_sem_mostrar_a_conta(monkeypatch):
    ANA(monkeypatch, logins=[RespostaFalsa({"status": "UNAUTHORIZED", "code": 401, "items": None,
                                            "message": f"usuario {IDENT} com a senha {SENHA} invalido"},
                                           status_code=401)])

    with pytest.raises(ana.ErroANA) as erro:
        ana.leituras(["66825000"], date(2026, 12, 1))
    assert "HTTP 401" in str(erro.value) and IDENT not in str(erro.value) and SENHA not in str(erro.value)


def test_sem_a_conta_no_env_nem_tenta_o_login(monkeypatch):
    monkeypatch.setattr(config, "ANA_SENHA", "")
    servico = ANA(monkeypatch)

    with pytest.raises(ana.ErroANA, match="ANA_IDENTIFICADOR e ANA_SENHA"):
        ana.leituras(["66825000"], date(2026, 12, 1))
    assert servico.logins == []


def test_os_tokens_nao_aparecem_na_mensagem_de_erro(monkeypatch):
    ANA(monkeypatch, RespostaFalsa({"status": "BAD_REQUEST", "code": 400, "items": None,
                                    "message": f"token {TOKEN} ou {OUTRO} recusado"}, status_code=400))

    with pytest.raises(ana.ErroANA) as erro:
        ana.leituras(["66825000"], date(2026, 12, 1))
    assert TOKEN not in str(erro.value) and OUTRO not in str(erro.value)


def test_o_cadastro_fica_com_as_telemetricas_e_as_colunas_do_projeto(monkeypatch):
    servico = ANA(monkeypatch, ok([estacao("66825000", "LADÁRIO (BASE NAVAL)"),
                                   estacao("1957000", "CORUMBÁ", tipo="Pluviometrica", rio="N/A"),
                                   estacao("66800000", "CONVENCIONAL", telemetrica="0"),
                                   estacao("66810000", "SEM POSIÇÃO", lat=None)]))

    tabela = ana.cadastro("MS")

    _, parametros, _ = servico.consultas[0]
    assert parametros == {"Unidade Federativa": "MS"}
    assert list(tabela.columns) == ana.COLUNAS_DO_CADASTRO
    assert tabela["codigo"].tolist() == [66825000, 1957000]
    assert tabela.loc[0, ["latitude", "longitude"]].tolist() == [-19.0019, -57.5953]
    assert tabela.loc[0, "area_drenagem"] == 478000.0 and pd.isna(tabela.loc[1, "area_drenagem"])
    assert tabela.loc[0, "atualizada_na_ana"] == pd.Timestamp("2026-04-07")
    assert tabela.loc[0, "rio"] == "RIO PARAGUAI" and pd.isna(tabela.loc[1, "rio"])
    assert tabela.loc[0, "telemetrica_desde"] == pd.Timestamp("1996-04-01")
    assert bool(tabela.loc[0, "operando"])


def test_a_estacao_pelo_codigo_vem_mesmo_sem_ser_telemetrica(monkeypatch):
    servico = ANA(monkeypatch, ok([estacao("66825001", "LADÁRIO (RÉGUA)", telemetrica="0")]), ok([]))

    tabela = ana.estacao(66825001)

    _, parametros, _ = servico.consultas[0]
    assert parametros == {"Código da Estação": 66825001}
    assert tabela["codigo"].tolist() == [66825001] and list(tabela.columns) == ana.COLUNAS_DO_CADASTRO
    assert ana.estacao(99999999).empty
