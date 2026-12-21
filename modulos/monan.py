"""Acesso ao MONAN, o modelo do INPE, direto do servidor de dados do CPTEC.

É o cliente da terceira fonte da previsão, ao lado do openmeteo.py e com o mesmo papel: devolver a
tabela horária das nossas colunas (openmeteo.COLUNAS_HORARIAS), sem conta de produto. Decidido com a
equipe em 21/12/2026: guardar como vem, de 3 em 3 horas, sem interpolar no tempo; na grade de 0,1° do
modelo; e sem rajada, que o MONAN não dá.

O que o servidor tem, visto em 21/12/2026:
- uma pasta por rodada, AAAA/MM/DD/HH, só das 00Z (11 dias) e das 12Z (5 dias), desde 02/2026;
- um arquivo por saída, de 3 em 3 horas: NetCDF4 (HDF5) da grade global de 0,1°, sem compressão, em
  blocos de 601 × 1201 pontos, com ~5,1 GB cada;
- um .ctl do GrADS, gravado junto com o último arquivo: é ele que diz quantas saídas a rodada tem;
- a rodada das 00Z chega às ~06:30 UTC (às vezes 09:30); a das 12Z, às ~18:00 UTC.

Nada de baixar 5 GB: o servidor aceita pedidos por faixas de bytes. O h5py lê pela rede só o índice
dos blocos (uns 120 KB), e os bytes do recorte de MS saem num pedido de várias faixas, uma por
linha da grade. Medido em 21/12/2026: ~400 KB e 2 a 3 s por saída, para as variáveis todas. O
netCDF4 do projeto abre o arquivo remoto, mas falha ao ler as variáveis em blocos ("HDF error").

As variáveis: a temperatura (t2m), a umidade específica (q2) e a pressão (surface_pressure), de que
saem a umidade relativa e o ponto de orvalho; a chuva, que vem acumulada desde o início da rodada
(rainnc + rainc) e vira a de cada intervalo de 3 h; e o vento a 10 m (u10, v10). Cada saída fecha o
intervalo que termina nela, como no Open-Meteo.
"""
import io
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import h5py
import numpy as np
import pandas as pd
import requests

from . import config, openmeteo

MODELO = config.MODELO_MONAN
PASSO = config.PASSOS_DA_PREVISAO[MODELO]   # horas entre as saídas
GRADE = config.GRADE_MONAN
RODADAS = (0, 12)                # horas UTC: o CPTEC só publica essas
DIAS_PROCURADOS = 2              # até onde a busca da mais recente volta
# Como no Open-Meteo: a rodada que acabou de chegar ainda pode estar sendo copiada
MARGEM_RODADA = timedelta(minutes=10)
LEITURAS_SIMULTANEAS = 4         # saídas lidas ao mesmo tempo; é um servidor público
BLOCO = 8 * 1024                 # bytes por pedido ao ler o índice do arquivo (medido: 8 KB é o melhor)
FAIXAS_POR_PEDIDO = 100          # o Apache aceita até 200 faixas; acima disso manda o arquivo inteiro
MARGEM_DA_JANELA = 0.3           # graus em volta do estado, para a grade e as estações da divisa
VARIAVEIS_DO_ARQUIVO = ("t2m", "q2", "surface_pressure", "rainnc", "rainc", "u10", "v10")
INDEFINIDO = 1e30                # o arquivo marca o ponto sem valor com 9,97e36
NOME_DA_SAIDA = re.compile(r"_(\d{10})_(\d{10})\.\d\d\.\d\d\.[^\"/]*\.nc$")
LINHA_DA_LISTA = re.compile(r'<a href="([^"?/]+)">[^<]*</a></td><td class="indexcollastmod">([^<]*)</td>'
                            r'<td class="indexcolsize">\s*([^<]*?)\s*</td>')
MULTIPLOS = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}


class ErroMONAN(Exception):
    pass


# =====================================================
# AS RODADAS
# =====================================================
@dataclass(frozen=True)
class Arquivo:
    nome: str
    gravado: datetime
    tamanho: float   # bytes, com a precisão da lista ("5.1G")


