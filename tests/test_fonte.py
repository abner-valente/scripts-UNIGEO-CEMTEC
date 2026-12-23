"""Fonte dos dados: a costura entre quem usa as leituras e de onde elas vêm."""
import ast
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
import pytest

from modulos import banco, calculos, coletor_inmet, config, fonte, inmet, openmeteo

RAIZ = Path(__file__).resolve().parent.parent


def test_cada_funcao_repassa_o_pedido_ao_inmet(monkeypatch):
    pedidos = {}

    def anotar(nome):
        def chamada(*args, **kwargs):
            pedidos[nome] = (args, kwargs)
            return nome
        return chamada

    for nome in ("listar_estacoes", "estacoes_de_apoio", "baixar_dados_estacao", "baixar_estacoes",
                 "baixar_apoio"):
        monkeypatch.setattr(inmet, nome, anotar(nome))
    fuso, recorte = config.FUSO_MS, config.RECORTE

    assert fonte.estacoes("SC") == "listar_estacoes"
    assert fonte.estacoes_de_apoio(recorte, [1], [2]) == "estacoes_de_apoio"
    assert fonte.leituras_da_estacao("A702", "inicio", "fim", fuso) == "baixar_dados_estacao"
    assert fonte.leituras_do_estado("inicio", "fim", uf="SC", fuso=fuso) == "baixar_estacoes"
    assert fonte.leituras_de_apoio(recorte, [1], [2], "inicio", "fim", fuso=fuso) == "baixar_apoio"

    assert pedidos["listar_estacoes"] == (("SC",), {})
    assert pedidos["baixar_dados_estacao"] == (("A702", "inicio", "fim", fuso), {})
    assert pedidos["baixar_estacoes"] == (("inicio", "fim"), {"uf": "SC", "fuso": fuso})
    assert pedidos["baixar_apoio"] == ((recorte, [1], [2], "inicio", "fim"), {"fuso": fuso})


def test_uma_fonte_que_nao_existe_para_com_o_nome_dela(monkeypatch):
    monkeypatch.setattr(config, "FONTE_DADOS", "bancoo")

    with pytest.raises(ValueError, match="FONTE_DADOS='bancoo'.*apis"):
        fonte.estacoes("MS")


def test_o_erro_da_fonte_e_o_que_os_produtos_tratam():
    assert issubclass(inmet.ErroINMET, fonte.ErroFonte)
    assert issubclass(banco.ErroBanco, fonte.ErroFonte)


def _quem_importa_o_inmet(pasta: Path) -> list[str]:
    culpados = []
    for arquivo in sorted(pasta.glob("*.py")):
        for no in ast.walk(ast.parse(arquivo.read_text(encoding="utf-8"))):
            importa = (isinstance(no, ast.ImportFrom) and any(nome.name == "inmet" for nome in no.names)) \
                or (isinstance(no, ast.ImportFrom) and (no.module or "").endswith("inmet")) \
                or (isinstance(no, ast.Import) and any(nome.name.endswith("inmet") for nome in no.names))
            if importa:
                culpados.append(str(arquivo.relative_to(RAIZ)))
                break
    return culpados


def test_produtos_e_painel_pedem_os_dados_a_fonte_e_nao_ao_inmet():
    assert _quem_importa_o_inmet(RAIZ / "modulos" / "produtos") == []
    assert _quem_importa_o_inmet(RAIZ / "app") == []


# =====================================================
# A FONTE "BANCO"
# =====================================================
CADASTRO = pd.DataFrame({
    "codigo": ["A702", "A703", "A704", "A807", "A001"],
    "nome": ["CAMPO GRANDE", "PONTA PORA", "AQUIDAUANA", "ICARAIMA", "BRASILIA"],
    "uf": ["MS", "MS", "MS", "PR", "DF"],
    "latitude": [-20.44361111, -22.55, -20.79, -23.39, -15.79],
    "longitude": [-54.72166666, -55.72, -51.71, -53.64, -47.93],
    "situacao": ["Operante", "Pane", "Operante", "Operante", "Operante"],
    "inicio_operacao": pd.to_datetime(["2001-05-07T00:00Z", None, "2003-02-01T00:00Z", None, None], utc=True),
})
DIA = datetime(2026, 10, 13, tzinfo=timezone.utc)


def registros_da_api(codigo: str, nome: str, horas_vazias=(5,)) -> list[dict]:
    # Como a consulta por estação responde: texto, uma linha por hora, e as horas sem medida vazias
    registros = []
    for hora in range(24):
        medidas = {coluna.upper(): None if hora in horas_vazias else f"{20 + hora / 10 + i:.1f}"
                   for i, coluna in enumerate(banco.COLUNAS_INMET)}
        registros.append({"DC_NOME": nome, "UF": "MS", "CD_ESTACAO": codigo, "DT_MEDICAO": "2026-10-13",
                          "HR_MEDICAO": f"{hora:02d}00", "VL_LATITUDE": "-20.44361111",
                          "VL_LONGITUDE": "-54.72166666", "TEM_SEN": None, "TEN_BAT": None, "TEM_CPU": None,
                          **medidas})
    return registros


