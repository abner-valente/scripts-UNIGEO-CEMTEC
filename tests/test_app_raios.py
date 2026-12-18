"""As contas da página Raios: a idade dos flashes, a contagem a cada 5 minutos e a densidade por km²."""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
import shapely

from app import raios
from modulos import calculos, config, fonte

AGORA = datetime(2026, 11, 18, 17, 2, 30, tzinfo=timezone.utc)
MS = config.FUSO_MS
# Um quadrado no meio de MS, para o "dentro do estado"
ESTADO = shapely.box(-56.0, -22.0, -53.0, -19.0)


def flashes(*idades_e_lugares) -> pd.DataFrame:
    # Cada flash: (minutos antes de AGORA, longitude, latitude)
    return pd.DataFrame({"hora_utc": [pd.Timestamp(AGORA) - pd.Timedelta(minutes=m) for m, _, _ in idades_e_lugares],
                         "longitude": [lon for _, lon, _ in idades_e_lugares],
                         "latitude": [lat for _, _, lat in idades_e_lugares]})


def test_a_cor_de_cada_idade():
    assert [raios.cor_da_idade(m) for m in (0, 4.9, 5, 14, 29, 59, 60)] == [
        "#fff200", "#fff200", "#ff9900", "#ff9900", "#ff2a00", "#a3007d", None]
    assert [rotulo for _, rotulo in raios.rotulos_das_idades()] == [
        "até 5 min", "5 a 15 min", "15 a 30 min", "30 a 60 min"]


def test_as_idades_que_cabem_no_quadro():
    assert raios.idades_ate(5) == [(5, "#fff200")]
    assert [rotulo for _, rotulo in raios.rotulos_das_idades(15)] == ["até 5 min", "5 a 15 min"]
    assert raios.idades_ate() == raios.IDADES and len(raios.rotulos_das_idades(60)) == 4


def test_o_fim_da_linha_do_tempo_do_agora():
    # O arquivo de 17:01:40 vai até 17:02:00: o fim é 17:02; o de 17:01:50, até 17:02:10, fica em 17:03
    assert raios.fim_do_agora(pd.Timestamp("2026-11-18 17:01:40", tz="UTC")) == pd.Timestamp("2026-11-18 17:02", tz="UTC")
    assert raios.fim_do_agora(pd.Timestamp("2026-11-18 17:01:50", tz="UTC")) == pd.Timestamp("2026-11-18 17:03", tz="UTC")


def test_os_quadros_da_linha_do_tempo_do_agora():
    fim = pd.Timestamp("2026-11-18 17:22", tz="UTC")
    quadros = raios.quadros_do_agora(fim, 60)
    # Pelo relógio, só os que cabem inteiros nas 24 h, e por último os 60 min até agora (que se
    # sobrepõem ao das 17:00)
    assert len(quadros) == 24 and quadros[0] == pd.Timestamp("2026-11-17 19:00", tz="UTC")
    assert quadros[-2:] == [pd.Timestamp("2026-11-18 17:00", tz="UTC"), fim]
    cinco = raios.quadros_do_agora(fim, 5)
    assert len(cinco) == 288 and cinco[0] == pd.Timestamp("2026-11-17 17:30", tz="UTC") and cinco[-1] == fim
    assert all(quadro.minute % 5 == 0 for quadro in cinco[:-1])
    # Com o fim no relógio, o último quadro não se repete
    redondo = raios.quadros_do_agora(pd.Timestamp("2026-11-18 17:30", tz="UTC"), 15)
    assert len(redondo) == 96 and redondo[-1] == pd.Timestamp("2026-11-18 17:30", tz="UTC")
    assert redondo[0] - pd.Timedelta(minutes=15) == pd.Timestamp("2026-11-17 17:30", tz="UTC")


def test_onde_a_linha_do_tempo_fica_quando_as_paradas_mudam():
    hora = lambda texto: pd.Timestamp(f"2026-11-18 {texto}", tz="UTC")
    fins = [hora("15:00"), hora("16:00"), hora("17:00"), hora("17:22")]
    assert raios.parada_da_linha_do_tempo(fins, None, pelo_fim=True) == hora("17:22")
    assert raios.parada_da_linha_do_tempo(fins, hora("16:00"), pelo_fim=True) == hora("16:00")
    # Do passo de 5 min (o quadro que acaba às 15:25) para o de 60: o que acaba às 16:00, que o contém
    assert raios.parada_da_linha_do_tempo(fins, hora("15:25"), pelo_fim=True) == hora("16:00")
    # O quadro dos últimos minutos andou: quem estava nele acompanha; quem saiu da janela vai ao começo
    assert raios.parada_da_linha_do_tempo(fins, hora("17:21"), pelo_fim=True, no_fim=True) == hora("17:22")
    assert raios.parada_da_linha_do_tempo(fins, hora("14:00"), pelo_fim=True) == hora("15:00")
    # Pelo começo (o Período): a última que começa antes; sem nenhuma, o fim
    comecos = [hora("14:00"), hora("15:00"), hora("16:00")]
    assert raios.parada_da_linha_do_tempo(comecos, hora("15:30"), pelo_fim=False) == hora("15:00")
    assert raios.parada_da_linha_do_tempo(comecos, hora("13:00"), pelo_fim=False) == hora("16:00")


