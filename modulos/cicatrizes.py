"""Cicatrizes de queimadas do IMASUL (área queimada por bioma), via ArcGIS REST.

Dado do informativo de incêndios: os polígonos de área queimada publicados pelo IMASUL/UNIGEO
num Feature Service do ArcGIS Enterprise. Diferente do INMET e do Open-Meteo, o serviço é
**protegido por token**, então este módulo gera um token do portal a partir de credenciais do
ambiente e consulta a camada.

É um domínio à parte — não entra no `fonte.py`, que é das estações do INMET. As contas puras
(variação, normalização de bioma, montagem da tabela a partir das respostas) ficam separadas do
acesso à rede (`_consultar`), para poderem ser testadas sem internet nem credenciais.

Credenciais, lidas do ambiente (nunca no código, como o TOKEN_INMET):
    ARCGIS_USUARIO, ARCGIS_SENHA   -> gera o token no portal
    ARCGIS_TOKEN                   -> opcional, um token já pronto (tem prioridade)

Campos usados da camada: bioma, goes_data (data), area_ha (hectares), caq (id do evento).
"""
import os
import time
from datetime import date, datetime, timedelta

import pandas as pd
import requests

from . import config

# ─── Endereços e campos do serviço (ficam aqui para não mexer no config.py) ───
SERVICO = "https://www.pinms.ms.gov.br/arcgis/rest/services/IMASUL/Cicatriz_de_Queimadas/FeatureServer"
CAMADA = 0
PORTAL = "https://www.pinms.ms.gov.br/portal"
URL_TOKEN = f"{PORTAL}/sharing/rest/generateToken"
# O referer precisa bater com o que o portal espera para o token valer no serviço federado.
REFERER = PORTAL

CAMPO_BIOMA = "bioma"
CAMPO_DATA = "goes_data"
CAMPO_AREA = "area_ha"
CAMPO_EVENTO = "caq"
CAMPO_OID = "OBJECTID"
CAMPO_MES = "mes"
CAMPO_CATEGORIA = "categoria"
CAMPO_MUNICIPIO = "municipio"

# Ordem e grafia canônica dos biomas exibidos.
BIOMAS = ("Cerrado", "Pantanal", "Mata Atlântica")

