"""O coletor da ANA: do HidroWebService para o banco, de hora em hora, o cadastro e o histórico.

A ANA é simulada (`ana.cadastro`, `ana.estacao`, `ana.leituras` e `ana.atualizadas` trocados por dados do
teste, no formato do cliente). Os testes que gravam usam o banco de teste (as fixtures `conexao` e `limpa`,
no conftest.py) e são pulados sem ele.
"""
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

import coletar
from modulos import ana, banco, coletor_ana, config

# 10:20 de 02/12/2026 em Brasília
AGORA = datetime(2026, 12, 2, 13, 20, tzinfo=timezone.utc)
# As leituras simuladas de cada dia (hora de Brasília): perto do começo, no meio e perto do fim, que é
# o que faz o dia contar como guardado. A ANA não manda leitura depois de agora
HORAS_DO_DIA = (timedelta(minutes=30), timedelta(hours=9), timedelta(hours=22, minutes=30))

# (nome, tipo, UF, latitude, longitude)
ESTACOES = {
    2054014: ("CAMPO GRANDE", "Pluviometrica", "MS", -20.45, -54.62),
    64320000: ("GUAÍRA", "Fluviometrica", "PR", -24.08, -54.25),         # do outro lado da divisa
    66825000: ("LADÁRIO", "Fluviometrica", "MS", -19.0019, -57.5953),
    2549006: ("CURITIBA", "Pluviometrica", "PR", -25.43, -49.27),        # a uns 500 km
}
NA_FAIXA = [2054014, 64320000, 66825000]
# A fluviométrica que a ANA não marca como telemétrica: só vem pelo código
FORA_DAS_TELEMETRICAS = {66825001: ("LADÁRIO (RÉGUA)", "Fluviometrica", "MS", -19.0019, -57.5953)}


def cadastro_de(estacoes: dict) -> pd.DataFrame:
    linhas = [{"codigo": codigo, "nome": nome, "tipo": tipo, "uf": uf, "latitude": latitude, "longitude": longitude,
               "operadora": "SGB-CPRM", "responsavel": "ANA", "operando": True,
               "telemetrica_desde": pd.Timestamp("2010-01-01"), "atualizada_na_ana": pd.Timestamp("2026-04-07")}
              for codigo, (nome, tipo, uf, latitude, longitude) in estacoes.items()]
    return pd.DataFrame(linhas, columns=ana.COLUNAS_DO_CADASTRO)


def leituras_de(codigos, horas_locais, devolve: dict, chuva: float) -> pd.DataFrame:
    # Como o cliente devolve: os itens da ANA (hora de Brasília, valores em texto) passados pelo ler_leituras
    itens = [{"codigoestacao": str(devolve.get(codigo, codigo)), "Data_Hora_Medicao": f"{hora:%Y-%m-%d %H:%M}:00.0",
              "Chuva_Adotada": f"{chuva:.2f}", "Chuva_Adotada_Status": "0",
              "Cota_Adotada": "395.00", "Cota_Adotada_Status": "0", "Vazao_Adotada": None, "Vazao_Adotada_Status": "0"}
             for codigo in codigos for hora in horas_locais]
    return ana.ler_leituras(itens)