def test_o_play_volta_ao_comeco_depois_do_ultimo_quadro():
    hora = lambda texto: pd.Timestamp(f"2026-12-14 {texto}", tz="UTC")
    paradas = [hora("13:00"), hora("14:00"), hora("15:00")]
    assert raios.parada_seguinte(paradas, hora("13:00")) == hora("14:00")
    assert raios.parada_seguinte(paradas, hora("15:00")) == hora("13:00")
    assert raios.parada_seguinte(paradas[:1], hora("13:00")) == hora("13:00")


def test_as_horas_do_grafico_do_agora():
    horas = raios.horas_do_grafico(pd.Timestamp("2026-11-18 17:22", tz="UTC"))
    assert len(horas) == 25 and horas[0] == pd.Timestamp("2026-11-17 18:00", tz="UTC")
    assert horas[-1] == pd.Timestamp("2026-11-18 18:00", tz="UTC")


def test_o_balao_de_um_quadro_passado_diz_o_dia():
    pontos = raios.pontos_por_idade(flashes((2, -54.6, -20.4)), AGORA, 15, MS, ao_vivo=False)
    assert pontos["detalhe"].tolist() == ["18/11/2026"]
    celulas = raios.celulas_da_janela(raios.em_celulas(flashes((2, -54.6, -20.4)), AGORA), AGORA, 15, MS,
                                      ao_vivo=False)
    assert celulas["detalhe"][0].startswith("o mais novo às 13:00:30 de 18/11\nCélula de 0,1°")
    assert "(há 2 min)" in raios.celulas_da_janela(raios.em_celulas(flashes((2, -54.6, -20.4)), AGORA), AGORA, 15,
                                                   MS)["detalhe"][0]


def test_os_pontos_da_janela_vem_do_mais_velho_ao_mais_novo():
    pontos = raios.pontos_por_idade(flashes((2, -54.6, -20.4), (40, -54.6, -20.4), (0.5, -55, -21), (70, -55, -21)),
                                    AGORA, 60, MS)
    assert pontos["idade"].round(1).tolist() == [40.0, 2.0, 0.5]
    assert pontos["cor"].tolist() == [[163, 0, 125, 255], [255, 242, 0, 255], [255, 242, 0, 255]]
    # 17:02:30 UTC é 13:02:30 em MS
    assert pontos["titulo"].tolist() == ["Flash às 12:22:30", "Flash às 13:00:30", "Flash às 13:02:00"]
    assert pontos["detalhe"].tolist() == ["há 40 min", "há 2 min", "há menos de 1 min"]
    assert len(raios.pontos_por_idade(flashes((2, -54.6, -20.4), (20, -54.6, -20.4)), AGORA, 15, MS)) == 1


def test_dentro_do_estado():
    tabela = flashes((1, -54.6, -20.4), (1, -57.5, -20.4), (1, -54.0, -23.0))
    assert raios.no_estado(tabela, ESTADO).tolist() == [True, False, False]
    assert raios.no_estado(tabela.iloc[:0], ESTADO).tolist() == []


def test_a_contagem_a_cada_5_minutos_escreve_as_barras_vazias():
    barras = raios.por_barra(flashes((0.5, -54.6, -20.4), (1, -54.6, -20.4), (12, -54.6, -20.4)), AGORA, MS, horas=1)
    assert len(barras) == 12
    # No horário de MS, sem o fuso: a última barra é a das 13:00 (em andamento)
    assert barras["inicio"].iloc[-1] == pd.Timestamp("2026-11-18 13:00")
    assert barras["inicio"].dt.tz is None
    assert barras.set_index("inicio")["flashes"].loc[[pd.Timestamp("2026-11-18 13:00"),
                                                       pd.Timestamp("2026-11-18 12:50"),
                                                       pd.Timestamp("2026-11-18 12:45")]].tolist() == [2, 1, 0]


def test_a_area_da_celula_encolhe_para_o_sul():
    centro, sul = raios.area_da_celula_km2([-205, -240])
    assert centro == pytest.approx(11.13 * 11.13 * np.cos(np.radians(-20.45)), rel=0.01)
    assert sul < centro


def test_a_densidade_e_a_matriz_da_caixa():
    por_celula = pd.DataFrame({"lon_celula": [-546, -592, -500], "lat_celula": [-205, -251, -162],
                               "flashes": [116, 1, 3]})
    tabela = raios.densidade(por_celula)
    assert tabela.loc[0, ["Longitude", "Latitude"]].tolist() == pytest.approx([-54.55, -20.45])
    assert tabela.loc[0, "densidade"] == pytest.approx(116 / raios.area_da_celula_km2(-205))
    lon, lat, valores = raios.matriz(tabela)
    # A caixa de -59,2 a -49,9 e de -25,1 a -16,1: 93 × 90 células, as bordas com uma a mais
    assert valores.shape == (90, 93)
    assert (lon[0], lon[-1], lat[0], lat[-1]) == pytest.approx((-59.2, -49.9, -25.1, -16.1))
    assert valores[-205 + 251, -546 + 592] == pytest.approx(tabela.loc[0, "densidade"])
    assert valores[0, 0] > 0 and valores[-1, -1] > 0
    assert np.count_nonzero(valores) == 3


def test_a_celula_fora_da_caixa_nao_quebra_a_matriz():
    por_celula = pd.DataFrame({"lon_celula": [-700], "lat_celula": [-205], "flashes": [5]})
    assert np.count_nonzero(raios.matriz(raios.densidade(por_celula))[2]) == 0


