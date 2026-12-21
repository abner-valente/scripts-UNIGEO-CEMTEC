"""Os raios do GLM: as leituras dos flashes, a contagem por hora e célula e o coletor.

Os testes do banco rodam nas duas fontes (config.FONTE_GLM): a nossa glm_rt, do esquema, e as duas
tabelas do colega, imitadas no schema de teste só com as colunas que o projeto lê. São pulados sem o
banco (a fixture `conexao`, no conftest.py).
"""
from datetime import datetime, timedelta, timezone

import pandas as pd
import psycopg
import pytest

import coletar
from modulos import banco, coletor_raios, config

# O schema do banco de teste (o mesmo da fixture `conexao`), onde ficam também as tabelas imitadas
SCHEMA_DE_TESTE = coletar.SCHEMA_DE_TESTE

ESQUEMA_DO_GLM = """
CREATE TABLE IF NOT EXISTS controle_processamento_glm (
    id bigint PRIMARY KEY,
    data_hora_referencia timestamptz NOT NULL UNIQUE,
    status text NOT NULL,
    concluido_em timestamptz
);
CREATE TABLE IF NOT EXISTS relampagos_glm_rt (
    id_registro bigserial PRIMARY KEY,
    id_cena bigint NOT NULL,
    time_utc timestamptz,
    flash_lat double precision,
    flash_lon double precision,
    flash_quality_flag integer
);
CREATE INDEX IF NOT EXISTS relampagos_glm_rt_cena ON relampagos_glm_rt (id_cena);
"""
UTC = timezone.utc
# O começo da hora das 14:00 (a de 13:00 a 14:00 UTC)
TREZE = datetime(2026, 11, 18, 13, tzinfo=UTC)
CAMPO_GRANDE = (-54.57, -20.43)    # a célula (-546, -205)
DOURADOS = (-54.81, -22.22)        # a célula (-549, -223)
CUIABA = (-56.10, -15.60)          # fora da caixa (ao norte)
# Para o círculo de 2.000 km de Campo Grande
ASSUNCAO = (-57.63, -25.28)        # fora da caixa (ao sul), a ~620 km: a célula (-577, -253)
PORTO_ALEGRE = (-51.23, -30.03)    # a ~1.120 km: a célula (-513, -301)
LIMA = (-77.04, -12.05)            # fora até da caixa do círculo
NO_CANTO = (-68.0, -32.0)          # dentro da caixa do círculo de 1.500 km, mas a ~1.850 km


def hora(texto: str) -> pd.Timestamp:
    return pd.Timestamp(f"2026-11-18 {texto}", tz="UTC")


# O controle e os flashes de cada fonte
TABELAS = {"nossa": ("controle_glm_rt", "glm_rt"), "colega": ("controle_processamento_glm", "relampagos_glm_rt")}


class GLM:
    # Escreve arquivos de 20 s nas tabelas da fonte, como o script do colega ou o nosso coletor
    def __init__(self, conexao, fonte: str):
        self.conexao = conexao
        self.controle, self.tabela = TABELAS[fonte]
        self.proximo_id = 1

    def arquivo(self, referencia: datetime, flashes=(), status: str = banco.CONCLUIDO, id_: int | None = None) -> int:
        id_ = id_ if id_ is not None else self.proximo_id
        self.proximo_id = max(self.proximo_id, id_) + 1
        # Como se tivesse entrado logo depois de a NOAA publicar
        self.conexao.execute(f"INSERT INTO {self.controle} (id, data_hora_referencia, status, concluido_em) "
                             "VALUES (%s, %s, %s, %s)", (id_, referencia, status, referencia + timedelta(seconds=40)))
        self.flashes(id_, referencia, flashes)
        self.conexao.commit()
        return id_

    def flashes(self, id_: int, referencia: datetime, flashes) -> None:
        # Cada flash: (longitude, latitude) ou (longitude, latitude, segundos depois da referência)
        for flash in flashes:
            lon, lat, segundos = (*flash, 5.0) if len(flash) == 2 else flash
            self.conexao.execute(f"INSERT INTO {self.tabela} (id_cena, time_utc, flash_lat, flash_lon, "
                                 "flash_quality_flag) VALUES (%s, %s, %s, %s, 0)",
                                 (id_, referencia + timedelta(seconds=segundos), lat, lon))

    def concluir(self, id_: int, referencia: datetime, flashes=()) -> None:
        self.conexao.execute(f"UPDATE {self.controle} SET status = %s WHERE id = %s", (banco.CONCLUIDO, id_))
        self.flashes(id_, referencia, flashes)
        self.conexao.commit()


