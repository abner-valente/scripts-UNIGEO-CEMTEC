"""Chuva: acumulados em janelas que olham para trás, e a cascata do período.

A chuva é a única grandeza que precisa de dado **fora** do período escolhido: um acumulado de
96 h, ou o do mês, começa antes do início da janela que a pessoa marcou na barra lateral. Por
isso ela não mora no catálogo de `app/variaveis.py`, onde todo produto respeita a janela — e por
isso tem aba própria, com a sua própria carga de dados.

As janelas seguem a convenção do projeto, `(início, fim]`: a leitura de uma hora cobre a hora
que termina nela, então entra a leitura do fim e não a do início.

Nas janelas longas, a estação que mediu pouco ou que mediu zero com chuva em volta sai sozinha do
mapa (`invalidas`, mais abaixo).

O dia e as janelas seguem um de três métodos (`Metodo`, mais abaixo): o horário do estado, o do
INMET (de 12 a 12 UTC) e o da OMM (de 00 a 24 UTC).

Só cálculo, sem tela, para poder ser testado.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from modulos import calculos

# Janelas que a equipe pediu, em horas, mais o acumulado do mês corrente.
JANELAS_HORAS = (3, 6, 12, 24, 48, 72, 96)
MENSAL = "Mensal"
# Do primeiro dia do período da barra lateral até o instante escolhido: com o instante no fim do
# período, que é o padrão, é a chuva do período inteiro (de 17/10 a 03/11, por exemplo), que
# nenhuma janela fixa alcança quando passa de 96 h ou atravessa a virada do mês
PERIODO = "Período"
COLUNA = "CHUVA"
# Nome que a cascata do estado usa no lugar da estação, por ela juntar todas numa linha só.
TODO_O_ESTADO = "Todo o estado"


def rotulos() -> list[str]:
    return [f"{horas} h" for horas in JANELAS_HORAS] + [MENSAL, PERIODO]


def legenda(rotulo: str) -> str:
    # O título de cada acumulado na tela: "Chuva 24 h", "Chuva Mensal", "Chuva do período"
    return "Chuva do período" if rotulo == PERIODO else f"Chuva {rotulo}"


def inicio_necessario(fim: datetime) -> datetime:
    return min(_comeco_do_mes(fim), fim - timedelta(hours=max(JANELAS_HORAS)))


def inicio_da_carga(fim: datetime) -> datetime:
    # Um dia antes do que as janelas pedem no horário do estado: no INMET e na OMM o dia começa na
    # véspera, em MS (o dia 1º, às 08:00 ou às 20:00 do último dia do mês anterior). Assim a troca de
    # método não pede consulta nova
    return inicio_necessario(fim) - timedelta(days=1)


def _comeco_do_mes(fim: datetime) -> datetime:
    return (fim - timedelta(microseconds=1)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def janela(fim: datetime, rotulo: str, inicio_periodo: datetime | None = None) -> tuple[datetime, datetime]:
    if rotulo == MENSAL:
        return _comeco_do_mes(fim), fim
    if rotulo == PERIODO:
        if inicio_periodo is None:
            raise ValueError("O acumulado do período precisa do começo do período.")
        return inicio_periodo, fim
    return fim - timedelta(hours=int(rotulo.split()[0])), fim


def horas_da_janela(fim: datetime, rotulo: str, inicio_periodo: datetime | None = None) -> float:
    comeco, termino = janela(fim, rotulo, inicio_periodo)
    return (termino - comeco).total_seconds() / 3600


def acumulado(leituras: pd.DataFrame, fim: datetime, rotulo: str,
              inicio_periodo: datetime | None = None) -> pd.Series:
    if leituras.empty or COLUNA not in leituras:
        return pd.Series(dtype=float)
    comeco, termino = janela(fim, rotulo, inicio_periodo)
    dentro = leituras[(leituras["dt_local"] > comeco) & (leituras["dt_local"] <= termino)]
    if dentro.empty:
        return pd.Series(dtype=float)
    # min_count=1: a estação sem nenhuma leitura de chuva na janela fica sem dado, e não com 0 mm
    return dentro.groupby("Estação", sort=False)[COLUNA].sum(min_count=1).rename(rotulo)


def cobre(leituras: pd.DataFrame, fim: datetime, rotulo: str, inicio_periodo: datetime | None = None) -> bool:
    if leituras.empty:
        return False
    comeco, _ = janela(fim, rotulo, inicio_periodo)
    return leituras["dt_local"].min() <= comeco + timedelta(hours=1)


# =====================================================
# O MÉTODO: ONDE O DIA VIRA E ONDE A JANELA FECHA
# =====================================================
# Pedido da equipe, 07/12/2026: para a sociedade, as últimas horas no horário local; para a meteorologia
# nacional e internacional, os acumulados no horário universal. Quatro métodos:
# - o do estado (MS, em UTC-4): o dia de 00:00 a 24:00 local, e as janelas terminam em qualquer hora,
#   contando para trás. É o de sempre;
# - INMET: o dia de 12 a 12 UTC, com a data do fim (o de 07/12 vai das 12 UTC de 06/12 às 12 UTC de
#   07/12), como a leitura das 12 UTC das estações convencionais;
# - OMM: o dia de 00 a 24 UTC;
# - UTC (pedido de 14/12/2026): o dia da OMM, mas as janelas terminam em qualquer hora, como no do
#   estado, com as horas em UTC.
# No INMET e na OMM as janelas fecham em horários fixos, em UTC: as de 3, 6 e 12 h nos múltiplos delas
# (00, 03, 06... UTC), e as de 24 h ou mais, o mensal e o do período, na virada do dia do método.
# Cada método é um relógio: o do estado, o UTC ou, no INMET, o UTC adiantado 12 horas, em que o dia de
# 12 a 12 UTC com a data do fim vira um dia de 00:00 a 24:00. Com as leituras nesse relógio
# (`no_relogio`), o dia (a leitura das 00:00 fecha o anterior), o começo do mês e o do período saem das
# contas de sempre. A hora que vai para a tela nunca sai dele: é a UTC e a do estado (`hora`)
UTC = timezone.utc


@dataclass(frozen=True)
class Metodo:
    nome: str
    horas_do_utc: int | None   # o relógio do método, em horas a partir do UTC; None é o horário do estado
    regra: str = ""            # o dia do método, curto, para os textos
    qualquer_hora: bool = False   # a janela termina em qualquer hora, como no do estado

    @property
    def em_utc(self) -> bool:
        # O dia no relógio do método, e a hora na tela em UTC, com a do estado ao lado
        return self.horas_do_utc is not None

    @property
    def fixo(self) -> bool:
        # As janelas fecham em horários fixos, em UTC
        return self.em_utc and not self.qualquer_hora

    def relogio(self, fuso):
        if self.horas_do_utc is None:
            return fuso
        return timezone(timedelta(hours=self.horas_do_utc)) if self.horas_do_utc else UTC


LOCAL = Metodo("Local", None)
INMET = Metodo("INMET", 12, "12 a 12 UTC, com a data do fim")
OMM = Metodo("OMM", 0, "00 a 24 UTC")
EM_UTC = Metodo("UTC", 0, "00 a 24 UTC", qualquer_hora=True)
METODOS = {metodo.nome: metodo for metodo in (LOCAL, INMET, OMM, EM_UTC)}
# Na previsão o método só diz onde o dia vira, e o do UTC seria o mesmo da OMM
METODOS_DO_DIA = [metodo.nome for metodo in METODOS.values() if not metodo.qualquer_hora]


def no_relogio(leituras: pd.DataFrame, metodo: Metodo, fuso) -> pd.DataFrame:
    if not metodo.em_utc or leituras.empty or "dt_local" not in leituras:
        return leituras
    return leituras.assign(dt_local=leituras["dt_local"].dt.tz_convert(metodo.relogio(fuso)))


def comeco_do_dia(dia: date, metodo: Metodo, fuso) -> pd.Timestamp:
    # 00:00 no estado, 12 UTC da véspera no INMET, 00 UTC na OMM
    return pd.Timestamp(dia).tz_localize(metodo.relogio(fuso))


def passo_de_fechamento(rotulo: str) -> int:
    if rotulo in (MENSAL, PERIODO):
        return 24
    return min(int(rotulo.split()[0]), 24)


def fecha(instante, rotulo: str, metodo: Metodo, fuso) -> bool:
    if not metodo.fixo:
        return True
    no_metodo = pd.Timestamp(instante).tz_convert(metodo.relogio(fuso))
    return no_metodo.minute == 0 and no_metodo.hour % passo_de_fechamento(rotulo) == 0


def fechamentos(instantes, rotulo: str, metodo: Metodo, fuso) -> list:
    return [instante for instante in instantes if fecha(instante, rotulo, metodo, fuso)]


# =====================================================
# A BARRA "ACUMULADO ATÉ"
# =====================================================
# Pedido da equipe, 08/12/2026: a barra mostra a janela inteira, com um marcador no começo e outro no
# fim, que andam juntos (arrastando um, o outro vai atrás, a janela sempre do mesmo tamanho; no mensal
# o começo fica preso no dia 1º, e no do período os dois andam livres dentro dele, pedido de
# 14/12/2026). Ela vai até o último registro,
# e não até o fim do dia, e a janela que estava no último registro anda com ele quando chega a hora nova.
# `fins` são os instantes em que a janela pode terminar, em ordem: os fechamentos do método dentro do
# período, até o último registro
def ultimo_dia_da_barra(ultimo_do_periodo: date, hoje: date) -> date:
    # Até que dia a barra vai: com o período chegando a ontem ou a hoje (o padrão da barra lateral desde
    # 09/12/2026), até hoje, e a janela termina no último registro de hoje (pedido de 08/12/2026). Um
    # período mais antigo, escolhido para olhar um evento passado, fica como está
    return hoje if ultimo_do_periodo >= hoje - timedelta(days=1) else ultimo_do_periodo


def ate_o_ultimo_registro(fim, *tabelas: pd.DataFrame):
    # O fim das cascatas e da série do ponto: o último registro de chuva, quando vem antes de `fim`. Com o
    # período chegando a hoje, o INMET manda as horas que ainda não passaram, sem valor, e elas virariam
    # degraus secos (pedido de 09/12/2026)
    marcas = [tabela.loc[tabela[COLUNA].notna(), "dt_local"].max() for tabela in tabelas
              if tabela is not None and COLUNA in tabela]
    marcas = [marca for marca in marcas if pd.notna(marca)]
    return min(pd.Timestamp(fim), max(marcas)) if marcas else fim


def tamanho_fixo(rotulo: str) -> bool:
    return rotulo not in (MENSAL, PERIODO)


def comeco_na_barra(fim, rotulo: str, metodo: Metodo, fuso, inicio_periodo=None) -> pd.Timestamp:
    # O começo da janela que termina em `fim`, contado no relógio do método (é nele que o mês e o
    # período começam à 00:00), e devolvido no fuso de `fim`
    fim = pd.Timestamp(fim)
    comeco, _ = janela(fim.tz_convert(metodo.relogio(fuso)), rotulo, inicio_periodo)
    return pd.Timestamp(comeco).tz_convert(fim.tz)


def marcas_da_barra(fins: list, rotulo: str, metodo: Metodo, fuso, inicio_periodo=None) -> list:
    # As opções da barra: do começo da primeira janela ao último fim, nos fechamentos do método
    comeco = comeco_na_barra(fins[0], rotulo, metodo, fuso, inicio_periodo)
    horas = pd.date_range(comeco, fins[-1], freq="h")
    return sorted(set(fechamentos(horas, rotulo, metodo, fuso)) | {comeco} | set(fins))


def janela_na_barra(escolhida, antes, fins: list, rotulo: str, metodo: Metodo, fuso,
                    inicio_periodo=None) -> tuple[pd.Timestamp, pd.Timestamp]:
    # O (começo, fim) que a barra mostra. `escolhida` é o par que ela tem agora (depois de a pessoa
    # arrastar um marcador), ou None; `antes`, o que `lembranca_da_barra` guardou na execução anterior,
    # ou None. O marcador que andou manda: o fim arrastado fica, e o começo arrastado leva o fim junto
    # (no mensal o começo não anda: volta ao dia 1º; no do período ele fica onde a pessoa o deixou).
    # Sem arrastar, a janela fica onde estava, ou anda com o último registro, se estava nele
    arrastou, comeco, livre = False, None, None
    if antes is None:
        fim = fins[-1]
    else:
        comeco_antes, fim_antes, estava_no_fim, livre = antes
        comeco, fim_escolhido = escolhida if escolhida is not None else (comeco_antes, fim_antes)
        if fim_escolhido != fim_antes:
            fim, arrastou = fim_escolhido, True
        elif comeco != comeco_antes and tamanho_fixo(rotulo):
            fim, arrastou = pd.Timestamp(comeco) + timedelta(hours=int(rotulo.split()[0])), True
        else:
            fim = fins[-1] if estava_no_fim else fim_antes
    # O fim é um dos `fins`: o último até ele. Antes do primeiro, o primeiro, se a pessoa arrastou para
    # lá; se não (outro período, mais adiante), o último, como na primeira vez
    ate_ele = [opcao for opcao in fins if opcao <= fim]
    fim = ate_ele[-1] if ate_ele else (fins[0] if arrastou else fins[-1])
    if rotulo != PERIODO:
        return comeco_na_barra(fim, rotulo, metodo, fuso, inicio_periodo), fim
    # No do período, os dois marcadores andam livres dentro dele (pedido de 14/12/2026): o começo
    # arrastado fica; sem arrastar, fica o que a pessoa escolheu antes, ou o começo do período
    if antes is None or comeco == comeco_antes:
        comeco = livre[1] if livre is not None and livre[0] == pd.Timestamp(inicio_periodo).date() else None
    return comeco_no_periodo(comeco, fim, fins, metodo, fuso, inicio_periodo), fim


def comeco_no_periodo(comeco, fim, fins: list, metodo: Metodo, fuso, inicio_periodo) -> pd.Timestamp:
    # O começo do acumulado do período numa marca da barra, antes do fim (a janela tem ao menos um passo:
    # uma hora no horário do estado, um dia no INMET e na OMM). Sem começo escolhido, ou com um de antes
    # do período, o começo do período
    marcas = [marca for marca in marcas_da_barra(fins, PERIODO, metodo, fuso, inicio_periodo) if marca < fim]
    if comeco is None:
        return marcas[0]
    ate_ele = [marca for marca in marcas if marca <= comeco]
    return ate_ele[-1] if ate_ele else marcas[0]


def lembranca_da_barra(comeco, fim, fins: list, rotulo: str, inicio_periodo=None) -> tuple:
    # O `antes` da execução seguinte: o par, se o fim estava no último registro (para andar com ele) e,
    # no do período, o começo que a pessoa escolheu, com o primeiro dia do período (outro período na
    # barra lateral volta o começo ao dele; outro método mantém o dia)
    livre = ((pd.Timestamp(inicio_periodo).date(), comeco)
             if rotulo == PERIODO and comeco > pd.Timestamp(inicio_periodo) else None)
    return comeco, fim, fim == fins[-1], livre


def hora(instante, metodo: Metodo, fuso, uf: str, com_ano: bool = False) -> str:
    # No horário do estado; nos métodos em UTC, em UTC com a do estado ao lado: "07/12 12 UTC (08:00 MS)",
    # e com a data quando ela muda: "08/12 00 UTC (07/12 20:00 MS)"
    data = "%d/%m/%Y" if com_ano else "%d/%m"
    local = pd.Timestamp(instante).tz_convert(fuso)
    if not metodo.em_utc:
        return local.strftime(f"{data} %H:%M")
    utc = pd.Timestamp(instante).tz_convert(UTC)
    no_estado = local.strftime("%H:%M" if local.date() == utc.date() else f"{data} %H:%M")
    return f"{utc.strftime(data)} {utc:%H} UTC ({no_estado} {uf})"


def janela_em_texto(comeco, fim, metodo: Metodo, fuso, uf: str, com_ano: bool = False) -> str:
    return f"{hora(comeco, metodo, fuso, uf, com_ano)} a {hora(fim, metodo, fuso, uf, com_ano)}"


def dia_em_texto(dia: date, metodo: Metodo, fuso, uf: str) -> str:
    # Só a data no horário do estado; nos métodos em UTC, com o começo e o fim do dia
    if not metodo.em_utc:
        return f"{dia:%d/%m/%Y}"
    comeco = comeco_do_dia(dia, metodo, fuso)
    return f"{dia:%d/%m/%Y} · {metodo.nome}, de {janela_em_texto(comeco, comeco + pd.Timedelta(days=1), metodo, fuso, uf)}"


def nota_dos_dias(metodo: Metodo) -> str:
    return f" Dias no método {metodo.nome} ({metodo.regra})." if metodo.em_utc else ""


# No subtítulo do boletim, que não cabe a hora do estado ao lado: nos métodos em UTC, só em UTC, com o
# método (no do UTC, o "UTC" já diz qual é)
def janela_no_boletim(comeco, fim, metodo: Metodo) -> str:
    de, ate = (pd.Timestamp(instante).tz_convert(UTC) for instante in (comeco, fim))
    return f"{de:%d/%m/%Y %H} a {ate:%d/%m/%Y %H} UTC" + (f" ({metodo.nome})" if metodo.fixo else "")


def dia_no_boletim(dia: date, metodo: Metodo, fuso) -> str:
    comeco = comeco_do_dia(dia, metodo, fuso)
    de, ate = comeco.tz_convert(UTC), (comeco + pd.Timedelta(days=1)).tz_convert(UTC)
    nome = f"{metodo.nome}: " if metodo.fixo else ""
    return f"{dia:%d/%m/%Y} ({nome}{de:%d/%m %H} a {ate:%d/%m %H} UTC)"


def cascata(leituras: pd.DataFrame, por_dia: bool, ultimas_horas: int = 24) -> pd.DataFrame:
    if leituras.empty or COLUNA not in leituras:
        return pd.DataFrame(columns=["Estação", "Passo", "ordem", "valor", "base", "topo", "tipo"])

    marcas = leituras["dt_local"]
    # No diário a leitura das 00:00 fecha o dia anterior, como nos produtos e no catálogo
    quando = (marcas - pd.Timedelta(hours=1)).dt.normalize() if por_dia else marcas
    passos = leituras.assign(_quando=quando)
    if not por_dia:
        ultimos = sorted(passos["_quando"].unique())[-ultimas_horas:]
        passos = passos[passos["_quando"].isin(ultimos)]
    # A estação sem nenhuma leitura de chuva nos passos fica fora, e não vira uma cascata de 0 mm.
    # Quem mediu algumas horas continua somando só as que mediu.
    passos = passos[passos.groupby("Estação")[COLUNA].transform("count") > 0]

    somas = (passos.groupby(["Estação", "_quando"], sort=True)[COLUNA].sum()
             .reset_index().rename(columns={COLUNA: "valor"}))
    # Só a hora nas barras horárias: são todas do mesmo dia ou do anterior, e a data completa
    # em 24 rótulos inclinados não caberia.
    formato = "%d/%m" if por_dia else "%H:%M"
    somas["Passo"] = somas["_quando"].dt.strftime(formato)
    somas["base"] = somas.groupby("Estação")["valor"].cumsum() - somas["valor"]
    somas["topo"] = somas["base"] + somas["valor"]
    somas["ordem"] = somas.groupby("Estação").cumcount()
    somas["tipo"] = "passo"

    totais = (somas.groupby("Estação", sort=False)
              .agg(valor=("valor", "sum"), ordem=("ordem", "max"))
              .reset_index()
              .assign(Passo="Total", base=0.0, tipo="total"))
    totais["topo"] = totais["valor"]
    totais["ordem"] = totais["ordem"] + 1

    colunas = ["Estação", "Passo", "ordem", "valor", "base", "topo", "tipo"]
    return pd.concat([somas[colunas], totais[colunas]], ignore_index=True)


def cascata_do_estado(leituras: pd.DataFrame, por_dia: bool, ultimas_horas: int = 24) -> pd.DataFrame:
    if leituras.empty or COLUNA not in leituras:
        return cascata(leituras, por_dia, ultimas_horas)
    return cascata(leituras.assign(**{"Estação": TODO_O_ESTADO}), por_dia, ultimas_horas)


# =====================================================
# A REGRA DA CHUVA: AS ESTAÇÕES QUE SAEM SOZINHAS
# =====================================================
# Pedido da equipe, 27/11/2026: algumas estações mandam chuva errada, como 0,0 mm, e o CICOE é para o
# público, que não tira estação na mão. Nas janelas de 96 h, do mês e do período (esta desde 02/12/2026,
# pedido da equipe; no CICOE, os 30 dias), sai do mapa e da interpolação da chuva a estação que:
# - mandou leitura em menos de 90% das horas da janela. O zero conta como leitura: é a hora sem chuva
#   (em 30 dias, a estação que mais teve horas com chuva teve 23% delas, medido em 27/11/2026);
# - ou somou 0,0 mm enquanto pelo menos 2/3 das vizinhas a até 100 km (no mínimo duas) mediram 1 mm
#   ou mais: o sensor parado em zero, que a contagem não pega. Versão de 30/11/2026, escolhida pela
#   equipe; a de antes (a mediana das vizinhas a até 50 km com 10 mm ou mais) deixava passar a estação
#   sem vizinha a 50 km (Corumbá, Faz. Xaraes) e os dois pluviômetros a 1 km um do outro que zeram
#   juntos e contam o zero um do outro (os do CEMADEN em Nioaque).
# As horas contadas são as que pelo menos metade da rede já mandou: a última, que ainda está
# chegando, e um buraco da rede inteira (a API, o coletor) não tiram ninguém. O INMET (as estações do
# estado e as vizinhas) e o CEMADEN são redes separadas nessa conta. Na distância e nas vizinhas, as
# três entram juntas
JANELAS_VALIDADAS = ("96 h", "720 h", MENSAL, PERIODO)
FRACAO_MINIMA = 0.9
RAIO_DAS_VIZINHAS_KM = 100.0
CHUVA_DAS_VIZINHAS_MM = 1.0       # a vizinha que mediu isto ou mais na janela choveu
VIZINHAS_COM_CHUVA = (2, 3)       # pelo menos 2 de cada 3 vizinhas choveram
VIZINHAS_MINIMAS = 2
SEM_CHUVA = 0.05   # mm: abaixo disso a soma é zero (a soma de leituras de 0,0 pode não dar 0 exato)


def validada(rotulo: str) -> bool:
    return rotulo in JANELAS_VALIDADAS


def _na_janela(leituras: pd.DataFrame, comeco: datetime, fim: datetime) -> pd.DataFrame:
    if leituras.empty or COLUNA not in leituras:
        return leituras.iloc[0:0]
    return leituras[(leituras["dt_local"] > comeco) & (leituras["dt_local"] <= fim) & leituras[COLUNA].notna()]


def horas_entregues(leituras: pd.DataFrame, comeco: datetime, fim: datetime) -> pd.Index:
    # As horas de (comeco, fim] que pelo menos metade das estações com leitura na janela já mandou
    dentro = _na_janela(leituras, comeco, fim)
    if dentro.empty:
        return pd.Index([])
    por_hora = dentro.groupby("dt_local")["Estação"].nunique()
    return por_hora.index[por_hora >= dentro["Estação"].nunique() / 2]


def completude(leituras: pd.DataFrame, comeco: datetime, fim: datetime) -> pd.Series:
    # A fração das horas entregues em que cada estação com alguma leitura na janela mandou a dela
    horas = horas_entregues(leituras, comeco, fim)
    dentro = _na_janela(leituras, comeco, fim)
    if not len(horas):
        return pd.Series(dtype=float)
    mandadas = dentro[dentro["dt_local"].isin(horas)].groupby("Estação")["dt_local"].nunique()
    return (mandadas.reindex(dentro["Estação"].unique(), fill_value=0) / len(horas)).rename("completude")


def _pct(fracao: float) -> str:
    # Para baixo: 89,6% sai 89%, e não 90%, que passaria na regra
    return f"{int(fracao * 100 + 1e-9)}%"


def invalidas(redes: list[pd.DataFrame], comeco: datetime, fim: datetime,
              coordenadas: pd.DataFrame) -> dict[str, str]:
    # As estações que a regra tira, com o motivo de cada uma. `redes`: as leituras de cada rede (as
    # colunas "Estação", "dt_local" e CHUVA); `coordenadas`: "Estação", "Longitude" e "Latitude"
    motivos: dict[str, str] = {}
    totais: dict[str, float] = {}
    for leituras in redes:
        for estacao, fracao in completude(leituras, comeco, fim).items():
            if fracao < FRACAO_MINIMA:
                motivos[estacao] = f"leitura em {_pct(fracao)} das horas"
        dentro = _na_janela(leituras, comeco, fim)
        if not dentro.empty:
            totais.update(dentro.groupby("Estação")[COLUNA].sum().to_dict())
    lugares = coordenadas.drop_duplicates("Estação").set_index("Estação")[["Longitude", "Latitude"]].astype(float)
    validas = [estacao for estacao in totais if estacao not in motivos and estacao in lugares.index]
    if not validas:
        return motivos
    lons, lats = lugares.loc[validas, "Longitude"].to_numpy(), lugares.loc[validas, "Latitude"].to_numpy()
    distancias = calculos.distancia_km(lons[:, None], lats[:, None], lons[None, :], lats[None, :])
    somas = np.array([totais[estacao] for estacao in validas])
    for i, estacao in enumerate(validas):
        if somas[i] >= SEM_CHUVA:
            continue
        perto = (distancias[i] <= RAIO_DAS_VIZINHAS_KM) & (np.arange(len(validas)) != i)
        total, choveram = int(perto.sum()), int((somas[perto] >= CHUVA_DAS_VIZINHAS_MM).sum())
        parte, todo = VIZINHAS_COM_CHUVA
        if total >= VIZINHAS_MINIMAS and choveram * todo >= total * parte:
            motivos[estacao] = f"0,0 mm, e {choveram} de {total} vizinhas a até {RAIO_DAS_VIZINHAS_KM:.0f} km choveram"
    return motivos


def sem_as_devolvidas(pela_regra: dict[str, str], devolvidas) -> dict[str, str]:
    # As que a regra tirou, menos as que o técnico devolveu ao mapa na gaveta (pedido de 08/12/2026):
    # a devolvida volta inteira, ao ponto, ao ranking e à interpolação
    devolvidas = set(devolvidas)
    return {nome: motivo for nome, motivo in pela_regra.items() if nome not in devolvidas}


REDES_DA_GAVETA = ("INMET", "CEMADEN", "ANA")


def por_estado_e_rede(motivos: dict[str, str], cadastro: pd.DataFrame,
                      uf: str) -> list[tuple[str, list[tuple[str, list[tuple[str, str]]]]]]:
    # As que a regra tirou, para a gaveta (pedido de 30/11/2026): por estado, o do painel (`uf`)
    # primeiro e os outros pela sigla, e em cada um por rede (o INMET, o CEMADEN e a ANA), com o motivo.
    # `cadastro`: as colunas "Estação", "SG_ESTADO" e "rede". A que não está no cadastro vai no fim,
    # com o estado vazio
    onde = cadastro.drop_duplicates("Estação").set_index("Estação")
    grupos: dict[str, dict[str, list[tuple[str, str]]]] = {}
    for nome, motivo in sorted(motivos.items()):
        estado = onde["SG_ESTADO"].get(nome, "") if nome in onde.index else ""
        rede = onde["rede"].get(nome, REDES_DA_GAVETA[0]) if nome in onde.index else REDES_DA_GAVETA[0]
        grupos.setdefault(estado if isinstance(estado, str) else "", {}).setdefault(rede, []).append((nome, motivo))
    ordem = sorted(grupos, key=lambda estado: (estado != uf, estado == "", estado))
    return [(estado, [(rede, grupos[estado][rede]) for rede in REDES_DA_GAVETA if rede in grupos[estado]])
            for estado in ordem]