@pytest.fixture
def servico(monkeypatch):
    simulado = {"cadastros": [], "estacoes": [], "leituras": [], "atualizadas": [], "falhar": set(),
                "sem_inventario": set(), "devolve": {}, "chuva": 0.2, "agora": AGORA}

    def falha(codigos, ate=None):
        if any(codigo in simulado["falhar"] or (codigo, ate) in simulado["falhar"] for codigo in codigos):
            raise ana.ErroANA("HTTP 504 (depois de 5 tentativas)")

    def cadastro(uf=config.UF):
        simulado["cadastros"].append(uf)
        if uf in simulado["sem_inventario"]:
            raise ana.ErroANA("HTTP 503 (depois de 5 tentativas)")
        return cadastro_de({codigo: estacao for codigo, estacao in ESTACOES.items() if estacao[2] == uf})

    def estacao(codigo):
        simulado["estacoes"].append(codigo)
        return cadastro_de({codigo: FORA_DAS_TELEMETRICAS[codigo]} if codigo in FORA_DAS_TELEMETRICAS else {})

    def leituras(codigos, ate, dias=30):
        simulado["leituras"].append((tuple(codigos), ate, dias))
        falha(codigos, ate)
        horas = [datetime.combine(ate - timedelta(days=atras), datetime.min.time()) + hora
                 for atras in range(dias - 1, -1, -1) for hora in HORAS_DO_DIA]
        agora_local = simulado["agora"].astimezone(config.FUSO_ANA).replace(tzinfo=None)
        return leituras_de(codigos, [hora for hora in horas if hora <= agora_local], simulado["devolve"],
                           simulado["chuva"])

    def atualizadas(codigos, horas, agora=None):
        simulado["atualizadas"].append((tuple(codigos), horas))
        falha(codigos)
        hora = pd.Timestamp(agora).tz_convert(config.FUSO_ANA).floor("h").tz_localize(None)   # a da hora cheia
        return leituras_de(codigos, [hora], simulado["devolve"], simulado["chuva"])

    monkeypatch.setattr(ana, "cadastro", cadastro)
    monkeypatch.setattr(ana, "estacao", estacao)
    monkeypatch.setattr(ana, "leituras", leituras)
    monkeypatch.setattr(ana, "atualizadas", atualizadas)
    monkeypatch.setattr(config, "ANA_IDENTIFICADOR", "12345678900")
    monkeypatch.setattr(config, "ANA_SENHA", "senha-de-teste")
    return simulado


def abrir(conexao):
    # Como o coletar.py passa a conexão ao coletor: o jeito de abri-la. Aqui é a do teste, que fica aberta
    return lambda: nullcontext(conexao)


def _contar(conexao, tabela: str) -> int:
    return conexao.execute(f"SELECT count(*) FROM {tabela}").fetchone()[0]


def _ler(conexao, inicio=datetime(2000, 1, 1, tzinfo=timezone.utc), fim=datetime(2100, 1, 1, tzinfo=timezone.utc)):
    return banco.ler_ana_leituras(conexao, inicio, fim)


# =====================================================
# SEM O BANCO
# =====================================================
def test_os_lotes_tem_as_10_estacoes_que_a_ana_aceita():
    assert [len(lote) for lote in coletor_ana.lotes(range(23))] == [10, 10, 3]


def test_a_faixa_fica_com_o_estado_e_os_vizinhos_perto_da_divisa():
    # A de MS com a posição errada (em Assunção) fica, porque é de MS
    estacoes = {**ESTACOES, 1957999: ("POSIÇÃO ERRADA", "Pluviometrica", "MS", -25.30, -57.60)}

    faixa = coletor_ana.faixa(cadastro_de(estacoes), km=100)

    assert faixa["codigo"].tolist() == [2054014, 64320000, 66825000, 1957999]
    assert coletor_ana.faixa(cadastro_de(estacoes), km=1000)["codigo"].tolist() == [*estacoes]


@pytest.mark.parametrize("atras, janela", [
    (timedelta(minutes=40), ("horas", 3)),
    (timedelta(hours=10), ("horas", 12)),
    (timedelta(hours=22), ("horas", 24)),
    (timedelta(hours=23), ("dias", 2)),        # 11:20 de ontem: dois dias de Brasília
    (timedelta(days=5), ("dias", 7)),
    (timedelta(days=90), ("dias", 30)),        # o resto é com o histórico
    (timedelta(minutes=-5), ("horas", 2)),
])
def test_a_janela_de_hora_em_hora_vai_da_ultima_leitura_com_folga(atras, janela):
    assert coletor_ana.janela_das_ultimas(AGORA - atras, AGORA) == janela


