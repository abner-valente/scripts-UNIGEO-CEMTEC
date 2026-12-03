"""O coletor da ANA: leva as leituras das telemétricas de MS e da faixa da divisa para o banco.

O `coletar.py` chama os três trabalhos:

- **de hora em hora** (`coletar_ultimas`): pede à ANA, em lotes de 10 estações (o máximo dela), as
  leituras que ela gravou ou corrigiu desde a última leitura do banco, com duas horas de folga. Pega
  a leitura que chegou atrasada (a estação sem sinal guarda e manda depois) e a que a ANA corrigiu, e
  o banco só reescreve a que mudou. Se a última leitura do banco é de mais de 22 horas atrás (a
  máquina, o banco ou a ANA fora), a busca passa a ser pela data da leitura, dos dias desde ela, até
  os 30 que a ANA dá numa consulta; mais que isso é com o histórico;
- **uma vez por dia** (`atualizar_cadastro`): o inventário de MS e dos cinco estados vizinhos, com
  as telemétricas de MS e as dos vizinhos a até `config.FAIXA_ANA_KM` da divisa. São ~45 MB de
  inventário (o de SP e o de MG, ~14 MB cada), por isso uma vez por dia, e não de hora em hora;
- **uma vez só** (`carregar_historico`): os dias desde 2015 (decidido em 02/12/2026), em janelas de
  até 30 dias, do dia mais novo para o mais antigo, retomando de onde parou. O mais perto de hoje é o
  que os meteorologistas mais usam (03/12/2026): ele entra primeiro, e se a carga parar, o que falta
  é o mais antigo. A janela entra inteira ou não entra: com uma consulta que
  falhou, ela fica para a próxima execução, que pede só os dias que faltam no banco (o dia pela
  metade conta como faltando: banco.dias_ana_guardados). Medido em 02/12/2026: ~1 a 2 min por
  janela, ~145 janelas desde 2015, umas 4 horas. As duas datas valem em qualquer ordem, e as
  estações são as do cadastro do banco: o inventário só vem antes com o cadastro vazio (com a ANA
  instável, ele levava minutos em cada retomada).

A conexão com o banco abre só para ler e para gravar, e fica fechada enquanto a ANA responde: o
servidor derruba a conexão parada há 10 minutos, e com a ANA instável (503 e 504 seguidos, cada um
com as suas tentativas) uma rodada de consultas passa disso. Até 03/12/2026 a conexão abria no
começo e esperava as consultas; nessas horas a gravação no fim caía, e o que tinha vindo se perdia.

O código que volta nas leituras sem estar no cadastro (a telemétrica de dois códigos, ana.py) é
procurado no inventário da ANA e entra no cadastro antes das leituras; o que nem lá existe fica de
fora, com aviso, para não derrubar a gravação das outras.
"""
import math
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import psycopg

from . import ana, banco, config
from .coletor_inmet import Coleta

# MS e os vizinhos: o Paraguai e a Bolívia não estão na ANA
UFS_DA_FAIXA = ("MS", "MT", "GO", "MG", "SP", "PR")
PROJECAO_DA_FAIXA = "EPSG:5880"   # a policônica do Brasil, em metros
# De hora em hora, o que a ANA gravou desde a última leitura do banco, mais esta folga: a leitura
# chega 20 a 40 minutos depois da medição, e uma execução perdida fica coberta pela seguinte
FOLGA_HORAS = 2
INICIO_DO_HISTORICO = date(2015, 1, 1)
# No histórico, os últimos dias são pedidos sempre: o de hoje entrou pela metade, e o de ontem ainda
# recebe a leitura atrasada. Assim, rodar a carga de novo fecha o buraco
DIAS_RECENTES = 2
# Consultas seguidas sem resposta (cada uma já com as suas tentativas) que dizem que a ANA está fora
# do ar: a coleta para, e o resto fica para depois
FALHAS_SEGUIDAS = 4


@dataclass
class Cadastro:
    estacoes: int = 0    # as telemétricas da faixa
    vizinhas: int = 0    # delas, as dos estados vizinhos
    mudadas: int = 0     # as novas ou mudadas no banco
    falhas: list[str] = field(default_factory=list)   # os estados cujo inventário falhou


def _hoje(agora: datetime | None = None) -> date:
    return (agora or datetime.now(timezone.utc)).astimezone(config.FUSO_ANA).date()


def _rotulo(dia: date) -> str:
    return f"{dia:%d/%m/%Y}"


def lotes(codigos) -> list[list[int]]:
    codigos = list(codigos)
    tamanho = config.ESTACOES_POR_CONSULTA_ANA
    return [codigos[comeco:comeco + tamanho] for comeco in range(0, len(codigos), tamanho)]


