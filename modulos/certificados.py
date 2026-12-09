"""Atos declaratórios em prevenção (ACCIF) do CBMMS, por bioma, via API de certificados florestais.

Dado do informativo de incêndios: a quantidade de certificados florestais (atos declaratórios de
conformidade — NT-45/CBMMS/2021) emitidos no período, agrupada por bioma. A API é do Corpo de
Bombeiros (CBMMS) e é **protegida por chave** (header `x-api-key`), então a chave é lida do
ambiente, como o TOKEN_INMET e as credenciais do ArcGIS — nunca fica no código.

É um domínio à parte — não entra no `fonte.py` (estações do INMET) nem no `cicatrizes.py` (IMASUL).
As contas puras (montagem do comparativo por bioma) ficam separadas do acesso à rede (`_consultar`),
para poderem ser testadas sem internet nem chave.

Chave, lida do ambiente (nunca no código):
    CBMMS_API_KEY   -> chave fornecida pelo CBMMS para o header x-api-key

Resposta da API (GET .../certificados-florestais?dataInicio=&dataFim=):
    total       quantidade de certificados no período (emitido + vencido)
    porBioma    lista de {bioma, quantidade}
    semBioma    certificados antigos sem bioma registrado
Observação do CBMMS: um certificado com mais de um bioma conta em cada um deles, então a soma de
porBioma pode ser maior que o total. Cancelados e cassados não entram.
"""
import os
import time
from datetime import date

import pandas as pd
import requests

from . import config
from .cicatrizes import normalizar_bioma, variacao_pct

# ─── Endereço do serviço (fica aqui para não mexer no config.py) ───
URL = "https://servicos.bombeiros.ms.gov.br/api/imasul/certificados-florestais"

# Ordem e grafia canônica dos biomas exibidos (mesma do cicatrizes).
BIOMAS = ("Cerrado", "Pantanal", "Mata Atlântica")

TIMEOUT = 60  # s por requisição


class ErroCertificados(Exception):
    """Falha ao consultar a API de certificados florestais do CBMMS."""


def _chave() -> str:
    """A chave do header x-api-key, lida do ambiente. Falha na hora se não estiver definida."""
    chave = os.environ.get("CBMMS_API_KEY")
    if not chave:
        raise ErroCertificados(
            "Chave do CBMMS ausente. Defina CBMMS_API_KEY no `.env` do servidor ou nos Secrets.")
    return chave


def _sem_segredo(texto) -> str:
    """Tira a chave de mensagens de erro antes de exibi-las."""
    texto = str(texto)
    chave = os.environ.get("CBMMS_API_KEY")
    if chave:
        texto = texto.replace(chave, "***")
    return texto


def _consultar(inicio: date, fim: date, bioma: str | None = None,
               situacao: str | None = None) -> dict:
    """Consulta a API no período, repetindo em caso de falha (como o cicatrizes._consultar).

    Repete config.TENTATIVAS vezes, dobrando a espera. Levanta ErroCertificados se nenhuma der certo.
    Erro de chave (401) sobe na hora: repetir não resolveria.
    """
    chave = _chave()  # erro de chave sobe antes do laço: repetir não ajuda
    parametros = {"dataInicio": f"{inicio:%Y-%m-%d}", "dataFim": f"{fim:%Y-%m-%d}"}
    if bioma:
        parametros["bioma"] = bioma
    if situacao:
        parametros["situacao"] = situacao
    cabecalho = {"x-api-key": chave}

    espera = config.PAUSA_ENTRE_TENTATIVAS
    motivo = ""
    for tentativa in range(1, config.TENTATIVAS + 1):
        try:
            resposta = requests.get(URL, params=parametros, headers=cabecalho, timeout=TIMEOUT)
            if resposta.status_code == 401:
                raise ErroCertificados("chave do CBMMS recusada (401). Confira a CBMMS_API_KEY.")
            if resposta.status_code == 400:
                raise ErroCertificados(f"filtro inválido (400): {_sem_segredo(resposta.text[:100])}")
            if resposta.status_code >= 400:
                raise ErroCertificados(f"HTTP {resposta.status_code}: {_sem_segredo(resposta.text[:100])}")
            return resposta.json()
        except ErroCertificados as erro:
            if "401" in str(erro):  # chave errada não melhora repetindo
                raise
            motivo = str(erro)
        except Exception as erro:  # noqa: BLE001  (rede, JSON inválido)
            motivo = _sem_segredo(erro)
        if tentativa == config.TENTATIVAS:
            raise ErroCertificados(f"{motivo} (depois de {tentativa} tentativas)")
        print(f"    ⚠️ {motivo} — tentando de novo em {espera:g} s ({tentativa}/{config.TENTATIVAS})")
        time.sleep(espera)
        espera *= 2


# ─────────────────────────────── contas puras ────────────────────────────────

def _por_bioma(dados: dict) -> dict[str, int]:
    """Extrai {bioma: quantidade} da resposta, com a grafia do bioma normalizada."""
    por: dict[str, int] = {}
    for item in dados.get("porBioma", []):
        bioma = normalizar_bioma(str(item.get("bioma", "")))
        por[bioma] = por.get(bioma, 0) + int(item.get("quantidade") or 0)
    return por


def comparativo(periodo_anterior: tuple[date, date],
                periodo_atual: tuple[date, date],
                biomas: tuple[str, ...] = BIOMAS) -> pd.DataFrame:
    """Atos declaratórios (certificados) por bioma, nos dois períodos, com a variação.

    Devolve um DataFrame indexado pelo bioma, com as colunas atos_anterior, atos_atual e var.

    O total **distinto** de certificados de cada período (campo `total` da API, que não
    dupla-conta um certificado com mais de um bioma) fica em `df.attrs["total_anterior"]` e
    `df.attrs["total_atual"]`, para a métrica de destaque não somar os biomas.
    """
    resp_ant = _consultar(*periodo_anterior)
    resp_atu = _consultar(*periodo_atual)
    ant = _por_bioma(resp_ant)
    atu = _por_bioma(resp_atu)

    linhas = []
    for bioma in biomas:
        a, b = ant.get(bioma, 0), atu.get(bioma, 0)
        linhas.append({"bioma": bioma, "atos_anterior": a, "atos_atual": b,
                       "var": variacao_pct(a, b)})
    tabela = pd.DataFrame(linhas).set_index("bioma")
    tabela.attrs["total_anterior"] = int(resp_ant.get("total") or 0)
    tabela.attrs["total_atual"] = int(resp_atu.get("total") or 0)
    return tabela