@dataclass(frozen=True)
class Rodada:
    inicio: datetime
    saidas: tuple[tuple[datetime, str], ...]   # (hora prevista, endereço do arquivo)


def _pasta(rodada: datetime) -> str:
    return f"{config.URL_MONAN}/{rodada:%Y/%m/%d/%H}/"


def _tamanho(texto: str) -> float:
    texto = texto.strip()
    if not texto or texto == "-":
        return 0.0
    multiplo = MULTIPLOS.get(texto[-1].upper(), 1)
    return float(texto.rstrip("KMGTkmgt")) * multiplo


def _pedir(url: str, sessao: requests.Session | None = None, **kwargs) -> requests.Response | None:
    # None é a pasta ou o arquivo que não existe (ainda); as falhas da rede e do servidor, de novo
    motivo = ""
    for tentativa in range(1, config.TENTATIVAS + 1):
        try:
            resposta = (sessao or requests).get(url, timeout=config.TIMEOUT_MONAN, **kwargs)
        except requests.RequestException as erro:
            motivo = f"sem resposta ({erro.__class__.__name__})"
        else:
            if resposta.status_code == 404:
                resposta.close()
                return None
            if resposta.status_code < 400:
                return resposta
            motivo = f"HTTP {resposta.status_code}"
            resposta.close()
            if resposta.status_code < 500:
                raise ErroMONAN(f"pedido recusado pelo CPTEC ({motivo}): {url}")
        if tentativa < config.TENTATIVAS:
            time.sleep(config.PAUSA_ENTRE_TENTATIVAS * 2 ** (tentativa - 1))
    raise ErroMONAN(f"o CPTEC não respondeu: {motivo} (depois de {config.TENTATIVAS} tentativas)")


def _lista(rodada: datetime) -> list[Arquivo] | None:
    resposta = _pedir(_pasta(rodada))
    if resposta is None:
        return None
    return [Arquivo(nome, datetime.strptime(quando.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc),
                    _tamanho(tamanho))
            for nome, quando, tamanho in LINHA_DA_LISTA.findall(resposta.text)]


def _saidas_do_ctl(texto: str, rodada: datetime) -> list[datetime]:
    # "tdef 89 linear 00Z21DEC2026 180mn": quantas saídas, de quanto em quanto
    achado = re.search(r"^tdef\s+(\d+)\s+linear\s+\S+\s+(\d+)mn", texto, re.MULTILINE | re.IGNORECASE)
    if achado is None:
        raise ErroMONAN("o .ctl da rodada não diz as saídas (tdef): o CPTEC mudou o formato?")
    quantas, minutos = int(achado.group(1)), int(achado.group(2))
    if minutos != PASSO * 60:
        raise ErroMONAN(f"as saídas da rodada vêm de {minutos} em {minutos} min, e não de {PASSO} em {PASSO} h")
    return [rodada + timedelta(hours=PASSO * indice) for indice in range(quantas)]


def pronta(rodada: datetime, agora: datetime | None = None) -> Rodada | None:
    # A rodada inteira no servidor: o .ctl (gravado com o último arquivo, e de que sai quantas saídas
    # são), todas as saídas dele, nenhuma pela metade, e a margem depois do .ctl
    agora = agora or datetime.now(timezone.utc)
    arquivos = _lista(rodada)
    if not arquivos:
        return None
    ctl = next((arquivo for arquivo in arquivos if arquivo.nome.endswith(".ctl")), None)
    if ctl is None or agora < ctl.gravado + MARGEM_RODADA:
        return None
    resposta = _pedir(_pasta(rodada) + ctl.nome)
    if resposta is None:
        return None
    esperadas = _saidas_do_ctl(resposta.text, rodada)
    por_hora = {}
    for arquivo in arquivos:
        achado = NOME_DA_SAIDA.search(arquivo.nome)
        if achado and achado.group(1) == f"{rodada:%Y%m%d%H}":
            hora = datetime.strptime(achado.group(2), "%Y%m%d%H").replace(tzinfo=timezone.utc)
            por_hora[hora] = arquivo
    if any(hora not in por_hora for hora in esperadas):
        return None
    maior = max(por_hora[hora].tamanho for hora in esperadas)
    if any(por_hora[hora].tamanho < 0.9 * maior for hora in esperadas):
        return None
    return Rodada(rodada, tuple((hora, _pasta(rodada) + por_hora[hora].nome) for hora in esperadas))


