"""Acesso ao HidroWebService da ANA: as estações telemétricas de chuva, nível e vazão.

Em MS são 239 telemétricas (149 pluviométricas e 90 fluviométricas, em 01/12/2026), da rede da
própria ANA (operada pelo SGB-CPRM: o Paraguai em Ladário e em Porto Murtinho, o Miranda, o
Aquidauana, o Taquari em Coxim) e de outras operadoras (hidrelétricas, Itaipu, DNIT, IMASUL). Parte
delas são os pluviômetros do CEMADEN e as estações do INMET que já temos, repassados pela ANA.

Conferido contra a API em 01/12/2026: uma leitura a cada 15 minutos (até ~2013, de hora em hora),
com a chuva do intervalo em mm, a cota em cm e a vazão em m³/s, e vazias quando a estação não mede
aquilo. Cada medida tem a sua situação, o controle de qualidade da ANA: 0 é ok, 1 é suspeito e 2 é
ruim (o manual; nas amostras apareceu também um 4, que ele não explica). As horas são as de Brasília
(config.FUSO_ANA). Uma consulta leva até 10 estações e até 30 dias, e pode pedir só o que a ANA
atualizou nas últimas horas. Os códigos são números de 7 ou 8 algarismos, sem zero à esquerda.

Uma telemétrica pode ter dois códigos no cadastro, o de pluviométrica e o de fluviométrica (a das
hidrelétricas, quase sempre: 147 das 296 pluviométricas da faixa, em 02/12/2026), e a série dela vem
sempre com o de fluviométrica, com a chuva junto: pedir o código de pluviométrica traz as leituras com
o outro. Quem pede não pode supor que volta o código que pediu.
"""
import time
from datetime import date, datetime

import numpy as np
import pandas as pd
import requests

from . import config

COLUNAS_DO_CADASTRO = ["codigo", "nome", "tipo", "uf", "municipio", "rio", "bacia", "sub_bacia", "latitude",
                       "longitude", "altitude", "area_drenagem", "operadora", "responsavel", "operando",
                       "telemetrica_desde", "atualizada_na_ana"]
MEDIDAS = ["chuva", "cota", "vazao"]
COLUNAS_DAS_LEITURAS = ["codigo", "leitura_utc", *MEDIDAS, *(f"{medida}_situacao" for medida in MEDIDAS)]
BOA = 0              # a situação da leitura boa; 1 é suspeita, 2 ruim (no banco há também 3 e 4, que o manual não explica)
CASAS = 2            # a ANA manda duas casas, e a conta em float dá 13.999999999999998
SEM_RIO = "N/A"      # o rio da estação pluviométrica
# Os parâmetros, com os nomes como a ANA os escreve (com espaço e acento)
UF, ESTACAO, CODIGOS, FILTRO, DIA, FAIXA = ("Unidade Federativa", "Código da Estação", "Codigos_Estacoes",
                                            "Tipo Filtro Data", "Data de Busca (yyyy-MM-dd)",
                                            "Range Intervalo de busca")
PELA_LEITURA, PELA_ATUALIZACAO = "DATA_LEITURA", "DATA_ULTIMA_ATUALIZACAO"
# As janelas que a ANA aceita: de 1 a 24 horas, e estes dias. Num dia que já passou, a de 30 dias
# vai da 00:00 de 29 dias antes até o fim do dia; no dia de hoje, conta para trás a partir de agora
DIAS_DA_ANA = (2, 7, 14, 21, 30)
HORAS_DA_ANA = range(1, 25)

# Uma sessão só, e o token dela, para o processo inteiro: o coletor é um só e consulta em fila. O
# login devolve dois tokens: o do "Authorization" e outro, que também não pode ir para o log
_ESTADO = {"sessao": None, "token": "", "outro_token": "", "obtido_em": 0.0, "ultima_consulta": float("-inf")}


class ErroANA(Exception):
    pass


def _sessao() -> requests.Session:
    if _ESTADO["sessao"] is None:
        _ESTADO["sessao"] = requests.Session()
    return _ESTADO["sessao"]


def _sem_credenciais(texto) -> str:
    texto = str(texto)
    for segredo in (config.ANA_IDENTIFICADOR, config.ANA_SENHA, _ESTADO["token"], _ESTADO["outro_token"]):
        if segredo:
            texto = texto.replace(segredo, "***")
    return texto


def _json(resposta: requests.Response):
    try:
        return resposta.json()
    except ValueError:
        return None


def _no_ritmo() -> None:
    espera = _ESTADO["ultima_consulta"] + config.INTERVALO_ANA - time.monotonic()
    if espera > 0:
        time.sleep(espera)
    _ESTADO["ultima_consulta"] = time.monotonic()


