"""O cliente do MONAN: as rodadas do CPTEC, a leitura do recorte por faixas de bytes e as contas."""
import threading
from datetime import datetime, timedelta, timezone

import h5py
import numpy as np
import pandas as pd
import pytest

from modulos import monan, openmeteo

RODADA = datetime(2026, 12, 21, 0, tzinfo=timezone.utc)
PASTA = f"{monan.config.URL_MONAN}/2026/12/21/00/"
CTL = "MONAN_DIAG_G_POS_GFS_2026122100_2026122100.00.00.x5898242L55.nc.template.ctl"


def nome_da_saida(hora: datetime) -> str:
    return f"MONAN_DIAG_G_POS_GFS_2026122100_{hora:%Y%m%d%H}.00.00.x5898242L55.nc"


def linha(nome: str, quando: str, tamanho: str) -> str:
    return (f'<tr class="odd"><td class="indexcolicon"><img src="/icons/unknown.gif" alt="[   ]"></td>'
            f'<td class="indexcolname"><a href="{nome}">{nome}</a></td><td class="indexcollastmod">{quando}  </td>'
            f'<td class="indexcolsize">{tamanho}</td><td class="indexcoldesc">&nbsp;</td></tr>')


class Resposta:
    def __init__(self, status_code=200, text="", content=b"", headers=None):
        self.status_code, self.text, self.content, self.headers = status_code, text, content, headers or {}

    def close(self):
        pass


# =====================================================
# AS RODADAS
# =====================================================
@pytest.fixture
def servidor(monkeypatch):
    # O CPTEC de mentira: a pasta da rodada das 00Z de 21/12, com três saídas e o .ctl
    saidas = [RODADA + timedelta(hours=3 * indice) for indice in range(3)]
    estado = {"linhas": [linha(CTL, "2026-12-21 09:30", " 32K")]
                        + [linha(nome_da_saida(hora), "2026-12-21 09:29", "5.1G") for hora in saidas],
              "ctl": "dset ^x.nc\ntdef 3 linear 00Z21DEC2026 180mn\nvars 2\n", "pedidos": []}

    def pedir(url, sessao=None, **kwargs):
        estado["pedidos"].append(url)
        if url == PASTA:
            return Resposta(text="<table>" + "\n".join(estado["linhas"]) + "</table>")
        if url == PASTA + CTL:
            return Resposta(text=estado["ctl"])
        return None

    monkeypatch.setattr(monan, "_pedir", pedir)
    return estado


def test_a_rodada_inteira_vem_com_as_saidas_na_ordem(servidor):
    rodada = monan.pronta(RODADA, datetime(2026, 12, 21, 10, tzinfo=timezone.utc))
    assert [hora.hour for hora, _ in rodada.saidas] == [0, 3, 6]
    assert rodada.saidas[1][1] == PASTA + nome_da_saida(RODADA + timedelta(hours=3))


def test_espera_a_margem_depois_do_ctl(servidor):
    assert monan.pronta(RODADA, datetime(2026, 12, 21, 9, 35, tzinfo=timezone.utc)) is None
    assert monan.pronta(RODADA, datetime(2026, 12, 21, 9, 40, tzinfo=timezone.utc)) is not None


def test_sem_o_ctl_a_rodada_ainda_esta_chegando(servidor):
    servidor["linhas"].pop(0)
    assert monan.pronta(RODADA, datetime(2026, 12, 22, tzinfo=timezone.utc)) is None


def test_falta_uma_saida_do_ctl(servidor):
    servidor["ctl"] = servidor["ctl"].replace("tdef 3", "tdef 4")
    assert monan.pronta(RODADA, datetime(2026, 12, 22, tzinfo=timezone.utc)) is None


def test_uma_saida_pela_metade(servidor):
    servidor["linhas"][2] = servidor["linhas"][2].replace("5.1G", "1.2G")
    assert monan.pronta(RODADA, datetime(2026, 12, 22, tzinfo=timezone.utc)) is None


def test_o_passo_que_nao_e_de_3_horas_e_erro(servidor):
    servidor["ctl"] = servidor["ctl"].replace("180mn", "60mn")
    with pytest.raises(monan.ErroMONAN, match="60 em 60 min"):
        monan.pronta(RODADA, datetime(2026, 12, 22, tzinfo=timezone.utc))


def test_a_mais_recente_volta_ate_achar_uma_inteira(servidor):
    # Às 20h de 21/12, a das 12Z ainda não existe: fica a das 00Z
    assert monan.rodada_mais_recente(datetime(2026, 12, 21, 20, tzinfo=timezone.utc)) == RODADA
    assert servidor["pedidos"][0].endswith("/2026/12/21/12/")


