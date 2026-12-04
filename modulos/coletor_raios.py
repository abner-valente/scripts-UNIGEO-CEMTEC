"""O coletor dos raios: conta os flashes do GLM (GOES-19) do estado por hora e por célula de 0,1°.

Os flashes vêm da glm_rt, que o nosso coletor do GLM alimenta (coletor_glm.py), ou das tabelas de um
colega da unidade (config.FONTE_GLM): uma linha por flash. O painel não lê um mês dali; lê a contagem
que este coletor guarda em `raios_glm_hora` (veja banco/esquema.sql).

O `coletar.py raios` roda de 10 em 10 minutos. Cada execução:

- lê no controle os arquivos de 20 s que entraram desde a anterior: os do tempo real e os de um dia
  buscado à mão, ou os do histórico que o colega preenchia de trás para frente;
- junta as horas que já estavam contadas sem os 180 arquivos: o arquivo pendente pode chegar depois;
- dessas horas, recontar só as que têm arquivo diferente do que estava na contagem, e nunca com
  menos arquivos do que ela tinha;
- copiar para a raios_glm_pontos, um a um e para sempre, os flashes de dentro do estado (decisão de
  04/12/2026): os da hora recontada vão junto com a contagem dela; os da hora contada antes disso,
  e os de um dia velho buscado de novo, até HORAS_DE_PONTOS_POR_EXECUCAO por execução;
- na nossa glm_rt, apagar os flashes com mais de config.DIAS_DOS_FLASHES_GLM dias (30, decidido em
  03/12/2026), uma hora por transação e até um dia por execução, só das horas que já estão
  contadas com todos os arquivos delas, com os pontos do estado copiados deles, e cujo último
  arquivo entrou há mais de uma hora. A contagem e os pontos dessas horas ficam como estão: sem
  os flashes, eles não são refeitos. Um dia velho buscado de novo (`coletar.py glm --dia`, ou pelo
  painel) volta para a contagem e para os pontos, e a limpeza seguinte o apaga outra vez.

A contagem de uma hora sai de uma consulta no próprio servidor (~3 s para 24 h, medido em 19/11/2026),
que apaga e grava a hora inteira: rodar de novo não duplica nada. Uma contagem por vez (uma trava do
PostgreSQL): a da tarefa e a que a busca de um dia pedido pelo painel faz no fim (coletor_glm.py).
"""
import functools
import time
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd
import psycopg

from . import banco, config

# O controle é relido com esta folga de ids: dois arquivos processados ao mesmo tempo podem
# entrar fora da ordem dos ids. O que já estava contado não é recontado
FOLGA_DE_IDS = 1000
HORAS_POR_CONSULTA = 12
# Se o plano da consulta sair ruim, ela para antes de pesar no banco de todo mundo
LIMITE_DA_CONSULTA = "5min"
UMA_HORA = pd.Timedelta(hours=1)
# A limpeza apaga até um dia de flashes por execução (~600 mil num dia médio): o atraso que ficou
# (a máquina fora, ou os 44 dias da primeira vez) sai aos poucos, uma execução a cada 10 minutos
HORAS_APAGADAS_POR_EXECUCAO = 24
# A chave da trava (pg_advisory_lock) que deixa uma contagem por vez
TRAVA_DA_CONTAGEM = 70_420_001
# Os pontos do estado das horas contadas antes de eles existirem (os 30 dias da glm_rt, ~720 horas
# em 04/12/2026) e dos dias velhos buscados de novo saem aos poucos: dois dias por execução
HORAS_DE_PONTOS_POR_EXECUCAO = 48
# O contorno do estado vai ao banco em texto, simplificado a ~100 m (o GLM vê a ~8 km)
SIMPLIFICACAO_DO_CONTORNO = 0.001


@dataclass
class ColetaDeRaios:
    arquivos_novos: int = 0
    horas: list[pd.Timestamp] = field(default_factory=list)
    flashes: int = 0
    incompletas: int = 0
    horas_apagadas: int = 0
    flashes_apagados: int = 0
    ate_onde: pd.Timestamp | None = None
    horas_por_apagar: int = 0
    nao_contadas: int = 0
    horas_com_pontos: int = 0
    pontos: int = 0
    horas_sem_pontos: int = 0


def hora_do_arquivo(referencias: pd.Series) -> pd.Series:
    # A hora de cada arquivo pelo fim dela, como na chuva: o das 13:59:40 vai para a das 14:00
    return referencias.dt.floor("h") + UMA_HORA


