"""Os raios do GOES-19 (GLM) no painel: as contas da página Raios, sem tela, para poder ser testado.

- **Agora**: as 24 h até o último arquivo do GLM no banco, numa linha do tempo de 5, 15, 30 ou 60
  minutos por quadro, com um play; cada flash com a cor da idade até o fim do quadro, e a contagem
  a cada 5 minutos. No círculo de 1.500 km de Campo Grande, os de dentro do estado vão um a um e
  os de fora em quadradinhos de 0,1°: um ponto por flash pesaria ~10 a 25 MB por minuto no
  navegador;
- **Período** (até 04/12/2026, Densidade): os flashes de MS hora a hora, um a um, com a cor do
  quarto da hora em que caíram (os pontos que o coletor guarda para sempre), com um play que anda
  de hora em hora ou de 10 em 10 minutos, e os flashes do
  período por km², nas células de 0,1° que o coletor conta, ou por município (desde 10/12/2026),
  contados um a um pelos pontos, com o ranking e, do município clicado (desde 18/12/2026), os
  flashes hora a hora e as horas de pico. O dia que falta pode ser pedido dali: o coletor o busca
  no bucket da NOAA.

O GLM é um sensor óptico em órbita: vê os raios dentro da nuvem e os que chegam ao solo, sem
separar uns dos outros, com ~8 a 10 km de resolução, e não pega todos. O flash marca onde houve
atividade elétrica, não o ponto exato de uma descarga.
"""
import math
import unicodedata
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pyproj
import shapely
from shapely.ops import polylabel

from app import interativo
from modulos import banco, calculos, config

CREDITO = "NOAA (GOES-19/GLM)/SEMADESC"
# As idades do mapa do Agora, do flash mais novo ao mais velho: até tantos minutos, esta cor
IDADES = [(5, "#fff200"), (15, "#ff9900"), (30, "#ff2a00"), (60, "#a3007d")]
# O título da legenda dessas cores: "Tempo", e não "Idade do flash" (pedido da equipe, 24/11/2026)
LEGENDA_DO_TEMPO = "Tempo"
JANELAS_DO_AGORA = [15, 30, 60]   # minutos no mapa de camadas (cada uma termina numa das idades)
# A linha do tempo do Agora (pedido de 04/12/2026): as 24 h até o último arquivo do GLM no banco, de
# tantos minutos por quadro; cada flash com a cor da idade até o fim do quadro
PASSOS_DO_AGORA = (5, 15, 30, 60)
HORAS_DO_AGORA = 24
# Os flashes de MS (e, no alcance do estado e no mapa de camadas, os da caixa) vão um a um até este
# tanto na janela (pedido de 30/11/2026: até ali era 5 mil, e acima disso viravam quadradinhos).
# Acima dele, os mais novos vão um a um e os mais velhos em quadradinhos (um_a_um_e_o_resto). Cada
# flash leva ~170 bytes ao navegador, que recebe o mapa de novo a cada minuto (com a cor na camada,
# camadas.flashes_por_tempo): 50 mil são ~8,5 MB. Na hora mais ativa em MS desde 05/10/2026, foram
# ~48 mil flashes
LIMITE_DE_PONTOS = 50_000
COLUNAS_DAS_CELULAS = ["lon_celula", "lat_celula", "faixa", "flashes", "mais_novo"]
HORAS_DO_GRAFICO = 3
MINUTOS_POR_BARRA = 5
# Flashes por km² no período: a célula sem flash fica sem cor; a primeira classe pega qualquer
# flash (um flash numa célula de 0,1° em MS dá ~0,009/km²)
NIVEIS_DENSIDADE = [0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20]
CORES_DENSIDADE = ["#fff7bc", "#fee391", "#fec44f", "#fe9929", "#ec7014", "#cc4c02", "#d7301f", "#b30000",
                   "#7a0177", "#49006a"]
UNIDADE_DENSIDADE = "flashes/km²"


def idade_em_minutos(horas: pd.Series, agora: datetime) -> pd.Series:
    return (pd.Timestamp(agora) - horas).dt.total_seconds() / 60


def cor_da_idade(minutos: float) -> str | None:
    for limite, cor in IDADES:
        if minutos < limite:
            return cor
    return None


def idades_ate(minutos: int = IDADES[-1][0]) -> list[tuple[int, str]]:
    # As idades que cabem num quadro de `minutos`: o de 5 min só tem a primeira
    return [(limite, cor) for limite, cor in IDADES if limite <= minutos]


def rotulos_das_idades(minutos: int = IDADES[-1][0]) -> list[tuple[str, str]]:
    # (cor, rótulo) para a legenda: "até 5 min", "5 a 15 min"... só as que cabem em `minutos`
    rotulos, anterior = [], 0
    for limite, cor in idades_ate(minutos):
        rotulos.append((cor, f"até {limite} min" if anterior == 0 else f"{anterior} a {limite} min"))
        anterior = limite
    return rotulos


# Os pontos do Período (pedido de 04/12/2026): a cor diz em que quarto da hora o flash caiu, nas
# mesmas quatro cores do Agora
QUARTOS_DA_HORA = [(15, "#fff200"), (30, "#ff9900"), (45, "#ff2a00"), (60, "#a3007d")]
LEGENDA_DOS_QUARTOS = "Minutos"


def rotulos_dos_quartos() -> list[tuple[str, str]]:
    # (cor, rótulo) para a legenda: "hh:00 a hh:15"... e "hh:45 a hh:59"
    rotulos, anterior = [], 0
    for limite, cor in QUARTOS_DA_HORA:
        rotulos.append((cor, f"hh:{anterior:02d} a hh:{min(limite, 59):02d}"))
        anterior = limite
    return rotulos