def test_as_candidatas_sao_as_00z_e_12z_para_tras():
    candidatas = monan.candidatas(datetime(2026, 12, 21, 11, 59, tzinfo=timezone.utc))
    assert candidatas[:3] == [RODADA, RODADA - timedelta(hours=12), RODADA - timedelta(days=1)]
    assert len(candidatas) == 2 * monan.DIAS_PROCURADOS + 1


def test_o_tamanho_da_lista():
    assert monan._tamanho("5.1G") == pytest.approx(5.1 * 1024 ** 3)
    assert (monan._tamanho(" 32K"), monan._tamanho("  - "), monan._tamanho("17")) == (32 * 1024, 0, 17)


# =====================================================
# A LEITURA POR FAIXAS DE BYTES
# =====================================================
class Sessao:
    # Um servidor de arquivos de mentira que responde às faixas como o Apache do CPTEC
    def __init__(self, dados: bytes, ignora_faixas=False):
        self.dados, self.ignora_faixas, self.pedidos = dados, ignora_faixas, []

    def get(self, url, timeout=None, headers=None, stream=False):
        faixas = (headers or {}).get("Range", "")
        self.pedidos.append(faixas)
        total = len(self.dados)
        if self.ignora_faixas or not faixas:
            return Resposta(200, content=self.dados)
        pedacos = [tuple(int(numero) for numero in faixa.split("-")) for faixa in faixas.removeprefix("bytes=").split(",")]
        if len(pedacos) == 1:
            comeco, fim = pedacos[0]
            return Resposta(206, content=self.dados[comeco:fim + 1],
                            headers={"Content-Range": f"bytes {comeco}-{fim}/{total}"})
        corpo = b""
        for comeco, fim in pedacos:
            corpo += (f"\r\n--LIMITE\r\nContent-Type: application/x-netcdf\r\n"
                      f"Content-Range: bytes {comeco}-{fim}/{total}\r\n\r\n").encode() + self.dados[comeco:fim + 1]
        corpo += b"\r\n--LIMITE--\r\n"
        return Resposta(206, content=corpo, headers={"Content-Type": "multipart/byteranges; boundary=LIMITE"})


@pytest.fixture
def arquivo(tmp_path):
    # Uma saída pequena, como as do CPTEC (float32 em blocos, sem compressão), de 40 × 60 pontos em
    # blocos de 16 × 32: a janela cruza quatro blocos
    caminho = tmp_path / "saida.nc"
    gerador = np.random.default_rng(7)
    campos = {nome: gerador.normal(size=(1, 40, 60)).astype("<f4") for nome in monan.VARIAVEIS_DO_ARQUIVO}
    campos["t2m"][0, 12, 25] = 9.96921e36   # o ponto sem valor
    with h5py.File(caminho, "w") as saida:
        for nome, valores in campos.items():
            saida.create_dataset(nome, data=valores, chunks=(1, 16, 32))
    return caminho.read_bytes(), campos


def test_le_so_a_janela_e_igual_ao_arquivo(arquivo, monkeypatch):
    dados, campos = arquivo
    sessao = Sessao(dados)
    monkeypatch.setattr(monan.requests, "Session", lambda: sessao)
    janela = monan.Janela(slice(10, 30), slice(20, 50))
    lidos = monan._ler_saida("http://cptec/saida.nc", janela, threading.local())
    for nome, valores in campos.items():
        esperado = valores[0, 10:30, 20:50]
        if nome == "t2m":
            esperado = np.where(esperado > 1e30, np.nan, esperado)
        np.testing.assert_array_equal(lidos[nome], esperado)
    assert np.isnan(lidos["t2m"][2, 5])
    # Um pedido de várias faixas para os bytes da janela, e não um por linha
    assert sum("," in pedido for pedido in sessao.pedidos) >= 1
    assert len(sessao.pedidos) < 20


def test_o_arquivo_inteiro_em_vez_das_faixas_e_erro(arquivo, monkeypatch):
    monkeypatch.setattr(monan.requests, "Session", lambda: Sessao(arquivo[0], ignora_faixas=True))
    with pytest.raises(monan.ErroMONAN, match="faixas de bytes"):
        monan._ler_saida("http://cptec/saida.nc", monan.Janela(slice(10, 30), slice(20, 50)), threading.local())


def test_a_variavel_comprimida_e_erro(tmp_path, monkeypatch):
    caminho = tmp_path / "saida.nc"
    with h5py.File(caminho, "w") as saida:
        for nome in monan.VARIAVEIS_DO_ARQUIVO:
            saida.create_dataset(nome, data=np.zeros((1, 40, 60), "<f4"), chunks=(1, 16, 32), compression="gzip")
    monkeypatch.setattr(monan.requests, "Session", lambda: Sessao(caminho.read_bytes()))
    with pytest.raises(monan.ErroMONAN, match="sem compressão"):
        monan._ler_saida("http://cptec/saida.nc", monan.Janela(slice(10, 30), slice(20, 50)), threading.local())