def trechos(horas: list[pd.Timestamp], maximo: int = HORAS_POR_CONSULTA) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    # As horas seguidas viram trechos (de, até], de até `maximo` horas, uma consulta cada
    trechos_, comeco, anterior = [], None, None
    for hora in sorted(set(horas)):
        if comeco is not None and hora - anterior == UMA_HORA and (hora - comeco) / UMA_HORA < maximo:
            anterior = hora
            continue
        if comeco is not None:
            trechos_.append((comeco - UMA_HORA, anterior))
        comeco = anterior = hora
    if comeco is not None:
        trechos_.append((comeco - UMA_HORA, anterior))
    return trechos_


@functools.lru_cache(maxsize=1)
def contorno_do_estado() -> dict:
    # O contorno do estado (config.UF) dos mapas, para o banco: os pontos guardados são os de dentro dele
    import geopandas as gpd
    estado = gpd.read_file(config.recorte_de(config.UF).shape_uf).to_crs("EPSG:4326").geometry.union_all()
    return banco.contorno_para_o_banco(estado.simplify(SIMPLIFICACAO_DO_CONTORNO))


def copiar_pontos(conexao: psycopg.Connection, coleta: ColetaDeRaios, agora: datetime | None = None,
                  primeiro=()) -> None:
    # Os pontos do estado que faltam nas horas já contadas: as de `primeiro` (o dia que o painel
    # pediu) na frente, e as outras das mais novas para as mais velhas
    agora = pd.Timestamp.now(tz="UTC") if agora is None else pd.Timestamp(agora).tz_convert("UTC")
    faltam = banco.horas_sem_pontos(conexao, agora - pd.Timedelta(minutes=config.MINUTOS_PARA_A_HORA_ASSENTAR_GLM))
    na_frente = {pd.Timestamp(hora).tz_convert("UTC") for hora in primeiro}
    faltam = sorted(faltam, key=lambda hora: hora not in na_frente)
    agora_vao = faltam[:HORAS_DE_PONTOS_POR_EXECUCAO]
    for de, ate in trechos(agora_vao):
        coleta.pontos += banco.copiar_pontos(conexao, de, ate, contorno_do_estado())
    coleta.horas_com_pontos = len(agora_vao)
    coleta.horas_sem_pontos = len(faltam) - len(agora_vao)


def a_recontar(atuais: pd.DataFrame, guardadas: pd.DataFrame) -> list[pd.Timestamp]:
    # As horas cujos arquivos mudaram desde a última contagem, ou que nunca foram contadas. Nunca
    # com menos arquivos do que a contagem tinha (com os trechos sem arquivo): os flashes da hora
    # velha já saíram da glm_rt
    juntas = atuais.merge(guardadas, on="hora_utc", how="left", suffixes=("", "_contados"))
    mudou = ((juntas["arquivos"] != juntas["arquivos_contados"])
             | (juntas["sem_arquivo"] != juntas["sem_arquivo_contados"]))
    menos = (juntas["arquivos"] + juntas["sem_arquivo"]
             < juntas["arquivos_contados"] + juntas["sem_arquivo_contados"])
    return list(juntas.loc[mudou & ~menos, "hora_utc"])


def limpar(conexao: psycopg.Connection, coleta: ColetaDeRaios, agora: datetime | None = None) -> None:
    # Os flashes da nossa glm_rt com mais de config.DIAS_DOS_FLASHES_GLM dias, das horas já contadas
    # com todos os arquivos que têm no controle. Com a fonte do colega, a contagem não sai da glm_rt
    if config.FONTE_GLM != "nossa" or not config.DIAS_DOS_FLASHES_GLM:
        return
    agora = pd.Timestamp.now(tz="UTC") if agora is None else pd.Timestamp(agora).tz_convert("UTC")
    antes = (agora - pd.Timedelta(days=config.DIAS_DOS_FLASHES_GLM)).floor("h")
    velhas = banco.horas_velhas_da_glm_rt(conexao, antes)
    chegando = velhas["ultima_entrada"] > agora - pd.Timedelta(minutes=config.MINUTOS_PARA_A_HORA_ASSENTAR_GLM)
    assentadas = velhas[~chegando.fillna(False).astype(bool)]
    contadas = assentadas.loc[assentadas["contados"].notna() & (assentadas["contados"] >= assentadas["arquivos"])
                              & assentadas["com_pontos"].notna() & (assentadas["com_pontos"] >= assentadas["arquivos"]),
                              "hora_utc"]
    coleta.nao_contadas = len(assentadas) - len(contadas)
    for hora in list(contadas)[:HORAS_APAGADAS_POR_EXECUCAO]:
        _, flashes = banco.apagar_hora_da_glm_rt(conexao, hora)
        coleta.horas_apagadas += 1
        coleta.flashes_apagados += flashes
        coleta.ate_onde = hora
    coleta.horas_por_apagar = len(contadas) - coleta.horas_apagadas