def test_sem_leitura_no_banco_a_coleta_pede_os_dois_ultimos_dias():
    assert coletor_ana.janela_das_ultimas(None, AGORA) == ("dias", 2)


def test_as_janelas_do_historico_juntam_ate_30_dias_na_menor_janela_da_ana():
    seguidos = [date(2015, 1, 1) + timedelta(days=n) for n in range(45)]

    assert coletor_ana.janelas(seguidos) == [(date(2015, 1, 30), 30), (date(2015, 2, 14), 21)]
    assert coletor_ana.janelas([date(2015, 1, 1), date(2015, 1, 2), date(2015, 1, 20)]) == [(date(2015, 1, 20), 21)]
    assert coletor_ana.janelas([date(2015, 1, 1), date(2015, 2, 15)]) == [(date(2015, 1, 1), 2), (date(2015, 2, 15), 2)]
    assert coletor_ana.janelas([]) == []


# =====================================================
# O CADASTRO
# =====================================================
def test_o_cadastro_grava_as_telemetricas_da_faixa_e_so_reescreve_o_que_mudou(limpa, servico, capsys):
    primeiro = coletor_ana.atualizar_cadastro(abrir(limpa))

    assert servico["cadastros"] == list(coletor_ana.UFS_DA_FAIXA)
    assert (primeiro.estacoes, primeiro.vizinhas, primeiro.mudadas, primeiro.falhas) == (3, 1, 3, [])
    assert banco.ler_ana_estacoes(limpa)["codigo"].tolist() == NA_FAIXA
    assert "3 telemétricas, 2 de MS e 1 dos vizinhos a até 100 km da divisa" in capsys.readouterr().out

    assert coletor_ana.atualizar_cadastro(abrir(limpa)).mudadas == 0


def test_o_estado_cujo_inventario_falha_fica_como_esta_no_banco(limpa, servico, capsys):
    coletor_ana.atualizar_cadastro(abrir(limpa))
    servico["sem_inventario"].add("PR")

    cadastro = coletor_ana.atualizar_cadastro(abrir(limpa))

    assert cadastro.falhas == ["PR"] and cadastro.estacoes == 2
    assert banco.ler_ana_estacoes(limpa)["codigo"].tolist() == NA_FAIXA
    assert "Sem o inventário de PR" in capsys.readouterr().out


# =====================================================
# DE HORA EM HORA
# =====================================================
def test_com_o_banco_vazio_a_coleta_busca_o_cadastro_e_os_dois_ultimos_dias(limpa, servico):
    coleta = coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA)

    assert servico["cadastros"] == list(coletor_ana.UFS_DA_FAIXA)
    assert servico["leituras"] == [(tuple(NA_FAIXA), date(2026, 12, 2), 2)]
    assert (coleta.consultas, coleta.leituras, coleta.gravadas, coleta.falhas) == (1, 15, 15, [])


def test_de_hora_em_hora_vem_o_que_a_ana_gravou_desde_a_ultima_leitura(limpa, servico):
    coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA)   # a última leitura é a das 09:00 de hoje, 12:00 UTC
    servico["cadastros"].clear()

    coleta = coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA)

    assert servico["atualizadas"] == [(tuple(NA_FAIXA), 4)] and not servico["cadastros"]
    assert coleta.gravadas == 3
    assert _ler(limpa)["leitura_utc"].max() == pd.Timestamp("2026-12-02 13:00", tz="UTC")


def test_so_a_leitura_que_a_ana_corrigiu_e_reescrita(limpa, servico):
    coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA)
    coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA)   # a das 10:00

    assert coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA).gravadas == 0
    servico["chuva"] = 1.4
    assert coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA).gravadas == 3
    corrigidas = _ler(limpa).query("leitura_utc == @pd.Timestamp('2026-12-02 13:00', tz='UTC')")["chuva"]
    assert corrigidas.tolist() == pytest.approx([1.4] * 3)