@pytest.fixture(params=["nossa", "colega"])
def glm(conexao, monkeypatch, request):
    monkeypatch.setattr(config, "GLM_SCHEMA", SCHEMA_DE_TESTE)
    monkeypatch.setattr(config, "FONTE_GLM", request.param)
    # Os testes são de 18/11/2026: sem isto, a limpeza dos 30 dias apagaria os flashes deles
    monkeypatch.setattr(config, "DIAS_DOS_FLASHES_GLM", 0)
    conexao.execute(ESQUEMA_DO_GLM)
    conexao.execute("TRUNCATE controle_processamento_glm, relampagos_glm_rt, controle_glm_rt, glm_rt, raios_glm_hora, "
                    "raios_glm_cobertura, raios_glm_coleta, raios_glm_pontos")
    conexao.commit()
    return GLM(conexao, request.param)


@pytest.fixture
def nossa(conexao, monkeypatch):
    # Só a nossa glm_rt, com a limpeza dos 30 dias
    monkeypatch.setattr(config, "FONTE_GLM", "nossa")
    monkeypatch.setattr(config, "DIAS_DOS_FLASHES_GLM", 30)
    conexao.execute("TRUNCATE controle_glm_rt, glm_rt, raios_glm_hora, raios_glm_cobertura, raios_glm_coleta, "
                    "raios_glm_pontos")
    conexao.commit()
    return GLM(conexao, "nossa")


def contagem(conexao) -> dict[tuple, int]:
    linhas = conexao.execute("SELECT hora_utc, lon_celula, lat_celula, flashes FROM raios_glm_hora").fetchall()
    conexao.rollback()
    return {(pd.Timestamp(h).tz_convert("UTC"), x, y): n for h, x, y, n in linhas}


def cobertura(conexao) -> dict[pd.Timestamp, tuple[int, int, int]]:
    tabela = banco.cobertura_dos_raios(conexao, TREZE - timedelta(days=1), TREZE + timedelta(days=1))
    return {linha.hora_utc: (linha.arquivos, linha.sem_arquivo, linha.flashes) for linha in tabela.itertuples()}


# =====================================================
# AS CONTAS, SEM BANCO
# =====================================================
def test_o_arquivo_vai_para_a_hora_que_termina_depois_dele():
    referencias = pd.Series([hora("13:00:00"), hora("13:59:40"), hora("14:00:00")])
    assert list(coletor_raios.hora_do_arquivo(referencias)) == [hora("14:00"), hora("14:00"), hora("15:00")]


def test_as_horas_seguidas_viram_trechos_de_ate_tantas_horas():
    horas = [hora("01:00"), hora("02:00"), hora("03:00"), hora("05:00"), hora("06:00"), hora("09:00")]
    assert coletor_raios.trechos(horas, maximo=2) == [
        (hora("00:00"), hora("02:00")), (hora("02:00"), hora("03:00")), (hora("04:00"), hora("06:00")),
        (hora("08:00"), hora("09:00"))]
    assert coletor_raios.trechos(horas[:3], maximo=12) == [(hora("00:00"), hora("03:00"))]
    assert coletor_raios.trechos([]) == []


def test_reconta_so_a_hora_cujos_arquivos_mudaram():
    atuais = pd.DataFrame({"hora_utc": [hora("01:00"), hora("02:00"), hora("03:00"), hora("04:00")],
                           "arquivos": [180, 179, 100, 0], "sem_arquivo": [0, 1, 0, 0]})
    guardadas = pd.DataFrame({"hora_utc": [hora("01:00"), hora("02:00"), hora("03:00")],
                              "arquivos": [180, 180, 100], "sem_arquivo": [0, 0, 0], "flashes": [5, 5, 5]})
    assert coletor_raios.a_recontar(atuais, guardadas) == [hora("02:00"), hora("04:00")]


def test_nunca_reconta_a_hora_com_menos_arquivos_do_que_a_contagem_tinha():
    # Os flashes da hora velha saíram da glm_rt: recontar zeraria a hora
    atuais = pd.DataFrame({"hora_utc": [hora("01:00"), hora("02:00"), hora("03:00")],
                           "arquivos": [0, 120, 180], "sem_arquivo": [0, 0, 0]})
    guardadas = pd.DataFrame({"hora_utc": [hora("01:00"), hora("02:00"), hora("03:00")],
                              "arquivos": [179, 179, 179], "sem_arquivo": [1, 1, 0], "flashes": [5, 5, 5]})
    assert coletor_raios.a_recontar(atuais, guardadas) == [hora("03:00")]


