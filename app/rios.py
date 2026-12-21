"""Os rios: a cota e a vazão das estações fluviométricas telemétricas da ANA.

A página Rios (pedido de 02/12/2026) mostra onde o rio está subindo ou descendo, e quanto. Daqui
saem a situação de cada estação num momento (a última leitura, a cota, a variação na janela, de 1 h
a 7 dias, a vazão e a tendência), os pontos do mapa, coloridos pela tendência, e as séries dos gráficos, hora a
hora ou por dia. As leituras vêm de `fonte.rio_ana`, só as que a ANA dá como boas: a cota em
centímetros, na régua da estação (não é profundidade nem altitude: a de uma estação não se compara
com a de outra), e a vazão em m³/s.

Só cálculo, sem tela, para poder ser testado.
"""
import base64
import functools
import html
import re

import numpy as np
import pandas as pd

from app import interativo, servicos, variaveis
from modulos import retiradas

# As janelas da variação (pedido de 16/12/2026, para a equipe avaliar a conta em cada uma): a cota da
# última leitura contra a do começo da janela e, no quadro "Nível dos rios", a média, a máxima e a
# mínima dela. A de 24 h é a de antes, e continua a do mapa de camadas
JANELAS = {"1 h": pd.Timedelta(hours=1), "6 h": pd.Timedelta(hours=6), "12 h": pd.Timedelta(hours=12),
           "24 h": pd.Timedelta(hours=24), "48 h": pd.Timedelta(hours=48), "72 h": pd.Timedelta(hours=72),
           "7 dias": pd.Timedelta(days=7)}
VARIACAO = JANELAS["24 h"]
MAIOR_JANELA = max(JANELAS.values())
# A cota do começo da janela é a leitura mais perto desse instante, a até 2 h dele (a estação de hora
# em hora ou com uma leitura perdida ainda tem com que comparar); nas janelas curtas, a até um quarto
# dela: na de 1 h, a folga de 2 h deixaria a variação ser contra a própria última leitura
FOLGA_DA_VARIACAO = pd.Timedelta(hours=2)
# A estação cuja última leitura tem mais que isso, contado do fim do período, fica "sem leitura
# recente": a leitura mais nova no banco já tem umas 3 h (02/12/2026), e há estação de hora em hora
RECENTE = pd.Timedelta(hours=6)
# Até esta variação, para cima ou para baixo, o rio está estável, em qualquer janela: a régua é lida em
# centímetros, e o vento e a onda mexem um ou dois
ESTAVEL_CM = 2.0


def folga(janela: pd.Timedelta) -> pd.Timedelta:
    return min(FOLGA_DA_VARIACAO, janela / 4)


def para_tras(janela: pd.Timedelta = VARIACAO) -> pd.Timedelta:
    # Para trás do fim, o que a situação precisa: a estação com a última leitura de até 6 h antes ainda
    # tem a do começo da janela dela, com a folga
    return janela + RECENTE + folga(janela)


PARA_TRAS = para_tras(VARIACAO)


def rotulo_da_janela(janela: pd.Timedelta) -> str:
    # "24 h", "7 dias"
    return next((nome for nome, valor in JANELAS.items() if valor == janela),
                f"{janela.total_seconds() / 3600:g} h")


def na_janela(janela: pd.Timedelta) -> str:
    # "nas 24 h", "nos 7 dias"
    rotulo = rotulo_da_janela(janela)
    return f"{'nos' if rotulo.endswith('dias') else 'nas'} {rotulo}"


SUBINDO, DESCENDO, ESTAVEL = "Subindo", "Descendo", "Estável"
# A estação sem a leitura do começo da janela: na tela, com a janela escolhida (nome_da_tendencia)
SEM_VARIACAO, SEM_LEITURA = "Sem a leitura de 24 h antes", "Sem leitura recente"
TENDENCIAS = [SUBINDO, ESTAVEL, DESCENDO, SEM_VARIACAO, SEM_LEITURA]
# Subindo em vermelho (é o que pede atenção), descendo em verde-azulado; sem dado, cinza claro e branco
CORES = {SUBINDO: [229, 57, 53], ESTAVEL: [144, 164, 174], DESCENDO: [0, 137, 123],
         SEM_VARIACAO: [207, 216, 220], SEM_LEITURA: [255, 255, 255]}