def _com_paciencia(pedir) -> requests.Response:
    # A falha passageira (sem resposta, HTTP 5xx ou uma página de erro do gateway no lugar do JSON) é
    # repetida, com a espera dobrando; o erro do pedido (4xx) volta para quem pediu
    espera, tentativa = config.PAUSA_ENTRE_TENTATIVAS_ANA, 0
    while True:
        _no_ritmo()
        try:
            resposta = pedir()
        except requests.RequestException as erro:
            motivo = _sem_credenciais(erro)
        else:
            if 400 <= resposta.status_code < 500 or (resposta.status_code < 400 and _json(resposta) is not None):
                return resposta
            motivo = f"HTTP {resposta.status_code}" + ("" if resposta.status_code >= 500 else " sem JSON")
        tentativa += 1
        if tentativa == config.TENTATIVAS_ANA:
            raise ErroANA(f"{motivo} (depois de {tentativa} tentativas)")
        print(f"    ⚠️ ANA: {motivo} — tentando de novo em {espera:g} s ({tentativa}/{config.TENTATIVAS_ANA})")
        time.sleep(espera)
        espera *= 2


def _novo_token() -> str:
    if not config.ANA_IDENTIFICADOR or not config.ANA_SENHA:
        raise ErroANA("a conta do HidroWebService não está configurada: preencha ANA_IDENTIFICADOR e ANA_SENHA no .env")
    resposta = _com_paciencia(lambda: _sessao().get(
        f"{config.URL_ANA}/OAUth/v1", timeout=config.TIMEOUT_ANA,
        headers={"Identificador": config.ANA_IDENTIFICADOR, "Senha": config.ANA_SENHA}))
    corpo = _json(resposta)
    itens = corpo.get("items") if isinstance(corpo, dict) else None
    token = itens.get("tokenautenticacao") if isinstance(itens, dict) else None
    if resposta.status_code != 200 or not token:
        mensagem = corpo.get("message") if isinstance(corpo, dict) else resposta.text[:150]
        raise ErroANA(f"a ANA recusou o login (HTTP {resposta.status_code}): {_sem_credenciais(mensagem)}")
    _ESTADO.update(token=token, outro_token=str(itens.get("token") or ""), obtido_em=time.monotonic())
    return token


def _token() -> str:
    if not _ESTADO["token"] or time.monotonic() - _ESTADO["obtido_em"] > config.VALIDADE_TOKEN_ANA:
        return _novo_token()
    return _ESTADO["token"]


def _consultar(rota: str, parametros: dict) -> list:
    # Os itens da resposta. Token recusado é renovado uma vez, com um login novo. A consulta sem
    # registro volta com HTTP 200, a lista vazia e "Não houve retorno de registros. Verifique!"
    renovado = False
    while True:
        resposta = _com_paciencia(lambda: _sessao().get(
            f"{config.URL_ANA}/{rota}", params=parametros, timeout=config.TIMEOUT_ANA,
            headers={"Authorization": f"Bearer {_token()}"}))
        if resposta.status_code in (401, 403) and not renovado:
            renovado, _ESTADO["token"] = True, ""
            continue
        corpo = _json(resposta)
        if resposta.status_code >= 400:
            mensagem = corpo.get("message") if isinstance(corpo, dict) else resposta.text[:150]
            raise ErroANA(f"HTTP {resposta.status_code}: {_sem_credenciais(mensagem)}")
        itens = corpo.get("items") if isinstance(corpo, dict) else None
        if itens is None or isinstance(itens, list):
            return itens or []
        raise ErroANA("a resposta veio em formato inesperado")


def cadastro(uf: str = config.UF) -> pd.DataFrame:
    # As estações telemétricas do estado. As datas vêm na hora de Brasília e ficam como vieram. A
    # área de drenagem (km²) é a da fluviométrica
    return _do_inventario(_consultar("HidroInventarioEstacoes/v1", {UF: uf}), so_telemetricas=True)


def estacao(codigo: int) -> pd.DataFrame:
    # Uma estação pelo código, telemétrica ou não: a do código que voltou nas leituras sem estar no
    # cadastro (a fluviométrica que a ANA não marca como telemétrica e traz a série da pluviométrica)
    return _do_inventario(_consultar("HidroInventarioEstacoes/v1", {ESTACAO: int(codigo)}), so_telemetricas=False)


def _do_inventario(itens: list, so_telemetricas: bool) -> pd.DataFrame:
    if not itens:
        return pd.DataFrame(columns=COLUNAS_DO_CADASTRO)
    tabela = pd.DataFrame(itens)
    try:
        if so_telemetricas:
            tabela = tabela[tabela["Tipo_Estacao_Telemetrica"].astype(str) == "1"]
        estacoes = pd.DataFrame({
            "codigo": _como_numero(tabela["codigoestacao"]),
            "nome": tabela["Estacao_Nome"].str.strip(),
            "tipo": tabela["Tipo_Estacao"],
            "uf": tabela["UF_Estacao"],
            "municipio": tabela["Municipio_Nome"],
            "rio": tabela["Rio_Nome"].where(tabela["Rio_Nome"] != SEM_RIO),
            "bacia": tabela["Bacia_Nome"],
            "sub_bacia": tabela["Sub_Bacia_Nome"],
            **{coluna: pd.to_numeric(tabela[origem], errors="coerce")
               for coluna, origem in (("latitude", "Latitude"), ("longitude", "Longitude"), ("altitude", "Altitude"),
                                      ("area_drenagem", "Area_Drenagem"))},
            "operadora": tabela["Operadora_Sigla"],
            "responsavel": tabela["Responsavel_Sigla"],
            "operando": tabela["Operando"].astype(str) == "1",
            **{coluna: pd.to_datetime(tabela[origem], errors="coerce", format="ISO8601")
               for coluna, origem in (("telemetrica_desde", "Data_Periodo_Telemetrica_Inicio"),
                                      ("atualizada_na_ana", "Data_Ultima_Atualizacao"))},
        })
    except KeyError as erro:
        raise ErroANA(f"o cadastro veio sem o campo {erro}") from None
    estacoes = estacoes.dropna(subset=["codigo", "latitude", "longitude"]).astype({"codigo": "int64"})
    return estacoes[COLUNAS_DO_CADASTRO].reset_index(drop=True)