@pytest.fixture
def no_banco(limpa, monkeypatch):
    monkeypatch.setattr(config, "FONTE_DADOS", "banco")
    monkeypatch.setattr(fonte, "_conectar", lambda: nullcontext(limpa))
    banco.gravar_estacoes(limpa, CADASTRO)
    for codigo in ("A702", "A807"):
        api = inmet._tabelar(registros_da_api(codigo, "X"))
        banco.gravar_inmet(limpa, coletor_inmet.leituras_para_o_banco(api))
    return limpa


def test_a_fonte_banco_devolve_a_tabela_que_a_api_devolveria(no_banco):
    da_api = inmet._tabelar(registros_da_api("A702", "CAMPO GRANDE"), config.FUSO_MS)

    do_banco = fonte.leituras_da_estacao("A702", DIA, DIA, config.FUSO_MS)

    assert sorted(do_banco.columns) == sorted(da_api.columns)
    assert len(do_banco) == 24 and do_banco.iloc[5][list(map(str.upper, banco.COLUNAS_INMET))].isna().all()
    pd.testing.assert_frame_equal(do_banco[sorted(da_api.columns)], da_api[sorted(da_api.columns)],
                                  check_dtype=False)


def test_a_estacao_sem_leitura_no_periodo_vem_vazia_como_na_api(no_banco):
    assert fonte.leituras_da_estacao("A704", DIA, DIA) is None
    assert fonte.leituras_da_estacao("A999", DIA, DIA) is None
    assert fonte.leituras_da_estacao("A702", datetime(2026, 9, 1, tzinfo=timezone.utc),
                                     datetime(2026, 9, 2, tzinfo=timezone.utc)) is None


def test_as_estacoes_do_banco_sao_as_operantes_da_uf_como_na_lista_do_inmet(no_banco):
    estacoes = fonte.estacoes("MS")
    # Na ordem da lista do INMET, pelo nome, e não pelo código: é ela que desempata os rankings
    assert estacoes["CD_ESTACAO"].tolist() == ["A704", "A702"]
    assert estacoes["Estação"].tolist() == ["Aquidauana", "Campo Grande"]
    assert {"CD_ESTACAO", "DC_NOME", "SG_ESTADO", "VL_LATITUDE", "VL_LONGITUDE"} <= set(estacoes.columns)
    assert estacoes.set_index("CD_ESTACAO").at["A702", "VL_LATITUDE"] == -20.44361111
    # O começo da operação, que a página "Localização Estações" mostra, como na lista do INMET
    assert pd.Timestamp(estacoes.set_index("CD_ESTACAO").at["A702", "DT_INICIO_OPERACAO"]) == pd.Timestamp("2001-05-07", tz="UTC")


def test_as_leituras_do_estado_vem_por_estacao(no_banco, capsys):
    coletados = fonte.leituras_do_estado(DIA, DIA)
    assert [estacao["CD_ESTACAO"] for estacao, _ in coletados] == ["A702"]
    assert len(coletados[0][1]) == 24
    assert "Sem leituras no período (1): Aquidauana" in capsys.readouterr().out


def test_as_de_apoio_saem_do_cadastro_do_banco(no_banco, monkeypatch):
    monkeypatch.setattr(inmet.calculos, "apoio_que_entra", lambda lon, *resto: np.ones(len(lon), dtype=bool))
    vizinhas = fonte.estacoes_de_apoio(config.RECORTE, [], [])
    assert vizinhas["CD_ESTACAO"].tolist() == ["A807"]          # a do DF fica longe demais de MS
    coletados = fonte.leituras_de_apoio(config.RECORTE, [], [], DIA, DIA)
    assert [estacao["CD_ESTACAO"] for estacao, _ in coletados] == ["A807"]


def test_o_banco_fora_do_ar_e_um_erro_da_fonte(monkeypatch, capsys):
    monkeypatch.setattr(config, "FONTE_DADOS", "banco")

    def cair():
        raise psycopg.OperationalError("server closed the connection unexpectedly\nmais detalhes")
    monkeypatch.setattr(fonte, "_conectar", cair)

    with pytest.raises(fonte.ErroFonte, match="falha ao ler o banco: server closed the connection unexpectedly$"):
        fonte.estacoes("MS")
    assert fonte.leituras_de_apoio(config.RECORTE, [], [], DIA, DIA) == []
    assert "a borda sai só com as do estado" in capsys.readouterr().out