def pontos_por_quarto(flashes: pd.DataFrame, hora: datetime, fuso) -> pd.DataFrame:
    # Os flashes da hora que termina em `hora`, com a cor do quarto da hora e o balão do mapa, do
    # começo da hora para o fim (o mais novo por cima). O flash que começou pouco antes do primeiro
    # arquivo da hora fica nela, como na contagem, e no primeiro quarto
    comeco = pd.Timestamp(hora).tz_convert("UTC") - pd.Timedelta(hours=1)
    pontos = flashes.sort_values("hora_utc", kind="stable").reset_index(drop=True)
    minutos = ((pontos["hora_utc"] - comeco).dt.total_seconds() / 60).clip(lower=0).to_numpy()
    quarto = np.minimum(np.searchsorted([limite for limite, _ in QUARTOS_DA_HORA[:-1]], minutos, side="right"),
                        len(QUARTOS_DA_HORA) - 1)
    cores = [interativo.rgba(cor) for _, cor in QUARTOS_DA_HORA]
    pontos[["longitude", "latitude"]] = pontos[["longitude", "latitude"]].round(4)
    pontos["cor"] = [cores[indice] for indice in quarto]
    locais = pontos["hora_utc"].dt.tz_convert(fuso)
    pontos["titulo"] = [f"Flash às {momento:%H:%M:%S}" for momento in locais]
    pontos["detalhe"] = [f"{momento:%d/%m/%Y}" for momento in locais]
    return pontos.drop(columns=["hora_utc"])


def paradas_do_play(comecos: list, minutos: int) -> list[pd.Timestamp]:
    # O começo de cada quadro da linha do tempo dos pontos: as horas, ou cada `minutos` dentro delas
    return [comeco + pd.Timedelta(minutes=m) for comeco in comecos for m in range(0, 60, minutos)]


def flashes_do_trecho(flashes: pd.DataFrame, comeco, minutos: int) -> pd.DataFrame:
    # Os flashes de uma hora (ler_pontos_de_raios) que caíram no trecho de `minutos` que começa em
    # `comeco`, pelo minuto da hora: o que começou antes do primeiro arquivo da hora fica no primeiro
    # trecho, e o último vai até o fim da hora
    comeco = pd.Timestamp(comeco)
    inicio_da_hora = comeco.floor("h")
    desde = ((flashes["hora_utc"] - inicio_da_hora.tz_convert("UTC")).dt.total_seconds() / 60).clip(lower=0)
    primeiro = (comeco - inicio_da_hora).total_seconds() / 60
    return flashes[(desde >= primeiro) & ((desde < primeiro + minutos) | (primeiro + minutos >= 60))]


def horas_do_periodo(inicio: datetime, fim: datetime, fuso) -> list[pd.Timestamp]:
    # O começo (no fuso) de cada hora de (início, fim]: a linha do tempo dos pontos
    comecos = pd.date_range(pd.Timestamp(inicio).tz_convert("UTC"),
                            pd.Timestamp(fim).tz_convert("UTC") - pd.Timedelta(hours=1), freq="h")
    return list(comecos.tz_convert(fuso))


def pontos_por_idade(flashes: pd.DataFrame, agora: datetime, minutos: int, fuso, ao_vivo: bool = True) -> pd.DataFrame:
    # Os flashes dos últimos `minutos`, com a cor da idade e o balão do mapa. Os mais velhos vêm
    # primeiro, para o mais novo ficar por cima no desenho. Num quadro passado da linha do tempo
    # (`ao_vivo` falso), o balão diz o dia, e não "há tantos minutos"
    idade = idade_em_minutos(flashes["hora_utc"], agora)
    dentro = (idade >= 0) & (idade < minutos)
    pontos = flashes.loc[dentro, ["hora_utc", "longitude", "latitude"]].assign(idade=idade[dentro])
    pontos = pontos.sort_values("idade", ascending=False, kind="stable").reset_index(drop=True)
    # 4 casas (~10 m, e o GLM vê a ~8 km): menos texto no mapa que vai ao navegador a cada minuto
    pontos[["longitude", "latitude"]] = pontos[["longitude", "latitude"]].round(4)
    pontos["cor"] = [interativo.rgba(cor_da_idade(valor)) for valor in pontos["idade"]]
    locais = pontos["hora_utc"].dt.tz_convert(fuso)
    pontos["titulo"] = [f"Flash às {hora:%H:%M:%S}" for hora in locais]
    pontos["detalhe"] = ([_ha(valor) for valor in pontos["idade"]] if ao_vivo else
                         [f"{hora:%d/%m/%Y}" for hora in locais])
    return pontos.drop(columns=["hora_utc"])


def no_estado(flashes: pd.DataFrame, estado) -> np.ndarray:
    if flashes.empty:
        return np.zeros(0, dtype=bool)
    return shapely.contains_xy(estado, flashes["longitude"].to_numpy(), flashes["latitude"].to_numpy())


def faixa_da_idade(minutos) -> np.ndarray:
    # 0 até a primeira idade (5 min), 1 até a segunda... como o width_bucket do banco
    return np.searchsorted([limite for limite, _ in IDADES[:-1]], np.asarray(minutos, dtype=float), side="right")


def em_celulas(flashes: pd.DataFrame, agora: datetime) -> pd.DataFrame:
    # Os flashes da última hora contados por célula de 0,1° e faixa de idade, como o banco conta os
    # do círculo (banco.ler_celulas_do_circulo)
    idade = idade_em_minutos(flashes["hora_utc"], agora) if not flashes.empty else pd.Series(dtype=float)
    dentro = (idade >= 0) & (idade < IDADES[-1][0])
    if not dentro.any():
        return pd.DataFrame(columns=COLUNAS_DAS_CELULAS)
    celulas = config.CELULAS_POR_GRAU_RAIOS
    tabela = pd.DataFrame({"lon_celula": np.floor(flashes.loc[dentro, "longitude"] * celulas).astype(int),
                           "lat_celula": np.floor(flashes.loc[dentro, "latitude"] * celulas).astype(int),
                           "faixa": faixa_da_idade(idade[dentro]), "hora_utc": flashes.loc[dentro, "hora_utc"]})
    return tabela.groupby(["lon_celula", "lat_celula", "faixa"], as_index=False).agg(
        flashes=("hora_utc", "size"), mais_novo=("hora_utc", "max"))