# =====================================================
# A CONTAGEM NO BANCO
# =====================================================
def test_conta_por_hora_e_celula_so_dentro_da_caixa(glm, conexao):
    glm.arquivo(TREZE, [CAMPO_GRANDE, CAMPO_GRANDE, DOURADOS, CUIABA])
    glm.arquivo(TREZE + timedelta(minutes=59, seconds=40), [CAMPO_GRANDE])
    glm.arquivo(TREZE + timedelta(hours=1), [DOURADOS])

    coleta = coletor_raios.coletar(conexao)

    assert contagem(conexao) == {(hora("14:00"), -546, -205): 3, (hora("14:00"), -549, -223): 1,
                                 (hora("15:00"), -549, -223): 1}
    assert coleta.arquivos_novos == 3
    assert coleta.horas == [hora("14:00"), hora("15:00")]
    assert coleta.flashes == 5
    assert cobertura(conexao) == {hora("14:00"): (2, 0, 4), hora("15:00"): (1, 0, 1)}
    assert banco.ultimo_id_dos_raios(conexao) == 3


def test_o_flash_que_comecou_antes_do_arquivo_fica_na_hora_do_arquivo(glm, conexao):
    # O GLM junta o flash ao arquivo em que ele termina: este começou meio segundo antes das 14:00
    glm.arquivo(TREZE + timedelta(hours=1), [(*CAMPO_GRANDE, -0.5)])
    coletor_raios.coletar(conexao)
    assert contagem(conexao) == {(hora("15:00"), -546, -205): 1}


def test_rodar_de_novo_sem_arquivo_novo_nao_reconta_nada(glm, conexao):
    glm.arquivo(TREZE, [CAMPO_GRANDE])
    coletor_raios.coletar(conexao)
    coleta = coletor_raios.coletar(conexao)
    assert coleta.arquivos_novos == 0
    assert coleta.horas == []
    assert contagem(conexao) == {(hora("14:00"), -546, -205): 1}


def test_o_arquivo_novo_reconta_a_hora_inteira_sem_duplicar(glm, conexao):
    glm.arquivo(TREZE, [CAMPO_GRANDE])
    glm.arquivo(TREZE + timedelta(hours=1), [DOURADOS])
    coletor_raios.coletar(conexao)

    glm.arquivo(TREZE + timedelta(minutes=20), [CAMPO_GRANDE, DOURADOS])
    coleta = coletor_raios.coletar(conexao)

    assert coleta.horas == [hora("14:00")]
    assert contagem(conexao) == {(hora("14:00"), -546, -205): 2, (hora("14:00"), -549, -223): 1,
                                 (hora("15:00"), -549, -223): 1}
    assert cobertura(conexao)[hora("14:00")] == (2, 0, 3)


def test_o_historico_que_chega_de_tras_para_frente_entra(glm, conexao):
    glm.arquivo(TREZE + timedelta(hours=1), [DOURADOS])
    coletor_raios.coletar(conexao)
    # O colega preenche o passado depois do tempo real: o id é maior, a hora é mais velha
    glm.arquivo(TREZE - timedelta(hours=5), [CAMPO_GRANDE])
    coleta = coletor_raios.coletar(conexao)
    assert coleta.horas == [hora("09:00")]
    assert contagem(conexao)[(hora("09:00"), -546, -205)] == 1


def test_o_arquivo_pendente_que_conclui_depois_reconta_a_hora(glm, conexao):
    pendente = glm.arquivo(TREZE, status="PENDENTE")
    glm.arquivo(TREZE + timedelta(seconds=20), [DOURADOS])
    glm.arquivo(TREZE + timedelta(seconds=40), status=banco.SEM_CENA)
    coletor_raios.coletar(conexao)
    assert cobertura(conexao)[hora("14:00")] == (1, 1, 1)
    assert banco.horas_de_raios_incompletas(conexao) == [hora("14:00")]

    # O id do pendente já ficou para trás: ele volta pela hora incompleta
    glm.concluir(pendente, TREZE, [CAMPO_GRANDE, CAMPO_GRANDE])
    coleta = coletor_raios.coletar(conexao)

    assert coleta.arquivos_novos == 0
    assert coleta.horas == [hora("14:00")]
    assert cobertura(conexao)[hora("14:00")] == (2, 1, 3)
    assert contagem(conexao)[(hora("14:00"), -546, -205)] == 2