def test_a_janela_do_estado_cobre_ms():
    janela = monan.janela_do_estado()
    latitudes = -90 + monan.GRADE * np.arange(janela.linhas.start, janela.linhas.stop)
    longitudes = monan.GRADE * np.arange(janela.colunas.start, janela.colunas.stop) - 360
    grade = openmeteo.pontos_da_grade(passo=monan.GRADE)
    assert latitudes.min() < grade["latitude"].min() and grade["latitude"].max() < latitudes.max()
    assert longitudes.min() < grade["longitude"].min() and grade["longitude"].max() < longitudes.max()


# =====================================================
# AS CONTAS
# =====================================================
def test_a_umidade_e_o_orvalho():
    # 30 °C, 1000 hPa e 15 g/kg: a pressão de vapor é de 2.390 Pa, e a de saturação, de 4.237 Pa
    assert monan.umidade_relativa(np.array(303.15), np.array(0.015), np.array(100000.0)) == pytest.approx(56.4, abs=0.1)
    assert monan.ponto_de_orvalho(np.array(0.015), np.array(100000.0)) == pytest.approx(20.4, abs=0.1)
    assert monan.umidade_relativa(np.array(283.15), np.array(0.02), np.array(100000.0)) == 100


def test_a_chuva_de_cada_intervalo_soma_a_acumulada():
    acumulada = np.array([[0.0], [0.04], [1.26], [1.26], [7.37]])
    intervalos = monan.chuva_dos_intervalos(acumulada)
    assert np.isnan(intervalos[0, 0])
    assert intervalos[1:, 0].tolist() == [0.0, 1.3, 0.0, 6.1]
    assert np.nansum(intervalos) == pytest.approx(7.4)


def test_a_chuva_nao_fica_negativa():
    assert monan.chuva_dos_intervalos(np.array([[0.0], [2.0], [1.9]]))[2, 0] == 0


def campos_de_teste(valores_por_variavel):
    janela = monan.Janela(slice(700, 703), slice(3040, 3043))   # -20,0 a -19,8 e -56,0 a -55,8
    horas = pd.date_range(RODADA, periods=2, freq="3h")
    valores = {nome: np.broadcast_to(np.asarray(valores_por_variavel.get(nome, 0.0), dtype=float), (2, 3, 3)).copy()
               for nome in monan.VARIAVEIS_DO_ARQUIVO}
    return monan.Campos(RODADA, horas, janela, valores)


def test_o_ponto_da_grade_leva_o_valor_dele_e_a_estacao_a_bilinear():
    t2m = np.array([[300.0, 301.0, 302.0], [303.0, 304.0, 305.0], [306.0, 307.0, 308.0]]) + 273.15 - 300
    campos = campos_de_teste({"t2m": t2m, "q2": 0.01, "surface_pressure": 100000.0})
    pontos = pd.DataFrame({"ponto": ["-19.90;-55.90", "A000"], "latitude": [-19.9, -19.95], "longitude": [-55.9, -55.85]})
    resultado = monan.tabela(campos, pontos)
    assert list(resultado.columns) == openmeteo.COLUNAS_HORARIAS
    # A estação no meio de quatro pontos: (1 + 2 + 4 + 5) / 4
    assert resultado.groupby("ponto")["temperatura"].first().to_dict() == {"-19.90;-55.90": 4.0, "A000": 3.0}
    assert resultado["rajada"].isna().all() and (resultado["modelo"] == "monan").all()
    assert resultado["hora_prevista_utc"].dt.hour.tolist() == [0, 3, 0, 3]


def test_a_direcao_e_de_onde_o_vento_sopra():
    pontos = pd.DataFrame({"ponto": ["p"], "latitude": [-19.9], "longitude": [-55.9]})
    de_oeste = monan.tabela(campos_de_teste({"u10": 5.0, "v10": 0.0}), pontos).iloc[0]
    de_norte = monan.tabela(campos_de_teste({"u10": 0.0, "v10": -2.0}), pontos).iloc[0]
    assert (de_oeste["direcao"], de_oeste["vento"]) == (270, 18.0)
    assert (de_norte["direcao"], de_norte["vento"]) == (0, 7.2)


def test_o_ponto_fora_da_janela_e_erro():
    pontos = pd.DataFrame({"ponto": ["longe"], "latitude": [-10.0], "longitude": [-55.9]})
    with pytest.raises(monan.ErroMONAN, match="fora da janela"):
        monan.tabela(campos_de_teste({}), pontos)