COTA, VAZAO = "COTA", "VAZAO"
COLUNAS_DA_SITUACAO = ["Estação", "CD_ESTACAO", "Rio", "Município", "UF", "Latitude", "Longitude",
                       "Última leitura", "Cota (cm)", "Variação (cm)", "Vazão (m³/s)", "Tendência"]
# A variação é a da janela: na tela, com ela no nome (coluna_da_variacao)
VALORES_NO_MAPA = {"Variação": ("Variação (cm)", 0, "cm", True), "Cota": ("Cota (cm)", 0, "cm", False),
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


def _da_estacao(dela: pd.DataFrame, ate, janela: pd.Timedelta) -> dict:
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
        distancia = np.abs(horas - (horas[-1] - janela.to_timedelta64()))
        mais_perto = int(distancia.argmin())
        if distancia[mais_perto] <= folga(janela).to_timedelta64():
            variacao = cota - float(valores[mais_perto])
    vazao = float(vazoes[com_vazao][-1]) if com_vazao.any() else float("nan")
    return {"Última leitura": ultima, "Cota (cm)": cota, "Variação (cm)": variacao, "Vazão (m³/s)": vazao,
            "Tendência": tendencia(variacao, ultima, ate)}


def situacao(leituras: pd.DataFrame, cadastro: pd.DataFrame, ate, janela: pd.Timedelta = VARIACAO) -> pd.DataFrame:
    # Uma linha por estação do cadastro com alguma leitura até `ate`, do rio e da estação em ordem, com a
    # variação na `janela`. `leituras`: "Estação", "dt_local", COTA e VAZAO; `cadastro`: as colunas de
    # fonte.estacoes_ana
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
                       **_da_estacao(dela, ate, janela)})
    if not linhas:
        return pd.DataFrame(columns=COLUNAS_DA_SITUACAO)
    tabela = pd.DataFrame(linhas)[COLUNAS_DA_SITUACAO]
    return tabela.sort_values(["Rio", "Estação"], key=lambda coluna: coluna.fillna("~").map(retiradas.sem_acento),
                              kind="stable").reset_index(drop=True)


def recortadas(leituras: pd.DataFrame, ate, janela: pd.Timedelta = VARIACAO) -> pd.DataFrame:
    # As leituras que a situação em `ate` usa, de um trecho maior (as linhas do tempo da página Rios e do
    # mapa de camadas): (ate - para_tras(janela), ate]
    if leituras.empty:
        return leituras
    ate = pd.Timestamp(ate)
    return leituras[(leituras["dt_local"] > ate - para_tras(janela)) & (leituras["dt_local"] <= ate)]


def nome_da_tendencia(nome: str, janela: pd.Timedelta = VARIACAO) -> str:
    # O nome que a tela mostra: o da estação sem a leitura do começo da janela diz qual janela
    return f"Sem a leitura de {rotulo_da_janela(janela)} antes" if nome == SEM_VARIACAO else nome


def coluna_da_variacao(janela: pd.Timedelta = VARIACAO) -> str:
    # "Variação 24 h (cm)", o nome da coluna na tabela da tela e no CSV
    return f"Variação {rotulo_da_janela(janela)} (cm)"


def contagem(tabela: pd.DataFrame) -> dict[str, int]:
    # Quantas estações em cada tendência, na ordem da legenda
    return {nome: int((tabela["Tendência"] == nome).sum()) for nome in TENDENCIAS}


def _numero(valor: float, casas: int, com_sinal: bool = False) -> str:
    return "—" if pd.isna(valor) else interativo._numero(valor, casas, com_sinal)


def _onde(rio, municipio, uf) -> str:
    # "Rio Taquari · Coxim/MS", sem o que faltar
    return " · ".join(str(parte) for parte in (rio, f"{municipio}/{uf}" if isinstance(municipio, str) else uf)
                      if isinstance(parte, str) and parte)