def test_as_classes_da_densidade():
    assert raios.classe([0, 0.001, 0.02, 0.021, 1, 10.5, 20, 500]).tolist() == [-1, 0, 0, 1, 5, 9, 9, 9]
    rotulos = raios.rotulos_das_classes()
    assert len(rotulos) == len(raios.CORES_DENSIDADE)
    assert rotulos[0] == "até 0,02" and rotulos[1] == "0,02 a 0,05" and rotulos[-1] == "acima de 10"


# Três "municípios": dois quadrados lado a lado e um terceiro longe, que fica sem flash
OESTE = shapely.box(-55.0, -21.0, -54.0, -20.0)
LESTE = shapely.box(-54.0, -21.0, -53.0, -20.0)
LONGE = shapely.box(-58.0, -18.0, -57.5, -17.5)
NOMES = ["Água Clara", "Amambai", "Zé Doca"]


def geometrias() -> list:
    # Cópias novas a cada teste: a contagem prepara as geometrias nelas mesmas
    return [shapely.from_wkt(g.wkt) for g in (OESTE, LESTE, LONGE)]


def test_o_municipio_de_cada_flash():
    # O último cai numa fresta, fora de todos, e fica com o mais perto (o de leste)
    longitude = [-54.5, -54.6, -53.5, -52.99]
    latitude = [-20.5, -20.2, -20.5, -20.5]
    assert raios.municipio_de_cada_flash(longitude, latitude, geometrias()).tolist() == [0, 0, 1, 1]
    assert raios.municipio_de_cada_flash([], [], geometrias()).tolist() == []


def test_a_contagem_por_municipio_e_o_ranking():
    tabela = raios.por_municipio([-54.5, -53.5, -53.4, -53.3], [-20.5] * 4, NOMES, geometrias(), [100.0, 50.0, 10.0])
    assert tabela.columns.tolist() == raios.COLUNAS_POR_MUNICIPIO
    assert tabela["Município"].tolist() == ["Amambai", "Água Clara", "Zé Doca"]
    assert tabela["Flashes"].tolist() == [3, 1, 0] and tabela["Posição"].tolist() == [1, 2, 3]
    assert tabela["Flashes/km²"].tolist() == [0.06, 0.01, 0.0]
    # No empate, a mesma posição, e o nome sem acento decide a ordem: Água Clara antes de Amambai
    empate = raios.por_municipio([-54.5, -53.5], [-20.5] * 2, NOMES, geometrias(), [1.0, 1.0, 1.0])
    assert empate["Município"].tolist() == ["Água Clara", "Amambai", "Zé Doca"]
    assert empate["Posição"].tolist() == [1, 1, 3]


def test_os_flashes_de_cada_municipio_por_hora():
    # Os quatro flashes de test_a_contagem_por_municipio_e_o_ranking, em três horas
    indice = raios.municipio_de_cada_flash([-54.5, -53.5, -53.4, -53.3], [-20.5] * 4, geometrias())
    horas = pd.to_datetime(["2026-12-17 15:00", "2026-12-17 15:00", "2026-12-17 15:00", "2026-12-17 18:00"], utc=True)
    por_hora = raios.horas_por_municipio(indice, horas, NOMES)
    assert por_hora.columns.tolist() == ["Município", "hora_utc", "Flashes"]
    assert por_hora.values.tolist() == [["Água Clara", pd.Timestamp("2026-12-17 15:00", tz="UTC"), 1],
                                        ["Amambai", pd.Timestamp("2026-12-17 15:00", tz="UTC"), 2],
                                        ["Amambai", pd.Timestamp("2026-12-17 18:00", tz="UTC"), 1]]
    vazio = raios.horas_por_municipio(np.array([], dtype=np.int64), pd.Series([], dtype="datetime64[ns, UTC]"), NOMES)
    assert vazio.empty and vazio.columns.tolist() == ["Município", "hora_utc", "Flashes"]


def test_as_horas_do_municipio_clicado_e_os_picos():
    por_hora = pd.DataFrame({"Município": ["Amambai", "Amambai", "Amambai", "Água Clara"],
                             "hora_utc": pd.to_datetime(["2026-12-17 15:00", "2026-12-17 17:00", "2026-12-17 18:00",
                                                         "2026-12-17 16:00"], utc=True),
                             "Flashes": [5, 9, 5, 7]})
    # As horas de (14:00, 18:00] UTC, com zero na sem flash, no horário de MS (UTC-4)
    horas = raios.horas_do_municipio(por_hora, "Amambai", datetime(2026, 12, 17, 14, tzinfo=timezone.utc),
                                     datetime(2026, 12, 17, 18, tzinfo=timezone.utc), MS)
    assert horas["inicio"].dt.strftime("%H:%M").tolist() == ["10:00", "11:00", "12:00", "13:00"]
    assert horas["fim"].dt.strftime("%H:%M").tolist() == ["11:00", "12:00", "13:00", "14:00"]
    assert horas["Flashes"].tolist() == [5, 0, 9, 5]
    # A que teve mais primeiro; no empate, a mais cedo; a sem flash fica de fora
    pico = raios.picos(horas)
    assert pico["Flashes"].tolist() == [9, 5, 5] and pico["Posição"].tolist() == [1, 2, 3]
    assert pico["inicio"].dt.strftime("%H:%M").tolist() == ["12:00", "10:00", "13:00"]
    assert pico["parte"].round(3).tolist() == [0.474, 0.263, 0.263]
    assert raios.picos(horas, quantos=1)["Flashes"].tolist() == [9]
    assert raios.picos(horas.assign(Flashes=0)).empty
    assert raios.nome_da_hora(pico["inicio"][0], pico["fim"][0]) == "17/12 12:00 às 13:00"
    assert raios.nome_da_hora(pico["inicio"][0], pico["fim"][0], com_ano=True) == "17/12/2026 12:00 às 13:00"