# =====================================================
# O CEMADEN PELA FONTE "BANCO"
# =====================================================
CADASTRO_CEMADEN = pd.DataFrame({
    "codigo": ["500270402A", "500270403A", "500830502A", "411069001A"],
    "id_estacao": [7931, 7932, 7929, 1],
    "nome": ["UPA Aparecida", "Centro", "São Carlos", "Escola"],
    "municipio": ["Campo Grande", "Campo Grande", "Três Lagoas", "Curitiba"],
    "codibge": [5002704, 5002704, 5008305, 4106902], "uf": ["MS", "MS", "MS", "PR"],
    "latitude": [-20.52545, -20.46, -20.80873, -25.43], "longitude": [-54.59831, -54.62, -51.71331, -49.27],
    "tipo": "Pluviométrica", "instalada_em": pd.Timestamp("2015-04-01"),
    # A de Três Lagoas parou em 21/10 e não mandou mais nada
    "ultima_parada": pd.to_datetime(["2026-01-22 12:59", "2026-03-01 10:00", "2026-10-21 16:46", "2025-01-01 08:00"]),
    "ultima_remessa": pd.to_datetime(["2026-11-03 17:00", "2026-11-03 17:10", "2026-10-21 14:45", "2026-11-03 17:00"]),
})
# Leituras da UPA, em UTC: a das 23:10 da véspera cai na hora das 00:00; a das 03:40 (seca) e a das
# 04:00 na das 04:00, que fecha o dia de MS anterior; a das 04:10 já é do dia 13 em MS; chovendo, de
# 10 em 10 minutos
LEITURAS_CEMADEN = [("2026-10-12 23:10", 1.0), ("2026-10-13 03:40", 0.0), ("2026-10-13 04:00", 0.4),
                    ("2026-10-13 04:10", 0.2), ("2026-10-13 13:10", 2.4), ("2026-10-13 13:20", 0.6),
                    ("2026-10-13 14:00", 0.2)]


@pytest.fixture
def cemaden_no_banco(limpa, monkeypatch):
    monkeypatch.setattr(config, "FONTE_DADOS", "banco")
    monkeypatch.setattr(fonte, "_conectar", lambda: nullcontext(limpa))
    banco.gravar_cemaden_estacoes(limpa, CADASTRO_CEMADEN)
    banco.gravar_cemaden_chuva(limpa, pd.DataFrame({
        "codigo": "500270402A", "leitura_utc": pd.to_datetime([quando for quando, _ in LEITURAS_CEMADEN], utc=True),
        "chuva": [mm for _, mm in LEITURAS_CEMADEN]}))
    # A parada mandou antes do período
    banco.gravar_cemaden_chuva(limpa, pd.DataFrame({"codigo": ["500830502A"], "chuva": [5.0],
                                                    "leitura_utc": [pd.Timestamp("2026-10-01 12:00", tz="UTC")]}))
    return limpa


def test_as_estacoes_do_cemaden_tem_as_colunas_do_inmet_e_o_municipio_no_nome(cemaden_no_banco):
    estacoes = fonte.estacoes_cemaden("MS")

    assert list(estacoes.columns) == fonte.COLUNAS_ESTACOES_CEMADEN
    assert estacoes["Estação"].tolist() == ["CEMADEN · Campo Grande (Centro)", "CEMADEN · Campo Grande (UPA Aparecida)",
                                            "CEMADEN · Três Lagoas (São Carlos)"]
    assert estacoes["CD_SITUACAO"].tolist() == ["Operante", "Operante", "Parada"]   # a parada fica na lista
    assert estacoes.at[1, "VL_LATITUDE"] == -20.52545
    assert (estacoes["DT_INICIO_OPERACAO"] == pd.Timestamp("2015-04-01")).all()     # a instalação, para a referência


def test_cada_leitura_do_cemaden_entra_na_hora_que_termina_na_hora_cheia_seguinte(cemaden_no_banco):
    estacoes = fonte.estacoes_cemaden("MS")

    coletados = fonte.chuva_cemaden(estacoes[estacoes["CD_ESTACAO"] == "500270402A"], DIA, DIA)

    (estacao, dados), = coletados
    assert estacao["Estação"] == "CEMADEN · Campo Grande (UPA Aparecida)"
    assert len(dados) == 24 and dados["dt_utc"].iloc[0] == pd.Timestamp("2026-10-13 00:00", tz="UTC")
    chuva = dados.set_index(dados["dt_utc"].dt.hour)["CHUVA"]
    assert chuva[0] == 1.0                     # a das 23:10 da véspera
    assert chuva[4] == 0.4 and chuva[5] == 0.2
    assert chuva[14] == 3.2                    # 13:10 + 13:20 + 14:00
    assert np.isnan(chuva[6])                  # sem leitura é sem dado, e não 0 mm
    assert {"CD_ESTACAO", "DC_NOME", "UF", "VL_LATITUDE", "VL_LONGITUDE", "DT_MEDICAO", "HR_MEDICAO",
            "dt_local"} <= set(dados.columns)