def test_a_hora_completa_sai_da_lista_das_incompletas(glm, conexao):
    for n in range(config.ARQUIVOS_GLM_POR_HORA - 1):
        glm.arquivo(TREZE + timedelta(seconds=20 * n))
    glm.arquivo(TREZE + timedelta(seconds=20 * 179), status=banco.SEM_CENA)
    coletor_raios.coletar(conexao)
    assert banco.horas_de_raios_incompletas(conexao) == []
    assert cobertura(conexao)[hora("14:00")] == (179, 1, 0)


def test_cada_trecho_e_gravado_inteiro(glm, conexao, monkeypatch):
    monkeypatch.setattr(coletor_raios, "HORAS_POR_CONSULTA", 1)
    for horas in range(3):
        glm.arquivo(TREZE + timedelta(hours=horas), [CAMPO_GRANDE])
    coleta = coletor_raios.coletar(conexao)
    assert coleta.horas == [hora("14:00"), hora("15:00"), hora("16:00")]
    assert sorted(cobertura(conexao)) == coleta.horas


def test_coletar_py_raios_no_banco_de_teste(glm, conexao, capsys):
    glm.arquivo(TREZE, [CAMPO_GRANDE])
    assert coletar.main(["raios", "--teste"]) == 0
    saida = capsys.readouterr().out
    assert "18/11 13:00 a 18/11 14:00 UTC: 1 h, 1 flashes" in saida
    assert "1 horas recontadas, 1 flashes" in saida
    assert "o banco tem de 18/11/2026 13:00 a 18/11/2026 14:00 UTC" in saida


# =====================================================
# A LIMPEZA DOS FLASHES COM MAIS DE 30 DIAS
# =====================================================
def flashes_na_glm_rt(conexao) -> int:
    (total,) = conexao.execute("SELECT count(*) FROM glm_rt").fetchone()
    conexao.rollback()
    return total


def arquivos_no_controle(conexao) -> int:
    (total,) = conexao.execute("SELECT count(*) FROM controle_glm_rt").fetchone()
    conexao.rollback()
    return total


def test_apaga_os_flashes_velhos_ja_contados_e_a_contagem_fica(glm, conexao, monkeypatch):
    monkeypatch.setattr(config, "DIAS_DOS_FLASHES_GLM", 30)
    glm.arquivo(TREZE, [CAMPO_GRANDE, CAMPO_GRANDE])
    glm.arquivo(TREZE + timedelta(seconds=20), status=banco.SEM_CENA)
    glm.arquivo(TREZE + timedelta(hours=1), [DOURADOS])
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    antes = contagem(conexao)

    # 30 dias e meia hora depois do fim da hora das 14:00: ela sai, a das 15:00 ainda não
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=30, hours=1, minutes=30))

    assert contagem(conexao) == antes
    if config.FONTE_GLM == "colega":    # a contagem vem das tabelas do colega: a glm_rt não é tocada
        assert coleta.horas_apagadas == 0
        return
    assert (coleta.horas_apagadas, coleta.flashes_apagados) == (1, 2)
    assert coleta.ate_onde == hora("14:00")
    assert flashes_na_glm_rt(conexao) == 1 and arquivos_no_controle(conexao) == 1
    assert cobertura(conexao)[hora("14:00")] == (1, 1, 2)

    # Sem os flashes, a hora velha não é recontada nas execuções seguintes
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=30, hours=1, minutes=40))
    assert coleta.horas == [] and contagem(conexao) == antes


def test_a_hora_velha_ainda_nao_contada_fica(nossa, conexao, monkeypatch, capsys):
    nossa.arquivo(TREZE, [CAMPO_GRANDE])
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    # Como se um arquivo tivesse entrado depois da contagem, e ela ainda não tivesse sido refeita
    conexao.execute("UPDATE raios_glm_cobertura SET arquivos = 0")
    conexao.commit()
    monkeypatch.setattr(coletor_raios, "a_recontar", lambda atuais, guardadas: [])

    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=40))

    assert coleta.horas_apagadas == 0 and coleta.nao_contadas == 1
    assert flashes_na_glm_rt(conexao) == 1
    assert "ainda não estão todos na contagem" in capsys.readouterr().out


def test_apaga_ate_um_dia_por_execucao(nossa, conexao, monkeypatch, capsys):
    monkeypatch.setattr(coletor_raios, "HORAS_APAGADAS_POR_EXECUCAO", 2)
    for horas in range(3):
        nossa.arquivo(TREZE + timedelta(hours=horas), [CAMPO_GRANDE])
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))

    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=40))
    assert (coleta.horas_apagadas, coleta.horas_por_apagar) == (2, 1)
    assert "1 horas velhas ficam para as próximas execuções" in capsys.readouterr().out
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=40))
    assert (coleta.horas_apagadas, coleta.horas_por_apagar) == (1, 0)
    assert flashes_na_glm_rt(conexao) == 0 and arquivos_no_controle(conexao) == 0
    assert len(contagem(conexao)) == 3