def celulas_da_janela(celulas: pd.DataFrame, agora: datetime, minutos: int, fuso,
                      ao_vivo: bool = True) -> pd.DataFrame:
    # Um quadradinho por célula com os flashes dos últimos `minutos` (as faixas de idade até ali),
    # na cor da idade do mais novo, com o balão do mapa
    faixas = [faixa for faixa, (limite, _) in enumerate(IDADES) if limite <= minutos]
    tabela = celulas[celulas["faixa"].isin(faixas)]
    if tabela.empty:
        return pd.DataFrame(columns=["lon_celula", "lat_celula", "flashes", "mais_novo", "Longitude", "Latitude",
                                     "cor", "titulo", "detalhe"])
    tabela = tabela.groupby(["lon_celula", "lat_celula"], as_index=False).agg(flashes=("flashes", "sum"),
                                                                             mais_novo=("mais_novo", "max"))
    idade = idade_em_minutos(tabela["mais_novo"], agora)
    tabela = tabela.assign(idade=idade).sort_values("idade", ascending=False, kind="stable").reset_index(drop=True)
    passo = 1 / config.CELULAS_POR_GRAU_RAIOS
    tabela["Longitude"] = ((tabela["lon_celula"] + 0.5) * passo).round(4)
    tabela["Latitude"] = ((tabela["lat_celula"] + 0.5) * passo).round(4)
    tabela["cor"] = [interativo.rgba(cor_da_idade(valor), 230) for valor in tabela["idade"]]
    tabela["titulo"] = [f"{n} flash" + ("es" if n != 1 else "") for n in tabela["flashes"]]
    tabela["detalhe"] = [f"o mais novo às {hora:%H:%M:%S} " + (f"({_ha(valor)})" if ao_vivo else f"de {hora:%d/%m}")
                         + f"\nCélula de 0,1° em {abs(lat):.2f}° S, {abs(lon):.2f}° O".replace(".", ",")
                         for hora, valor, lon, lat in zip(tabela["mais_novo"].dt.tz_convert(fuso), tabela["idade"],
                                                          tabela["Longitude"], tabela["Latitude"])]
    return tabela.drop(columns=["idade"])


def _ha(minutos: float) -> str:
    return f"há {int(minutos)} min" if minutos >= 1 else "há menos de 1 min"


