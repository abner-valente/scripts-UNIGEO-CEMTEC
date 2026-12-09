"""Verificações de qualidade das leituras das estações automáticas.

São conferências que nenhum produto faz: eles calculam em cima do que a API mandou. Aqui a
pergunta é outra — dá para confiar nesse dado? O módulo é só cálculo, sem tela, para poder
ser testado.

As faixas plausíveis abaixo são grosseiras de propósito: a ideia é pegar defeito de sensor,
não discutir recorde meteorológico.
"""
import pandas as pd

# coluna -> (mínimo plausível, máximo plausível). Vento em km/h, como o explorador exibe.
LIMITES = {
    "TEM_INS": (-10, 55), "TEM_MAX": (-10, 55), "TEM_MIN": (-10, 55), "PTO_INS": (-20, 40),
    "UMD_INS": (0, 100), "UMD_MIN": (0, 100), "UMD_MAX": (0, 100),
    "CHUVA": (0, 150), "RAD_GLO": (-50, 5000), "PRE_INS": (800, 1100),
    "VEN_VEL": (0, 150), "VEN_RAJ": (0, 200), "VEN_DIR": (0, 360),
}
# Colunas em que repetir o mesmo valor por horas seguidas é sinal de sensor travado. Chuva e
# vento ficam de fora: zero repetido é o normal em tempo seco e calmo.
COLUNAS_TRAVAMENTO = ["TEM_INS", "UMD_INS", "PRE_INS"]
HORAS_TRAVADO = 6
TENSAO_MINIMA = 11.5  # volts; abaixo disso a estação costuma sair do ar em pouco tempo


def dia_da_leitura(horas: pd.Series) -> pd.Series:
    return (horas - pd.Timedelta(hours=1)).dt.date


def com_medida(tabela: pd.DataFrame) -> pd.DataFrame:
    # O INMET manda linha sem valor nenhum para a hora que não chegou e para as horas de hoje que ainda
    # não passaram: só a linha com alguma medida é hora com dado
    medidas = [coluna for coluna in LIMITES if coluna in tabela]
    return tabela[tabela[medidas].notna().any(axis=1)] if medidas else tabela.iloc[0:0]


def valores_impossiveis(tabela: pd.DataFrame) -> pd.DataFrame:
    achados = []
    for coluna, (minimo, maximo) in LIMITES.items():
        if coluna not in tabela:
            continue
        fora = tabela[(tabela[coluna] < minimo) | (tabela[coluna] > maximo)]
        if fora.empty:
            continue
        achados.append(fora[["Estação", "dt_local", coluna]]
                       .rename(columns={"dt_local": "Quando", coluna: "Valor"})
                       .assign(Variável=coluna, Esperado=f"{minimo:g} a {maximo:g}"))
    if not achados:
        return pd.DataFrame(columns=["Estação", "Quando", "Variável", "Valor", "Esperado"])
    return (pd.concat(achados, ignore_index=True)[["Estação", "Quando", "Variável", "Valor", "Esperado"]]
            .sort_values(["Estação", "Quando"], ignore_index=True))


def sensores_travados(tabela: pd.DataFrame, horas_minimas: int = HORAS_TRAVADO) -> pd.DataFrame:
    achados = []
    for (estacao, coluna), serie in _series_por_estacao(tabela):
        valores = serie.dropna()
        if valores.empty:
            continue
        blocos = (valores != valores.shift()).cumsum()
        for _, bloco in valores.groupby(blocos):
            if len(bloco) >= horas_minimas:
                achados.append({"Estação": estacao, "Variável": coluna, "Valor": bloco.iloc[0],
                                "Horas": len(bloco), "De": bloco.index[0], "Até": bloco.index[-1]})
    return pd.DataFrame(achados, columns=["Estação", "Variável", "Valor", "Horas", "De", "Até"]) \
        .sort_values("Horas", ascending=False, ignore_index=True)


def horas_esperadas(inicio, fim, agora) -> int:
    # Com o período chegando a hoje, as horas que ainda não passaram não contam como falta
    return max(int((min(fim, agora) - inicio).total_seconds() // 3600), 0)


def completude_por_dia(tabela: pd.DataFrame, agora=None) -> pd.DataFrame:
    medidas = com_medida(tabela)
    contagem = (medidas.pivot_table(index="Estação", columns=dia_da_leitura(medidas["dt_local"]), values="dt_utc",
                                    aggfunc="count")
                .reindex(index=sorted(tabela["Estação"].unique()),
                         columns=sorted(dia_da_leitura(tabela["dt_local"]).unique())))
    horas = pd.Series(24, index=contagem.columns)
    if agora is not None:
        # O dia de hoje espera só as horas que já passaram: às 08 h, as leituras da 01 h às 08 h
        local = pd.Timestamp(agora).tz_convert(tabela["dt_local"].dt.tz).floor("h")
        hoje = dia_da_leitura(pd.Series([local]))[0]
        if hoje in horas.index:
            horas[hoje] = max(int((local - pd.Timestamp(hoje, tz=local.tz)).total_seconds() // 3600), 1)
    return (contagem.fillna(0).div(horas, axis=1) * 100).clip(upper=100).round(0)


def completude_por_variavel(tabela: pd.DataFrame, colunas: list[str] | None = None) -> pd.DataFrame:
    medidas = [coluna for coluna in (colunas or LIMITES) if coluna in tabela]
    horas = com_medida(tabela).groupby("Estação").size()
    return (tabela.groupby("Estação")[medidas].count().div(horas, axis=0) * 100).round(0)


def resumo_por_estacao(tabela: pd.DataFrame, horas_esperadas: int) -> pd.DataFrame:
    impossiveis = valores_impossiveis(tabela).groupby("Estação").size()
    travados = sensores_travados(tabela).groupby("Estação")["Horas"].sum()
    com_dado = com_medida(tabela).groupby("Estação").size().reindex(tabela["Estação"].unique(), fill_value=0)
    resumo = pd.DataFrame({
        "Horas com dado": com_dado,
        "Valores impossíveis": impossiveis,
        "Horas travadas": travados,
    })
    if "RAD_GLO" in tabela:
        resumo["Radiação negativa (h)"] = tabela[tabela["RAD_GLO"] < 0].groupby("Estação").size()
    if "TEN_BAT" in tabela:
        resumo["Bateria mín. (V)"] = tabela.groupby("Estação")["TEN_BAT"].min().round(1)

    resumo = resumo.fillna({coluna: 0 for coluna in resumo.columns if coluna != "Bateria mín. (V)"})
    resumo.insert(1, "Completude", (resumo["Horas com dado"] / max(horas_esperadas, 1) * 100).clip(upper=100).round(0))
    return resumo.sort_values(["Completude", "Valores impossíveis"], ascending=[True, False]).reset_index()


def _series_por_estacao(tabela: pd.DataFrame):
    for estacao, dados in tabela.groupby("Estação"):
        ordenados = dados.sort_values("dt_local")
        for coluna in COLUNAS_TRAVAMENTO:
            if coluna in ordenados:
                yield (estacao, coluna), ordenados.set_index("dt_local")[coluna]