def test_o_dia_de_ms_soma_a_chuva_do_cemaden_como_a_do_inmet(cemaden_no_banco):
    estacoes = fonte.estacoes_cemaden("MS")
    (_, dados), = fonte.chuva_cemaden(estacoes[estacoes["CD_ESTACAO"] == "500270402A"], DIA, DIA)
    dia_em_ms = datetime(2026, 10, 13, 4, tzinfo=timezone.utc)   # 00:00 de 13/10 em MS

    # A hora das 04:00 UTC (as leituras das 03:40 e das 04:00) é do dia 12 em MS
    assert calculos.acumulado_chuva(dados, dia_em_ms, dia_em_ms + timedelta(days=1)) == 3.4


def test_a_estacao_do_cemaden_sem_leitura_no_periodo_fica_de_fora_com_aviso(cemaden_no_banco, capsys):
    coletados = fonte.chuva_cemaden(fonte.estacoes_cemaden("MS"), DIA, DIA)

    assert [estacao["CD_ESTACAO"] for estacao, _ in coletados] == ["500270402A"]
    assert ("CEMADEN: 1 de 3 estações com leitura no período; sem leitura (2): CEMADEN · Campo Grande (Centro), "
            "CEMADEN · Três Lagoas (São Carlos)") in capsys.readouterr().out


def test_com_a_fonte_apis_nao_ha_cemaden_e_o_banco_nem_e_aberto(monkeypatch):
    monkeypatch.setattr(fonte, "_conectar", lambda: pytest.fail("não devia abrir o banco"))

    assert fonte.estacoes_cemaden("MS").empty
    assert list(fonte.estacoes_cemaden("MS").columns) == fonte.COLUNAS_ESTACOES_CEMADEN
    assert fonte.chuva_cemaden(CADASTRO_CEMADEN.rename(columns={"codigo": "CD_ESTACAO"}), DIA, DIA) == []


def test_os_nomes_do_cemaden_se_separam_dos_do_inmet_numa_lista_que_junta_as_duas_redes():
    nomes = ["Campo Grande", "CEMADEN · Bonito (Centro)", float("nan"), "Cemaden sem o prefixo"]

    assert fonte.do_cemaden(nomes) == ["CEMADEN · Bonito (Centro)"]
    assert fonte.do_cemaden(pd.Index(["Campo Grande", "Dourados"])) == []


# =====================================================
# A ANA PELA FONTE "BANCO"
# =====================================================
def _cadastro_ana(*estacoes) -> pd.DataFrame:
    colunas = ["codigo", "nome", "tipo", "uf", "municipio", "rio", "latitude", "longitude"]
    tabela = pd.DataFrame(estacoes, columns=colunas)
    return tabela.assign(bacia="RIO PARANÁ", sub_bacia=None, altitude=np.nan, area_drenagem=np.nan, operadora="SGB-CPRM",
                         responsavel="ANA", operando=True, telemetrica_desde=pd.Timestamp("2014-05-01"),
                         atualizada_na_ana=pd.Timestamp("2026-04-07"))