def candidatas(agora: datetime) -> list[datetime]:
    # As das 00Z e das 12Z de agora para trás, a mais nova primeiro
    ultima = pd.Timestamp(agora).floor("12h").to_pydatetime()
    return [ultima - timedelta(hours=12 * indice) for indice in range(2 * DIAS_PROCURADOS + 1)]


def rodada_mais_recente(agora: datetime | None = None) -> datetime | None:
    agora = agora or datetime.now(timezone.utc)
    for rodada in candidatas(agora):
        if pronta(rodada, agora) is not None:
            return rodada
    return None


# =====================================================
# A LEITURA DO RECORTE
# =====================================================
class _ArquivoHTTP(io.RawIOBase):
    # O arquivo remoto como um arquivo local para o h5py, lido em blocos pequenos e guardados
    def __init__(self, url: str, sessao: requests.Session):
        super().__init__()
        self.url, self.sessao, self.posicao, self.blocos = url, sessao, 0, {}
        resposta = _pedir(url, sessao, headers={"Range": "bytes=0-0"})
        if resposta is None:
            raise ErroMONAN(f"o arquivo sumiu do CPTEC: {url}")
        total = resposta.headers.get("Content-Range", "").rpartition("/")[2]
        if resposta.status_code != 206 or not total.isdigit():
            resposta.close()
            raise ErroMONAN("o CPTEC deixou de aceitar pedidos por faixas de bytes")
        self.tamanho = int(total)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.posicao

    def seek(self, deslocamento: int, de_onde: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self.posicao, io.SEEK_END: self.tamanho}[de_onde]
        self.posicao = base + deslocamento
        return self.posicao

    def _bloco(self, indice: int) -> bytes:
        if indice not in self.blocos:
            comeco = indice * BLOCO
            fim = min(comeco + BLOCO, self.tamanho) - 1
            resposta = _pedir(self.url, self.sessao, headers={"Range": f"bytes={comeco}-{fim}"})
            if resposta is None or resposta.status_code != 206:
                raise ErroMONAN("o CPTEC deixou de aceitar pedidos por faixas de bytes")
            self.blocos[indice] = resposta.content
        return self.blocos[indice]

    def readinto(self, destino) -> int:
        lidos = 0
        while lidos < len(destino) and self.posicao < self.tamanho:
            indice, dentro = divmod(self.posicao, BLOCO)
            pedaco = self._bloco(indice)[dentro:dentro + len(destino) - lidos]
            destino[lidos:lidos + len(pedaco)] = pedaco
            lidos += len(pedaco)
            self.posicao += len(pedaco)
        return lidos


@dataclass(frozen=True)
class Janela:
    linhas: slice     # na grade global: a latitude sobe com a linha (-90 a 90)
    colunas: slice    # a longitude vai de 0 a 360


@lru_cache(maxsize=1)
def janela_do_estado() -> Janela:
    oeste, sul, leste, norte = openmeteo._contorno(str(config.RECORTE.shape_uf)).bounds
    oeste, sul, leste, norte = oeste - MARGEM_DA_JANELA, sul - MARGEM_DA_JANELA, leste + MARGEM_DA_JANELA, norte + MARGEM_DA_JANELA
    if oeste < -180 or leste >= 0:
        raise ErroMONAN("o leitor do MONAN só sabe recortar a oeste de Greenwich")
    linhas = slice(int(np.floor((sul + 90) / GRADE)), int(np.ceil((norte + 90) / GRADE)) + 1)
    colunas = slice(int(np.floor((oeste + 360) / GRADE)), int(np.ceil((leste + 360) / GRADE)) + 1)
    return Janela(linhas, colunas)