def coletar(conexao: psycopg.Connection, agora: datetime | None = None, primeiro=()) -> ColetaDeRaios:
    conexao.execute(f"SET statement_timeout = '{LIMITE_DA_CONSULTA}'")
    conexao.execute("SELECT pg_advisory_lock(%s)", (TRAVA_DA_CONTAGEM,))
    conexao.commit()
    try:
        return _coletar(conexao, agora, primeiro)
    finally:
        if conexao.info.transaction_status == psycopg.pq.TransactionStatus.INERROR:
            conexao.rollback()
        conexao.execute("SELECT pg_advisory_unlock(%s)", (TRAVA_DA_CONTAGEM,))
        conexao.commit()


def _coletar(conexao: psycopg.Connection, agora: datetime | None, primeiro=()) -> ColetaDeRaios:
    comeco = time.monotonic()
    coleta = ColetaDeRaios()
    ultimo = banco.ultimo_id_dos_raios(conexao)
    novos = banco.controle_do_glm(conexao, max(ultimo - FOLGA_DE_IDS, 0))
    coleta.arquivos_novos = int((novos["id"] > ultimo).sum())
    candidatas = set(hora_do_arquivo(novos["referencia"])) | set(banco.horas_de_raios_incompletas(conexao))
    if candidatas:
        atuais = banco.arquivos_do_glm(conexao, candidatas)
        guardadas = banco.cobertura_dos_raios(conexao, horas=candidatas)
        coleta.horas = sorted(a_recontar(atuais, guardadas))
        print(f"⚡ {coleta.arquivos_novos} arquivos novos no controle do GLM; {len(coleta.horas)} horas para "
              f"recontar", flush=True)
        for de, ate in trechos(coleta.horas):
            antes = time.monotonic()
            flashes = banco.contar_raios(conexao, de, ate, atuais, contorno_do_estado())
            coleta.flashes += flashes
            horas = round((ate - de) / UMA_HORA)
            print(f"   {de:%d/%m %H:%M} a {ate:%d/%m %H:%M} UTC: {horas} h, {flashes} flashes "
                  f"({time.monotonic() - antes:.1f} s)", flush=True)
    if not novos.empty:
        banco.guardar_ultimo_id_dos_raios(conexao, max(int(novos["id"].max()), ultimo))
    coleta.incompletas = len(banco.horas_de_raios_incompletas(conexao))
    copiar_pontos(conexao, coleta, agora, primeiro)
    limpar(conexao, coleta, agora)
    relatar(conexao, coleta, time.monotonic() - comeco)
    return coleta


def relatar(conexao: psycopg.Connection, coleta: ColetaDeRaios, segundos: float) -> None:
    primeira, ultima = banco.alcance_dos_raios(conexao)
    alcance = (f"; o banco tem de {primeira - UMA_HORA:%d/%m/%Y %H:%M} a {ultima:%d/%m/%Y %H:%M} UTC"
               if primeira is not None else "")
    print(f"✅ {len(coleta.horas)} horas recontadas, {coleta.flashes} flashes na caixa ({segundos:.0f} s){alcance}")
    if coleta.incompletas:
        print(f"   ⏳ {coleta.incompletas} horas sem os {config.ARQUIVOS_GLM_POR_HORA} arquivos (a hora corrente, "
              "o começo do histórico, os pendentes e os que o tempo real do GLM perdeu): são conferidas a cada "
              "execução e recontadas se o arquivo chegar")
    if coleta.horas_com_pontos:
        print(f"   📍 Pontos de {config.UF}: {coleta.horas_com_pontos} horas copiadas ({coleta.pontos} flashes) para a "
              "raios_glm_pontos" + (f"; {coleta.horas_sem_pontos} ficam para as próximas execuções (até "
                                    f"{HORAS_DE_PONTOS_POR_EXECUCAO} por vez)" if coleta.horas_sem_pontos else ""))
    if coleta.horas_apagadas:
        print(f"   🧹 Flashes com mais de {config.DIAS_DOS_FLASHES_GLM} dias: {coleta.horas_apagadas} horas apagadas "
              f"da glm_rt ({coleta.flashes_apagados} flashes, até {coleta.ate_onde:%d/%m/%Y %H:%M} UTC); a "
              "contagem delas fica")
    if coleta.horas_por_apagar:
        print(f"   🧹 {coleta.horas_por_apagar} horas velhas ficam para as próximas execuções "
              f"(até {HORAS_APAGADAS_POR_EXECUCAO} por vez)")
    if coleta.nao_contadas:
        print(f"   ⚠️ {coleta.nao_contadas} horas com mais de {config.DIAS_DOS_FLASHES_GLM} dias ficaram na glm_rt: "
              f"os flashes delas ainda não estão todos na contagem ou nos pontos de {config.UF}")