def test_a_area_e_o_lugar_do_numero_de_cada_municipio():
    # Um grau por um grau perto de 20° S tem ~11.6 mil km²
    assert raios.areas_km2([OESTE])[0] == pytest.approx(11_620, rel=0.01)
    # Num "C", o centroide cai no vão; o número vai dentro
    letra_c = shapely.box(0, 0, 3, 3).difference(shapely.box(1, 1, 3, 2))
    lon, lat = raios.pontos_dos_rotulos([letra_c, shapely.MultiPolygon([OESTE, LONGE])])
    assert letra_c.contains(shapely.Point(lon[0], lat[0]))
    assert OESTE.contains(shapely.Point(lon[1], lat[1]))


def test_as_classes_dos_municipios():
    assert raios.classe([0, 1, 10, 11, 5_000, 120_000, 900_000], raios.NIVEIS_MUNICIPIO).tolist() == [
        -1, 0, 0, 1, 5, 9, 9]
    rotulos = raios.rotulos_dos_municipios()
    assert len(rotulos) == len(raios.CORES_DENSIDADE)
    assert rotulos[0] == "até 10" and rotulos[5] == "1.000 a 5.000" and rotulos[-1] == "acima de 100.000"
    assert raios.cor_do_municipio([0, 3])[0] is None and raios.cor_do_municipio([0, 3])[1] == raios.CORES_DENSIDADE[0]
    legenda = raios.legenda_dos_municipios([0, 3])
    assert legenda[0][1] == "acima de 100.000" and legenda[-1] == ("#ffffff", "sem flash")
    assert raios.legenda_dos_municipios([3])[-1][1] == "até 10"


def test_os_municipios_no_mapa_navegavel_e_no_boletim():
    tabela = raios.por_municipio([-53.5] * 1234 + [-54.5], [-20.5] * 1235, NOMES, geometrias(), [100.0, 50.0, 10.0])
    no_mapa = raios.municipios_no_mapa(tabela)
    assert no_mapa["rotulo"].tolist() == ["1.234", "1", "0"]
    assert no_mapa["detalhe"][0] == "1.234 flashes\n24,68 flashes/km²\n1º de 3 no ranking"
    assert no_mapa["detalhe"][1].startswith("1 flash\n")
    assert no_mapa["cor"][0][3] == raios.ALFA_DO_MUNICIPIO and no_mapa["cor"][2] == raios.SEM_COR
    assert raios.ranking_do_boletim(tabela) == "Mais flashes:\n1. Amambai: 1.234\n2. Água Clara: 1"
    assert raios.ranking_do_boletim(tabela.assign(Flashes=0)) == ""


def test_as_celulas_do_mapa_navegavel():
    celulas = raios.celulas_do_mapa(pd.DataFrame({"lon_celula": [-546, -547], "lat_celula": [-205, -205],
                                                  "flashes": [1, 300]}))
    assert celulas["titulo"].tolist() == ["1 flash", "300 flashes"]
    assert celulas["detalhe"][0].startswith("0,01 flashes/km²\nCélula de 0,1° em 20,45° S, 54,55° O")
    assert celulas["cor"][1][3] == 200


def test_as_horas_que_faltam_na_contagem():
    inicio = datetime(2026, 11, 18, 10, tzinfo=timezone.utc)
    fim = datetime(2026, 11, 18, 14, tzinfo=timezone.utc)
    cobertura = pd.DataFrame({"hora_utc": pd.to_datetime(["2026-11-18 12:00", "2026-11-18 13:00",
                                                          "2026-11-18 14:00"], utc=True),
                              "arquivos": [180, 177, 40], "sem_arquivo": [0, 1, 0], "flashes": [1, 1, 1]})
    # As 11:00 não estão; as 13:00 perderam 2 arquivos; as 14:00 têm 40
    assert raios.horas_que_faltam(cobertura, inicio, fim) == {"esperadas": 4, "ausentes": 1, "faltando": 142,
                                                              "previstos": 540, "ultima": None}
    # Com a última hora ainda chegando, ela fica à parte
    assert raios.horas_que_faltam(cobertura, inicio, fim, chegando=True) == {
        "esperadas": 4, "ausentes": 1, "faltando": 2, "previstos": 360, "ultima": 40}
    # Uma última hora completa entra com as outras
    assert raios.horas_que_faltam(cobertura, inicio, fim - timedelta(hours=2), chegando=True) == {
        "esperadas": 2, "ausentes": 1, "faltando": 0, "previstos": 180, "ultima": None}
    assert raios.horas_que_faltam(cobertura.iloc[:0], inicio, fim, chegando=True) == {
        "esperadas": 4, "ausentes": 4, "faltando": 0, "previstos": 0, "ultima": None}