# =====================================================
# O CADASTRO
# =====================================================
def faixa(cadastro: pd.DataFrame, km: float = config.FAIXA_ANA_KM, uf: str = config.UF) -> pd.DataFrame:
    # As estações do estado e as dos vizinhos a até `km` do contorno dele. A de dentro está a 0 km
    import geopandas as gpd  # só aqui: o coletor de hora em hora não precisa carregar o geopandas

    if cadastro.empty:
        return cadastro
    contorno = gpd.read_file(config.recorte_de(uf).shape_uf).to_crs(PROJECAO_DA_FAIXA).union_all()
    pontos = gpd.GeoSeries(gpd.points_from_xy(cadastro["longitude"], cadastro["latitude"]),
                           crs="EPSG:4326").to_crs(PROJECAO_DA_FAIXA)
    perto = pontos.distance(contorno).to_numpy() <= km * 1000
    return cadastro[(cadastro["uf"] == uf).to_numpy() | perto].reset_index(drop=True)


def atualizar_cadastro(conectar: banco.Conectar) -> Cadastro:
    # O estado cujo inventário falhou fica como está no banco: o cadastro só acrescenta e corrige
    comeco = time.monotonic()
    resultado, partes = Cadastro(), []
    for uf in UFS_DA_FAIXA:
        try:
            partes.append(ana.cadastro(uf))
        except ana.ErroANA as erro:
            print(f"    ❌ Inventário de {uf}: {erro}")
            resultado.falhas.append(uf)
    partes = [parte for parte in partes if not parte.empty]
    if partes:
        cadastro = faixa(pd.concat(partes, ignore_index=True))
        resultado.estacoes, resultado.vizinhas = len(cadastro), int((cadastro["uf"] != config.UF).sum())
        with conectar() as conexao:
            resultado.mudadas = banco.gravar_ana_estacoes(conexao, cadastro)
    print(f"🗂️ Cadastro: {resultado.estacoes} telemétricas, {resultado.estacoes - resultado.vizinhas} de "
          f"{config.UF} e {resultado.vizinhas} dos vizinhos a até {config.FAIXA_ANA_KM:g} km da divisa; "
          f"{resultado.mudadas} novas ou mudadas na ANA ({time.monotonic() - comeco:.0f} s)")
    if resultado.falhas:
        print(f"   ⚠️ Sem o inventário de {', '.join(resultado.falhas)}: as estações de lá ficam como estão no banco")
    return resultado


def _codigos_do_banco(conexao: psycopg.Connection) -> set[int]:
    return set(banco.ler_ana_estacoes(conexao)["codigo"].astype(int))


def _cadastrar_as_que_faltam(conectar: banco.Conectar, leituras: pd.DataFrame, conhecidas: set[int],
                             coleta: Coleta) -> pd.DataFrame:
    # O código das leituras que não está no cadastro é procurado no inventário (um por consulta) e
    # entra antes delas: a leitura dele quebraria a chave do cadastro e derrubaria a gravação das
    # outras. O que nem lá existe fica de fora; o que falhou na consulta, também, e conta como falha
    faltam = sorted(set(leituras["codigo"].astype(int)) - conhecidas)
    achadas = []
    for codigo in faltam:
        try:
            achadas.append(ana.estacao(codigo))
        except ana.ErroANA as erro:
            print(f"    ❌ Estação {codigo}, que veio nas leituras sem estar no cadastro: {erro}")
            coleta.falhas.append(f"estação {codigo}")
    achadas = [estacao for estacao in achadas if not estacao.empty]
    if achadas:
        novas = pd.concat(achadas, ignore_index=True)
        with conectar() as conexao:
            coleta.estacoes_novas += banco.gravar_ana_estacoes(conexao, novas)
        conhecidas.update(novas["codigo"].astype(int))
    sem_estacao = [codigo for codigo in faltam if codigo not in conhecidas and f"estação {codigo}" not in coleta.falhas]
    if sem_estacao:
        mostrados = ", ".join(map(str, sem_estacao[:10])) + (", ..." if len(sem_estacao) > 10 else "")
        print(f"    ⚠️ {len(sem_estacao)} códigos vieram nas leituras sem estação no inventário da ANA ({mostrados}): "
              "as leituras deles ficam de fora")
    return leituras[leituras["codigo"].isin(conhecidas)]


