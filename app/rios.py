"""Os rios: a cota e a vazão das estações fluviométricas telemétricas da ANA.

A página Rios (pedido de 02/12/2026) mostra onde o rio está subindo ou descendo, e quanto. Daqui
saem a situação de cada estação no fim do período (a última leitura, a cota, a variação em 24 h, a
vazão e a tendência), os pontos do mapa, coloridos pela tendência, e as séries dos gráficos, hora a
hora ou por dia. As leituras vêm de `fonte.rio_ana`, só as que a ANA dá como boas: a cota em
centímetros, na régua da estação (não é profundidade nem altitude: a de uma estação não se compara
com a de outra), e a vazão em m³/s.

Só cálculo, sem tela, para poder ser testado.
"""
import html
import re

import numpy as np
import pandas as pd

from app import interativo, servicos, variaveis
from modulos import retiradas

# A cota de 24 h antes é a leitura mais perto desse instante, a até 2 h dele (a estação de hora em hora
# ou com uma leitura perdida ainda tem com que comparar)
VARIACAO = pd.Timedelta(hours=24)
FOLGA_DA_VARIACAO = pd.Timedelta(hours=2)
# A estação cuja última leitura tem mais que isso, contado do fim do período, fica "sem leitura
# recente": a leitura mais nova no banco já tem umas 3 h (02/12/2026), e há estação de hora em hora
RECENTE = pd.Timedelta(hours=6)
# Até esta variação em 24 h, para cima ou para baixo, o rio está estável: a régua é lida em centímetros,
# e o vento e a onda mexem um ou dois
ESTAVEL_CM = 2.0
# Para trás do fim, o que a situação precisa: a estação com a última leitura de até 6 h antes ainda tem
# a de 24 h antes dela, com a folga
PARA_TRAS = VARIACAO + RECENTE + FOLGA_DA_VARIACAO

SUBINDO, DESCENDO, ESTAVEL = "Subindo", "Descendo", "Estável"
SEM_VARIACAO, SEM_LEITURA = "Sem a leitura de 24 h antes", "Sem leitura recente"
TENDENCIAS = [SUBINDO, ESTAVEL, DESCENDO, SEM_VARIACAO, SEM_LEITURA]
# Subindo em vermelho (é o que pede atenção), descendo em verde-azulado; sem dado, cinza claro e branco
CORES = {SUBINDO: [229, 57, 53], ESTAVEL: [144, 164, 174], DESCENDO: [0, 137, 123],
         SEM_VARIACAO: [207, 216, 220], SEM_LEITURA: [255, 255, 255]}

COTA, VAZAO = "COTA", "VAZAO"
COLUNAS_DA_SITUACAO = ["Estação", "CD_ESTACAO", "Rio", "Município", "UF", "Latitude", "Longitude",
                       "Última leitura", "Cota (cm)", "Variação 24 h (cm)", "Vazão (m³/s)", "Tendência"]
VALORES_NO_MAPA = {"Variação 24 h": ("Variação 24 h (cm)", 0, "cm", True), "Cota": ("Cota (cm)", 0, "cm", False),
                   "Vazão": ("Vazão (m³/s)", 1, "m³/s", False)}
SERIES = {COTA: "Cota (cm)", VAZAO: "Vazão (m³/s)"}
COLUNAS_DAS_LEITURAS = ["Estação", "dt_utc", "dt_local", COTA, VAZAO]
# Quatro de cada cinco fluviométricas são das usinas (em 02/12/2026, 68 das 85 de MS e 154 das 190 da
# faixa inteira): o rio
# ali sobe e desce com a operação delas, e a régua do barramento mede o reservatório, com cotas de
# centenas de metros. O nome as entrega
USINAS = re.compile(r"\b(PCH|UHE|CGH)\b")


def de_usina(nome: str) -> bool:
    return bool(USINAS.search(str(nome)))


def juntar(coletados: list[tuple[pd.Series, pd.DataFrame]]) -> pd.DataFrame:
    # As leituras de fonte.rio_ana numa tabela só, com o nome da estação
    tabelas = [dados.assign(**{"Estação": estacao["Estação"]})[COLUNAS_DAS_LEITURAS] for estacao, dados in coletados]
    if not tabelas:
        return pd.DataFrame(columns=COLUNAS_DAS_LEITURAS)
    return pd.concat(tabelas, ignore_index=True)


def tendencia(variacao: float, ultima, ate) -> str:
    if pd.isna(ultima) or ate - ultima > RECENTE:
        return SEM_LEITURA
    if pd.isna(variacao):
        return SEM_VARIACAO
    if abs(variacao) <= ESTAVEL_CM:
        return ESTAVEL
    return SUBINDO if variacao > 0 else DESCENDO