def test_os_dias_que_faltam_para_pedir_na_noaa():
    hora = lambda texto: pd.Timestamp(texto, tz="UTC")
    # De 17/11 21:00 a 19/11 08:00 de MS; agora é 19/11 12:30 UTC (08:30 de MS)
    inicio, fim = hora("2026-11-18 01:00"), hora("2026-11-19 12:00")
    horas = pd.date_range(inicio + pd.Timedelta(hours=1), fim, freq="h")
    cobertura = pd.DataFrame({"hora_utc": horas, "arquivos": 180, "sem_arquivo": 0, "flashes": 1})
    agora = hora("2026-11-19 12:30")
    assert raios.dias_que_faltam(cobertura, inicio, fim, config.FUSO_MS, agora) == []
    # A hora que termina às 04:00 UTC (23:00 a 24:00 de MS) é do dia 17; sem ela, falta o 17
    sem = cobertura[cobertura["hora_utc"] != hora("2026-11-18 04:00")]
    assert raios.dias_que_faltam(sem, inicio, fim, config.FUSO_MS, agora) == [date(2026, 11, 17)]
    # Uma hora do dia 18 com 179 arquivos (e nenhum dado por perdido): falta o 18 também
    incompleta = sem.assign(arquivos=np.where(sem["hora_utc"] == hora("2026-11-18 20:00"), 179, 180))
    assert raios.dias_que_faltam(incompleta, inicio, fim, config.FUSO_MS, agora) == [date(2026, 11, 18),
                                                                                      date(2026, 11, 17)]
    # A hora que acabou há menos de uma hora ainda está chegando: não conta
    chegando = cobertura.assign(arquivos=np.where(cobertura["hora_utc"] == hora("2026-11-19 12:00"), 90, 180))
    assert raios.dias_que_faltam(chegando, inicio, fim, config.FUSO_MS, agora) == []
    assert raios.dias_que_faltam(cobertura.iloc[:0], inicio, fim, config.FUSO_MS, agora) == [
        date(2026, 11, 19), date(2026, 11, 18), date(2026, 11, 17)]


def test_os_dias_sem_os_pontos_do_estado():
    hora = lambda texto: pd.Timestamp(texto, tz="UTC")
    # De 01/11 a 03/11 de MS, com tudo contado; agora é 03/12, 12:30 UTC
    inicio, fim = hora("2026-11-01 04:00"), hora("2026-11-04 04:00")
    horas = pd.date_range(inicio + pd.Timedelta(hours=1), fim, freq="h")
    cobertura = pd.DataFrame({"hora_utc": horas, "arquivos": 180, "sem_arquivo": 0, "flashes": 1, "pontos": 1.0})
    agora = hora("2026-12-03 12:30")
    assert raios.dias_sem_pontos(cobertura, inicio, fim, config.FUSO_MS, agora) == []
    # Uma hora do dia 02 contada antes de 04/12/2026, sem os pontos: os flashes dela já saíram da glm_rt
    sem = cobertura.assign(pontos=np.where(cobertura["hora_utc"] == hora("2026-11-02 15:00"), np.nan, 1.0))
    assert raios.dias_sem_pontos(sem, inicio, fim, config.FUSO_MS, agora) == [date(2026, 11, 2)]
    assert raios.dias_que_faltam(sem, inicio, fim, config.FUSO_MS, agora) == [date(2026, 11, 2)]
    # A hora que nem está na contagem falta por ela, e não pelos pontos
    fora = sem[sem["hora_utc"] != hora("2026-11-01 15:00")]
    assert raios.dias_sem_pontos(fora, inicio, fim, config.FUSO_MS, agora) == [date(2026, 11, 2)]
    assert raios.dias_que_faltam(fora, inicio, fim, config.FUSO_MS, agora) == [date(2026, 11, 2), date(2026, 11, 1)]
    # Com menos de 30 dias, os flashes ainda estão na glm_rt: o coletor copia os pontos sozinho
    recente = hora("2026-11-04 03:00")
    ainda = cobertura.assign(pontos=np.where(cobertura["hora_utc"] == recente, np.nan, 1.0))
    assert raios.dias_sem_pontos(ainda, inicio, fim, config.FUSO_MS, hora("2026-12-03 12:30")) == []
    # Sem a coluna (o painel antes do esquema novo), nada falta por ela
    assert raios.dias_sem_pontos(sem.drop(columns="pontos"), inicio, fim, config.FUSO_MS, agora) == []


def test_os_pontos_pelo_quarto_da_hora():
    hora = pd.Timestamp("2026-12-03 19:00", tz="UTC")       # de 14:00 às 15:00 de MS
    momentos = ["2026-12-03 18:50:00", "2026-12-03 18:00:05", "2026-12-03 18:59:59", "2026-12-03 17:59:58",
                "2026-12-03 18:15:00", "2026-12-03 18:44:59"]
    flashes = pd.DataFrame({"hora_utc": pd.to_datetime(momentos, utc=True), "longitude": -54.123456,
                            "latitude": [-20.0, -20.1, -20.2, -20.3, -20.4, -20.5]})
    pontos = raios.pontos_por_quarto(flashes, hora, config.FUSO_MS)
    # Do começo da hora para o fim; o que começou pouco antes do primeiro arquivo fica no primeiro quarto
    assert list(pontos["latitude"]) == [-20.3, -20.1, -20.4, -20.5, -20.0, -20.2]
    cores = [raios.interativo.rgba(cor) for _, cor in raios.QUARTOS_DA_HORA]
    assert list(pontos["cor"]) == [cores[0], cores[0], cores[1], cores[2], cores[3], cores[3]]
    assert list(pontos["titulo"])[:2] == ["Flash às 13:59:58", "Flash às 14:00:05"]
    assert set(pontos["detalhe"]) == {"03/12/2026"} and np.allclose(pontos["longitude"], -54.1235)
    assert list(pontos.columns) == ["longitude", "latitude", "cor", "titulo", "detalhe"]
    assert raios.pontos_por_quarto(flashes.iloc[:0], hora, config.FUSO_MS).empty
    assert raios.rotulos_dos_quartos() == [("#fff200", "hh:00 a hh:15"), ("#ff9900", "hh:15 a hh:30"),
                                           ("#ff2a00", "hh:30 a hh:45"), ("#a3007d", "hh:45 a hh:59")]