# =====================================================
# AS LEITURAS
# =====================================================
def _coletar(conectar: banco.Conectar, codigos: list[int], pedir, conhecidas: set[int],
             tudo_ou_nada: bool = False) -> Coleta:
    # pedir(lote) é a consulta de um lote de estações. Com tudo_ou_nada (o histórico), nada é gravado
    # se alguma consulta falhou: os dias ficam faltando no banco, e a execução seguinte os pede de novo
    coleta, partes, seguidas = Coleta(), [], 0
    for lote in lotes(codigos):
        coleta.consultas += 1
        try:
            partes.append(pedir(lote))
            seguidas = 0
        except ana.ErroANA as erro:
            print(f"    ❌ Estações {lote[0]} a {lote[-1]}: {erro}")
            coleta.falhas.append(f"estações {lote[0]} a {lote[-1]}")
            seguidas += 1
            if seguidas >= FALHAS_SEGUIDAS:
                print(f"    ⛔ {seguidas} consultas seguidas sem resposta: a ANA parece fora do ar, e o resto fica "
                      "para depois")
                coleta.interrompida = True
                break
    partes = [parte for parte in partes if not parte.empty]
    if (tudo_ou_nada and coleta.falhas) or not partes:
        return coleta
    leituras = _cadastrar_as_que_faltam(conectar, pd.concat(partes, ignore_index=True), conhecidas, coleta)
    if tudo_ou_nada and coleta.falhas:
        return coleta
    coleta.leituras = len(leituras)
    with conectar() as conexao:
        coleta.gravadas = banco.gravar_ana_leituras(conexao, leituras)
    return coleta


def janela_das_ultimas(ultima: datetime | None, agora: datetime) -> tuple[str, int]:
    # ("horas", n): o que a ANA gravou nas últimas n horas; ("dias", n): as leituras dos n dias até
    # hoje, pela data da leitura, quando já passou do alcance das horas (24) ou o banco está vazio
    if ultima is None:
        return "dias", min(ana.DIAS_DA_ANA)
    horas = max(math.ceil((agora - ultima) / timedelta(hours=1)), 0) + FOLGA_HORAS
    if horas <= max(ana.HORAS_DA_ANA):
        return "horas", horas
    dias = (_hoje(agora) - ultima.astimezone(config.FUSO_ANA).date()).days + 1
    return "dias", next((janela for janela in ana.DIAS_DA_ANA if janela >= dias), max(ana.DIAS_DA_ANA))


def _conhecidas(conectar: banco.Conectar) -> set[int]:
    # As estações do cadastro do banco, que o trabalho do cadastro atualiza uma vez por dia. Com ele
    # vazio (a primeira execução), o inventário vem antes
    with conectar() as conexao:
        conhecidas = _codigos_do_banco(conexao)
    if not conhecidas:
        print("🗂️ O cadastro da ANA está vazio no banco: antes das leituras, o inventário...")
        atualizar_cadastro(conectar)
        with conectar() as conexao:
            conhecidas = _codigos_do_banco(conexao)
    return conhecidas


def coletar_ultimas(conectar: banco.Conectar, agora: datetime | None = None) -> Coleta:
    comeco = time.monotonic()
    agora = agora or datetime.now(timezone.utc)
    conhecidas = _conhecidas(conectar)
    if not conhecidas:
        print("❌ Sem o cadastro, não há estação para pedir. A próxima execução tenta de novo.")
        return Coleta(falhas=["cadastro"])
    with conectar() as conexao:
        ultima = banco.ultima_leitura_ana(conexao, agora)
    codigos = sorted(conhecidas)
    modo, quantos = janela_das_ultimas(ultima, agora)
    if modo == "horas":
        print(f"🌊 Buscando o que a ANA gravou nas últimas {quantos} horas, em {len(codigos)} estações "
              f"({len(lotes(codigos))} consultas)...")
        pedir = lambda lote: ana.atualizadas(lote, quantos, agora)
    else:
        hoje = _hoje(agora)
        if ultima is not None and hoje - ultima.astimezone(config.FUSO_ANA).date() >= timedelta(days=quantos):
            print(f"⚠️ A última leitura no banco é de {_rotulo(ultima.astimezone(config.FUSO_ANA).date())}: vêm os "
                  f"{quantos} dias que a ANA dá numa consulta, e o que ficar antes é com "
                  f"`python coletar.py ana --historico {ultima.astimezone(config.FUSO_ANA).date():%Y-%m-%d}`")
        print(f"🌊 Buscando as leituras de {_rotulo(hoje - timedelta(days=quantos - 1))} a {_rotulo(hoje)} "
              f"(dias de Brasília), em {len(codigos)} estações ({len(lotes(codigos))} consultas)...")
        pedir = lambda lote: ana.leituras(lote, hoje, quantos)
    coleta = _coletar(conectar, codigos, pedir, conhecidas)
    relatar(coleta, time.monotonic() - comeco)
    return coleta