def _da_estacao(dela: pd.DataFrame, ate) -> dict:
    # `dela` vem em ordem de hora. Em numpy: com o pandas, cada estação levava uns 4 ms, e o quadro da
    # linha do tempo do mapa de camadas, com as 180 da faixa, 0,8 s
    cotas, vazoes = dela[COTA].to_numpy(dtype=float), dela[VAZAO].to_numpy(dtype=float)
    com_cota, com_vazao = ~np.isnan(cotas), ~np.isnan(vazoes)
    com_algo = com_cota | com_vazao
    ultima = dela["dt_local"].iloc[np.flatnonzero(com_algo)[-1]] if com_algo.any() else pd.NaT
    cota = variacao = float("nan")
    if com_cota.any():
        horas, valores = dela["dt_local"].to_numpy(dtype="datetime64[ns]")[com_cota], cotas[com_cota]
        cota = float(valores[-1])
        distancia = np.abs(horas - (horas[-1] - VARIACAO.to_timedelta64()))
        mais_perto = int(distancia.argmin())
        if distancia[mais_perto] <= FOLGA_DA_VARIACAO.to_timedelta64():
            variacao = cota - float(valores[mais_perto])
    vazao = float(vazoes[com_vazao][-1]) if com_vazao.any() else float("nan")
    return {"Última leitura": ultima, "Cota (cm)": cota, "Variação 24 h (cm)": variacao, "Vazão (m³/s)": vazao,
            "Tendência": tendencia(variacao, ultima, ate)}


def situacao(leituras: pd.DataFrame, cadastro: pd.DataFrame, ate) -> pd.DataFrame:
    # Uma linha por estação do cadastro com alguma leitura até `ate`, do rio e da estação em ordem.
    # `leituras`: "Estação", "dt_local", COTA e VAZAO; `cadastro`: as colunas de fonte.estacoes_ana
    ate = pd.Timestamp(ate)
    ate_aqui = leituras[leituras["dt_local"] <= ate] if not leituras.empty else leituras
    # Em ordem de hora e separadas por estação de uma vez, e não com uma máscara para cada uma
    ate_aqui = ate_aqui.sort_values("dt_local", kind="stable")
    por_estacao = dict(tuple(ate_aqui.groupby("Estação", sort=False))) if not ate_aqui.empty else {}
    linhas = []
    for _, estacao in cadastro.iterrows():
        dela = por_estacao.get(estacao["Estação"])
        if dela is None:
            continue
        linhas.append({"Estação": estacao["Estação"], "CD_ESTACAO": estacao["CD_ESTACAO"],
                       "Rio": estacao.get("RIO"), "Município": estacao.get("MUNICIPIO"), "UF": estacao["SG_ESTADO"],
                       "Latitude": float(estacao["VL_LATITUDE"]), "Longitude": float(estacao["VL_LONGITUDE"]),
                       **_da_estacao(dela, ate)})
    if not linhas:
        return pd.DataFrame(columns=COLUNAS_DA_SITUACAO)
    tabela = pd.DataFrame(linhas)[COLUNAS_DA_SITUACAO]
    return tabela.sort_values(["Rio", "Estação"], key=lambda coluna: coluna.fillna("~").map(retiradas.sem_acento),
                              kind="stable").reset_index(drop=True)


def recortadas(leituras: pd.DataFrame, ate) -> pd.DataFrame:
    # As leituras que a situação em `ate` usa, de um trecho maior (a linha do tempo do mapa de camadas):
    # (ate - PARA_TRAS, ate], como as que o "Agora" da página Rios lê
    if leituras.empty:
        return leituras
    ate = pd.Timestamp(ate)
    return leituras[(leituras["dt_local"] > ate - PARA_TRAS) & (leituras["dt_local"] <= ate)]


def contagem(tabela: pd.DataFrame) -> dict[str, int]:
    # Quantas estações em cada tendência, na ordem da legenda
    return {nome: int((tabela["Tendência"] == nome).sum()) for nome in TENDENCIAS}


def _numero(valor: float, casas: int, com_sinal: bool = False) -> str:
    return "—" if pd.isna(valor) else interativo._numero(valor, casas, com_sinal)


def _onde(rio, municipio, uf) -> str:
    # "Rio Taquari · Coxim/MS", sem o que faltar
    return " · ".join(str(parte) for parte in (rio, f"{municipio}/{uf}" if isinstance(municipio, str) else uf)
                      if isinstance(parte, str) and parte)