def test_as_paradas_do_play():
    comecos = [pd.Timestamp("2026-12-02 00:00", tz=config.FUSO_MS), pd.Timestamp("2026-12-02 01:00", tz=config.FUSO_MS)]
    assert raios.paradas_do_play(comecos, 60) == comecos
    paradas = raios.paradas_do_play(comecos, 10)
    assert len(paradas) == 12 and [f"{p:%H:%M}" for p in paradas[4:8]] == ["00:40", "00:50", "01:00", "01:10"]


def test_os_flashes_do_trecho_de_10_min():
    # A hora de 14:00 às 15:00 de MS, que termina às 19:00 UTC
    momentos = ["17:59:58", "18:05:00", "18:10:00", "18:19:59", "18:55:00", "19:00:02"]
    flashes = pd.DataFrame({"hora_utc": pd.to_datetime([f"2026-12-03 {m}" for m in momentos], utc=True),
                            "longitude": -54.0, "latitude": list(range(6))})
    trecho = lambda texto: list(raios.flashes_do_trecho(
        flashes, pd.Timestamp(f"2026-12-03 {texto}", tz=config.FUSO_MS), 10)["latitude"])
    # O que começou antes do primeiro arquivo fica no primeiro trecho; o último vai até o fim da hora
    assert trecho("14:00") == [0, 1]
    assert trecho("14:10") == [2, 3]
    assert trecho("14:30") == []
    assert trecho("14:50") == [4, 5]
    assert list(raios.flashes_do_trecho(flashes, pd.Timestamp("2026-12-03 14:00", tz=config.FUSO_MS), 60)[
        "latitude"]) == list(range(6))


def test_as_horas_do_periodo():
    inicio, fim = pd.Timestamp("2026-12-02 04:00", tz="UTC"), pd.Timestamp("2026-12-02 07:00", tz="UTC")
    horas = raios.horas_do_periodo(inicio, fim, config.FUSO_MS)
    assert [f"{hora:%d/%m %H:%M}" for hora in horas] == ["02/12 00:00", "02/12 01:00", "02/12 02:00"]
    assert raios.horas_do_periodo(inicio, inicio + pd.Timedelta(hours=1), config.FUSO_MS) == [
        pd.Timestamp("2026-12-02 00:00", tz=config.FUSO_MS)]


def test_o_andamento_da_busca_na_noaa():
    hora = lambda texto: pd.Timestamp(texto, tz="UTC")
    clique, outro_clique = hora("2026-12-04 11:05"), hora("2026-12-01 09:00")
    pedidos = pd.DataFrame({
        "dia": [date(2026, 8, 14), date(2026, 8, 13), date(2026, 8, 12), date(2026, 8, 1)],
        "situacao": ["BUSCANDO", "NA_FILA", "NA_FILA", "PRONTO"],
        "pedido_em": [clique, clique, clique, outro_clique],
        "comecou_em": [hora("2026-12-04 11:06"), pd.NaT, pd.NaT, hora("2026-12-01 09:01")]})
    # Dez minutos depois de começar, metade do dia: falta 10 min nele e 20 em cada um da fila
    andamento = raios.andamento_da_busca(pedidos, {date(2026, 8, 14): 2160}, hora("2026-12-04 11:16"), 4320)
    [dia] = andamento["buscando"]
    assert (dia["dia"], dia["arquivos"], dia["fracao"]) == (date(2026, 8, 14), 2160, 0.5)
    assert dia["falta"].total_seconds() == pytest.approx(600)
    assert andamento["na_fila"] == [date(2026, 8, 13), date(2026, 8, 12)]
    # O 01/08 é de outro pedido, que já terminou: fica fora
    assert (andamento["terminados"], andamento["total"]) == (0, 3)
    assert andamento["fracao"] == pytest.approx(0.5 / 3)
    assert andamento["falta"].total_seconds() == pytest.approx(50 * 60)
    # No primeiro minuto ainda não dá para saber o ritmo
    cedo = raios.andamento_da_busca(pedidos, {date(2026, 8, 14): 100}, hora("2026-12-04 11:06:40"), 4320)
    assert cedo["buscando"][0]["falta"] is None and cedo["falta"] is None
    # Um dia do pedido já pronto, outro sendo buscado
    meio = pedidos.assign(situacao=["PRONTO", "BUSCANDO", "NA_FILA", "PRONTO"],
                          comecou_em=[hora("2026-12-04 11:06"), hora("2026-12-04 11:18"), pd.NaT,
                                      hora("2026-12-01 09:01")])
    andamento = raios.andamento_da_busca(meio, {date(2026, 8, 13): 1080}, hora("2026-12-04 11:23"), 4320)
    assert (andamento["terminados"], andamento["total"], andamento["na_fila"]) == (1, 3, [date(2026, 8, 12)])
    assert andamento["fracao"] == pytest.approx(1.25 / 3)
    # Tudo na fila (a tarefa ainda não pegou o pedido) e nada pendente
    fila = pedidos.assign(situacao=["NA_FILA", "NA_FILA", "NA_FILA", "PRONTO"])
    andamento = raios.andamento_da_busca(fila, {}, hora("2026-12-04 11:05:30"), 4320)
    assert andamento["buscando"] == [] and andamento["falta"] is None and andamento["fracao"] == 0
    assert andamento["na_fila"] == [date(2026, 8, 14), date(2026, 8, 13), date(2026, 8, 12)]
    nada = raios.andamento_da_busca(pedidos.assign(situacao="PRONTO"), {}, hora("2026-12-04 12:00"), 4320)
    assert (nada["total"], nada["fracao"], nada["buscando"], nada["na_fila"]) == (0, 0.0, [], [])