# =====================================================
# O HISTÓRICO
# =====================================================
def janelas(dias) -> list[tuple[date, int]]:
    # Os dias que faltam em consultas que a ANA aceita: (último dia, dias da janela). Cada janela junta
    # os que cabem em 30 dias a partir do primeiro, e é a menor da ANA que vai dele ao último; ela pode
    # começar antes do primeiro, num dia que já está no banco, que fica como está
    resultado, primeiro, ultimo = [], None, None
    for dia in sorted(set(dias)):
        if primeiro is not None and (dia - primeiro).days >= max(ana.DIAS_DA_ANA):
            resultado.append(_janela(primeiro, ultimo))
            primeiro = None
        primeiro, ultimo = primeiro or dia, dia
    if primeiro is not None:
        resultado.append(_janela(primeiro, ultimo))
    return resultado


def _janela(primeiro: date, ultimo: date) -> tuple[date, int]:
    extensao = (ultimo - primeiro).days + 1
    return ultimo, next(janela for janela in ana.DIAS_DA_ANA if janela >= extensao)


def carregar_historico(conectar: banco.Conectar, desde: date = INICIO_DO_HISTORICO, ate: date | None = None,
                       agora: datetime | None = None) -> Coleta:
    comeco = time.monotonic()
    hoje = _hoje(agora)
    # As duas pontas em qualquer ordem: "--historico 2026-11-30 --ate 2018-05-15" é o mesmo período
    desde, ate = sorted([desde, ate or hoje])
    ate = min(ate, hoje)   # nada do futuro
    conhecidas = _conhecidas(conectar)
    if not conhecidas:
        print("❌ Sem o cadastro, não há estação para pedir. Rode de novo mais tarde.")
        return Coleta(falhas=["cadastro"])
    with conectar() as conexao:
        guardados = banco.dias_ana_guardados(conexao, desde, ate) if desde <= ate else set()
    codigos = sorted(conhecidas)
    recentes = {hoje - timedelta(days=atras) for atras in range(DIAS_RECENTES)}
    faltam = [desde + timedelta(days=n) for n in range((ate - desde).days + 1)]
    faltam = [dia for dia in faltam if dia not in guardados or dia in recentes]
    consultas = janelas(faltam)[::-1]   # do mais novo para o mais antigo
    print(f"📚 Carregando de {_rotulo(ate)} para trás, até {_rotulo(desde)} (dias de Brasília): {len(faltam)} dias "
          f"faltam no banco (os que já estão ficam), em {len(consultas)} janelas de até 30 dias, com "
          f"{len(lotes(codigos))} consultas cada...")
    if not consultas:
        print("   Nada a pedir: todos os dias do período já estão no banco.")
    total = Coleta()
    for ultimo, dias in consultas:
        antes = time.monotonic()
        rotulo = f"{_rotulo(ultimo - timedelta(days=dias - 1))} a {_rotulo(ultimo)}"
        coleta = _coletar(conectar, codigos, lambda lote: ana.leituras(lote, ultimo, dias), conhecidas,
                          tudo_ou_nada=True)
        falhou = bool(coleta.falhas)
        coleta.falhas = [rotulo] if falhou else []
        total.somar(coleta)
        situacao = "⚠️ não gravada, fica para a próxima" if falhou else f"{coleta.gravadas} novas ou mudadas"
        print(f"   {rotulo}: {coleta.leituras} leituras, {situacao} ({time.monotonic() - antes:.0f} s)", flush=True)
        if coleta.interrompida:
            print(f"❌ A ANA parou de responder na janela de {rotulo}: a carga para aqui.")
            break
    relatar(total, time.monotonic() - comeco, "janelas")
    return total


def relatar(coleta: Coleta, segundos: float, o_que: str = "consultas") -> None:
    print(f"✅ {coleta.consultas} consultas à ANA, {coleta.leituras} leituras: {coleta.gravadas} novas ou mudadas "
          f"no banco ({segundos:.0f} s)")
    if coleta.estacoes_novas:
        print(f"   🆕 {coleta.estacoes_novas} estações novas no cadastro, vindas das leituras (fora das telemétricas "
              "da faixa)")
    if coleta.falhas:
        mostradas = ", ".join(coleta.falhas[:10]) + (", ..." if len(coleta.falhas) > 10 else "")
        print(f"   ⚠️ {len(coleta.falhas)} {o_que} falharam ({mostradas}); a próxima execução tenta de novo")