# Em MS: um pluviômetro de 15 em 15 minutos, um piezômetro (com pluviômetro; a cota é a da água no
# subsolo), Coxim (fluviométrica com pluviômetro) e os dois códigos de uma PCH (a série vem só no
# fluviométrico, e sem chuva). Em MG, duas fluviométricas de mesmo nome, a 2 km uma da outra. No
# Paraná, uma pluviométrica que nunca mandou nada
CADASTRO_ANA = _cadastro_ana(
    (2152000, "PORTO VELHO", "Pluviometrica", "MS", "TRÊS LAGOAS", None, -21.0, -51.8),
    (2155004, "PZ_NIOAQUE", "Pluviometrica", "MS", "NIOAQUE", None, -21.14, -55.83),
    (66870000, "COXIM", "Fluviometrica", "MS", "COXIM", "RIO TAQUARI", -18.51, -54.76),
    (63001550, "PCH PORTO DAS PEDRAS BARRAMENTO", "Fluviometrica", "MS", "ÁGUA CLARA", "RIO SUCURIÚ", -19.1, -52.6),
    (1952020, "PCH PORTO DAS PEDRAS BARRAMENTO", "Pluviometrica", "MS", "ÁGUA CLARA", None, -19.1, -52.6),
    (60925001, "PONTE SÃO DOMINGOS", "Fluviometrica", "MG", "LIMEIRA DO OESTE", "RIO PARANAÍBA", -19.208, -50.663),
    (60927010, "PONTE SÃO DOMINGOS", "Fluviometrica", "MG", "LIMEIRA DO OESTE", "RIO SÃO DOMINGOS", -19.221, -50.677),
    (2353004, "PORTO SÃO JOSÉ", "Pluviometrica", "PR", "SÃO PEDRO DO PARANÁ", None, -22.71, -53.18),
)
# (código, hora UTC, chuva, situação da chuva, cota, situação da cota, vazão, situação da vazão)
LEITURAS_ANA = [
    # A das 23:15 da véspera cai na hora das 00:00; das 13:15 às 14:00, na das 14:00; às 15:30 a ANA
    # marcou uma leitura de ruim (2), e a hora das 16:00 fica sem dado; a das 16:15, seca, é 0 mm
    (2152000, "2026-10-12 23:15", 1.0, 0, None, None, None, None),
    (2152000, "2026-10-13 13:15", 0.4, 0, None, None, None, None),
    (2152000, "2026-10-13 13:30", 0.6, 0, None, None, None, None),
    (2152000, "2026-10-13 13:45", 0.0, 0, None, None, None, None),
    (2152000, "2026-10-13 14:00", 0.2, 0, None, None, None, None),
    (2152000, "2026-10-13 15:15", 2.0, 0, None, None, None, None),
    (2152000, "2026-10-13 15:30", 50.0, 2, None, None, None, None),
    (2152000, "2026-10-13 16:15", 0.0, 0, None, None, None, None),
    (2155004, "2026-10-13 10:00", 0.0, 0, -700.0, 0, None, None),
    # Às 12:15 a cota de Coxim é suspeita (1) e a vazão é boa; às 12:30 não veio nem cota nem vazão
    (66870000, "2026-10-13 12:00", 3.0, 0, 380.0, 0, 650.5, 0),
    (66870000, "2026-10-13 12:15", 0.0, 0, 381.0, 1, 651.0, 0),
    (66870000, "2026-10-13 12:30", 0.0, 0, None, None, None, None),
    (63001550, "2026-10-13 10:00", None, None, 250.0, 0, 12.3, 0),
    # As de MG, uma semana depois
    (60925001, "2026-10-20 10:00", None, None, 310.0, 0, None, None),
    (60927010, "2026-10-20 10:00", None, None, 120.0, 0, None, None),
]


@pytest.fixture
def ana_no_banco(limpa, monkeypatch):
    monkeypatch.setattr(config, "FONTE_DADOS", "banco")
    monkeypatch.setattr(fonte, "_conectar", lambda: nullcontext(limpa))
    banco.gravar_ana_estacoes(limpa, CADASTRO_ANA)
    leituras = pd.DataFrame(LEITURAS_ANA, columns=["codigo", "leitura_utc", "chuva", "chuva_situacao", "cota",
                                                   "cota_situacao", "vazao", "vazao_situacao"])
    leituras["leitura_utc"] = pd.to_datetime(leituras["leitura_utc"], utc=True)
    for medida in ("chuva", "cota", "vazao"):
        leituras[medida] = leituras[medida].astype(float)
        leituras[f"{medida}_situacao"] = leituras[f"{medida}_situacao"].astype("Int16")
    banco.gravar_ana_leituras(limpa, leituras)
    return limpa


def test_as_estacoes_da_ana_tem_as_colunas_do_inmet_e_o_municipio_no_nome(ana_no_banco):
    estacoes = fonte.estacoes_ana()

    assert list(estacoes.columns) == fonte.COLUNAS_ESTACOES_ANA
    # Em ordem de nome, só as que mandaram alguma leitura: sem o código pluviométrico da PCH e sem a do
    # Paraná. As de mesmo nome em MG ganham o código no fim
    assert estacoes["Estação"].tolist() == [
        "ANA · Água Clara (PCH Porto das Pedras Barramento)", "ANA · Coxim",
        "ANA · Limeira do Oeste (Ponte São Domingos) · 60925001", "ANA · Limeira do Oeste (Ponte São Domingos) · 60927010",
        "ANA · PZ Nioaque", "ANA · Três Lagoas (Porto Velho)"]
    coxim = estacoes.set_index("CD_ESTACAO").loc["66870000"]   # o código é texto, como o do INMET
    assert (coxim["TIPO"], coxim["RIO"], coxim["MUNICIPIO"], coxim["CD_SITUACAO"]) == \
        ("Fluviometrica", "Rio Taquari", "Coxim", "Operante")
    assert coxim["DT_INICIO_OPERACAO"] == pd.Timestamp("2014-05-01")
    assert fonte.estacoes_ana("MG")["CD_ESTACAO"].tolist() == ["60925001", "60927010"]
    assert fonte.estacoes_ana("PR").empty