def _como_numero(codigos: pd.Series) -> pd.Series:
    return pd.to_numeric(codigos.astype(str).str.strip(), errors="coerce")


def _codigos(codigos) -> str:
    codigos = [str(codigo).strip() for codigo in codigos]
    if not codigos or len(codigos) > config.ESTACOES_POR_CONSULTA_ANA:
        raise ValueError(f"uma consulta leva de 1 a {config.ESTACOES_POR_CONSULTA_ANA} estações, e não {len(codigos)}")
    return ",".join(codigos)


def leituras(codigos, ate: date, dias: int = 30) -> pd.DataFrame:
    # As leituras de até 10 estações nos `dias` que terminam no fim de `ate` (na hora de Brasília)
    if dias not in DIAS_DA_ANA:
        raise ValueError(f"a ANA só aceita janelas de {', '.join(map(str, DIAS_DA_ANA))} dias, e não {dias}")
    return ler_leituras(_consultar("HidroinfoanaSerieTelemetricaAdotada/v2", {
        CODIGOS: _codigos(codigos), FILTRO: PELA_LEITURA, DIA: f"{ate:%Y-%m-%d}", FAIXA: f"DIAS_{dias}"}))


def atualizadas(codigos, horas: int, agora: datetime | None = None) -> pd.DataFrame:
    # As leituras de até 10 estações que a ANA gravou ou corrigiu nas últimas `horas`: a coleta de
    # hora em hora, que pega também a correção de uma leitura antiga
    if horas not in HORAS_DA_ANA:
        raise ValueError(f"a ANA só aceita de 1 a 24 horas, e não {horas}")
    hoje = (agora or datetime.now(config.FUSO_ANA)).astimezone(config.FUSO_ANA).date()
    return ler_leituras(_consultar("HidroinfoanaSerieTelemetricaAdotada/v2", {
        CODIGOS: _codigos(codigos), FILTRO: PELA_ATUALIZACAO, DIA: f"{hoje:%Y-%m-%d}", FAIXA: f"HORA_{horas}"}))


def em_utc(horas: pd.Series) -> pd.Series:
    # A hora de Brasília (com o horário de verão de antes de 2019) em UTC. A hora repetida na
    # madrugada em que o relógio atrasou vem uma vez só: fica a da hora padrão, a segunda das duas
    locais = pd.to_datetime(horas, errors="coerce", format="ISO8601")
    return locais.dt.tz_localize(config.FUSO_ANA, ambiguous=np.zeros(len(locais), dtype=bool),
                                 nonexistent="shift_forward").dt.tz_convert("UTC")


def ler_leituras(itens: list) -> pd.DataFrame:
    if not itens:
        return pd.DataFrame(columns=COLUNAS_DAS_LEITURAS)
    tabela = pd.DataFrame(itens)
    try:
        leituras_ = pd.DataFrame({
            "codigo": _como_numero(tabela["codigoestacao"]),
            "leitura_utc": em_utc(tabela["Data_Hora_Medicao"]),
            **{medida: pd.to_numeric(tabela[f"{nome}_Adotada"], errors="coerce").round(CASAS)
               for medida, nome in zip(MEDIDAS, ("Chuva", "Cota", "Vazao"))},
            **{f"{medida}_situacao": pd.to_numeric(tabela[f"{nome}_Adotada_Status"], errors="coerce").astype("Int16")
               for medida, nome in zip(MEDIDAS, ("Chuva", "Cota", "Vazao"))},
        })
    except KeyError as erro:
        raise ErroANA(f"as leituras vieram sem o campo {erro}") from None
    # A ANA manda a situação também da medida que não veio (a vazão de quem não a mede, com "0")
    for medida in MEDIDAS:
        leituras_[f"{medida}_situacao"] = leituras_[f"{medida}_situacao"].where(leituras_[medida].notna())
    # A leitura sem medida nenhuma não diz nada, e fica de fora
    leituras_ = leituras_.dropna(subset=["codigo", "leitura_utc"]).dropna(subset=MEDIDAS, how="all")
    leituras_ = leituras_.astype({"codigo": "int64"}).drop_duplicates(["codigo", "leitura_utc"], keep="last")
    return leituras_.sort_values(["codigo", "leitura_utc"])[COLUNAS_DAS_LEITURAS].reset_index(drop=True)