def _faixas_da_variavel(conjunto, janela: Janela) -> list[tuple[int, int, int, int]]:
    # (começo, fim, linha, coluna) de cada pedaço de linha da janela, dentro dos blocos do arquivo:
    # a linha e a coluna dizem onde o pedaço cai na janela
    if conjunto.compression is not None or conjunto.dtype != np.dtype("<f4") or conjunto.chunks is None:
        raise ErroMONAN(f"{conjunto.name} não está como em 21/12/2026 (float32 em blocos, sem compressão): "
                        "o leitor do MONAN precisa mudar")
    _, altura, largura = conjunto.chunks
    faixas = []
    for linha in range(janela.linhas.start, janela.linhas.stop):
        coluna = janela.colunas.start
        while coluna < janela.colunas.stop:
            topo, esquerda = (linha // altura) * altura, (coluna // largura) * largura
            ate = min(janela.colunas.stop, esquerda + largura)
            info = conjunto.id.get_chunk_info_by_coord((0, topo, esquerda))
            comeco = info.byte_offset + ((linha - topo) * largura + (coluna - esquerda)) * 4
            faixas.append((comeco, comeco + (ate - coluna) * 4 - 1, linha - janela.linhas.start,
                           coluna - janela.colunas.start))
            coluna = ate
    return faixas


def _partes(resposta: requests.Response) -> dict[int, bytes]:
    # O corpo "multipart/byteranges": cada parte diz em Content-Range de onde é
    tipo = resposta.headers.get("Content-Type", "")
    corpo = resposta.content
    if "multipart/byteranges" not in tipo:
        comeco = int(re.match(r"bytes (\d+)-", resposta.headers["Content-Range"]).group(1))
        return {comeco: corpo}
    separador = ("--" + tipo.split("boundary=")[1].strip().strip('"')).encode()
    partes, posicao = {}, corpo.find(separador)
    while posicao >= 0:
        cabecalho_fim = corpo.find(b"\r\n\r\n", posicao)
        if cabecalho_fim < 0:
            break
        achado = re.search(rb"Content-Range:\s*bytes (\d+)-(\d+)/", corpo[posicao:cabecalho_fim], re.IGNORECASE)
        if achado is None:
            break
        comeco, fim = int(achado.group(1)), int(achado.group(2))
        dados = corpo[cabecalho_fim + 4:cabecalho_fim + 4 + fim - comeco + 1]
        partes[comeco] = dados
        posicao = corpo.find(separador, cabecalho_fim + 4 + len(dados))
    return partes


def _bytes_das_faixas(url: str, sessao: requests.Session, faixas: list[tuple[int, int]]) -> list[bytes]:
    lidas = []
    for primeira in range(0, len(faixas), FAIXAS_POR_PEDIDO):
        grupo = faixas[primeira:primeira + FAIXAS_POR_PEDIDO]
        pedido = ",".join(f"{comeco}-{fim}" for comeco, fim in grupo)
        resposta = _pedir(url, sessao, headers={"Range": f"bytes={pedido}"}, stream=True)
        if resposta is None or resposta.status_code != 206:
            # Um 200 seria o arquivo inteiro, 5 GB: corta antes de baixar
            if resposta is not None:
                resposta.close()
            raise ErroMONAN("o CPTEC respondeu o arquivo inteiro a um pedido por faixas de bytes")
        partes = _partes(resposta)
        for comeco, fim in grupo:
            dentro = next(((inicio, dados) for inicio, dados in partes.items()
                           if inicio <= comeco and fim < inicio + len(dados)), None)
            if dentro is None:
                raise ErroMONAN("o CPTEC respondeu faixas de bytes que não foram pedidas")
            inicio, dados = dentro
            lidas.append(dados[comeco - inicio:fim - inicio + 1])
    return lidas


def _ler_saida(url: str, janela: Janela, sessoes: threading.local) -> dict[str, np.ndarray]:
    sessao = sessoes.__dict__.setdefault("sessao", requests.Session())
    altura, largura = janela.linhas.stop - janela.linhas.start, janela.colunas.stop - janela.colunas.start
    with h5py.File(_ArquivoHTTP(url, sessao), "r") as arquivo:
        faltam = [nome for nome in VARIAVEIS_DO_ARQUIVO if nome not in arquivo]
        if faltam:
            raise ErroMONAN(f"a saída não tem {', '.join(faltam)}: o CPTEC mudou as variáveis?")
        por_variavel = {nome: _faixas_da_variavel(arquivo[nome], janela) for nome in VARIAVEIS_DO_ARQUIVO}
    todas = [faixa for faixas in por_variavel.values() for faixa in faixas]
    lidas = iter(_bytes_das_faixas(url, sessao, [(comeco, fim) for comeco, fim, _, _ in todas]))
    campos = {}
    for nome, faixas in por_variavel.items():
        campo = np.full((altura, largura), np.nan, dtype=np.float32)
        for (_, _, linha, coluna), dados in zip(faixas, lidas):
            valores = np.frombuffer(dados, dtype="<f4")
            campo[linha, coluna:coluna + len(valores)] = valores
        campos[nome] = np.where(np.abs(campo) < INDEFINIDO, campo, np.nan)
    return campos


@dataclass(frozen=True)
class Campos:
    rodada: datetime
    horas: pd.DatetimeIndex
    janela: Janela
    valores: dict[str, np.ndarray]   # (saídas, linhas, colunas) de cada variável do arquivo


def _conferir_grade(url: str) -> None:
    # A grade global de 0,1° que a janela supõe, conferida na primeira saída
    with h5py.File(_ArquivoHTTP(url, requests.Session()), "r") as arquivo:
        latitudes, longitudes = arquivo["latitude"][:], arquivo["longitude"][:]
    if (len(latitudes), len(longitudes)) != (1801, 3601) or abs(latitudes[0] + 90) > 1e-3 or abs(longitudes[0]) > 1e-3:
        raise ErroMONAN("a grade do MONAN não é mais a global de 0,1° (de -90 e de 0 grau): o leitor precisa mudar")


@lru_cache(maxsize=1)
def ler_rodada(rodada: datetime) -> Campos:
    # A grade e as estações vêm da mesma leitura: a janela é a do estado, e a última rodada lida fica guardada
    achada = pronta(rodada)
    if achada is None:
        raise ErroMONAN(f"a rodada de {rodada:%d/%m %H}Z não está inteira no CPTEC")
    janela = janela_do_estado()
    _conferir_grade(achada.saidas[0][1])
    sessoes = threading.local()
    with ThreadPoolExecutor(max_workers=LEITURAS_SIMULTANEAS) as leitores:
        saidas = list(leitores.map(lambda saida: _ler_saida(saida[1], janela, sessoes), achada.saidas))
    valores = {nome: np.stack([saida[nome] for saida in saidas]) for nome in VARIAVEIS_DO_ARQUIVO}
    horas = pd.DatetimeIndex([hora for hora, _ in achada.saidas]).tz_convert("UTC")
    return Campos(rodada, horas, janela, valores)


# =====================================================
# DOS CAMPOS À TABELA
# =====================================================
def _pesos(pontos: pd.DataFrame, janela: Janela) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    # Os quatro pontos da grade em volta de cada ponto pedido e os pesos da bilinear. O ponto da
    # nossa grade de 0,1° cai em cima de um da grade do modelo e leva o valor dele
    y = np.round((pontos["latitude"].to_numpy(dtype=float) + 90) / GRADE - janela.linhas.start, 6)
    x = np.round((pontos["longitude"].to_numpy(dtype=float) % 360) / GRADE - janela.colunas.start, 6)
    linha, coluna = np.floor(y).astype(int), np.floor(x).astype(int)
    altura, largura = janela.linhas.stop - janela.linhas.start, janela.colunas.stop - janela.colunas.start
    fora = (linha < 0) | (coluna < 0) | (linha + 1 >= altura) | (coluna + 1 >= largura)
    if fora.any():
        raise ErroMONAN(f"{int(fora.sum())} pontos fora da janela de MS: {', '.join(pontos['ponto'][fora].astype(str)[:5])}")
    fy, fx = y - linha, x - coluna
    linhas = np.stack([linha, linha, linha + 1, linha + 1], axis=1)
    colunas = np.stack([coluna, coluna + 1, coluna, coluna + 1], axis=1)
    pesos = np.stack([(1 - fy) * (1 - fx), (1 - fy) * fx, fy * (1 - fx), fy * fx], axis=1)
    return linhas, colunas, pesos


def _nos_pontos(campo: np.ndarray, linhas: np.ndarray, colunas: np.ndarray, pesos: np.ndarray) -> np.ndarray:
    # (saídas, pontos). O vizinho de peso zero não entra: um sem valor não estraga o ponto que cai em cima de outro
    vizinhos = campo[:, linhas, colunas]                     # (saídas, pontos, 4)
    return np.where(pesos > 1e-9, vizinhos * pesos, 0.0).sum(axis=2)


def umidade_relativa(temperatura_k: np.ndarray, especifica: np.ndarray, pressao_pa: np.ndarray) -> np.ndarray:
    vapor = especifica * pressao_pa / (0.622 + 0.378 * especifica)
    celsius = temperatura_k - 273.15
    saturacao = 610.94 * np.exp(17.625 * celsius / (celsius + 243.04))
    return np.clip(100 * vapor / saturacao, 0, 100)


def ponto_de_orvalho(especifica: np.ndarray, pressao_pa: np.ndarray) -> np.ndarray:
    vapor = especifica * pressao_pa / (0.622 + 0.378 * especifica)
    with np.errstate(divide="ignore", invalid="ignore"):
        log = np.log(vapor / 610.94)
        return 243.04 * log / (17.625 - log)


def chuva_dos_intervalos(acumulada: np.ndarray) -> np.ndarray:
    # A acumulada arredondada a 0,1 mm antes da diferença: a soma dos intervalos de um dia dá a
    # diferença das acumuladas, e não junta o erro do arredondamento de cada um. A primeira saída não
    # tem intervalo
    redonda = np.round(acumulada, 1)
    intervalos = np.round(np.diff(redonda, axis=0), 1).clip(min=0)
    return np.vstack([np.full((1, acumulada.shape[1]), np.nan), intervalos])


def tabela(campos: Campos, pontos: pd.DataFrame) -> pd.DataFrame:
    linhas, colunas, pesos = _pesos(pontos, campos.janela)
    nos = {nome: _nos_pontos(valores, linhas, colunas, pesos) for nome, valores in campos.valores.items()}
    leste, norte = nos["u10"], nos["v10"]
    variaveis = {
        "temperatura": np.round(nos["t2m"] - 273.15, 1),
        "umidade": np.round(umidade_relativa(nos["t2m"], nos["q2"], nos["surface_pressure"]), 0),
        "orvalho": np.round(ponto_de_orvalho(nos["q2"], nos["surface_pressure"]), 1),
        "chuva": chuva_dos_intervalos(nos["rainnc"] + nos["rainc"]),
        "vento": np.round(np.hypot(leste, norte) * 3.6, 1),
        "rajada": np.full(leste.shape, np.nan),
        # De onde o vento sopra, como no Open-Meteo: o vento de oeste (u > 0) é 270°
        "direcao": np.round((270 - np.degrees(np.arctan2(norte, leste))) % 360, 0) % 360,
    }
    saidas, quantos = len(campos.horas), len(pontos)
    resultado = pd.DataFrame({
        "modelo": MODELO,
        "rodada_utc": pd.Timestamp(campos.rodada).tz_convert("UTC"),
        "ponto": np.repeat(pontos["ponto"].to_numpy(), saidas),
        "latitude": np.repeat(pontos["latitude"].to_numpy(dtype=float), saidas),
        "longitude": np.repeat(pontos["longitude"].to_numpy(dtype=float), saidas),
        "hora_prevista_utc": pd.to_datetime(np.tile(campos.horas.tz_localize(None).to_numpy(), quantos)).tz_localize("UTC"),
        # Os valores vêm (saídas, pontos): um ponto por bloco de linhas, na ordem das horas
        **{coluna: valores.T.ravel() for coluna, valores in variaveis.items()},
    })
    return resultado[openmeteo.COLUNAS_HORARIAS]


def buscar(pontos: pd.DataFrame, rodada: datetime) -> pd.DataFrame:
    return tabela(ler_rodada(rodada), pontos)