def test_a_chuva_da_ana_entra_na_hora_que_termina_na_hora_cheia_seguinte_e_so_a_leitura_boa(ana_no_banco):
    estacoes = fonte.estacoes_ana()

    (estacao, dados), = fonte.chuva_ana(estacoes[estacoes["CD_ESTACAO"] == "2152000"], DIA, DIA)

    assert estacao["Estação"] == "ANA · Três Lagoas (Porto Velho)"
    assert len(dados) == 24 and dados["dt_utc"].iloc[0] == pd.Timestamp("2026-10-13 00:00", tz="UTC")
    chuva = dados.set_index(dados["dt_utc"].dt.hour)["CHUVA"]
    assert chuva[0] == 1.0                     # a das 23:15 da véspera
    assert chuva[14] == 1.2                    # 13:15 + 13:30 + 13:45 + 14:00
    assert np.isnan(chuva[16])                 # com a leitura ruim, a hora fica sem dado, e não com 2 mm
    assert chuva[17] == 0.0                    # seca é 0 mm
    assert np.isnan(chuva[6])                  # sem leitura é sem dado
    assert {"CD_ESTACAO", "DC_NOME", "UF", "VL_LATITUDE", "VL_LONGITUDE", "DT_MEDICAO", "HR_MEDICAO",
            "dt_local"} <= set(dados.columns)
    dia_em_ms = datetime(2026, 10, 13, 4, tzinfo=timezone.utc)
    assert calculos.acumulado_chuva(dados, dia_em_ms, dia_em_ms + timedelta(days=1)) == 1.2


def test_fica_de_fora_a_estacao_da_ana_sem_chuva_no_periodo(ana_no_banco, capsys):
    coletados = fonte.chuva_ana(fonte.estacoes_ana(), DIA, DIA)

    # A PCH e as de MG mandam só cota e vazão
    assert [estacao["CD_ESTACAO"] for estacao, _ in coletados] == ["66870000", "2155004", "2152000"]
    assert "ANA: 3 de 6 estações com chuva no período" in capsys.readouterr().out


def test_o_rio_da_ana_traz_a_cota_e_a_vazao_boas_e_so_das_fluviometricas(ana_no_banco, capsys):
    coletados = fonte.rio_ana(fonte.estacoes_ana(), DIA, DIA + timedelta(days=1))

    # O piezômetro tem cota, mas é a da água no subsolo; as de MG não têm leitura neste dia
    assert [estacao["CD_ESTACAO"] for estacao, _ in coletados] == ["63001550", "66870000"]
    coxim = coletados[1][1]
    assert coxim["dt_utc"].tolist() == pd.to_datetime(["2026-10-13 12:00", "2026-10-13 12:15"], utc=True).tolist()
    assert coxim["COTA"].iloc[0] == 380.0 and np.isnan(coxim["COTA"].iloc[1])   # a suspeita fica sem dado
    assert coxim["VAZAO"].tolist() == [650.5, 651.0]
    assert coxim["dt_local"].iloc[0] == pd.Timestamp("2026-10-13 08:00", tz=config.FUSO_MS)
    assert "ANA: 2 de 4 fluviométricas com cota ou vazão no período" in capsys.readouterr().out


def test_as_cotas_de_referencia_vem_na_ordem_do_quadro_com_o_codigo_em_texto(ana_no_banco):
    # A carga do esquema, e uma estação que a equipe pôs sem nome nem ordem
    ana_no_banco.execute("INSERT INTO ana_cota_referencia (codigo, nome, rio, alerta) VALUES (3, '  ', '', 300)")
    ana_no_banco.commit()
    try:
        cotas = fonte.cotas_de_referencia()
    finally:
        ana_no_banco.execute("DELETE FROM ana_cota_referencia WHERE codigo = 3")
        ana_no_banco.commit()

    assert list(cotas.columns) == fonte.COLUNAS_COTAS_DE_REFERENCIA
    assert cotas["CD_ESTACAO"].tolist()[:2] == ["66650000", "66710000"] and cotas["CD_ESTACAO"].iloc[-1] == "3"
    coxim = cotas.set_index("CD_ESTACAO").loc["66870000"]
    assert (coxim["NOME"], coxim["RIO"], coxim["ESTIAGEM"], coxim["ALERTA"], coxim["EMERGENCIA"]) == (
        "Coxim", "Rio Taquari", 350.0, 400.0, 500.0)
    assert pd.isna(cotas["NOME"].iloc[-1]) and pd.isna(cotas["RIO"].iloc[-1])


def test_lendo_das_apis_nao_ha_cotas_de_referencia(monkeypatch):
    monkeypatch.setattr(config, "FONTE_DADOS", "apis")

    vazia = fonte.cotas_de_referencia()
    assert vazia.empty and list(vazia.columns) == fonte.COLUNAS_COTAS_DE_REFERENCIA