# O campo 'mes' vem como nome em português e com caixa inconsistente ("Setembro", "julho").
# Mapeia o nome (minúsculo) para o número do mês; nomes em branco ou fora da lista são ignorados.
MESES = {"janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3, "abril": 4, "maio": 5, "junho": 6,
         "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}
NOMES_MES = ["", "Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]

TIMEOUT = 60              # s por requisição
PAGINA_DISTINTOS = 2000   # feições por página na contagem de eventos distintos

# Token guardado entre chamadas, com a validade que o portal devolveu.
_token_cache: dict = {"token": None, "expira": datetime.min}


class ErroCicatrizes(Exception):
    """Falha ao consultar o serviço de cicatrizes do IMASUL."""


def _sem_segredo(texto) -> str:
    """Tira token e senha de mensagens de erro antes de exibi-las."""
    texto = str(texto)
    for segredo in (_token_cache.get("token"), os.environ.get("ARCGIS_SENHA"),
                    os.environ.get("ARCGIS_TOKEN")):
        if segredo:
            texto = texto.replace(segredo, "***")
    return texto


def _token() -> str:
    """Um token válido para o serviço: o do ambiente, ou um gerado no portal e guardado.

    Regenera quando falta menos de um minuto para expirar, para não usar um token que vence no
    meio da consulta.
    """
    pronto = os.environ.get("ARCGIS_TOKEN")
    if pronto:
        return pronto

    if _token_cache["token"] and datetime.now() < _token_cache["expira"] - timedelta(minutes=1):
        return _token_cache["token"]

    usuario = os.environ.get("ARCGIS_USUARIO")
    senha = os.environ.get("ARCGIS_SENHA")
    if not (usuario and senha):
        raise ErroCicatrizes(
            "Credenciais do ArcGIS ausentes. Defina ARCGIS_USUARIO e ARCGIS_SENHA "
            "(ou ARCGIS_TOKEN) no ambiente / nos Secrets.")

    dados = {"username": usuario, "password": senha, "referer": REFERER,
             "expiration": 120, "f": "json"}
    try:
        resposta = requests.post(URL_TOKEN, data=dados, timeout=TIMEOUT)
        resposta.raise_for_status()
        corpo = resposta.json()
    except Exception as erro:  # noqa: BLE001
        raise ErroCicatrizes(f"falha ao gerar token: {_sem_segredo(erro)}") from erro

    if "token" not in corpo:
        raise ErroCicatrizes(f"portal não devolveu token: {_sem_segredo(corpo)}")

    _token_cache["token"] = corpo["token"]
    # 'expires' vem em milissegundos desde a época; na falta, vale a expiração pedida.
    expira_ms = corpo.get("expires")
    _token_cache["expira"] = (datetime.fromtimestamp(expira_ms / 1000)
                              if expira_ms else datetime.now() + timedelta(minutes=120))
    return _token_cache["token"]


def _consultar(parametros: dict, formato: str = "json") -> dict:
    """Consulta a camada com o token, repetindo em caso de falha (como o inmet._consultar).

    `formato` é o `f` da API ("json" para atributos/estatística, "geojson" para geometrias).
    Repete config.TENTATIVAS vezes, dobrando a espera. Levanta ErroCicatrizes se nenhuma der certo.
    """
    url = f"{SERVICO}/{CAMADA}/query"
    token = _token()  # erro de credencial/token sobe na hora: repetir não resolveria config
    espera = config.PAUSA_ENTRE_TENTATIVAS
    motivo = ""
    for tentativa in range(1, config.TENTATIVAS + 1):
        try:
            corpo = dict(parametros, f=formato, token=token)
            resposta = requests.get(url, params=corpo, timeout=TIMEOUT)
            if resposta.status_code >= 400:
                raise ErroCicatrizes(f"HTTP {resposta.status_code}: {_sem_segredo(resposta.text[:100])}")
            dados = resposta.json()
            if "error" in dados:
                raise ErroCicatrizes(f"erro do serviço: {_sem_segredo(dados['error'])}")
            return dados
        except ErroCicatrizes as erro:
            motivo = str(erro)
        except Exception as erro:  # noqa: BLE001  (rede, JSON inválido)
            motivo = _sem_segredo(erro)
        if tentativa == config.TENTATIVAS:
            raise ErroCicatrizes(f"{motivo} (depois de {tentativa} tentativas)")
        print(f"    ⚠️ {motivo} — tentando de novo em {espera:g} s ({tentativa}/{config.TENTATIVAS})")
        time.sleep(espera)
        espera *= 2


# ─────────────────────────────── contas puras ────────────────────────────────

def normalizar_bioma(valor: str) -> str:
    """Padroniza a grafia do bioma (acentos/caixa) para as três grafias canônicas."""
    texto = (valor or "").strip()
    baixo = texto.lower()
    if baixo.startswith("cerrado"):
        return "Cerrado"
    if baixo.startswith("pantanal"):
        return "Pantanal"
    if baixo.startswith("mata"):
        return "Mata Atlântica"
    return texto


def variacao_pct(anterior: float, atual: float) -> float:
    """Variação percentual de anterior para atual. Sem base (anterior 0): +inf se cresceu, 0 se não."""
    if anterior == 0:
        return float("inf") if atual > 0 else 0.0
    return (atual - anterior) / anterior * 100.0


def _where(inicio: date, fim: date) -> str:
    """Cláusula de data (início, fim] sobre o campo de data, em TIMESTAMP."""
    return (f"{CAMPO_DATA} >= TIMESTAMP '{inicio:%Y-%m-%d} 00:00:00' "
            f"AND {CAMPO_DATA} <= TIMESTAMP '{fim:%Y-%m-%d} 23:59:59'")


def _soma_area_por(campo: str, where: str) -> dict[str, float]:
    """Soma de area_ha agrupada por um campo, no servidor (outStatistics + groupBy).

    Serve para campos de baixa cardinalidade (bioma, categoria, mês, município ≤ 81), em que uma
    consulta basta. A chave vem como texto, já aparada (`strip`).
    """
    parametros = {
        "where": where,
        "returnGeometry": "false",
        "groupByFieldsForStatistics": campo,
        "outStatistics": ('[{"statisticType":"sum","onStatisticField":"'
                          f'{CAMPO_AREA}","outStatisticFieldName":"area_sum"}}]'),
        "outFields": campo,
    }
    dados = _consultar(parametros)
    soma: dict[str, float] = {}
    for feicao in dados.get("features", []):
        atributos = feicao.get("attributes", {})
        chave = str(atributos.get(campo, "") or "").strip()
        soma[chave] = soma.get(chave, 0.0) + float(atributos.get("area_sum") or 0.0)
    return soma


def _area_por_bioma(where: str) -> dict[str, float]:
    """Soma de area_ha por bioma, com a grafia normalizada."""
    soma: dict[str, float] = {}
    for chave, valor in _soma_area_por(CAMPO_BIOMA, where).items():
        bioma = normalizar_bioma(chave)
        soma[bioma] = soma.get(bioma, 0.0) + valor
    return soma


def _eventos_por_bioma(where: str) -> dict[str, int]:
    """Contagem de eventos distintos (caq) por bioma.

    Esta camada não aceita `returnDistinctValues` (devolve erro 400). Em vez disso, agrupa por
    (bioma, caq) com uma contagem: cada combinação distinta vira uma linha, então contar as linhas
    por bioma dá os eventos distintos daquele bioma. É uma consulta de estatística, que o serviço
    aceita, e pagina com `orderByFields` + `resultOffset`.
    """
    contagem: dict[str, int] = {}
    pagina = 0
    while pagina < 25:  # trava de segurança: 25 páginas * 2000 = 50 mil combinações
        parametros = {
            "where": where,
            "returnGeometry": "false",
            "groupByFieldsForStatistics": f"{CAMPO_BIOMA},{CAMPO_EVENTO}",
            "outStatistics": ('[{"statisticType":"count","onStatisticField":"'
                              f'{CAMPO_OID}","outStatisticFieldName":"n"}}]'),
            "orderByFields": f"{CAMPO_BIOMA},{CAMPO_EVENTO}",
            "resultOffset": pagina * PAGINA_DISTINTOS,
            "resultRecordCount": PAGINA_DISTINTOS,
        }
        dados = _consultar(parametros)
        feicoes = dados.get("features", [])
        for feicao in feicoes:
            bioma = normalizar_bioma(str(feicao.get("attributes", {}).get(CAMPO_BIOMA, "")))
            contagem[bioma] = contagem.get(bioma, 0) + 1   # uma linha = uma combinação distinta
        if len(feicoes) < PAGINA_DISTINTOS:
            break
        pagina += 1
    return contagem


def _eventos_distintos(where: str) -> int:
    """Total de eventos (caq) distintos no estado inteiro, agrupando só por caq.

    Diferente de `_eventos_por_bioma`: aqui um evento que cruza a divisa de dois biomas conta uma
    vez só, então este é o total "de verdade". A soma dos biomas pode ser um pouco maior, porque lá
    o mesmo caq aparece em cada bioma que ele toca. Pagina como a contagem por bioma.
    """
    distintos = 0
    pagina = 0
    while pagina < 50:  # trava: 50 páginas * 2000 = 100 mil eventos distintos
        parametros = {
            "where": where,
            "returnGeometry": "false",
            "groupByFieldsForStatistics": CAMPO_EVENTO,
            "outStatistics": ('[{"statisticType":"count","onStatisticField":"'
                              f'{CAMPO_OID}","outStatisticFieldName":"n"}}]'),
            "orderByFields": CAMPO_EVENTO,
            "resultOffset": pagina * PAGINA_DISTINTOS,
            "resultRecordCount": PAGINA_DISTINTOS,
        }
        dados = _consultar(parametros)
        feicoes = dados.get("features", [])
        distintos += len(feicoes)   # uma linha = um caq distinto
        if len(feicoes) < PAGINA_DISTINTOS:
            break
        pagina += 1
    return distintos


def comparativo(periodo_anterior: tuple[date, date],
                periodo_atual: tuple[date, date],
                biomas: tuple[str, ...] = BIOMAS) -> pd.DataFrame:
    """Área queimada e eventos de fogo por bioma, nos dois períodos, com a variação.

    Devolve um DataFrame indexado pelo bioma, com as colunas:
    area_anterior, area_atual, eventos_anterior, eventos_atual, var_area, var_eventos.

    O total de eventos **distintos no estado** (caq distinto, sem dupla contagem de quem cruza
    bioma) fica em `df.attrs["eventos_distintos_anterior"]` e `["eventos_distintos_atual"]`, para a
    métrica de destaque usar o número exato — a soma dos eventos por bioma pode ser maior.
    """
    where_ant, where_atu = _where(*periodo_anterior), _where(*periodo_atual)
    area_ant = _area_por_bioma(where_ant)
    area_atu = _area_por_bioma(where_atu)
    ev_ant = _eventos_por_bioma(where_ant)
    ev_atu = _eventos_por_bioma(where_atu)

    linhas = []
    for bioma in biomas:
        aa, ba = area_ant.get(bioma, 0.0), area_atu.get(bioma, 0.0)
        ea, eb = ev_ant.get(bioma, 0), ev_atu.get(bioma, 0)
        linhas.append({
            "bioma": bioma,
            "area_anterior": aa, "area_atual": ba,
            "eventos_anterior": ea, "eventos_atual": eb,
            "var_area": variacao_pct(aa, ba),
            "var_eventos": variacao_pct(ea, eb),
        })
    tabela = pd.DataFrame(linhas).set_index("bioma")
    tabela.attrs["eventos_distintos_anterior"] = _eventos_distintos(where_ant)
    tabela.attrs["eventos_distintos_atual"] = _eventos_distintos(where_atu)
    return tabela


def _area_por_mes(where: str) -> dict[int, float]:
    """Soma de area_ha por número do mês (1–12), somando grafias diferentes do mesmo mês."""
    por_num: dict[int, float] = {}
    for nome, area in _soma_area_por(CAMPO_MES, where).items():
        num = MESES.get(nome.lower())
        if num:
            por_num[num] = por_num.get(num, 0.0) + area
    return por_num


def area_mensal(periodo_anterior: tuple[date, date],
                periodo_atual: tuple[date, date]) -> pd.DataFrame:
    """Área queimada por mês nos dois períodos, em formato longo para o gráfico.

    Colunas: mes (1–12), mes_nome (abreviado), periodo (o ano do início, como texto) e area (ha).
    """
    linhas = []
    for inicio, fim in (periodo_anterior, periodo_atual):
        por_num = _area_por_mes(_where(inicio, fim))
        for num in sorted(por_num):
            linhas.append({"mes": num, "mes_nome": NOMES_MES[num],
                           "periodo": str(inicio.year), "area": por_num[num]})
    return pd.DataFrame(linhas, columns=["mes", "mes_nome", "periodo", "area"])


def area_por_categoria(inicio: date, fim: date) -> pd.DataFrame:
    """Área queimada por uso do solo (categoria) no período, da maior para a menor."""
    linhas = [{"categoria": k, "area": v}
              for k, v in _soma_area_por(CAMPO_CATEGORIA, _where(inicio, fim)).items() if k]
    df = pd.DataFrame(linhas, columns=["categoria", "area"])
    return df.sort_values("area", ascending=False, ignore_index=True)


def area_por_municipio(inicio: date, fim: date, top: int = 12) -> pd.DataFrame:
    """Os `top` municípios com maior área queimada no período."""
    linhas = [{"municipio": k, "area": v}
              for k, v in _soma_area_por(CAMPO_MUNICIPIO, _where(inicio, fim)).items() if k]
    df = pd.DataFrame(linhas, columns=["municipio", "area"])
    return df.sort_values("area", ascending=False, ignore_index=True).head(top)


# ─── Geometrias para o mapa (GeoJSON puxado do portal, desenhado com pydeck) ──

def geometrias(inicio: date, fim: date, limite: int = 6000) -> dict:
    """As cicatrizes do período como GeoJSON (EPSG:4326), direto do serviço do IMASUL.

    A geometria é simplificada no servidor (`maxAllowableOffset`) para o mapa carregar leve. Pagina
    até `limite` feições. Cada feição traz bioma, município, área (ha) e data, para o tooltip.
    """
    colecao = {"type": "FeatureCollection", "features": []}
    pagina = 2000
    offset = 0
    while len(colecao["features"]) < limite:
        parametros = {
            "where": _where(inicio, fim),
            "outFields": f"{CAMPO_BIOMA},{CAMPO_MUNICIPIO},{CAMPO_AREA},{CAMPO_DATA}",
            "returnGeometry": "true",
            "outSR": 4326,
            "maxAllowableOffset": 0.003,   # ~300 m: simplifica sem descaracterizar no zoom estadual
            "resultOffset": offset,
            "resultRecordCount": pagina,
        }
        dados = _consultar(parametros, formato="geojson")
        feicoes = dados.get("features", [])
        colecao["features"].extend(feicoes)
        if len(feicoes) < pagina:
            break
        offset += pagina
    return colecao