def test_o_codigo_que_volta_fora_do_cadastro_entra_pelo_inventario(limpa, servico, capsys):
    servico["devolve"] = {66825000: 66825001, 64320000: 99999999}

    coleta = coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA)

    assert servico["estacoes"] == [66825001, 99999999]
    assert coleta.estacoes_novas == 1 and coleta.gravadas == 2 * 5 and not coleta.falhas
    assert 66825001 in banco.ler_ana_estacoes(limpa)["codigo"].tolist()
    assert sorted(_ler(limpa)["codigo"].unique()) == [2054014, 66825001]
    saida = capsys.readouterr().out
    assert "1 códigos vieram nas leituras sem estação no inventário da ANA (99999999)" in saida
    assert "1 estações novas no cadastro" in saida


def test_a_consulta_que_falha_fica_para_a_proxima_e_as_outras_entram(limpa, servico, monkeypatch, capsys):
    monkeypatch.setattr(config, "ESTACOES_POR_CONSULTA_ANA", 1)
    servico["falhar"].add(64320000)

    coleta = coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA)

    assert coleta.consultas == 3 and coleta.falhas == ["estações 64320000 a 64320000"]
    assert coleta.gravadas == 2 * 5
    assert "1 consultas falharam" in capsys.readouterr().out


def test_consultas_seguidas_sem_resposta_param_a_coleta(limpa, servico, monkeypatch):
    monkeypatch.setattr(config, "ESTACOES_POR_CONSULTA_ANA", 1)
    monkeypatch.setattr(coletor_ana, "FALHAS_SEGUIDAS", 2)
    servico["falhar"].update({2054014, 64320000})

    coleta = coletor_ana.coletar_ultimas(abrir(limpa), agora=AGORA)

    assert [codigos for codigos, _, _ in servico["leituras"]] == [(2054014,), (64320000,)]   # a terceira nem sai
    assert coleta.interrompida and coleta.gravadas == 0


def test_o_dia_guardado_e_o_dia_de_brasilia_com_leitura_no_comeco_e_no_fim(limpa, servico):
    # 01/10 inteiro; 02/10 só a partir das 09:00 (a coleta dos últimos dias); 03/10 só com a leitura das
    # 23:30 de 02/10, que em UTC já é 03/10, e a das 22:30; 04/10 só com a da madrugada (o dia de hoje)
    coletor_ana.atualizar_cadastro(abrir(limpa))
    leituras = leituras_de([66825000], [datetime(2026, 10, 1, 0, 30), datetime(2026, 10, 1, 22, 30),
                                        datetime(2026, 10, 2, 9, 0), datetime(2026, 10, 2, 23, 30),
                                        datetime(2026, 10, 3, 22, 30), datetime(2026, 10, 4, 0, 30)], {}, 0.0)
    banco.gravar_ana_leituras(limpa, leituras)

    assert banco.dias_ana_guardados(limpa, date(2026, 10, 1), date(2026, 10, 4)) == {date(2026, 10, 1)}


def test_a_ultima_leitura_nao_conta_a_do_relogio_adiantado(limpa, servico):
    coletor_ana.atualizar_cadastro(abrir(limpa))
    assert banco.ultima_leitura_ana(limpa, AGORA) is None

    leituras = leituras_de([66825000], [datetime(2026, 12, 2, 9, 0), datetime(2026, 12, 4, 9, 0)], {}, 0.0)
    banco.gravar_ana_leituras(limpa, leituras)

    assert banco.ultima_leitura_ana(limpa, AGORA) == datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