def pontos(tabela: pd.DataFrame, valor: str) -> pd.DataFrame:
    # Os pontos do mapa, na cor da tendência, com o valor escolhido escrito ao lado (VALORES_NO_MAPA) e
    # tudo no balão
    if tabela.empty:
        return pd.DataFrame(columns=interativo.COLUNAS_DOS_PONTOS)
    coluna, casas, _, com_sinal = VALORES_NO_MAPA[valor]
    pontos = tabela.copy()
    pontos["cor"] = [[*CORES[nome], 235] for nome in pontos["Tendência"]]
    pontos["rotulo"] = [_numero(numero, casas, com_sinal) for numero in pontos[coluna]]
    pontos["titulo"] = pontos["Estação"]
    onde = [_onde(rio, municipio, uf) for rio, municipio, uf in zip(pontos["Rio"], pontos["Município"], pontos["UF"])]
    variacao = [f" ({_numero(numero, 0, True)} cm em 24 h)" if pd.notna(numero) else ""
                for numero in pontos["Variação 24 h (cm)"]]
    pontos["detalhe"] = [
        f"{lugar}{interativo.QUEBRA}{nome}{interativo.QUEBRA}Cota: {_numero(cota, 0)} cm{mudou}{interativo.QUEBRA}"
        f"Vazão: {_numero(vazao, 1)} m³/s{interativo.QUEBRA}Última leitura: "
        + (f"{ultima:%d/%m %H:%M}" if pd.notna(ultima) else "—")
        for lugar, nome, cota, mudou, vazao, ultima in zip(onde, pontos["Tendência"], pontos["Cota (cm)"], variacao,
                                                          pontos["Vazão (m³/s)"], pontos["Última leitura"])]
    return pontos[interativo.COLUNAS_DOS_PONTOS].reset_index(drop=True)


def _com_unidade(valor: float, casas: int, unidade: str, com_sinal: bool = False) -> str:
    return "—" if pd.isna(valor) else f"{interativo._numero(valor, casas, com_sinal)} {unidade}"


def ficha(linha: pd.Series) -> str:
    # O HTML da ficha da estação clicada no mapa de camadas (pedido de 07/12/2026), no estilo da ficha
    # dos relatos: onde ela fica, a tendência na cor do ponto e os números do balão. `linha` é uma linha
    # de situacao(). O gráfico vem embaixo, na tela
    nome, tendencia = str(linha["Estação"]), linha["Tendência"]
    cor = "rgb({}, {}, {})".format(*CORES[tendencia])
    # Sobre o cinza claro e o branco das estações sem dado, a letra escura
    letra = "white" if tendencia in (SUBINDO, ESTAVEL, DESCENDO) else "#1a1a1a"
    ultima = linha["Última leitura"]
    numeros = [("Cota", _com_unidade(linha["Cota (cm)"], 0, "cm")),
               ("Em 24 h", _com_unidade(linha["Variação 24 h (cm)"], 0, "cm", com_sinal=True)),
               ("Vazão", _com_unidade(linha["Vazão (m³/s)"], 1, "m³/s")),
               ("Última leitura", f"{ultima:%d/%m %H:%M}" if pd.notna(ultima) else "—")]
    partes = [
        servicos.ESTILO_DA_FICHA, '<div class="ficha">',
        '<div class="topo"><div class="rotulo">Estação fluviométrica · ANA</div>'
        f'<div class="titulo">{html.escape(nome)}</div>'
        f'<div class="miudo">{html.escape(_onde(linha["Rio"], linha["Município"], linha["UF"]))}</div></div>',
        f'<div class="bloco"><div class="rotulo">A cota nas 24 h até a última leitura</div>'
        f'<span class="etiqueta" style="background:{cor}; color:{letra}">{html.escape(tendencia)}</span>'
        '<div class="tempo">' + "".join(f'<div style="--cor:{cor}"><span>{rotulo}</span><b>{valor}</b></div>'
                                        for rotulo, valor in numeros) + "</div></div>",
    ]
    if de_usina(nome):
        partes.append('<div class="bloco miudo">Estação de usina: o rio sobe e desce com a operação dela, e a régua '
                      "do barramento mede o reservatório.</div>")
    partes += [f'<div class="bloco miudo">Código na ANA: {html.escape(str(linha["CD_ESTACAO"]))} · A cota é a da '
               "régua da estação, e não se compara com a de outra · Dados: ANA</div>", "</div>"]
    return "".join(partes)


def serie(leituras: pd.DataFrame, nomes: list[str], medida: str, modo: str) -> pd.DataFrame:
    # A série das estações escolhidas, no formato longo dos gráficos do painel ("dt_local", "Estação",
    # "Série", "valor"): hora a hora, a média das leituras da hora que termina na hora cheia (a das
    # 13:15 à das 14:00 vão para as 14:00, como a chuva); por dia, a média do dia
    dados = leituras[leituras["Estação"].isin(nomes) & leituras[medida].notna()]
    if dados.empty:
        return pd.DataFrame(columns=["dt_local", "Estação", "Série", "valor"])
    if modo == variaveis.DIA:
        quando = dados["dt_local"].dt.floor("D")
    else:
        quando = dados["dt_local"].dt.ceil("h")
    medias = dados.groupby([quando.rename("dt_local"), "Estação"])[medida].mean().rename("valor").reset_index()
    return medias.assign(Série=SERIES[medida])[["dt_local", "Estação", "Série", "valor"]]