def pontos(tabela: pd.DataFrame, valor: str, janela: pd.Timedelta = VARIACAO) -> pd.DataFrame:
    # Os pontos do mapa, na cor da tendência, com o valor escolhido escrito ao lado (VALORES_NO_MAPA) e
    # tudo no balão, com a variação na `janela` de situacao()
    if tabela.empty:
        return pd.DataFrame(columns=interativo.COLUNAS_DOS_PONTOS)
    coluna, casas, _, com_sinal = VALORES_NO_MAPA[valor]
    pontos = tabela.copy()
    pontos["cor"] = [[*CORES[nome], 235] for nome in pontos["Tendência"]]
    pontos["rotulo"] = [_numero(numero, casas, com_sinal) for numero in pontos[coluna]]
    pontos["titulo"] = pontos["Estação"]
    onde = [_onde(rio, municipio, uf) for rio, municipio, uf in zip(pontos["Rio"], pontos["Município"], pontos["UF"])]
    variacao = [f" ({_numero(numero, 0, True)} cm em {rotulo_da_janela(janela)})" if pd.notna(numero) else ""
                for numero in pontos["Variação (cm)"]]
    pontos["detalhe"] = [
        f"{lugar}{interativo.QUEBRA}{nome}{interativo.QUEBRA}Cota: {_numero(cota, 0)} cm{mudou}{interativo.QUEBRA}"
        f"Vazão: {_numero(vazao, 1)} m³/s{interativo.QUEBRA}Última leitura: "
        + (f"{ultima:%d/%m %H:%M}" if pd.notna(ultima) else "—")
        for lugar, nome, cota, mudou, vazao, ultima in zip(onde, pontos["Tendência"].map(
            lambda nome: nome_da_tendencia(nome, janela)), pontos["Cota (cm)"], variacao,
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
               ("Em 24 h", _com_unidade(linha["Variação (cm)"], 0, "cm", com_sinal=True)),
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


# =====================================================
# AS COTAS DE REFERÊNCIA
# =====================================================
# Outra equipe acompanha a cota de algumas estações com três marcas na régua de cada uma: a da
# estiagem, a do alerta e a da emergência (pedido de 07/12/2026; a tabela ana_cota_referencia do banco,
# que a equipe mantém, por fonte.cotas_de_referencia). A situação é a da cota da última leitura: na
# emergência ou acima, emergência; no alerta ou acima, alerta; na estiagem ou abaixo, estiagem. A
# estação sem leitura recente fica sem situação
EMERGENCIA, ALERTA, ESTIAGEM, NORMAL = "Emergência", "Alerta", "Estiagem", "Normal"
SITUACOES = [EMERGENCIA, ALERTA, ESTIAGEM, NORMAL, SEM_LEITURA]
# O amarelo e o vermelho das células da planilha da equipe, o marrom da terra seca e o azul do rio
CORES_DA_SITUACAO = {EMERGENCIA: "#d32f2f", ALERTA: "#ffc107", ESTIAGEM: "#8d5b3c", NORMAL: "#1e88e5",
                     SEM_LEITURA: "#b0bec5"}
LETRA_DA_SITUACAO = {EMERGENCIA: "white", ALERTA: "#1a1a1a", ESTIAGEM: "white", NORMAL: "white",
                     SEM_LEITURA: "#1a1a1a"}
MARCAS = {"ESTIAGEM": "Estiagem (cm)", "ALERTA": "Alerta (cm)", "EMERGENCIA": "Emergência (cm)"}
COLUNAS_COM_REFERENCIA = [*COLUNAS_DA_SITUACAO, *MARCAS.values(), "Situação"]
# Os símbolos da alternativa B do protótipo, que a equipe escolheu (07/12/2026): a forma diz a
# situação também para quem não distingue as cores, e os que pedem atenção são maiores
TAMANHO_DO_SIMBOLO = {EMERGENCIA: 34, ALERTA: 34, ESTIAGEM: 34, NORMAL: 24, SEM_LEITURA: 24}
COLUNAS_DOS_SIMBOLOS = [*interativo.COLUNAS_DOS_PONTOS, "icone", "tamanho", "borda"]
SETAS = {SUBINDO: "↑", DESCENDO: "↓", ESTAVEL: "→"}
# O quadro "Nível dos rios" (a equipe, 08/12/2026): a cota máxima de cada um dos três dias antes de
# hoje, no dia de MS (de 00:00 a 24:00), a última, e a média, a máxima e a mínima das 24 h até a
# última leitura (de 16/12/2026, da janela escolhida). A das 07:00, como na planilha, chegava da ANA
# depois das 08:00
DIAS_DO_QUADRO = 3
DO_QUADRO = ["Estiagem", "Alerta", "Emergência"]
NA_JANELA = ["Média", "Máx.", "Mín."]


def situacao_da_cota(cota: float, estiagem: float, alerta: float, emergencia: float) -> str:
    # A marca que falta (a estação só com a de alerta) não conta
    if pd.isna(cota):
        return SEM_LEITURA
    if pd.notna(emergencia) and cota >= emergencia:
        return EMERGENCIA
    if pd.notna(alerta) and cota >= alerta:
        return ALERTA
    if pd.notna(estiagem) and cota <= estiagem:
        return ESTIAGEM
    return NORMAL


def com_referencia(tabela: pd.DataFrame, referencias: pd.DataFrame) -> pd.DataFrame:
    # A situação (situacao()) com as marcas de cada estação (as colunas de fonte.cotas_de_referencia) e a
    # situação da cota. A estação sem marca nenhuma fica com a situação vazia, e sem símbolo
    marcas = referencias[["CD_ESTACAO", *MARCAS]].rename(columns=MARCAS)
    juntas = tabela.merge(marcas, on="CD_ESTACAO", how="left")
    com_marca = juntas[list(MARCAS.values())].notna().any(axis=1)
    juntas["Situação"] = ["" if not tem else SEM_LEITURA if nome == SEM_LEITURA else situacao_da_cota(cota, *limites)
                          for tem, nome, cota, *limites in zip(com_marca, juntas["Tendência"], juntas["Cota (cm)"],
                                                               *(juntas[coluna] for coluna in MARCAS.values()))]
    return juntas[COLUNAS_COM_REFERENCIA]


def com_marca(referencias: pd.DataFrame) -> pd.DataFrame:
    # As referências com alguma marca: a linha que a equipe pôs sem as cotas ainda não conta
    return referencias[referencias[list(MARCAS)].notna().any(axis=1)]


def contagem_das_situacoes(tabela: pd.DataFrame) -> dict[str, int]:
    return {nome: int((tabela["Situação"] == nome).sum()) for nome in SITUACOES}


def _passou(cota: float, marca: float, nome: str) -> str:
    diferenca = round(abs(cota - marca))
    if diferenca == 0:
        return f"na cota de {nome}"
    return f"{diferenca:.0f} cm {'acima' if cota > marca else 'abaixo'} da cota de {nome}"


def distancia(cota: float, situacao: str, estiagem: float, alerta: float, emergencia: float) -> str:
    # Quanto a cota passou da marca da situação, e quanto falta para a próxima
    if situacao == EMERGENCIA:
        return _passou(cota, emergencia, "emergência")
    if situacao == ALERTA:
        texto = _passou(cota, alerta, "alerta")
        return texto + (f"; faltam {round(emergencia - cota):.0f} cm para a de emergência" if pd.notna(emergencia)
                        else "")
    if situacao == ESTIAGEM:
        return _passou(cota, estiagem, "estiagem")
    if situacao == NORMAL:
        proxima = next(((marca, nome) for marca, nome in ((alerta, "alerta"), (emergencia, "emergência"))
                        if pd.notna(marca)), None)
        if proxima is not None:
            return f"faltam {round(proxima[0] - cota):.0f} cm para a cota de {proxima[1]}"
    return ""


def texto_das_marcas(estiagem: float, alerta: float, emergencia: float) -> str:
    # "Estiagem 123 · Alerta 600 · Emergência 700 cm", sem a que faltar
    partes = [f"{nome} {_numero(marca, 0)}" for nome, marca in zip(DO_QUADRO, (estiagem, alerta, emergencia))
              if pd.notna(marca)]
    return " · ".join(partes) + " cm" if partes else ""


def svg_do_simbolo(situacao: str) -> str:
    # O triângulo do alerta, o octógono da emergência, a gota cortada da estiagem, a gota do normal e o
    # traço da estação sem leitura recente
    abre = "<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64' viewBox='0 0 64 64'>"
    exclamacao = ("<rect x='29' y='{y}' width='6' height='19' rx='2' fill='{cor}'/>"
                  "<circle cx='32' cy='{c}' r='3.6' fill='{cor}'/>")
    cor = CORES_DA_SITUACAO[situacao]
    if situacao == ALERTA:
        corpo = (f"<path d='M32 5 L61 57 H3 Z' fill='{cor}' stroke='#1a1a1a' stroke-width='3.5' "
                 "stroke-linejoin='round'/>" + exclamacao.format(y=22, c=48, cor="#1a1a1a"))
    elif situacao == EMERGENCIA:
        corpo = (f"<path d='M20 3 H44 L61 20 V44 L44 61 H20 L3 44 V20 Z' fill='{cor}' stroke='white' "
                 "stroke-width='3.5' stroke-linejoin='round'/>" + exclamacao.format(y=14, c=43, cor="white"))
    elif situacao == ESTIAGEM:
        corpo = (f"<circle cx='32' cy='32' r='28' fill='{cor}' stroke='white' stroke-width='4'/>"
                 "<path d='M32 13 C32 13 19 29 19 38 a13 13 0 0 0 26 0 C45 29 32 13 32 13 Z' fill='none' "
                 "stroke='white' stroke-width='4'/><line x1='17' y1='50' x2='47' y2='14' stroke='white' "
                 "stroke-width='4' stroke-linecap='round'/>")
    elif situacao == NORMAL:
        corpo = (f"<circle cx='32' cy='32' r='26' fill='{cor}' stroke='white' stroke-width='4'/>"
                 "<path d='M32 14 C32 14 20 29 20 37 a12 12 0 0 0 24 0 C44 29 32 14 32 14 Z' fill='white'/>")
    else:
        corpo = (f"<circle cx='32' cy='32' r='26' fill='{cor}' stroke='white' stroke-width='4'/>"
                 "<rect x='20' y='29' width='24' height='6' rx='2' fill='white'/>")
    return abre + corpo + "</svg>"


@functools.cache
def icone_do_simbolo(situacao: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg_do_simbolo(situacao).encode("utf-8")).decode("ascii")


def simbolos(tabela: pd.DataFrame, valor: str, janela: pd.Timedelta = VARIACAO) -> pd.DataFrame:
    # Um símbolo por estação com marca (as de com_referencia com situação), com o valor escolhido escrito
    # ao lado, como nos pontos; no balão, a situação, quanto falta e as marcas, e a faixa dele na cor da
    # situação
    delas = tabela[tabela["Situação"] != ""].reset_index(drop=True)
    if delas.empty:
        return pd.DataFrame(columns=COLUNAS_DOS_SIMBOLOS)
    feitos = pontos(delas[COLUNAS_DA_SITUACAO], valor, janela)
    marcas = [delas[coluna] for coluna in MARCAS.values()]
    cabecalhos = []
    for nome, cota, *limites in zip(delas["Situação"], delas["Cota (cm)"], *marcas):
        falta = distancia(cota, nome, *limites)
        cabecalhos.append((f"{nome}: {falta}" if falta else nome) + interativo.QUEBRA + texto_das_marcas(*limites))
    feitos["detalhe"] = [f"{cabecalho}{interativo.QUEBRA}{detalhe}"
                         for cabecalho, detalhe in zip(cabecalhos, feitos["detalhe"])]
    feitos["icone"] = [{"url": icone_do_simbolo(nome), "width": 64, "height": 64, "anchorY": 32}
                       for nome in delas["Situação"]]
    feitos["tamanho"] = [TAMANHO_DO_SIMBOLO[nome] for nome in delas["Situação"]]
    feitos["borda"] = [CORES_DA_SITUACAO[nome] for nome in delas["Situação"]]
    return feitos[COLUNAS_DOS_SIMBOLOS]


def _nome_na_planilha(referencia: pd.Series, nome_de: dict) -> str:
    nome = referencia["NOME"]
    return nome if isinstance(nome, str) and nome else nome_de.get(referencia["CD_ESTACAO"], referencia["CD_ESTACAO"])


def faixa(tabela: pd.DataFrame, referencias: pd.DataFrame, cadastro: pd.DataFrame) -> str:
    # Acima do mapa, uma caixa por situação com as estações nela, a cota e quanto passou da marca (no
    # nome que a equipe usa). A estação com marca que não está na tabela (sem leitura nenhuma no
    # trecho lido) entra na caixa da que está sem leitura recente
    nome_de = dict(zip(cadastro["CD_ESTACAO"], cadastro["Estação"]))
    referencia_de = {referencia["CD_ESTACAO"]: referencia for _, referencia in com_marca(referencias).iterrows()}
    nomes = {nome: [] for nome in SITUACOES}
    for _, linha in tabela[tabela["Situação"] != ""].iterrows():
        nome = html.escape(_nome_na_planilha(referencia_de[linha["CD_ESTACAO"]], nome_de))
        situacao = linha["Situação"]
        if situacao == SEM_LEITURA:
            nomes[situacao].append(f"<b>{nome}</b>")
            continue
        texto = f"<b>{nome}</b> {_com_unidade(linha['Cota (cm)'], 0, 'cm')}"
        if situacao != NORMAL:
            falta = distancia(linha["Cota (cm)"], situacao, *(linha[coluna] for coluna in MARCAS.values()))
            texto += f" <span style='opacity:.75'>({html.escape(falta)})</span>"
        nomes[situacao].append(texto)
    no_mapa = set(tabela["CD_ESTACAO"])
    nomes[SEM_LEITURA] += [f"<b>{html.escape(_nome_na_planilha(referencia, nome_de))}</b>"
                           for codigo, referencia in referencia_de.items() if codigo not in no_mapa]
    caixas = []
    for situacao, dela in nomes.items():
        apagada = "" if dela else "opacity:.45;"
        caixas.append(
            f"<div style='{apagada}flex:1;min-width:9.5rem;border-left:6px solid {CORES_DA_SITUACAO[situacao]};"
            "background:rgba(127,127,127,.10);border-radius:6px;padding:0.5rem 0.65rem'>"
            "<div style='font-size:.72rem;letter-spacing:.06em;text-transform:uppercase;font-weight:700;"
            f"opacity:.8'>{html.escape(situacao)}</div>"
            f"<div style='font-size:1.5rem;font-weight:700;line-height:1.2'>{len(dela)}</div>"
            f"<div style='font-size:.8rem;line-height:1.45'>{'<br>'.join(dela) or '—'}</div></div>")
    return f"<div style='display:flex;gap:0.5rem;flex-wrap:wrap'>{''.join(caixas)}</div>"


def dias_do_quadro(ate: pd.Timestamp) -> list[pd.Timestamp]:
    # Os três dias inteiros antes do de `ate`, do mais antigo ao mais novo
    hoje = ate.normalize()
    return [hoje - pd.Timedelta(days=quantos) for quantos in range(DIAS_DO_QUADRO, 0, -1)]


def inicio_do_quadro(ate: pd.Timestamp) -> pd.Timestamp:
    # As leituras são pedidas de (início, fim]: um minuto antes, a das 00:00 do primeiro dia entra
    return dias_do_quadro(ate)[0] - pd.Timedelta(minutes=1)


def inicio_das_leituras(ate: pd.Timestamp, janela: pd.Timedelta = VARIACAO) -> pd.Timestamp:
    # Desde quando o quadro e a situação em `ate` precisam das leituras: os três dias do quadro ou, nas
    # janelas maiores, a janela com a folga
    return min(inicio_do_quadro(ate), ate - para_tras(janela))


def coluna_do_quadro(janela: pd.Timedelta = VARIACAO) -> str:
    # "Em 24 h", "Em 7 dias"
    return f"Em {rotulo_da_janela(janela)}"


def _maxima_do_dia(dela: pd.DataFrame, dia: pd.Timestamp) -> float:
    do_dia = dela.loc[(dela["dt_local"] >= dia) & (dela["dt_local"] < dia + pd.Timedelta(days=1)), COTA]
    return float(do_dia.max()) if not do_dia.empty else float("nan")


def quadro(leituras: pd.DataFrame, tabela: pd.DataFrame, referencias: pd.DataFrame, cadastro: pd.DataFrame,
           ate, janela: pd.Timedelta = VARIACAO) -> pd.DataFrame:
    # O quadro "Nível dos rios", como a planilha da equipe: uma linha por estação com marca, na ordem das
    # referências. `leituras` são as dessas estações de inicio_das_leituras(ate, janela) até `ate`, e
    # `tabela`, a de com_referencia em `ate`, com a mesma janela. Os números ficam em cm; "Em 24 h" (o
    # nome é o da janela) é a seta da tendência com a variação. A média, a máxima e a mínima são da
    # janela que ele compara: da leitura do começo dela até a última. O nome e o rio são os da equipe,
    # e, sem eles, os do cadastro
    ate = pd.Timestamp(ate)
    em_quanto = coluna_do_quadro(janela)
    dias = dias_do_quadro(ate)
    nome_de = dict(zip(cadastro["CD_ESTACAO"], cadastro["Estação"]))
    rio_de = dict(zip(cadastro["CD_ESTACAO"], cadastro["RIO"]))
    da_tabela = tabela.set_index("CD_ESTACAO")
    com_cota = leituras[leituras[COTA].notna() & (leituras["dt_local"] <= ate)].sort_values("dt_local", kind="stable")
    por_estacao = dict(tuple(com_cota.groupby("Estação", sort=False))) if not com_cota.empty else {}
    vazia = com_cota.iloc[0:0]
    linhas = []
    for _, referencia in com_marca(referencias).iterrows():
        codigo = referencia["CD_ESTACAO"]
        dela = por_estacao.get(nome_de.get(codigo), vazia)
        da_janela = dela[COTA].iloc[0:0]
        rio = referencia["RIO"] if isinstance(referencia["RIO"], str) and referencia["RIO"] else rio_de.get(codigo)
        linha = {"Rio": rio, "Estação": _nome_na_planilha(referencia, nome_de),
                 **dict(zip(DO_QUADRO, (referencia[coluna] for coluna in MARCAS))),
                 **{f"{dia:%d/%m}": _maxima_do_dia(dela, dia) for dia in dias}}
        if codigo in da_tabela.index:
            situacao = da_tabela.loc[codigo]
            variacao, seta = situacao["Variação (cm)"], SETAS.get(situacao["Tendência"], "")
            linha.update({"Última": situacao["Cota (cm)"],
                          em_quanto: f"{seta} {_numero(variacao, 0, True)}".strip() if pd.notna(variacao) else "—",
                          "Situação": situacao["Situação"]})
            if not dela.empty:
                da_janela = dela.loc[dela["dt_local"] >= dela["dt_local"].iloc[-1] - janela, COTA]
        else:
            linha.update({"Última": float("nan"), em_quanto: "—", "Situação": SEM_LEITURA})
        linha.update(dict(zip(NA_JANELA, (da_janela.mean(), da_janela.max(), da_janela.min()) if not da_janela.empty
                              else [float("nan")] * 3)))
        linhas.append(linha)
    colunas = ["Rio", "Estação", *DO_QUADRO, *(f"{dia:%d/%m}" for dia in dias), "Última", em_quanto, *NA_JANELA,
               "Situação"]
    return pd.DataFrame(linhas, columns=colunas)


def estilos_do_quadro(tabela: pd.DataFrame) -> pd.DataFrame:
    # O estilo de cada célula do quadro, como na planilha da equipe: a cota no alerta ou acima em
    # amarelo, na emergência ou acima em vermelho, e, aqui também, na estiagem ou abaixo em marrom
    das_cotas = [coluna for coluna in tabela.columns if coluna[:2].isdigit() or coluna == "Última"]
    estilos = pd.DataFrame("", index=tabela.index, columns=tabela.columns)
    for indice, linha in tabela.iterrows():
        marcas = [linha[coluna] for coluna in DO_QUADRO]
        for coluna in [*das_cotas, "Situação"]:
            situacao = linha[coluna] if coluna == "Situação" else situacao_da_cota(linha[coluna], *marcas)
            if situacao in (EMERGENCIA, ALERTA, ESTIAGEM):
                estilos.loc[indice, coluna] = (f"background-color: {CORES_DA_SITUACAO[situacao]}; "
                                               f"color: {LETRA_DA_SITUACAO[situacao]}; font-weight: 700")
    return estilos