@pytest.mark.parametrize("municipio, nome, esperado", [
    ("TRÊS LAGOAS", "PORTO VELHO", "ANA · Três Lagoas (Porto Velho)"),
    ("COXIM", "COXIM", "ANA · Coxim"),
    ("LADÁRIO", "LADÁRIO (BASE NAVAL)", "ANA · Ladário (Base Naval)"),
    ("MIRANDA", "ESTRADA MT-738", "ANA · Miranda (Estrada MT-738)"),
    ("DIAMANTE DO NORTE", "PZ_DIAMANTE DO NORTE/PR", "ANA · PZ Diamante do Norte/PR"),
    ("BONITO", "FAZENDA BONITOLÂNDIA", "ANA · Bonito (Fazenda Bonitolândia)"),   # Bonito não é Bonitolândia
    ("BARÃO DE MELGAÇO", "POUSADA TAIAMÃ  (Ex-Porto Jofre)", "ANA · Barão de Melgaço (Pousada Taiamã, Ex-Porto Jofre)"),
    (None, "UHE ILHA SOLTEIRA II", "ANA · UHE Ilha Solteira II"),
])
def test_o_nome_da_ana_sai_das_maiusculas_mas_guarda_as_siglas(municipio, nome, esperado):
    assert fonte._nome_ana(municipio, nome) == esperado


def test_a_regua_que_nunca_passou_de_zero_com_os_dias_bastantes_e_a_sem_pluviometro(ana_no_banco):
    # O PZ Nioaque só mandou 0,0 mm, num dia; Três Lagoas e Coxim choveram, e a PCH não manda chuva
    assert fonte.ana_sem_pluviometro(dias=1) == {"2155004"}
    assert fonte.ana_sem_pluviometro(dias=2) == set()             # com menos dias, pode ser só a seca
    assert fonte.ana_sem_pluviometro() == set()                   # os 30 dias de config.ANA_SEM_PLUVIOMETRO_DIAS


def test_com_a_fonte_apis_nao_ha_ana_e_o_banco_nem_e_aberto(monkeypatch):
    monkeypatch.setattr(fonte, "_conectar", lambda: pytest.fail("não devia abrir o banco"))
    estacoes = CADASTRO_ANA.rename(columns={"codigo": "CD_ESTACAO", "tipo": "TIPO"})

    assert fonte.estacoes_ana().empty and list(fonte.estacoes_ana().columns) == fonte.COLUNAS_ESTACOES_ANA
    assert fonte.chuva_ana(estacoes, DIA, DIA) == [] and fonte.rio_ana(estacoes, DIA, DIA) == []
    assert fonte.ana_sem_pluviometro() == set() and not fonte.tem_ana()


def test_os_nomes_da_ana_se_separam_dos_das_outras_redes():
    assert fonte.do_ana(["Coxim", "ANA · Coxim", "CEMADEN · Coxim (Centro)", None]) == ["ANA · Coxim"]


# =====================================================
# A PREVISÃO PELA FONTE "BANCO"
# =====================================================
RODADAS = [datetime(2026, 10, 13, 12, tzinfo=timezone.utc), datetime(2026, 10, 14, 0, tzinfo=timezone.utc)]


def prevista(pontos: list[str], modelo: str, rodada: datetime) -> pd.DataFrame:
    horas = pd.date_range(rodada, periods=2, freq="h")
    return pd.DataFrame([{"modelo": modelo, "rodada_utc": pd.Timestamp(rodada), "ponto": ponto,
                          "latitude": -20.0, "longitude": -54.0, "hora_prevista_utc": hora,
                          **{coluna: 1.0 for coluna in openmeteo.VARIAVEIS.values()}}
                         for ponto in pontos for hora in horas])


@pytest.fixture
def previsao_no_banco(limpa, monkeypatch):
    monkeypatch.setattr(config, "FONTE_DADOS", "banco")
    monkeypatch.setattr(fonte, "_conectar", lambda: nullcontext(limpa))
    for rodada in RODADAS:
        banco.gravar_previsao(limpa, prevista(["A702", "A703", "A704"], "ecmwf_ifs025", rodada), "estacao")
    banco.gravar_previsao(limpa, prevista(["A702"], "gfs_seamless", RODADAS[0]), "estacao")
    semanal = pd.DataFrame([{"modelo": config.MODELO_SEMANAS, "rodada_utc": pd.Timestamp(RODADAS[1]), "ponto": ponto,
                             "latitude": -20.0, "longitude": -54.0, "semana": datetime(2026, 10, 19).date(),
                             **{coluna: 0.5 for coluna in openmeteo.VARIAVEIS_SEMANAIS.values()}}
                            for ponto in ("A702", "A703")])
    banco.gravar_semanas(limpa, semanal, "estacao")
    return limpa


def test_a_rodada_da_previsao_no_banco_e_a_ultima_guardada_de_cada_modelo(previsao_no_banco):
    assert fonte.rodadas_da_previsao("estacao", config.MODELOS_PREVISAO) == {
        "ecmwf_ifs025": RODADAS[1], "gfs_seamless": RODADAS[0]}      # o ICON não tem rodada
    assert fonte.rodada_das_semanas("estacao") == RODADAS[1]
    assert fonte.rodada_das_semanas("grade") is None
    assert fonte.origem_da_previsao() == "o banco"