# =====================================================
# O HISTÓRICO
# =====================================================
def test_o_historico_grava_a_janela_inteira_ou_nada_e_retoma_so_o_que_falta(limpa, servico, monkeypatch, capsys):
    monkeypatch.setattr(config, "ESTACOES_POR_CONSULTA_ANA", 1)
    servico["falhar"].add((64320000, date(2015, 3, 1)))

    primeira = coletor_ana.carregar_historico(abrir(limpa), date(2015, 1, 1), date(2015, 3, 1), agora=AGORA)

    assert sorted({(ate, dias) for _, ate, dias in servico["leituras"]}) == [(date(2015, 1, 30), 30),
                                                                             (date(2015, 3, 1), 30)]
    assert primeira.falhas == ["31/01/2015 a 01/03/2015"] and primeira.gravadas == 3 * 30 * 3
    assert _ler(limpa)["leitura_utc"].max() < pd.Timestamp("2015-01-31", tz=config.FUSO_ANA)
    assert "não gravada, fica para a próxima" in capsys.readouterr().out

    servico["leituras"].clear()
    servico["falhar"].clear()
    segunda = coletor_ana.carregar_historico(abrir(limpa), date(2015, 1, 1), date(2015, 3, 1), agora=AGORA)

    assert {(ate, dias) for _, ate, dias in servico["leituras"]} == {(date(2015, 3, 1), 30)}
    assert not segunda.falhas and segunda.gravadas == 3 * 30 * 3


def test_o_historico_nao_pede_o_futuro_e_pede_sempre_os_ultimos_dias(limpa, servico):
    coletor_ana.carregar_historico(abrir(limpa), date(2026, 11, 25), date(2026, 12, 10), agora=AGORA)

    assert [(ate, dias) for _, ate, dias in servico["leituras"]] == [(date(2026, 12, 2), 14)]

    servico["leituras"].clear()
    coletor_ana.carregar_historico(abrir(limpa), date(2026, 11, 25), date(2026, 12, 10), agora=AGORA)

    assert [(ate, dias) for _, ate, dias in servico["leituras"]] == [(date(2026, 12, 2), 2)]


def test_o_historico_vai_do_dia_mais_novo_para_o_mais_antigo(limpa, servico):
    coletor_ana.carregar_historico(abrir(limpa), date(2015, 1, 1), date(2015, 3, 31), agora=AGORA)

    pedidas = [(ate, dias) for _, ate, dias in servico["leituras"]]
    assert pedidas == [(date(2015, 3, 31), 30), (date(2015, 3, 1), 30), (date(2015, 1, 30), 30)]


def test_o_historico_aceita_as_duas_datas_em_qualquer_ordem(limpa, servico, capsys):
    coletor_ana.carregar_historico(abrir(limpa), date(2015, 3, 1), date(2015, 1, 1), agora=AGORA)

    pedidas = [(ate, dias) for _, ate, dias in servico["leituras"]]
    assert pedidas == [(date(2015, 3, 1), 30), (date(2015, 1, 30), 30)]
    assert "de 01/03/2015 para trás, até 01/01/2015" in capsys.readouterr().out


def test_o_historico_usa_o_cadastro_do_banco_sem_baixar_o_inventario(limpa, servico, capsys):
    coletor_ana.atualizar_cadastro(abrir(limpa))
    servico["cadastros"].clear()

    coletor_ana.carregar_historico(abrir(limpa), date(2015, 1, 1), date(2015, 1, 30), agora=AGORA)
    coletor_ana.carregar_historico(abrir(limpa), date(2015, 1, 1), date(2015, 1, 30), agora=AGORA)

    assert servico["cadastros"] == [] and len(servico["leituras"]) == 1
    assert "Nada a pedir" in capsys.readouterr().out


def test_o_historico_para_quando_a_ana_sai_do_ar(limpa, servico, monkeypatch, capsys):
    monkeypatch.setattr(config, "ESTACOES_POR_CONSULTA_ANA", 1)
    monkeypatch.setattr(coletor_ana, "FALHAS_SEGUIDAS", 2)
    servico["falhar"].update({2054014, 64320000})

    coleta = coletor_ana.carregar_historico(abrir(limpa), date(2015, 1, 1), date(2015, 3, 1), agora=AGORA)

    assert {ate for _, ate, _ in servico["leituras"]} == {date(2015, 3, 1)}   # a primeira, a mais nova
    assert coleta.interrompida and coleta.gravadas == 0 and _contar(limpa, "ana_telemetria") == 0
    assert "a carga para aqui" in capsys.readouterr().out