def test_o_dia_velho_buscado_de_novo_nao_estraga_a_contagem(nossa, conexao):
    nossa.arquivo(TREZE, [CAMPO_GRANDE])
    nossa.arquivo(TREZE + timedelta(seconds=20), [DOURADOS])
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    antes = contagem(conexao)
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=40))
    assert flashes_na_glm_rt(conexao) == 0

    # O coletar.py glm --dia traz os arquivos de volta, um por um (ids novos): com menos arquivos
    # do que a contagem tinha, ela fica
    nossa.arquivo(TREZE, [CAMPO_GRANDE], id_=500)
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    assert coleta.horas == [] and contagem(conexao) == antes
    # Com mais (o que faltava na primeira vez), a hora é recontada
    nossa.arquivo(TREZE + timedelta(seconds=20), [DOURADOS], id_=501)
    nossa.arquivo(TREZE + timedelta(seconds=40), [DOURADOS], id_=502)
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    assert coleta.horas == [hora("14:00")] and cobertura(conexao)[hora("14:00")] == (3, 0, 3)


def test_a_hora_que_ainda_esta_chegando_nao_e_apagada(nossa, conexao):
    # Um dia velho sendo buscado agora (--dia, ou um pedido do painel): a contagem ainda não tem tudo
    agora = TREZE + timedelta(days=40)
    nossa.arquivo(TREZE, [CAMPO_GRANDE])
    nossa.arquivo(TREZE + timedelta(hours=1), [CAMPO_GRANDE])
    conexao.execute("UPDATE controle_glm_rt SET concluido_em = %s WHERE data_hora_referencia = %s",
                    (agora - timedelta(minutes=10), TREZE))
    conexao.commit()
    coletor_raios.coletar(conexao, agora=agora)
    coleta = coletor_raios.coletar(conexao, agora=agora)
    assert coleta.ate_onde is None and (coleta.horas_por_apagar, coleta.nao_contadas) == (0, 0)
    assert flashes_na_glm_rt(conexao) == 1                          # a das 15:00 saiu na primeira
    coleta = coletor_raios.coletar(conexao, agora=agora + timedelta(hours=1))
    assert coleta.ate_onde == hora("14:00") and flashes_na_glm_rt(conexao) == 0


def test_uma_contagem_por_vez(nossa, conexao):
    # Outra conexão segura a trava: a contagem espera e segue quando ela solta
    nossa.arquivo(TREZE, [CAMPO_GRANDE])
    with banco.conectar("teste", schema=SCHEMA_DE_TESTE) as outra:
        outra.execute("SELECT pg_advisory_lock(%s)", (coletor_raios.TRAVA_DA_CONTAGEM,))
        outra.commit()
        conexao.execute("SET lock_timeout = '1s'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
        conexao.rollback()
        outra.execute("SELECT pg_advisory_unlock(%s)", (coletor_raios.TRAVA_DA_CONTAGEM,))
        outra.commit()
    conexao.execute("RESET lock_timeout")
    conexao.commit()
    assert coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1)).flashes == 1


def test_com_zero_dias_nao_apaga_nada(nossa, conexao, monkeypatch):
    monkeypatch.setattr(config, "DIAS_DOS_FLASHES_GLM", 0)
    nossa.arquivo(TREZE, [CAMPO_GRANDE])
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=400))
    assert coleta.horas_apagadas == 0 and flashes_na_glm_rt(conexao) == 1


# =====================================================
# OS PONTOS DE DENTRO DO ESTADO, PARA SEMPRE
# =====================================================
def pontos(conexao) -> dict[pd.Timestamp, int]:
    linhas = conexao.execute("SELECT hora_utc, count(*) FROM raios_glm_pontos GROUP BY 1").fetchall()
    conexao.rollback()
    return {pd.Timestamp(h).tz_convert("UTC"): n for h, n in linhas}


def pontos_na_cobertura(conexao) -> dict[pd.Timestamp, tuple]:
    linhas = conexao.execute("SELECT hora_utc, pontos, pontos_arquivos FROM raios_glm_cobertura").fetchall()
    conexao.rollback()
    return {pd.Timestamp(h).tz_convert("UTC"): (n, a) for h, n, a in linhas}