def test_a_previsao_do_banco_traz_a_rodada_pedida_so_nos_pontos_pedidos(previsao_no_banco):
    pedidos = pd.DataFrame({"ponto": ["A702", "A704"]})
    tabela = fonte.previsao("estacao", pedidos, "ecmwf_ifs025", RODADAS[0])
    assert list(tabela.columns) == openmeteo.COLUNAS_HORARIAS
    assert sorted(tabela["ponto"].unique()) == ["A702", "A704"]
    assert set(tabela["rodada_utc"]) == {pd.Timestamp(RODADAS[0])} and len(tabela) == 4
    semanas = fonte.semanas("estacao", pedidos, RODADAS[1])
    assert semanas["ponto"].tolist() == ["A702"] and list(semanas.columns) == openmeteo.COLUNAS_SEMANAIS


# A rodada das 12Z de 23/12 começa às 08:00 de MS; a das 00Z, às 20:00 da véspera
DOZE_Z = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
PEDIDO = pd.DataFrame({"ponto": ["A702"]})


def rodada_do_monan(rodada, valor, saidas=17):
    # De 3 em 3 horas, com a chuva da primeira saída vazia, como o cliente do CPTEC devolve
    horas = [pd.Timestamp(rodada) + pd.Timedelta(hours=3 * passo) for passo in range(saidas)]
    tabela = pd.DataFrame([{"modelo": config.MODELO_MONAN, "rodada_utc": pd.Timestamp(rodada), "ponto": "A702",
                            "latitude": -20.0, "longitude": -54.0, "hora_prevista_utc": hora,
                            **{coluna: valor for coluna in openmeteo.VARIAVEIS.values()}} for hora in horas])
    tabela.loc[0, "chuva"] = np.nan
    return tabela[openmeteo.COLUNAS_HORARIAS]


@pytest.fixture
def monan_no_banco(limpa, monkeypatch):
    monkeypatch.setattr(config, "FONTE_DADOS", "banco")
    monkeypatch.setattr(fonte, "_conectar", lambda: nullcontext(limpa))
    banco.gravar_previsao(limpa, rodada_do_monan(DOZE_Z, 2.0), "estacao")
    return limpa


@pytest.mark.parametrize("horas_antes", [12, 24])
def test_o_comeco_do_dia_do_monan_vem_da_rodada_anterior(monan_no_banco, horas_antes):
    anterior = DOZE_Z - timedelta(hours=horas_antes)
    banco.gravar_previsao(monan_no_banco, rodada_do_monan(anterior, 1.0), "estacao")

    tabela = fonte.previsao("estacao", PEDIDO, config.MODELO_MONAN, DOZE_Z)

    assert list(tabela.columns) == openmeteo.COLUNAS_HORARIAS
    assert set(tabela["rodada_utc"]) == {pd.Timestamp(DOZE_Z)}
    horas = tabela["hora_prevista_utc"]
    assert horas.is_monotonic_increasing and horas.is_unique and horas.iloc[0] == pd.Timestamp(anterior)
    antes, na_rodada = tabela[horas < DOZE_Z], tabela[horas == DOZE_Z].iloc[0]
    assert set(antes["temperatura"]) == {1.0}
    # Na hora da rodada, só a chuva é da anterior: o resto já é o da rodada nova
    assert (na_rodada["temperatura"], na_rodada["chuva"]) == (2.0, 1.0)
    assert set(tabela.loc[horas > DOZE_Z, "chuva"]) == {2.0}
    dias = openmeteo.diario(tabela).set_index("dia_previsto")
    # Hoje: as saídas das 02:00, 05:00 e 08:00 da anterior (1 mm cada) e as cinco seguintes (2 mm cada)
    hoje = datetime(2026, 12, 23).date()
    assert (dias.loc[hoje, "horas"], dias.loc[hoje, "chuva"]) == (24, 13.0)


def test_sem_a_rodada_anterior_o_monan_fica_como_veio(monan_no_banco):
    tabela = fonte.previsao("estacao", PEDIDO, config.MODELO_MONAN, DOZE_Z)
    assert len(tabela) == 17 and tabela["hora_prevista_utc"].iloc[0] == pd.Timestamp(DOZE_Z)
    assert np.isnan(tabela["chuva"].iloc[0])


def test_a_grade_da_previsao_e_a_do_banco_ou_a_da_busca_sob_demanda(monkeypatch):
    monkeypatch.setattr(openmeteo, "pontos_da_grade", lambda recorte=config.RECORTE, passo=None: passo)
    assert (fonte.pontos_da_grade(), fonte.pontos_da_grade_semanal()) == (0.5, 0.5)
    monkeypatch.setattr(config, "FONTE_DADOS", "banco")
    assert (fonte.pontos_da_grade(), fonte.pontos_da_grade_semanal()) == (0.25, 0.5)
