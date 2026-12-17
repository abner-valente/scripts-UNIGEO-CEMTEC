"""Focos de calor do INPE (satélite de referência), total e por bioma, via ArcGIS do IMASUL.

Dado do informativo de incêndios: a quantidade de focos de calor detectados no estado. O serviço é o
`quei_focos_calor_diarios_inpe` do IMASUL, no mesmo portal das cicatrizes — então reusa o token de lá
(um só token para o portal).

O INPE conta focos pelo **satélite de referência** (AQUA_M-T, a passagem da tarde do Aqua), para não
contar o mesmo foco visto por vários satélites. É esse recorte que bate com o boletim do CEMTEC
(2024 ≈ 13.044 e 2025 = 1.844 no estado). Por isso toda consulta filtra `satelite = 'AQUA_M-T'`.

Como cada foco é um ponto, ele cai num único bioma: a soma dos biomas é igual ao total (diferente dos
eventos de cicatriz, em que um caq pode cruzar a divisa).
"""
import time
from datetime import date

import requests

from . import config
from .cicatrizes import _sem_segredo, _token, normalizar_bioma, variacao_pct

# ─── Endereço e campos do serviço (ficam aqui para não mexer no config.py) ───
SERVICO = ("https://www.pinms.ms.gov.br/arcgis/rest/services/IMASUL/"
           "quei_focos_calor_diarios_inpe/FeatureServer")
CAMADA = 6
# Satélite de referência do INPE: um foco por passagem, sem contar o mesmo foco de vários satélites.
SATELITE_REFERENCIA = "AQUA_M-T"

CAMPO_DATA = "data_hora"
CAMPO_BIOMA = "nm_bioma"
CAMPO_SATELITE = "satelite"
CAMPO_OID = "objectid"

BIOMAS = ("Cerrado", "Pantanal", "Mata Atlântica")

TIMEOUT = 60


class ErroFocos(Exception):
    """Falha ao consultar o serviço de focos de calor do IMASUL/INPE."""


def _consultar(parametros: dict) -> dict:
    """Consulta a camada de focos com o token do portal, repetindo em caso de falha.

    Reusa o token das cicatrizes (mesmo portal). Repete config.TENTATIVAS vezes, dobrando a espera.
    """
    url = f"{SERVICO}/{CAMADA}/query"
    token = _token()  # erro de credencial/token sobe na hora: repetir não resolveria
    espera = config.PAUSA_ENTRE_TENTATIVAS
    motivo = ""
    for tentativa in range(1, config.TENTATIVAS + 1):
        try:
            corpo = dict(parametros, f="json", token=token)
            resposta = requests.get(url, params=corpo, timeout=TIMEOUT)
            if resposta.status_code >= 400:
                raise ErroFocos(f"HTTP {resposta.status_code}: {_sem_segredo(resposta.text[:100])}")
            dados = resposta.json()
            if "error" in dados:
                raise ErroFocos(f"erro do serviço: {_sem_segredo(dados['error'])}")
            return dados
        except ErroFocos as erro:
            motivo = str(erro)
        except Exception as erro:  # noqa: BLE001  (rede, JSON inválido)
            motivo = _sem_segredo(erro)
        if tentativa == config.TENTATIVAS:
            raise ErroFocos(f"{motivo} (depois de {tentativa} tentativas)")
        time.sleep(espera)
        espera *= 2


def _where(inicio: date, fim: date) -> str:
    """Cláusula de data (fechada nos dois lados) no satélite de referência."""
    return (f"{CAMPO_DATA} >= TIMESTAMP '{inicio:%Y-%m-%d} 00:00:00' "
            f"AND {CAMPO_DATA} <= TIMESTAMP '{fim:%Y-%m-%d} 23:59:59' "
            f"AND {CAMPO_SATELITE} = '{SATELITE_REFERENCIA}'")


def total(inicio: date, fim: date) -> int:
    """Total de focos de calor do estado no período (satélite de referência)."""
    dados = _consultar({"where": _where(inicio, fim), "returnCountOnly": "true"})
    return int(dados.get("count") or 0)


def totais(periodo_anterior: tuple[date, date],
           periodo_atual: tuple[date, date]) -> tuple[int, int]:
    """Total de focos nos dois períodos: (anterior, atual)."""
    return total(*periodo_anterior), total(*periodo_atual)


def por_bioma(inicio: date, fim: date) -> dict[str, int]:
    """Focos de calor por bioma no período, com a grafia do bioma normalizada.

    Como cada foco é um ponto (um bioma só), a soma por bioma é igual ao total.
    """
    dados = _consultar({
        "where": _where(inicio, fim),
        "returnGeometry": "false",
        "groupByFieldsForStatistics": CAMPO_BIOMA,
        "outStatistics": ('[{"statisticType":"count","onStatisticField":"'
                          f'{CAMPO_OID}","outStatisticFieldName":"n"}}]'),
    })
    por: dict[str, int] = {}
    for feicao in dados.get("features", []):
        atributos = feicao.get("attributes", {})
        bioma = normalizar_bioma(str(atributos.get(CAMPO_BIOMA, "") or ""))
        por[bioma] = por.get(bioma, 0) + int(atributos.get("n") or 0)
    return por