def um_a_um_e_o_resto(flashes: pd.DataFrame, agora: datetime, minutos: int, fuso,
                      ao_vivo: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    # Os flashes dos últimos `minutos`: os LIMITE_DE_PONTOS mais novos um a um (pontos_por_idade) e os
    # mais velhos que passam disso como vieram, para os quadradinhos (em_celulas)
    idade = idade_em_minutos(flashes["hora_utc"], agora) if not flashes.empty else pd.Series(dtype=float)
    na_janela = flashes[((idade >= 0) & (idade < minutos)).to_numpy()].sort_values("hora_utc", kind="stable")
    sobra = max(len(na_janela) - LIMITE_DE_PONTOS, 0)
    return pontos_por_idade(na_janela.iloc[sobra:], agora, minutos, fuso, ao_vivo), na_janela.iloc[:sobra]


def agora_no_circulo(flashes: pd.DataFrame, dentro: np.ndarray, de_fora: pd.DataFrame, agora: datetime,
                     minutos: int, fuso, ao_vivo: bool = True) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    # O mapa do círculo: os flashes de dentro do estado um a um (até LIMITE_DE_PONTOS, os mais novos)
    # e o resto em quadradinhos: os da caixa que ficam fora do estado e os do estado que passam do
    # limite, contados aqui, e os de fora da caixa, já contados no banco. O número do fim é quantos do
    # estado foram para os quadradinhos
    pontos, resto = um_a_um_e_o_resto(flashes[dentro], agora, minutos, fuso, ao_vivo)
    da_caixa = pd.concat([flashes[~dentro], resto], ignore_index=True) if not resto.empty else flashes[~dentro]
    contadas = [tabela for tabela in (em_celulas(da_caixa, agora), de_fora) if not tabela.empty]
    celulas = pd.concat(contadas, ignore_index=True) if contadas else pd.DataFrame(columns=COLUNAS_DAS_CELULAS)
    return pontos, celulas_da_janela(celulas, agora, minutos, fuso, ao_vivo), len(resto)


def fim_do_agora(ultimo) -> pd.Timestamp:
    # O fim da linha do tempo do Agora: o minuto que vem depois do fim do arquivo de 20 s mais novo
    return (pd.Timestamp(ultimo).tz_convert("UTC") + pd.Timedelta(seconds=config.SEGUNDOS_DO_ARQUIVO_GLM)).ceil("min")


def quadros_do_agora(fim, minutos: int, horas: int = HORAS_DO_AGORA) -> list[pd.Timestamp]:
    # O fim de cada quadro da linha do tempo do Agora: nas `horas` até `fim`, de `minutos` em `minutos`
    # pelo relógio (os rótulos não mudam a cada minuto), e por último os `minutos` até `fim`, que se
    # sobrepõem ao quadro de antes: é o "últimos tantos minutos" de sempre
    fim = pd.Timestamp(fim).tz_convert("UTC")
    passo = f"{minutos}min"
    primeiro = (fim - pd.Timedelta(hours=horas) + pd.Timedelta(minutes=minutos)).ceil(passo)
    quadros = list(pd.date_range(primeiro, fim.floor(passo), freq=passo)) if primeiro <= fim.floor(passo) else []
    if not quadros or quadros[-1] != fim:
        quadros.append(fim)
    return quadros


def horas_do_grafico(fim, horas: int = HORAS_DO_AGORA) -> list[pd.Timestamp]:
    # O fim de cada hora do relógio que toca as `horas` até `fim`: o gráfico do Agora lê hora a hora
    fim = pd.Timestamp(fim).tz_convert("UTC")
    return list(pd.date_range((fim - pd.Timedelta(hours=horas)).floor("h") + pd.Timedelta(hours=1), fim.ceil("h"),
                              freq="h"))


def parada_da_linha_do_tempo(paradas: list, atual, pelo_fim: bool, no_fim: bool = False) -> pd.Timestamp:
    # Onde a linha do tempo fica quando as paradas mudam (outro passo, outro período, a janela do Agora
    # que andou). Sem nada escolhido, ou acompanhando o fim, no fim; a mesma, se ainda existe. Senão,
    # com as paradas pelo fim de cada quadro (o Agora), a primeira que termina depois dela, e, pelo
    # começo (o Período), a última que começa antes
    if atual is None or no_fim or not isinstance(atual, pd.Timestamp):
        return paradas[-1]
    if atual in paradas:
        return atual
    if pelo_fim:
        depois = [parada for parada in paradas if parada >= atual]
        return depois[0] if depois else paradas[-1]
    antes = [parada for parada in paradas if parada <= atual]
    return antes[-1] if antes else paradas[-1]


def parada_seguinte(paradas: list, atual) -> pd.Timestamp:
    # Um passo do play: a parada depois de `atual` e, depois da última, a primeira. O play fica em
    # looping e só para no botão (pedido de 14/12/2026)
    return paradas[(paradas.index(atual) + 1) % len(paradas)]


def aneis(centro: tuple[float, float] = config.CENTRO_DOS_RAIOS,
          distancias: tuple[int, ...] = config.ANEIS_DOS_RAIOS_KM) -> pd.DataFrame:
    # Os anéis de distância em volta do centro: o caminho de cada um e onde vai o rótulo (no sul dele,
    # o lado que a equipe mais olha)
    linhas = []
    for km in distancias:
        lon, lat = calculos.circulo(centro, km)
        sul = int(np.argmin(lat))
        linhas.append({"km": km, "caminho": np.column_stack([lon, lat]).round(4).tolist(), "rotulo": em_km(km),
                       "lon_rotulo": float(lon[sul]), "lat_rotulo": float(lat[sul])})
    return pd.DataFrame(linhas)


def em_km(km: float) -> str:
    return f"{km:,.0f} km".replace(",", ".")


def por_barra(flashes: pd.DataFrame, agora: datetime, fuso, horas: int = HORAS_DO_GRAFICO,
              minutos: int = MINUTOS_POR_BARRA) -> pd.DataFrame:
    # Os flashes a cada 5 minutos, com as barras vazias escritas: o gráfico mostra se a atividade
    # cresce ou enfraquece. A barra corrente vem pela metade. O começo de cada barra vai no horário
    # do estado, sem o fuso, como nos outros gráficos: o navegador não o converte
    passo = f"{minutos}min"
    ultima = pd.Timestamp(agora).tz_convert(fuso).floor(passo)
    inicios = pd.date_range(ultima - pd.Timedelta(hours=horas) + pd.Timedelta(minutes=minutos), ultima, freq=passo)
    contagem = flashes["hora_utc"].dt.tz_convert(fuso).dt.floor(passo).value_counts()
    return pd.DataFrame({"inicio": inicios.tz_localize(None),
                         "flashes": contagem.reindex(inicios, fill_value=0).to_numpy()})


# =====================================================
# DENSIDADE
# =====================================================
def celulas_da_caixa() -> tuple[np.ndarray, np.ndarray]:
    # Os índices das células (floor(grau × 10)) de oeste a leste e de sul a norte
    oeste, sul, leste, norte = (round(valor * config.CELULAS_POR_GRAU_RAIOS) for valor in config.CAIXA_RAIOS)
    return np.arange(oeste, leste), np.arange(sul, norte)


def area_da_celula_km2(lat_celula) -> np.ndarray:
    # A célula de 0,1° na esfera: encolhe com o cosseno da latitude (~116 km² no centro de MS)
    passo = 1 / config.CELULAS_POR_GRAU_RAIOS
    sul = np.radians(np.asarray(lat_celula, dtype=float) * passo)
    norte = np.radians((np.asarray(lat_celula, dtype=float) + 1) * passo)
    return config.RAIO_DA_TERRA_KM ** 2 * math.radians(passo) * (np.sin(norte) - np.sin(sul))


def densidade(por_celula: pd.DataFrame) -> pd.DataFrame:
    # A soma de cada célula (de fonte.raios_do_periodo) com o centro e os flashes por km²
    passo = 1 / config.CELULAS_POR_GRAU_RAIOS
    tabela = por_celula.copy()
    tabela["Longitude"] = (tabela["lon_celula"] + 0.5) * passo
    tabela["Latitude"] = (tabela["lat_celula"] + 0.5) * passo
    tabela["densidade"] = tabela["flashes"] / area_da_celula_km2(tabela["lat_celula"])
    return tabela


def matriz(por_celula: pd.DataFrame, coluna: str = "densidade") -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    # A caixa inteira numa matriz (linhas de sul a norte), com as bordas das células para o
    # pcolormesh. A célula sem flash fica com 0
    xs, ys = celulas_da_caixa()
    valores = np.zeros((len(ys), len(xs)))
    if not por_celula.empty:
        dentro = por_celula["lon_celula"].between(xs[0], xs[-1]) & por_celula["lat_celula"].between(ys[0], ys[-1])
        tabela = por_celula[dentro]
        valores[tabela["lat_celula"] - ys[0], tabela["lon_celula"] - xs[0]] = tabela[coluna]
    passo = 1 / config.CELULAS_POR_GRAU_RAIOS
    return np.append(xs, xs[-1] + 1) * passo, np.append(ys, ys[-1] + 1) * passo, valores


def classe(valores, niveis: list[float] = NIVEIS_DENSIDADE) -> np.ndarray:
    # A classe de cada valor (a densidade, ou os flashes do município): -1 sem flash; acima do último
    # nível, a última classe
    valores = np.asarray(valores, dtype=float)
    classes = np.digitize(valores, niveis[1:], right=True)
    return np.where(valores > 0, np.minimum(classes, len(niveis) - 2), -1)


def rotulos_das_classes(niveis: list[float] = NIVEIS_DENSIDADE, numero=None) -> list[str]:
    numero = numero or _numero
    rotulos = []
    for de, ate in zip(niveis[:-1], niveis[1:]):
        rotulos.append(f"até {numero(ate)}" if de == 0 else f"{numero(de)} a {numero(ate)}")
    rotulos[-1] = f"acima de {numero(niveis[-2])}"
    return rotulos


def _numero(valor: float) -> str:
    return f"{valor:g}".replace(".", ",")


def inteiro(valor) -> str:
    return f"{int(valor):,}".replace(",", ".")


def celulas_do_mapa(por_celula: pd.DataFrame, minimo: float = 0.0) -> pd.DataFrame:
    # As células com flash para o mapa navegável: a cor da classe e o balão
    tabela = densidade(por_celula)
    tabela = tabela[tabela["flashes"] > minimo].reset_index(drop=True)
    classes = classe(tabela["densidade"])
    tabela["cor"] = [interativo.rgba(CORES_DENSIDADE[c], 200) for c in classes]
    tabela["titulo"] = [f"{n} flash" + ("es" if n != 1 else "") for n in tabela["flashes"]]
    tabela["detalhe"] = [f"{valor:.2f} flashes/km²".replace(".", ",") + f"\nCélula de 0,1° em "
                         f"{abs(lat):.2f}° S, {abs(lon):.2f}° O".replace(".", ",")
                         for valor, lon, lat in zip(tabela["densidade"], tabela["Longitude"], tabela["Latitude"])]
    return tabela


def horas_que_faltam(cobertura: pd.DataFrame, inicio: datetime, fim: datetime,
                     chegando: bool = False) -> dict[str, int | None]:
    # As horas de (início, fim] que não estão na contagem e os arquivos de 20 s que faltam nas que
    # estão. A última hora, se ainda está chegando, fica à parte, com os arquivos que já tem
    esperadas = pd.date_range(pd.Timestamp(inicio).tz_convert("UTC") + pd.Timedelta(hours=1),
                              pd.Timestamp(fim).tz_convert("UTC"), freq="h")
    por_hora = (cobertura.set_index("hora_utc")[["arquivos", "sem_arquivo"]].sum(axis=1)
                if not cobertura.empty else pd.Series(dtype=float))
    tem = por_hora.reindex(esperadas)
    ultima = None
    if chegando and len(tem) and pd.notna(tem.iloc[-1]) and tem.iloc[-1] < config.ARQUIVOS_GLM_POR_HORA:
        ultima, tem = int(tem.iloc[-1]), tem.iloc[:-1]
    contadas = tem.dropna()
    return {"esperadas": len(esperadas), "ausentes": int(tem.isna().sum()),
            "faltando": int((config.ARQUIVOS_GLM_POR_HORA - contadas).clip(lower=0).sum()),
            "previstos": config.ARQUIVOS_GLM_POR_HORA * len(contadas), "ultima": ultima}


def _faltas(cobertura: pd.DataFrame, inicio: datetime, fim: datetime,
            agora: datetime) -> tuple[pd.DatetimeIndex, np.ndarray, np.ndarray]:
    # As horas de (início, fim] e, de cada uma, se está fora da contagem ou sem os 180 arquivos e se
    # está contada, mas sem os pontos do estado, depois de os flashes saírem da glm_rt
    # (config.DIAS_DOS_FLASHES_GLM).
    # A hora que acabou há menos de uma hora ainda está chegando: o tempo real dá o trecho perdido
    # pela NOAA 15 minutos depois de a hora fechar
    agora = pd.Timestamp(agora).tz_convert("UTC")
    limite = (agora - pd.Timedelta(hours=1)).floor("h")
    esperadas = pd.date_range(pd.Timestamp(inicio).tz_convert("UTC") + pd.Timedelta(hours=1),
                              min(pd.Timestamp(fim).tz_convert("UTC"), limite), freq="h")
    por_hora = (cobertura.set_index("hora_utc")[["arquivos", "sem_arquivo"]].sum(axis=1)
                if not cobertura.empty else pd.Series(dtype=float))
    tem = por_hora.reindex(esperadas)
    sem_contagem = (tem.isna() | (tem < config.ARQUIVOS_GLM_POR_HORA)).to_numpy()
    sem_pontos = np.zeros(len(esperadas), dtype=bool)
    if "pontos" in cobertura.columns and config.DIAS_DOS_FLASHES_GLM:
        pontos = (cobertura.set_index("hora_utc")["pontos"] if not cobertura.empty
                  else pd.Series(dtype=float)).reindex(esperadas)
        velhas = esperadas <= agora - pd.Timedelta(days=config.DIAS_DOS_FLASHES_GLM)
        sem_pontos = pontos.isna().to_numpy() & np.asarray(velhas) & tem.notna().to_numpy()
    return esperadas, sem_contagem, sem_pontos


def _dias_das_horas(horas: pd.DatetimeIndex, fuso) -> list[date]:
    return sorted({(hora - pd.Timedelta(hours=1)).tz_convert(fuso).date() for hora in horas}, reverse=True)


def dias_que_faltam(cobertura: pd.DataFrame, inicio: datetime, fim: datetime, fuso, agora: datetime) -> list[date]:
    # Os dias (no fuso) com alguma hora de (início, fim] fora da contagem, sem os 180 arquivos ou sem
    # os pontos do estado (veja _faltas), do mais novo para o mais velho
    esperadas, sem_contagem, sem_pontos = _faltas(cobertura, inicio, fim, agora)
    return _dias_das_horas(esperadas[sem_contagem | sem_pontos], fuso)


def dias_sem_pontos(cobertura: pd.DataFrame, inicio: datetime, fim: datetime, fuso, agora: datetime) -> list[date]:
    # Os dias com alguma hora sem os pontos do estado: os flashes um a um dela já saíram da glm_rt, e
    # só voltam com o dia buscado de novo na NOAA
    esperadas, _, sem_pontos = _faltas(cobertura, inicio, fim, agora)
    return _dias_das_horas(esperadas[sem_pontos], fuso)


def andamento_da_busca(pedidos: pd.DataFrame, arquivos: dict, agora: datetime, por_dia: int) -> dict:
    # O andamento dos pedidos de dias na NOAA que ainda não terminaram (a tabela vem com os outros
    # dias de cada pedido): o dia que está sendo buscado, com os arquivos que já entraram, e o pedido
    # inteiro, com os dias que já terminaram. O tempo que falta sai do ritmo do dia desde que ele
    # começou, depois do primeiro minuto; antes disso, e com o dia ainda na fila, fica sem
    pendentes = pedidos["situacao"].isin([banco.NA_FILA, banco.BUSCANDO])
    lote = pedidos[pedidos["pedido_em"].isin(pedidos.loc[pendentes, "pedido_em"])]
    buscando, ritmo = [], None
    for linha in lote[lote["situacao"] == banco.BUSCANDO].sort_values("dia", ascending=False).itertuples():
        feitos = int(arquivos.get(linha.dia, 0))
        decorrido = (pd.Timestamp(agora) - linha.comecou_em).total_seconds() if pd.notna(linha.comecou_em) else 0.0
        falta = None
        if decorrido >= 60 and feitos > 0:
            ritmo = feitos / decorrido
            falta = timedelta(seconds=max(por_dia - feitos, 0) / ritmo)
        buscando.append({"dia": linha.dia, "arquivos": feitos, "fracao": min(feitos / por_dia, 1.0), "falta": falta})
    na_fila = lote[lote["situacao"] == banco.NA_FILA].sort_values(["pedido_em", "dia"], ascending=[True, False])
    terminados = int(lote["situacao"].isin([banco.PRONTO, banco.FALHOU]).sum())
    total = len(lote)
    falta = None
    if ritmo and all(dia["falta"] is not None for dia in buscando):
        falta = (sum((dia["falta"] for dia in buscando), timedelta(0))
                 + len(na_fila) * timedelta(seconds=por_dia / ritmo))
    return {"buscando": buscando, "na_fila": na_fila["dia"].tolist(), "terminados": terminados, "total": total,
            "fracao": (terminados + sum(dia["fracao"] for dia in buscando)) / total if total else 0.0,
            "falta": falta}


def total_no_estado(por_celula: pd.DataFrame, estado) -> int:
    # Os flashes das células cujo centro cai dentro do estado
    if por_celula.empty:
        return 0
    tabela = densidade(por_celula)
    dentro = shapely.contains_xy(estado, tabela["Longitude"].to_numpy(), tabela["Latitude"].to_numpy())
    return int(tabela.loc[dentro, "flashes"].sum())


def nos_pixels(por_celula: pd.DataFrame, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    # A densidade em cada pixel de uma grade mais fina (a do GeoTIFF, de 0,01°): a da célula em que o
    # centro dele cai; fora da caixa, NaN. O pixel não cai na borda de uma célula: o centro dele fica
    # no meio do caminho entre duas bordas de 0,01°
    xs, ys = celulas_da_caixa()
    _, _, valores = matriz(densidade(por_celula))
    coluna = np.floor(np.asarray(lon) * config.CELULAS_POR_GRAU_RAIOS).astype(int) - xs[0]
    linha = np.floor(np.asarray(lat) * config.CELULAS_POR_GRAU_RAIOS).astype(int) - ys[0]
    dentro = (coluna >= 0) & (coluna < len(xs)) & (linha >= 0) & (linha < len(ys))
    campo = np.full(np.shape(lon), np.nan)
    campo[dentro] = valores[linha[dentro], coluna[dentro]]
    return campo


def quadro_do_circulo(centro: tuple[float, float] = config.CENTRO_DOS_RAIOS, km: float = config.RAIO_DOS_RAIOS_KM,
                      margem: float = config.MARGEM_DO_QUADRO_DOS_RAIOS) -> tuple[float, float, float, float]:
    # Oeste, leste, sul e norte do PNG do círculo: a caixa dele com `margem` graus em volta
    oeste, sul, leste, norte = calculos.caixa_do_circulo(centro, km)
    return oeste - margem, leste + margem, sul - margem, norte + margem


def flashes_da_janela(flashes: pd.DataFrame, agora: datetime, minutos: int) -> pd.DataFrame:
    # Os flashes dos últimos `minutos`, com a idade, para o PNG do boletim
    if flashes.empty:
        return pd.DataFrame(columns=["longitude", "latitude", "idade"])
    idade = idade_em_minutos(flashes["hora_utc"], agora)
    dentro = (idade >= 0) & (idade < minutos)
    return flashes.loc[dentro, ["longitude", "latitude"]].assign(idade=idade[dentro]).reset_index(drop=True)


def latitude_do_meio(sul: float, norte: float) -> float:
    # A latitude que fica no meio da tela entre `sul` e `norte`, no Mercator do mapa navegável: o
    # sul do círculo estica mais que o norte, e o meio fica abaixo do centro dele
    def y(latitude: float) -> float:
        return math.log(math.tan(math.pi / 4 + math.radians(latitude) / 2))
    return math.degrees(2 * math.atan(math.exp((y(sul) + y(norte)) / 2)) - math.pi / 2)


def zoom_para_caber(sul: float, norte: float, altura_px: int, folga: float = 0.2) -> float:
    # O zoom do mapa navegável (Web Mercator, ladrilhos de 512 px) em que de `sul` a `norte` cabe em
    # `altura_px` pixels, com uma folga: o círculo inteiro na altura do mapa
    def y(latitude: float) -> float:
        return math.log(math.tan(math.pi / 4 + math.radians(latitude) / 2))
    return math.log2(altura_px * 2 * math.pi / ((y(norte) - y(sul)) * 512)) - folga


# =====================================================
# POR MUNICÍPIO
# =====================================================
# Quantos flashes caíram em cada município no período (pedido de 10/12/2026), contados um a um pelos
# pontos de dentro do estado (a raios_glm_pontos), e não pelas células de 0,1°, que na divisa caem
# em dois municípios. Os pontos existem desde 04/11/2026 e nos dias buscados na NOAA depois de
# 04/12/2026. A cor vem de classes fixas, como a da densidade: o mesmo tom é a mesma faixa de
# flashes num dia ou num mês
NIVEIS_MUNICIPIO = [0, 10, 50, 100, 500, 1_000, 5_000, 10_000, 50_000, 100_000, 500_000]
UNIDADE_MUNICIPIO = "Flashes"
COLUNAS_POR_MUNICIPIO = ["Posição", "Município", "Flashes", "Área (km²)", "Flashes/km²"]
MUNICIPIOS_NO_GRAFICO = 20     # as barras do ranking na página; a tabela tem todos
MUNICIPIOS_NO_BOLETIM = 10     # o quadro do ranking no PNG do boletim
# Os contornos dos municípios estão em SIRGAS 2000, cujo elipsoide é o GRS80
ELIPSOIDE = pyproj.Geod(ellps="GRS80")
# A cor do município no mapa navegável: a do zero quase transparente, para o mouse ainda achar ele
ALFA_DO_MUNICIPIO = 190
SEM_COR = [255, 255, 255, 1]


def areas_km2(geometrias) -> np.ndarray:
    # A área de cada geometria (em graus) sobre o elipsoide: a de MS inteiro dá ~357 mil km²
    return np.array([abs(ELIPSOIDE.geometry_area_perimeter(geometria)[0]) for geometria in geometrias]) / 1e6


def pontos_dos_rotulos(geometrias) -> tuple[np.ndarray, np.ndarray]:
    # Onde escrever o número de cada município: o ponto de dentro mais longe da borda, na maior parte
    # dele. O centroide de um município comprido ou curvo cai fora dele
    pontos = []
    for geometria in geometrias:
        maior = max(getattr(geometria, "geoms", [geometria]), key=lambda parte: parte.area)
        pontos.append(polylabel(maior, tolerance=0.005))
    return np.array([ponto.x for ponto in pontos]), np.array([ponto.y for ponto in pontos])


def municipio_de_cada_flash(longitude, latitude, geometrias) -> np.ndarray:
    # O índice da geometria em que cai cada flash. O que não cai em nenhuma (numa fresta entre os
    # contornos simplificados, ou bem na divisa: ~300 em 2 milhões) fica com a mais perto. As
    # geometrias são preparadas nelas mesmas: não podem ser as de um cache que as sessões dividem
    # (veja contorno_do_estado, em app/paginas/raios.py). Com o teste da caixa de cada uma antes, 2 milhões de
    # flashes nos 79 municípios de MS levam ~1,5 s
    x, y = np.asarray(longitude, dtype=float), np.asarray(latitude, dtype=float)
    indice = np.full(len(x), -1, dtype=np.int64)
    for posicao, geometria in enumerate(geometrias):
        shapely.prepare(geometria)
        oeste, sul, leste, norte = geometria.bounds
        candidatos = np.flatnonzero((indice < 0) & (x >= oeste) & (x <= leste) & (y >= sul) & (y <= norte))
        indice[candidatos[shapely.contains_xy(geometria, x[candidatos], y[candidatos])]] = posicao
    fora = np.flatnonzero(indice < 0)
    if len(fora):
        de_quem, mais_perto = shapely.STRtree(geometrias).query_nearest(shapely.points(x[fora], y[fora]),
                                                                        all_matches=False)
        indice[fora[de_quem]] = mais_perto
    return indice


def _sem_acento(nome: str) -> str:
    return unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().lower()


def por_municipio(longitude, latitude, nomes, geometrias, areas) -> pd.DataFrame:
    return tabela_por_municipio(municipio_de_cada_flash(longitude, latitude, geometrias), nomes, areas)


def tabela_por_municipio(indice, nomes, areas) -> pd.DataFrame:
    # Os flashes de cada município (`indice`: o de cada flash, de municipio_de_cada_flash), do que teve
    # mais ao que teve menos (no empate, pelo nome), com a posição (o empate divide a posição), a área e
    # os flashes por km². O sem flash fica, com zero
    nomes = list(nomes)
    tabela = pd.DataFrame({"Município": nomes, "Flashes": np.bincount(np.asarray(indice, dtype=np.int64),
                                                                      minlength=len(nomes)),
                           "Área (km²)": np.asarray(areas, dtype=float)})
    tabela["Flashes/km²"] = tabela["Flashes"] / tabela["Área (km²)"]
    tabela["Posição"] = tabela["Flashes"].rank(method="min", ascending=False).astype(int)
    ordem = tabela.assign(_nome=tabela["Município"].map(_sem_acento)).sort_values(
        ["Flashes", "_nome"], ascending=[False, True]).index
    return tabela.loc[ordem, COLUNAS_POR_MUNICIPIO].reset_index(drop=True)


def cor_do_municipio(flashes) -> list[str | None]:
    # A cor (hex) da classe de cada município; o sem flash, sem cor
    return [CORES_DENSIDADE[c] if c >= 0 else None for c in classe(flashes, NIVEIS_MUNICIPIO)]


def rotulos_dos_municipios() -> list[str]:
    return rotulos_das_classes(NIVEIS_MUNICIPIO, inteiro)


def legenda_dos_municipios(flashes) -> list[tuple[str, str]]:
    # (cor, rótulo) das classes, da maior para a menor, como a da densidade, e o "sem flash" embaixo
    # quando algum município ficou sem
    itens = list(zip(CORES_DENSIDADE, rotulos_dos_municipios()))[::-1]
    return itens + ([("#ffffff", "sem flash")] if (np.asarray(flashes) == 0).any() else [])


def _flashes(n: int) -> str:
    return f"{inteiro(n)} flash" + ("es" if n != 1 else "")


def municipios_no_mapa(tabela: pd.DataFrame) -> pd.DataFrame:
    # Para o mapa navegável, na ordem da tabela: a cor RGBA da classe, o número escrito e o balão
    total = len(tabela)
    return pd.DataFrame({
        "Município": tabela["Município"],
        "cor": [interativo.rgba(cor, ALFA_DO_MUNICIPIO) if cor else SEM_COR
                for cor in cor_do_municipio(tabela["Flashes"])],
        "rotulo": tabela["Flashes"].map(inteiro),
        "titulo": tabela["Município"],
        "detalhe": [f"{_flashes(n)}\n" + f"{densidade:.2f} flashes/km²".replace(".", ",")
                    + f"\n{posicao}º de {total} no ranking"
                    for n, densidade, posicao in zip(tabela["Flashes"], tabela["Flashes/km²"], tabela["Posição"])]})


def ranking_do_boletim(tabela: pd.DataFrame, quantos: int = MUNICIPIOS_NO_BOLETIM) -> str:
    # O quadro do PNG: os que tiveram mais flashes, só os que tiveram algum
    linhas = [f"{linha.Posição}. {linha.Município}: {inteiro(linha.Flashes)}"
              for linha in tabela[tabela["Flashes"] > 0].head(quantos).itertuples()]
    return "\n".join(["Mais flashes:", *linhas]) if linhas else ""


# O município clicado no mapa navegável (pedido de 18/12/2026): os flashes dele hora a hora, num
# histograma com uma barra de duas alças que escolhe as horas mostradas (como o "Horas de Gráfico" da
# REDEMET), e as horas de pico do período inteiro. A hora é a da contagem do coletor: a hora_utc da
# raios_glm_pontos é o fim dela, e o flash que começou pouco antes do primeiro arquivo fica nela
HORAS_DE_PICO = 5


def horas_por_municipio(indice, horas, nomes) -> pd.DataFrame:
    # Os flashes de cada município (`indice`, de municipio_de_cada_flash) em cada hora (`horas`: a
    # hora_utc de cada flash), só as horas que tiveram algum
    nomes = np.asarray(list(nomes), dtype=object)
    if len(indice) == 0:
        return pd.DataFrame({"Município": pd.Series(dtype=object), "hora_utc": pd.Series(dtype="datetime64[ns, UTC]"),
                             "Flashes": pd.Series(dtype=np.int64)})
    contagem = (pd.DataFrame({"indice": np.asarray(indice, dtype=np.int64), "hora_utc": pd.to_datetime(horas, utc=True)})
                .groupby(["indice", "hora_utc"], sort=True).size().reset_index(name="Flashes"))
    return pd.DataFrame({"Município": nomes[contagem["indice"].to_numpy()], "hora_utc": contagem["hora_utc"],
                         "Flashes": contagem["Flashes"].astype(np.int64)})


def horas_do_municipio(por_hora: pd.DataFrame, municipio: str, inicio: datetime, fim: datetime, fuso) -> pd.DataFrame:
    # Todas as horas de (início, fim] do município, as sem flash com zero: o começo e o fim de cada uma
    # no horário do estado, sem o fuso, como nos outros gráficos (o navegador não o converte)
    fins = pd.date_range(pd.Timestamp(inicio).tz_convert("UTC").ceil("h") + pd.Timedelta(hours=1),
                         pd.Timestamp(fim).tz_convert("UTC").floor("h"), freq="h")
    dele = por_hora.loc[por_hora["Município"] == municipio].set_index("hora_utc")["Flashes"]
    locais = fins.tz_convert(fuso).tz_localize(None)
    return pd.DataFrame({"inicio": locais - pd.Timedelta(hours=1), "fim": locais,
                         "Flashes": dele.reindex(fins, fill_value=0).to_numpy(dtype=np.int64)})


def picos(horas: pd.DataFrame, quantos: int = HORAS_DE_PICO) -> pd.DataFrame:
    # As horas com mais flashes, da que teve mais para a que teve menos (no empate, a mais cedo), só as
    # que tiveram algum, com a posição e a parte dos flashes do período que caiu nela
    total = int(horas["Flashes"].sum())
    pico = (horas[horas["Flashes"] > 0].sort_values(["Flashes", "inicio"], ascending=[False, True], kind="stable")
            .head(quantos).reset_index(drop=True))
    return pico.assign(Posição=np.arange(1, len(pico) + 1), parte=pico["Flashes"] / total if total else 0.0)


def nome_da_hora(inicio: pd.Timestamp, fim: pd.Timestamp, com_ano: bool = False) -> str:
    # "17/12 14:00 às 15:00": a hora inteira, no horário do estado
    return f"{inicio:%d/%m}" + (f"/{inicio:%Y}" if com_ano else "") + f" {inicio:%H:%M} às {fim:%H:%M}"