def test_os_pontos_de_dentro_do_estado_vao_com_a_contagem(glm, conexao):
    glm.arquivo(TREZE, [CAMPO_GRANDE, CUIABA, ASSUNCAO])
    glm.arquivo(TREZE + timedelta(seconds=20), [(*DOURADOS, 3.5)])
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    # Cuiabá (MT) e Assunção ficam só na contagem da caixa, ou nem nela
    assert pontos(conexao) == {hora("14:00"): 2}
    assert pontos_na_cobertura(conexao) == {hora("14:00"): (2, 2)}
    lidos = banco.ler_pontos_de_raios(conexao, hora("14:00"))
    assert list(lidos["hora_utc"]) == [TREZE + timedelta(seconds=5), TREZE + timedelta(seconds=23.5)]
    assert lidos[["longitude", "latitude"]].round(2).values.tolist() == [list(CAMPO_GRANDE), list(DOURADOS)]
    # O período lê os pontos das horas de (início, fim], com a hora da contagem (o fim dela) e o lugar: a
    # hora das 14:00 é a de 13:00 a 14:00
    periodo = banco.ler_pontos_do_periodo(conexao, TREZE, TREZE + timedelta(hours=1))
    assert periodo.columns.tolist() == ["hora_utc", "longitude", "latitude"]
    assert periodo["hora_utc"].tolist() == [hora("14:00")] * 2
    assert sorted(periodo[["longitude", "latitude"]].round(2).values.tolist()) == sorted([list(CAMPO_GRANDE),
                                                                                         list(DOURADOS)])
    assert banco.ler_pontos_do_periodo(conexao, TREZE + timedelta(hours=1), TREZE + timedelta(hours=2)).empty
    # Um arquivo novo reconta a hora e copia os pontos de novo, sem duplicar
    glm.arquivo(TREZE + timedelta(seconds=40), [CAMPO_GRANDE])
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    assert pontos(conexao) == {hora("14:00"): 3}
    assert pontos_na_cobertura(conexao) == {hora("14:00"): (3, 3)}


def test_a_hora_contada_antes_dos_pontos_ganha_os_pontos_depois(nossa, conexao, capsys):
    nossa.arquivo(TREZE, [CAMPO_GRANDE, DOURADOS])
    nossa.arquivo(TREZE + timedelta(hours=1), [CAMPO_GRANDE])
    # Contadas como antes de 04/12/2026, sem os pontos
    atuais = banco.arquivos_do_glm(conexao, [hora("14:00"), hora("15:00")])
    banco.contar_raios(conexao, TREZE, TREZE + timedelta(hours=2), atuais)
    assert pontos_na_cobertura(conexao) == {hora("14:00"): (None, None), hora("15:00"): (None, None)}

    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))

    assert coleta.horas == [] and (coleta.horas_com_pontos, coleta.pontos) == (2, 3)
    assert pontos(conexao) == {hora("14:00"): 2, hora("15:00"): 1}
    assert pontos_na_cobertura(conexao) == {hora("14:00"): (2, 1), hora("15:00"): (1, 1)}
    assert "Pontos de MS: 2 horas copiadas (3 flashes)" in capsys.readouterr().out
    assert coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1)).horas_com_pontos == 0


def test_os_pontos_que_faltam_saem_aos_poucos(nossa, conexao, monkeypatch, capsys):
    monkeypatch.setattr(coletor_raios, "HORAS_DE_PONTOS_POR_EXECUCAO", 2)
    for horas in range(3):
        nossa.arquivo(TREZE + timedelta(hours=horas), [CAMPO_GRANDE])
    atuais = banco.arquivos_do_glm(conexao, [TREZE + timedelta(hours=h) for h in range(1, 4)])
    banco.contar_raios(conexao, TREZE, TREZE + timedelta(hours=3), atuais)

    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    # As mais novas primeiro
    assert (coleta.horas_com_pontos, coleta.horas_sem_pontos) == (2, 1)
    assert sorted(pontos(conexao)) == [hora("15:00"), hora("16:00")]
    assert "1 ficam para as próximas execuções" in capsys.readouterr().out
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    assert (coleta.horas_com_pontos, coleta.horas_sem_pontos) == (1, 0) and len(pontos(conexao)) == 3