def test_o_total_no_estado_e_os_pixels_do_geotiff():
    por_celula = pd.DataFrame({"lon_celula": [-546, -580], "lat_celula": [-205, -205], "flashes": [10, 7]})
    assert raios.total_no_estado(por_celula, ESTADO) == 10
    assert raios.total_no_estado(por_celula.iloc[:0], ESTADO) == 0
    lon, lat = np.meshgrid([-54.545, -54.455, -60.005], [-20.405])
    campo = raios.nos_pixels(por_celula, lon, lat)
    assert campo[0, 0] == pytest.approx(10 / raios.area_da_celula_km2(-205))
    assert campo[0, 1] == 0
    assert np.isnan(campo[0, 2])


def test_sem_banco_a_fonte_nao_tem_raios():
    # Os testes rodam com a fonte "apis" (conftest): no Streamlit Cloud a página nem aparece
    assert not fonte.tem_raios()
    recentes, ultimo = fonte.raios_recentes(AGORA, AGORA)
    assert recentes.empty and ultimo is None
    por_celula, cobertura = fonte.raios_do_periodo(AGORA, AGORA)
    assert list(por_celula.columns) == fonte.COLUNAS_RAIOS_POR_CELULA and cobertura.empty
    assert fonte.alcance_dos_raios() == (None, None)
    assert list(fonte.celulas_do_circulo(AGORA, AGORA, [5, 60]).columns) == fonte.COLUNAS_CELULAS_DO_CIRCULO
    assert fonte.raios_do_circulo(AGORA, AGORA).empty
    assert fonte.raios_da_caixa(AGORA, AGORA).empty and fonte.ultimo_do_glm(AGORA) is None


# =====================================================
# O CÍRCULO DE 2.000 KM DE CAMPO GRANDE
# =====================================================
def test_os_flashes_da_ultima_hora_em_quadradinhos_por_faixa_de_idade():
    celulas = raios.em_celulas(flashes((1, -54.55, -20.45), (3, -54.56, -20.44), (10, -54.55, -20.45),
                                       (70, -54.55, -20.45), (-1, -54.55, -20.45)), AGORA)
    # As de 70 min (fora da hora) e a do futuro ficam de fora
    assert {(l.lon_celula, l.lat_celula, l.faixa): l.flashes for l in celulas.itertuples()} == {
        (-546, -205, 0): 2, (-546, -205, 1): 1}
    assert celulas.loc[celulas["faixa"] == 0, "mais_novo"].iloc[0] == pd.Timestamp(AGORA) - pd.Timedelta(minutes=1)
    assert list(raios.faixa_da_idade([0, 4.9, 5, 14.9, 15, 29, 30, 59])) == [0, 0, 1, 1, 2, 2, 3, 3]
    assert list(raios.em_celulas(flashes((1, -54.5, -20.5)).iloc[:0], AGORA).columns) == raios.COLUNAS_DAS_CELULAS


def test_cada_quadradinho_soma_as_faixas_da_janela_e_tem_a_cor_do_mais_novo():
    do_banco = pd.DataFrame({"lon_celula": [-600], "lat_celula": [-300], "faixa": [3], "flashes": [4],
                             "mais_novo": [pd.Timestamp(AGORA) - pd.Timedelta(minutes=40)]})
    celulas = pd.concat([raios.em_celulas(flashes((1, -54.55, -20.45), (10, -54.55, -20.45)), AGORA), do_banco])
    quinze = raios.celulas_da_janela(celulas, AGORA, 15, MS)
    assert len(quinze) == 1
    assert (quinze.loc[0, "Longitude"], quinze.loc[0, "Latitude"], quinze.loc[0, "flashes"]) == (-54.55, -20.45, 2)
    assert quinze.loc[0, "cor"] == [255, 242, 0, 230]
    assert quinze.loc[0, "titulo"] == "2 flashes"
    assert quinze.loc[0, "detalhe"] == "o mais novo às 13:01:30 (há 1 min)\nCélula de 0,1° em 20,45° S, 54,55° O"
    hora = raios.celulas_da_janela(celulas, AGORA, 60, MS)
    # O mais velho primeiro, como os pontos
    assert list(hora["titulo"]) == ["4 flashes", "2 flashes"]
    assert hora.loc[0, "cor"] == [163, 0, 125, 230]
    assert raios.celulas_da_janela(celulas.iloc[:0], AGORA, 60, MS).empty