class Conexoes:
    # O jeito de abrir a conexão do teste, que conta quantas estão abertas agora e quantas vezes abriu
    def __init__(self, conexao):
        self.conexao, self.abertas, self.vezes = conexao, 0, 0

    @contextmanager
    def __call__(self):
        self.abertas += 1
        self.vezes += 1
        try:
            yield self.conexao
        finally:
            self.abertas -= 1


def test_a_conexao_fica_fechada_enquanto_a_ana_responde(limpa, servico, monkeypatch):
    # O servidor derruba a conexão parada há 10 minutos: ela não pode esperar as consultas à ANA
    conexoes = Conexoes(limpa)
    for nome in ("cadastro", "estacao", "leituras", "atualizadas"):
        def conferida(*args, _consulta=getattr(ana, nome), **kwargs):
            assert conexoes.abertas == 0, "a conexão com o banco ficou aberta durante a consulta à ANA"
            return _consulta(*args, **kwargs)
        monkeypatch.setattr(ana, nome, conferida)
    servico["devolve"] = {66825000: 66825001}   # o código fora do cadastro, que vai ao inventário

    coletor_ana.coletar_ultimas(conexoes, agora=AGORA)                      # com o banco vazio: o cadastro antes
    coletor_ana.coletar_ultimas(conexoes, agora=AGORA + timedelta(hours=1))
    coletor_ana.carregar_historico(conexoes, date(2015, 1, 1), date(2015, 1, 10), agora=AGORA)

    assert servico["estacoes"] and servico["atualizadas"] and len(servico["leituras"]) >= 2
    assert conexoes.vezes > 0 and conexoes.abertas == 0
    assert _contar(limpa, "ana_telemetria") > 0


# =====================================================
# O COLETAR.PY
# =====================================================
def test_o_coletar_sem_a_conta_da_ana_nao_conecta(monkeypatch, capsys):
    monkeypatch.setattr(config, "ANA_SENHA", "")
    monkeypatch.setattr(banco, "conectar", lambda *args, **kwargs: pytest.fail("não devia conectar"))

    assert coletar.main(["ana"]) == 1
    assert "ANA_IDENTIFICADOR" in capsys.readouterr().out


@pytest.mark.parametrize("linha", [["ana", "--cadastro", "--historico", "2015-01-01"], ["ana", "--ate", "2015-01-01"]])
def test_o_coletar_recusa_as_opcoes_que_nao_combinam(linha):
    with pytest.raises(SystemExit):
        coletar.argumentos(linha)


def test_o_coletar_no_banco_de_teste(conexao, limpa, servico):
    servico["agora"] = datetime.now(timezone.utc)   # o coletar.py usa a hora de verdade

    assert coletar.main(["ana", "--teste"]) == 0
    assert _contar(limpa, "ana_telemetria") > 0

    servico["sem_inventario"].add("SP")
    assert coletar.main(["ana", "--cadastro", "--teste"]) == 1


def test_o_historico_do_coletar_vai_do_primeiro_ao_ultimo_dia_e_reconecta(servico, monkeypatch, capsys):
    monkeypatch.setattr(coletar, "ESPERA_PARA_RECONECTAR", 0)
    monkeypatch.setattr(banco, "conectar", lambda *args, **kwargs: nullcontext("conexão"))
    pedidas = []

    def carregar(conectar, desde, ate):
        pedidas.append((desde, ate))
        if len(pedidas) == 1:
            raise banco.ErroBanco("não foi possível conectar ao banco (BANCO_GRAVACAO): connection timeout expired")
        return coletor_ana.Coleta(consultas=51)

    monkeypatch.setattr(coletor_ana, "carregar_historico", carregar)

    assert coletar.main(["ana", "--historico", "2015-01-01", "--ate", "31/12/2015"]) == 0
    assert pedidas == [(date(2015, 1, 1), date(2015, 12, 31))] * 2
    assert "Reconectando" in capsys.readouterr().out