def test_os_pontos_do_dia_pedido_vao_na_frente(nossa, conexao, monkeypatch):
    monkeypatch.setattr(coletor_raios, "HORAS_DE_PONTOS_POR_EXECUCAO", 1)
    for horas in range(3):
        nossa.arquivo(TREZE + timedelta(hours=horas), [CAMPO_GRANDE])
    atuais = banco.arquivos_do_glm(conexao, [TREZE + timedelta(hours=h) for h in range(1, 4)])
    banco.contar_raios(conexao, TREZE, TREZE + timedelta(hours=3), atuais)
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1), primeiro=[hora("14:00")])
    assert coleta.horas_com_pontos == 1 and list(pontos(conexao)) == [hora("14:00")]


def test_a_hora_sem_arquivo_nenhum_ganha_zero_pontos(nossa, conexao):
    nossa.arquivo(TREZE, status=banco.SEM_CENA)
    atuais = banco.arquivos_do_glm(conexao, [hora("14:00")])
    banco.contar_raios(conexao, TREZE, TREZE + timedelta(hours=1), atuais)
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=1))
    assert pontos_na_cobertura(conexao) == {hora("14:00"): (0, 0)}


def test_a_limpeza_espera_os_pontos(nossa, conexao, monkeypatch, capsys):
    nossa.arquivo(TREZE, [CAMPO_GRANDE])
    atuais = banco.arquivos_do_glm(conexao, [hora("14:00")])
    banco.contar_raios(conexao, TREZE, TREZE + timedelta(hours=1), atuais)
    monkeypatch.setattr(coletor_raios, "copiar_pontos", lambda *argumentos: None)

    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=40))

    assert coleta.horas_apagadas == 0 and coleta.nao_contadas == 1
    assert flashes_na_glm_rt(conexao) == 1
    assert "ainda não estão todos na contagem ou nos pontos de MS" in capsys.readouterr().out


def test_a_hora_chegando_so_ganha_os_pontos_quando_assenta(nossa, conexao):
    # Um dia velho sendo buscado agora: a hora com 1 dos 180 arquivos não ganha os pontos pela metade
    agora = TREZE + timedelta(days=40)
    nossa.arquivo(TREZE, [CAMPO_GRANDE])
    conexao.execute("UPDATE controle_glm_rt SET concluido_em = %s", (agora - timedelta(minutes=10),))
    conexao.commit()
    atuais = banco.arquivos_do_glm(conexao, [hora("14:00")])
    banco.contar_raios(conexao, TREZE, TREZE + timedelta(hours=1), atuais)
    assert banco.horas_sem_pontos(conexao, agora - timedelta(hours=1)) == []
    # Com os 180 (os outros 179 que a NOAA não publicou), ela está completa e já ganha
    for segundos in range(20, 3600, 20):
        nossa.arquivo(TREZE + timedelta(seconds=segundos), status=banco.SEM_CENA)
    assert banco.horas_sem_pontos(conexao, agora - timedelta(hours=1)) == [hora("14:00")]
    # E a de um arquivo só, uma hora depois do último que entrou
    conexao.execute("DELETE FROM controle_glm_rt WHERE status = %s", (banco.SEM_CENA,))
    conexao.commit()
    assert banco.horas_sem_pontos(conexao, agora) == [hora("14:00")]


def test_o_dia_velho_buscado_de_novo_volta_para_os_pontos(nossa, conexao):
    # A hora contada antes dos pontos existirem, cujos flashes já saíram da glm_rt
    nossa.arquivo(TREZE, [CAMPO_GRANDE])
    nossa.arquivo(TREZE + timedelta(seconds=20), [DOURADOS])
    atuais = banco.arquivos_do_glm(conexao, [hora("14:00")])
    banco.contar_raios(conexao, TREZE, TREZE + timedelta(hours=1), atuais)
    conexao.execute("DELETE FROM glm_rt")
    conexao.execute("DELETE FROM controle_glm_rt")
    conexao.commit()
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=40))
    assert coleta.horas_com_pontos == 0 and pontos_na_cobertura(conexao) == {hora("14:00"): (None, None)}

    # O painel pede o dia e ele volta inteiro: a contagem fica, e os pontos chegam
    nossa.arquivo(TREZE, [CAMPO_GRANDE], id_=500)
    nossa.arquivo(TREZE + timedelta(seconds=20), [DOURADOS], id_=501)
    coleta = coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=40))
    assert coleta.horas == [] and coleta.horas_com_pontos == 1
    assert pontos_na_cobertura(conexao) == {hora("14:00"): (2, 2)}
    # A limpeza seguinte apaga os flashes de novo, e os pontos ficam
    coletor_raios.coletar(conexao, agora=TREZE + timedelta(days=40, hours=2))
    assert flashes_na_glm_rt(conexao) == 0 and pontos(conexao) == {hora("14:00"): 2}