def test_no_circulo_o_estado_vai_um_a_um_e_o_resto_em_quadradinhos(monkeypatch):
    caixa = flashes((2, -54.5, -20.5), (2, -57.55, -20.45), (20, -57.55, -20.45))
    dentro = raios.no_estado(caixa, ESTADO)
    de_fora = pd.DataFrame({"lon_celula": [-600], "lat_celula": [-300], "faixa": [1], "flashes": [5],
                            "mais_novo": [pd.Timestamp(AGORA) - pd.Timedelta(minutes=6)]})
    pontos, celulas, no_resto = raios.agora_no_circulo(caixa, dentro, de_fora, AGORA, 60, MS)
    assert (len(pontos), no_resto) == (1, 0)
    assert {(l.lon_celula, l.lat_celula): l.flashes for l in celulas.itertuples()} == {(-576, -205): 2, (-600, -300): 5}
    pontos, celulas, _ = raios.agora_no_circulo(caixa, dentro, de_fora, AGORA, 15, MS)
    assert len(pontos) + celulas["flashes"].sum() == 7
    # Com flashes demais no estado, os que passam do limite vão em quadradinhos, e nenhum se perde
    monkeypatch.setattr(raios, "LIMITE_DE_PONTOS", 0)
    pontos, celulas, no_resto = raios.agora_no_circulo(caixa, dentro, de_fora, AGORA, 60, MS)
    assert (len(pontos), no_resto, celulas["flashes"].sum()) == (0, 1, 8)
    vazio = raios.agora_no_circulo(caixa.iloc[:0], dentro[:0], de_fora.iloc[:0], AGORA, 60, MS)
    assert vazio[0].empty and vazio[1].empty and not vazio[2]


def test_acima_do_limite_os_mais_novos_vao_um_a_um_e_os_mais_velhos_sobram(monkeypatch):
    monkeypatch.setattr(raios, "LIMITE_DE_PONTOS", 2)
    caixa = flashes((40, -54.5, -20.5), (2, -54.4, -20.5), (10, -54.3, -20.5), (90, -54.2, -20.5))

    pontos, resto = raios.um_a_um_e_o_resto(caixa, AGORA, 60, MS)

    assert pontos["longitude"].tolist() == [-54.3, -54.4]       # os dois mais novos, o mais novo por último
    assert resto["longitude"].tolist() == [-54.5]               # o de 90 min ficou fora da janela
    assert raios.um_a_um_e_o_resto(caixa.iloc[:0], AGORA, 60, MS)[0].empty


def test_os_aneis_de_distancia_em_volta_de_campo_grande():
    aneis = raios.aneis()
    assert list(aneis["km"]) == list(config.ANEIS_DOS_RAIOS_KM)
    assert config.RAIO_DOS_RAIOS_KM == 1500                  # a equipe preferiu 1.500 km a 2.000 km
    assert list(aneis["rotulo"]) == ["500 km", "1.000 km", "1.500 km"]
    lon, lat = config.CENTRO_DOS_RAIOS
    for anel in aneis.itertuples():
        caminho = np.asarray(anel.caminho)
        distancias = calculos.distancia_km(lon, lat, caminho[:, 0], caminho[:, 1])
        assert distancias == pytest.approx(anel.km, abs=0.05)
        assert caminho[0].tolist() == caminho[-1].tolist()          # fecha o anel
        assert anel.lat_rotulo == pytest.approx(caminho[:, 1].min())   # o rótulo vai no sul
    assert raios.em_km(500) == "500 km"


def test_o_quadro_do_png_e_o_meio_da_tela_do_circulo():
    oeste, leste, sul, norte = raios.quadro_do_circulo(margem=1.0)
    c_oeste, c_sul, c_leste, c_norte = calculos.caixa_do_circulo(config.CENTRO_DOS_RAIOS, config.RAIO_DOS_RAIOS_KM)
    assert (oeste, leste, sul, norte) == pytest.approx((c_oeste - 1, c_leste + 1, c_sul - 1, c_norte + 1))
    assert raios.latitude_do_meio(-10, 10) == pytest.approx(0)
    # No Mercator o sul estica mais: o meio da tela fica ao sul do centro do círculo
    assert c_sul < raios.latitude_do_meio(c_sul, c_norte) < config.CENTRO_DOS_RAIOS[1]


def test_os_flashes_da_janela_para_o_png():
    janela = raios.flashes_da_janela(flashes((1, -54.5, -20.5), (20, -60.0, -30.0), (70, -54.5, -20.5)), AGORA, 30)
    assert list(janela.columns) == ["longitude", "latitude", "idade"]
    assert janela["idade"].round(3).tolist() == [1.0, 20.0]
    assert raios.flashes_da_janela(flashes((1, -54.5, -20.5)).iloc[:0], AGORA, 30).empty


def test_o_zoom_que_poe_o_circulo_inteiro_na_altura_do_mapa():
    # Com 2.000 km, 3,8 foi o que se viu caber nos 900 px (24/11/2026); com menos, aproxima mais
    assert raios.zoom_para_caber(-38.456, -2.483, 900) == pytest.approx(3.81, abs=0.01)
    _, sul, _, norte = calculos.caixa_do_circulo(config.CENTRO_DOS_RAIOS, config.RAIO_DOS_RAIOS_KM)
    assert raios.zoom_para_caber(sul, norte, 900) > raios.zoom_para_caber(-38.456, -2.483, 900)
    assert raios.zoom_para_caber(sul, norte, 1800) == pytest.approx(raios.zoom_para_caber(sul, norte, 900) + 1)