# =====================================================
# AS LEITURAS DO PAINEL
# =====================================================
def test_os_flashes_recentes_vem_pelo_horario_de_cada_um(glm, conexao):
    glm.arquivo(TREZE, [(*CAMPO_GRANDE, 5), CUIABA])
    # Começou antes das 13:00:20 e veio no arquivo seguinte: entra pelo horário dele
    glm.arquivo(TREZE + timedelta(seconds=20), [(*DOURADOS, -1), (*DOURADOS, 10)])
    glm.arquivo(TREZE + timedelta(minutes=10), [CAMPO_GRANDE])

    recentes = banco.ler_raios_recentes(conexao, TREZE + timedelta(seconds=10), TREZE + timedelta(minutes=10))

    assert list(recentes["hora_utc"]) == [hora("13:00:19"), hora("13:00:30")]
    assert recentes[["longitude", "latitude"]].round(2).values.tolist() == [list(DOURADOS), list(DOURADOS)]


def test_o_ultimo_arquivo_processado(glm, conexao):
    glm.arquivo(TREZE)
    glm.arquivo(TREZE + timedelta(seconds=20))
    glm.arquivo(TREZE + timedelta(seconds=40), status="PENDENTE")
    assert banco.ultimo_arquivo_do_glm(conexao, TREZE - timedelta(days=1)) == hora("13:00:20")
    assert banco.ultimo_arquivo_do_glm(conexao, TREZE + timedelta(hours=1)) is None


def test_a_soma_por_celula_e_o_alcance(glm, conexao):
    glm.arquivo(TREZE, [CAMPO_GRANDE, DOURADOS])
    glm.arquivo(TREZE + timedelta(hours=1), [CAMPO_GRANDE])
    glm.arquivo(TREZE + timedelta(hours=2), [CAMPO_GRANDE])
    coletor_raios.coletar(conexao)

    somas = banco.ler_raios_por_celula(conexao, TREZE, TREZE + timedelta(hours=2))
    assert somas.values.tolist() == [[-549, -223, 1], [-546, -205, 2]]
    assert banco.alcance_dos_raios(conexao) == (hora("14:00"), hora("16:00"))
    assert list(banco.cobertura_dos_raios(conexao, TREZE, TREZE + timedelta(hours=1))["hora_utc"]) == [hora("14:00")]


def test_sem_nada_contado_o_alcance_e_vazio(glm, conexao):
    assert banco.alcance_dos_raios(conexao) == (None, None)
    assert banco.ler_raios_por_celula(conexao, TREZE, TREZE + timedelta(hours=1)).empty


# =====================================================
# O CÍRCULO DE 2.000 KM DE CAMPO GRANDE
# =====================================================
def test_os_quadradinhos_do_circulo_ficam_fora_da_caixa_e_dentro_do_raio(glm, conexao):
    quatorze = TREZE + timedelta(hours=1)
    glm.arquivo(TREZE + timedelta(minutes=10), [ASSUNCAO])                               # ~50 min antes
    glm.arquivo(TREZE + timedelta(minutes=30), [CAMPO_GRANDE, ASSUNCAO, PORTO_ALEGRE, LIMA, NO_CANTO])
    glm.arquivo(TREZE + timedelta(minutes=56), [ASSUNCAO, ASSUNCAO])                     # ~4 min antes
    celulas = banco.ler_celulas_do_circulo(conexao, TREZE, quatorze, [5, 15, 30, 60])
    # Campo Grande está na caixa (vem um a um, em ler_raios_recentes); Lima e o canto, longe demais
    assert {(l.lon_celula, l.lat_celula, l.faixa): l.flashes for l in celulas.itertuples()} == {
        (-577, -253, 0): 2, (-577, -253, 2): 1, (-577, -253, 3): 1, (-513, -301, 2): 1}
    mais_novo = celulas.set_index(["lon_celula", "lat_celula", "faixa"]).loc[(-577, -253, 0), "mais_novo"]
    assert mais_novo == pd.Timestamp(TREZE + timedelta(minutes=56, seconds=5))
    todos = banco.ler_raios_do_circulo(conexao, TREZE, quatorze)
    assert len(todos) == 6                                   # Campo Grande, Porto Alegre e 4 em Assunção
    assert list(todos.columns) == ["hora_utc", "longitude", "latitude"]
    assert banco.ler_celulas_do_circulo(conexao, quatorze, quatorze + timedelta(hours=1), [5, 60]).empty
