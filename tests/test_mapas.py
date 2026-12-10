"""Mapas: base cartográfica (máscara da grade e recorte pelo estado), estações e indicadores."""
from dataclasses import replace
import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest
import shapely

from modulos import config, mapas

ESTACOES = pd.DataFrame({
    "Estação": ["Campo Grande", "Dourados", "Corumba", "Tres Lagoas", "Coxim"],
    "Latitude": [-20.45, -22.22, -19.01, -20.79, -18.51],
    "Longitude": [-54.62, -54.81, -57.65, -51.70, -54.76],
})
CHUVA = mapas.EspecMapa("Chuva", "Chuva (mm)", "Chuva de teste", "subtítulo", "Mapa_Teste", "Blues",
                        "Chuva (mm)", "5 MAIORES ACUMULADOS")


@pytest.fixture(scope="module")
def base():
    return mapas.carregar_base()


def test_superficie_cobre_todas_as_celulas_que_tocam_o_estado(base):
    lon, lat, dentro = base.lon_grade, base.lat_grade, base.dentro_uf
    estado = base.uf.geometry.union_all()
    shapely.prepare(estado)
    celulas = shapely.box(lon[:-1, :-1], lat[:-1, :-1], lon[1:, 1:], lat[1:, 1:])
    tocam_o_estado = shapely.intersects(celulas, estado)
    quatro_cantos_calculados = dentro[:-1, :-1] & dentro[1:, :-1] & dentro[:-1, 1:] & dentro[1:, 1:]
    assert np.all(quatro_cantos_calculados[tocam_o_estado])


def test_recorte_segue_o_contorno_do_estado(base):
    assert base.contorno_uf.contains_point((-54.62, -20.45))    # Campo Grande
    assert base.contorno_uf.contains_point((-57.65, -19.01))    # Corumbá, na divisa oeste
    assert not base.contorno_uf.contains_point((-56.10, -15.60))  # Cuiabá (MT)
    assert not base.contorno_uf.contains_point((-51.0, -17.3))    # Goiás, sob os logos


def test_estacoes_com_zero_entram_no_mapa():
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 0.0, 12.5, 0.0]})
    assert len(mapas._preparar_dados(tabela, CHUVA)) == 5


def test_casas_decimais_dos_rotulos():
    horas = mapas.EspecMapa("Risco", "Horas", "t", "s", "a", "YlOrRd", "h", "r", decimais=0)
    assert mapas._formato(horas)(5.0) == "5"
    assert mapas._formato(CHUVA)(5.0) == "5.0"


def test_indicadores_ocupam_sempre_a_mesma_posicao():
    tabela = pd.DataFrame({
        "Latitude": [-20.0, -22.0], "Longitude": [-55.0, -53.0], "Nível": [2, 1],
        "A": [True, False], "B": [False, True], "C": [True, False],
    })
    indicadores = mapas.Indicadores(["A", "B", "C"], ["a", "b", "c"], ["purple", "blue", "green"], "teste")
    fig, ax = plt.subplots()
    mapas._desenhar_indicadores(ax, mapas.preparar_pontos(tabela, "Nível"), indicadores)
    posicoes = [colecao.get_offsets() for colecao in ax.collections]
    plt.close(fig)

    passo, descida = mapas.PASSO_INDICADORES, mapas.DESCIDA_INDICADORES
    # A primeira estação tem A e C: se os pontos fossem centralizados, ficariam a meio passo da estação,
    # e não a um passo inteiro para cada lado
    esperadas = [
        [(-55.0 - passo, -20.0 - descida)],  # A: só a primeira estação, à esquerda
        [(-53.0, -22.0 - descida)],          # B: só a segunda, no meio
        [(-55.0 + passo, -20.0 - descida)],  # C: só a primeira, à direita
    ]
    assert len(posicoes) == 3
    for obtida, esperada in zip(posicoes, esperadas):
        np.testing.assert_allclose(obtida, esperada)


def test_dia_sem_chuva_em_nenhuma_estacao_ainda_gera_os_mapas(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DPI", 40)
    tabela = ESTACOES.assign(**{"Chuva (mm)": 0.0})
    mapas.gerar_mapas({"Chuva": tabela}, [CHUVA], tmp_path, "teste")
    assert sorted(p.name for p in tmp_path.glob("*.png")) == ["Mapa_Teste_teste.png", "Mapa_Teste_teste_interpolado.png"]


def test_mapa_devolve_a_figura_sem_gravar_nada(base):
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)

    figura = mapas.mapa_interpolado(gdf, CHUVA, base)

    assert figura is not None
    assert len(figura.axes) >= 2  # o mapa e a barra de cores


def test_no_mapa_do_relatorio_as_instituicoes_vao_so_no_rodape(base, monkeypatch, tmp_path):
    # Pedido da equipe (16/11/2026): o título e o subtítulo dizem o quê e quando, e "INMET/SEMADESC"
    # fica numa linha embaixo do mapa. Vale para os mapas do main.py, que gravam o PNG daqui
    monkeypatch.setattr(config, "DPI", 40)
    gdf = mapas._preparar_dados(ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]}), CHUVA)

    mapa = mapas.mapa_interpolado(gdf, CHUVA, base, tmp_path / "relatorio.png").axes[0]
    classes = mapas.mapa_classes_pontual(gdf.assign(Nivel=[0, 1, 2, 3, 0]), "Nivel",
                                         mapas.EspecClasses("Risco de teste", "03/09/2026", "", config.CORES_RISCO,
                                                            config.ROTULOS_RISCO), base).axes[0]

    for desenho in (mapa, classes):
        assert "SEMADESC" not in desenho.get_title() and "INMET" not in desenho.get_title()
        assert "Dados: INMET/SEMADESC" in [texto.get_text() for texto in desenho.texts]
    assert mapa.get_title() == "Chuva de teste\nsubtítulo"


def test_na_tela_o_mapa_sai_sem_titulo_nem_logos(base, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DPI", 40)
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)

    relatorio = mapas.mapa_interpolado(gdf, CHUVA, base, tmp_path / "relatorio.png")
    na_tela = mapas.mapa_interpolado(gdf, CHUVA, base, tela=mapas.Tela())

    assert relatorio.axes[0].get_title().startswith(CHUVA.titulo)
    assert na_tela.axes[0].get_title() == ""
    assert len(relatorio.axes[0].child_axes) == len(config.LOGOS)  # cada logo é um eixo filho
    assert na_tela.axes[0].child_axes == []
    assert (tmp_path / "relatorio.png").exists()  # o relatório continua saindo com tudo


def test_o_rodape_vai_embaixo_do_mapa_do_relatorio_e_nao_no_da_tela(base):
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)
    com_rodape = replace(CHUVA, rodape="Citação da rede")

    relatorio = mapas.mapa_interpolado(gdf, com_rodape, base)
    na_tela = mapas.mapa_interpolado(gdf, com_rodape, base, tela=mapas.Tela())
    sem_rodape = mapas.mapa_interpolado(gdf, CHUVA, base)

    # O crédito na primeira linha do rodapé, e o rodapé da espec embaixo dele
    assert "Dados: INMET/SEMADESC\nCitação da rede" in [texto.get_text() for texto in relatorio.axes[0].texts]
    assert relatorio.axes[0].get_title() == "Chuva de teste\nsubtítulo"
    assert not any("Citação da rede" in texto.get_text() for texto in na_tela.axes[0].texts)
    assert "Dados: INMET/SEMADESC" in [texto.get_text() for texto in sem_rodape.axes[0].texts]


# Campo Grande e duas vizinhas a ~5 e ~10 km (0,045° e 0,09° de latitude), mais as outras longe
PERTO = pd.concat([ESTACOES, pd.DataFrame({"Estação": ["CG 2", "CG 3"], "Latitude": [-20.495, -20.54],
                                           "Longitude": [-54.62, -54.62]})], ignore_index=True)


def test_do_grupo_fica_so_a_estacao_de_mais_chuva_na_ordem_em_que_veio():
    tabela = PERTO.assign(**{"Chuva (mm)": [3.0, 5.0, 12.0, 0.0, 8.0, 9.5, 1.0]})

    maiores = mapas.o_maior_de_cada_grupo(tabela, "Chuva (mm)", 15)

    assert maiores["Estação"].tolist() == ["Dourados", "Corumba", "Tres Lagoas", "Coxim", "CG 2"]
    assert mapas.o_maior_de_cada_grupo(tabela, "Chuva (mm)", 0) is tabela


def test_no_mapa_agrupado_a_superficie_leva_todas_e_o_desenho_so_o_maior_de_cada_grupo(base, monkeypatch):
    tabela = PERTO.assign(**{"Chuva (mm)": [3.0, 5.0, 12.0, 0.0, 8.0, 9.5, 1.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)
    entraram = []
    idw = mapas.calculos.interpolar_idw
    monkeypatch.setattr(mapas.calculos, "interpolar_idw",
                        lambda lons, *args, **kwargs: entraram.append(len(lons)) or idw(lons, *args, **kwargs))

    agrupado = mapas.mapa_interpolado(gdf, replace(CHUVA, agrupar_km=15), base)
    textos = [texto.get_text() for texto in agrupado.axes[0].texts]

    assert entraram[0] == 7                                     # a superfície, com todas
    numeros = sorted(texto for texto in textos if texto[:1].isdigit() and not texto.startswith("5 MAIORES"))
    assert numeros == ["0.0", "12.0", "5.0", "8.0", "9.5"]
    ranking = next(texto for texto in textos if texto.startswith("5 MAIORES"))
    assert "CG 2: 9.5" in ranking and "Campo Grande" not in ranking and "CG 3" not in ranking
    assert f"Dados: INMET/SEMADESC\n{mapas.AVISO_DO_GRUPO.format(km=15)}" in textos


def test_sem_estacao_juntada_o_mapa_agrupado_nao_leva_o_aviso(base):
    gdf = mapas._preparar_dados(ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]}), CHUVA)

    agrupado = mapas.mapa_interpolado(gdf, replace(CHUVA, agrupar_km=15), base)
    sem_agrupar = mapas.mapa_interpolado(gdf, CHUVA, base)

    assert [texto.get_text() for texto in agrupado.axes[0].texts] == \
        [texto.get_text() for texto in sem_agrupar.axes[0].texts]


def test_o_aviso_do_grupo_vai_junto_da_citacao_no_rodape(base):
    gdf = mapas._preparar_dados(PERTO.assign(**{"Chuva (mm)": [3.0, 5.0, 12.0, 0.0, 8.0, 9.5, 1.0]}), CHUVA)

    figura = mapas.mapa_interpolado(gdf, replace(CHUVA, agrupar_km=15, rodape="Citação da rede"), base)

    assert f"Dados: INMET/SEMADESC\nCitação da rede\n{mapas.AVISO_DO_GRUPO.format(km=15)}" in \
        [t.get_text() for t in figura.axes[0].texts]


def test_na_tela_o_mapa_agrupado_tambem_escreve_so_o_maior_de_cada_grupo(base):
    gdf = mapas._preparar_dados(PERTO.assign(**{"Chuva (mm)": [3.0, 5.0, 12.0, 0.0, 8.0, 9.5, 1.0]}), CHUVA)

    na_tela = mapas.mapa_interpolado(gdf, replace(CHUVA, agrupar_km=15), base, tela=mapas.Tela(rotulos=True))

    assert len(na_tela.axes[0].texts) == 5


def test_na_tela_o_mapa_sai_sem_barra_de_cores_e_sem_valores(base):
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)

    relatorio = mapas.mapa_interpolado(gdf, CHUVA, base)
    na_tela = mapas.mapa_interpolado(gdf, CHUVA, base, tela=mapas.Tela())
    com_valores = mapas.mapa_interpolado(gdf, CHUVA, base, tela=mapas.Tela(rotulos=True))

    assert len(relatorio.axes) == 2 and len(na_tela.axes) == 1  # o eixo a mais é a barra de cores
    assert len(na_tela.axes[0].texts) == 0
    assert len(com_valores.axes[0].texts) == len(ESTACOES)
    assert len(relatorio.axes[0].texts) > len(ESTACOES)  # os valores mais o quadro do ranking


def test_na_tela_nao_sai_a_grade_de_latitude_e_longitude(base):
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)

    relatorio = mapas.mapa_interpolado(gdf, CHUVA, base)
    na_tela = mapas.mapa_interpolado(gdf, CHUVA, base, tela=mapas.Tela())

    assert relatorio.axes[0].axison and not na_tela.axes[0].axison
    assert relatorio.axes[0].get_xlabel() == "Longitude"
    # o recorte continua o mesmo: some a moldura, não o enquadramento
    assert na_tela.axes[0].get_xlim() == relatorio.axes[0].get_xlim()


def test_na_tela_os_valores_saem_maiores(base):
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)
    escala = 1.5

    relatorio = mapas.mapa_interpolado(gdf, CHUVA, base)
    na_tela = mapas.mapa_interpolado(gdf, CHUVA, base, tela=mapas.Tela(rotulos=True, escala_rotulos=escala))

    assert na_tela.axes[0].texts[0].get_fontsize() == pytest.approx(
        relatorio.axes[0].texts[0].get_fontsize() * escala)


def test_na_tela_o_valor_vai_contornado_e_sem_caixa(base):
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)

    relatorio = mapas.mapa_interpolado(gdf, CHUVA, base)
    na_tela = mapas.mapa_interpolado(gdf, CHUVA, base, tela=mapas.Tela(rotulos=True))

    assert na_tela.axes[0].texts[0].get_bbox_patch() is None
    assert na_tela.axes[0].texts[0].get_path_effects()  # o contorno é o que segura a leitura
    assert relatorio.axes[0].texts[0].get_bbox_patch() is not None  # na folha inteira, cabe


def test_a_base_segue_o_enquadramento_do_recorte(base):
    apertado = replace(config.RECORTE, limites=(-56.0, -53.0, -22.0, -19.0))

    outra = mapas.carregar_base(apertado)

    assert outra.recorte is apertado
    assert base.recorte is config.RECORTE
    assert (outra.lon_grade.min(), outra.lon_grade.max()) == (-56.0, -53.0)
    oeste, leste, _, _ = config.RECORTE.limites
    assert (base.lon_grade.min(), base.lon_grade.max()) == (oeste, leste)


def test_o_apoio_entra_na_interpolacao(base, monkeypatch):
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)
    vizinha = mapas._preparar_dados(
        pd.DataFrame({"Estação": ["Fora"], "Latitude": [-19.0], "Longitude": [-51.0],
                      "Chuva (mm)": [200.0]}), CHUVA)
    quantos = []
    original = mapas.calculos.interpolar_idw
    monkeypatch.setattr(mapas.calculos, "interpolar_idw",
                        lambda lons, *resto: quantos.append(len(lons)) or original(lons, *resto))

    mapas.mapa_interpolado(gdf, CHUVA, base)
    mapas.mapa_interpolado(gdf, CHUVA, base, apoio=vizinha)

    # Com apoio são duas contas: a superfície, com a vizinha, e a do estado sozinho, que dá a faixa
    # em que a escala de cores fica presa (ver test_a_vizinha_nao_estica_a_escala_de_cores).
    assert quantos == [len(gdf), len(gdf) + 1, len(gdf)]


def test_o_apoio_muda_a_superficie_e_nao_o_desenho(base):
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)
    vizinha = mapas._preparar_dados(
        pd.DataFrame({"Estação": ["Fora"], "Latitude": [-19.0], "Longitude": [-51.0],
                      "Chuva (mm)": [200.0]}), CHUVA)

    sozinho = mapas.mapa_interpolado(gdf, CHUVA, base)
    com_apoio = mapas.mapa_interpolado(gdf, CHUVA, base, apoio=vizinha)

    desenhados = [colecao.get_offsets().shape[0] for colecao in com_apoio.axes[0].collections
                  if colecao.get_offsets() is not None and len(colecao.get_offsets())]
    assert max(desenhados) == len(gdf)          # nenhum ponto a mais no mapa
    superficie_antes = sozinho.axes[0].collections[0].get_array()
    superficie_depois = com_apoio.axes[0].collections[0].get_array()
    assert (superficie_antes is None) == (superficie_depois is None)
    assert len(com_apoio.axes[0].texts) == len(sozinho.axes[0].texts)   # nem rótulo, nem ranking


def test_poucas_estacoes_nao_viram_superficie(base):
    tabela = ESTACOES.head(2).assign(**{"Chuva (mm)": [1.0, 2.0]})
    gdf = mapas._preparar_dados(tabela, CHUVA)
    assert mapas.mapa_interpolado(gdf, CHUVA, base, tela=mapas.Tela()) is None



def test_as_vizinhas_entram_so_no_mapa_interpolado(monkeypatch, tmp_path, base):
    recebidos = {}
    monkeypatch.setattr(mapas, "mapa_pontual",
                        lambda dados, espec, base, caminho: recebidos.setdefault("pontual", len(dados)))
    monkeypatch.setattr(mapas, "mapa_interpolado",
                        lambda dados, espec, base, caminho, apoio=None:
                        recebidos.setdefault("interpolado", (len(dados), 0 if apoio is None else len(apoio))))
    tabela = ESTACOES.assign(**{"Chuva (mm)": [0.0, 5.0, 12.0, 3.0, 8.0]})
    vizinhas = pd.DataFrame({"Estação": ["V1", "V2"], "Latitude": [-24.2, -21.8],
                             "Longitude": [-54.2, -52.1], "Chuva (mm)": [4.0, 7.0]})

    mapas.gerar_mapas({"Chuva": tabela}, [CHUVA], tmp_path, "teste", base=base,
                      apoio={"Chuva": vizinhas})

    assert recebidos["pontual"] == len(tabela)                 # o pontual não vê as vizinhas
    assert recebidos["interpolado"] == (len(tabela), 2)        # a superfície vê as duas


def test_a_vizinha_nao_estica_a_escala_de_cores(monkeypatch, base):
    vistas = []
    monkeypatch.setattr(mapas, "mapa_de_grade", lambda grade, *args, **kwargs: vistas.append(grade))
    gdf = mapas._preparar_dados(ESTACOES.assign(**{"Chuva (mm)": [10.0, 12.0, 14.0, 16.0, 18.0]}), CHUVA)
    seca = mapas._preparar_dados(pd.DataFrame({"Estação": ["V"], "Latitude": [-24.3], "Longitude": [-54.5],
                                               "Chuva (mm)": [1.0]}), CHUVA)

    mapas.mapa_interpolado(gdf, CHUVA, base)
    mapas.mapa_interpolado(gdf, CHUVA, base, apoio=seca)

    sem, com = (grade[base.dentro_uf] for grade in vistas)
    assert not np.array_equal(sem, com)                     # a vizinha mexeu na superfície
    assert com.min() >= sem.min() and com.max() <= sem.max()   # mas dentro da faixa do estado


# =====================================================
# AS CLASSES DESIGUAIS E OS MAPAS DA PREVISÃO
# =====================================================
def _sem_estacoes(coluna: str = "v"):
    return gpd.GeoDataFrame(pd.DataFrame({"Estação": [], coluna: []}), geometry=gpd.points_from_xy([], []),
                            crs="EPSG:4326")


def _cor_de_cada_classe(figura, niveis):
    from matplotlib.colors import to_hex
    superficie = next(colecao for colecao in figura.axes[0].collections if hasattr(colecao, "levels"))
    meios = [(a + b) / 2 for a, b in zip(niveis[:-1], niveis[1:])]
    return [to_hex(superficie.cmap(superficie.norm(meio))) for meio in meios]


def test_classes_desiguais_tem_uma_cor_por_classe_como_a_barra_da_tela():
    from matplotlib import colormaps
    from matplotlib.colors import BoundaryNorm, to_hex
    base = mapas.carregar_base()
    niveis = [0.2, 1, 5, 10, 20, 30, 50, 75, 100]
    grade = (base.lon_grade - base.lon_grade.min()) / np.ptp(base.lon_grade) * 100
    espec = mapas.EspecMapa("", "v", "t", "", "", "Blues", "mm", "")

    figura = mapas.mapa_de_grade(grade, _sem_estacoes(), espec, base, niveis=niveis, tela=mapas.Tela())

    por_classe = BoundaryNorm(niveis, ncolors=256, extend="max")
    barra = [to_hex(colormaps["Blues"](por_classe((a + b) / 2))) for a, b in zip(niveis[:-1], niveis[1:])]
    assert _cor_de_cada_classe(figura, niveis) == barra


def test_niveis_iguais_seguem_pintados_pela_regua_como_no_main_py():
    from matplotlib.colors import BoundaryNorm
    base = mapas.carregar_base()
    grade = (base.lon_grade - base.lon_grade.min()) / np.ptp(base.lon_grade) * 10
    espec = mapas.EspecMapa("", "v", "t", "", "", "Blues", "h", "")

    figura = mapas.mapa_de_grade(grade, _sem_estacoes(), espec, base, niveis=np.arange(0, 11), tela=mapas.Tela())

    superficie = next(colecao for colecao in figura.axes[0].collections if hasattr(colecao, "levels"))
    assert not isinstance(superficie.norm, BoundaryNorm)


def test_na_anomalia_o_normal_sai_branco_mesmo_com_a_escala_assimetrica():
    base = mapas.carregar_base()
    niveis = [-50, -30, -20, -10, -5, 5, 10, 25, 50, 100]
    grade = (base.lon_grade - base.lon_grade.min()) / np.ptp(base.lon_grade) * 150 - 50
    espec = mapas.EspecMapa("", "v", "t", "", "", "BrBG", "mm", "")

    cores = _cor_de_cada_classe(mapas.mapa_de_grade(grade, _sem_estacoes(), espec, base, niveis=niveis,
                                                    tela=mapas.Tela()), niveis)

    vermelho, verde, azul = (int(cores[4][i:i + 2], 16) for i in (1, 3, 5))
    assert min(vermelho, verde, azul) > 235                        # a classe de -5 a 5 é quase branca


def test_o_mapa_de_grade_sai_sem_estacoes():
    base = mapas.carregar_base()
    espec = mapas.EspecMapa("", "v", "t", "s", "", "Blues", "mm", "5 MAIORES ACUMULADOS")

    figura = mapas.mapa_de_grade(np.zeros(base.lon_grade.shape), _sem_estacoes(), espec, base, niveis=[1, 5, 25])

    assert figura is not None


def test_o_ranking_das_anomalias_e_pelo_tamanho_do_desvio():
    base = mapas.carregar_base()
    pontos = gpd.GeoDataFrame(pd.DataFrame({"Estação": list("ABCDEF"), "v": [0.4, -3.4, -0.3, -2.9, 1.0, -0.1]}),
                              geometry=gpd.points_from_xy([-54.0] * 6, [-20.0 - i * 0.3 for i in range(6)]),
                              crs="EPSG:4326")
    espec = mapas.EspecMapa("", "v", "t", "s", "", "RdBu_r", "°C", "5 MAIORES DESVIOS DO NORMAL",
                            ranking_absoluto=True)

    figura = mapas.mapa_de_grade(np.zeros(base.lon_grade.shape), pontos, espec, base,
                                 niveis=[-5, -1, -0.5, 0.5, 1, 5])

    ranking = next(texto.get_text() for texto in figura.axes[0].texts if texto.get_text().startswith("5 MAIORES"))
    assert ranking.splitlines()[1:6] == ["B: -3.4", "D: -2.9", "E: 1.0", "A: 0.4", "C: -0.3"]


def test_nas_anomalias_os_positivos_levam_o_sinal():
    espec = mapas.EspecMapa("", "v", "t", "s", "", "RdBu_r", "°C", "", com_sinal=True)

    assert [mapas._formato(espec)(valor) for valor in (0.4, -2.1, 0.0)] == ["+0.4", "-2.1", "+0.0"]
    assert mapas._formato(mapas.EspecMapa("", "v", "t", "s", "", "RdBu_r", "°C", ""))(0.4) == "0.4"


def test_com_classes_a_barra_marca_todas_as_fronteiras():
    base = mapas.carregar_base()
    niveis = [-5, -4, -3, -2, -1, -0.5, 0.5, 1, 2, 3, 4, 5]
    espec = mapas.EspecMapa("", "v", "t", "s", "", "RdBu_r", "°C", "")

    figura = mapas.mapa_de_grade(np.zeros(base.lon_grade.shape), _sem_estacoes(), espec, base, niveis=niveis)

    assert list(figura.axes[1].get_yticks()) == niveis


def test_no_mapa_de_referencia_cada_rede_tem_a_sua_cor_e_a_legenda(base):
    tabela = pd.DataFrame({"Nº": [1, 2, 3], "Estação": ["Corumba", "Dourados", "CEMADEN · Dourados (Centro)"],
                           "Rede": ["INMET", "INMET", "CEMADEN"],
                           "Latitude": [-19.02, -22.19, -22.22], "Longitude": [-57.67, -54.91, -54.80]})

    figura = mapas.mapa_de_referencia(tabela, "Estações em MS", "2 e 1", base, credito=mapas.CREDITO_COM_CEMADEN)

    mapa, lista = figura.axes[0], figura.axes[1]
    assert [texto.get_text() for texto in mapa.get_legend().get_texts()] == [
        mapas.NOMES_DAS_REDES["INMET"], mapas.NOMES_DAS_REDES["CEMADEN"]]
    numeros = {texto.get_text(): texto.get_color() for texto in lista.texts if texto.get_text().isdigit()}
    assert numeros == {"1": mapas.CORES_DAS_REDES["INMET"], "2": mapas.CORES_DAS_REDES["INMET"],
                       "3": mapas.CORES_DAS_REDES["CEMADEN"]}
    assert "Dados: INMET/SEMADESC/CEMADEN" in [texto.get_text() for texto in mapa.texts]


def test_o_mapa_de_referencia_numera_as_estacoes_e_lista_os_nomes(base):
    tabela = pd.DataFrame({"Nº": [1, 2], "Estação": ["Corumba", "Dourados"],
                           "Latitude": [-19.02, -22.19], "Longitude": [-57.67, -54.91]})

    figura = mapas.mapa_de_referencia(tabela, "Estações do INMET em MS", "2 estações", base)

    mapa, lista = figura.axes[0], figura.axes[1]
    assert mapa.get_title() == "Estações do INMET em MS\n2 estações"
    assert "Dados: INMET/SEMADESC" in {texto.get_text() for texto in mapa.texts}
    assert {"1", "2"} <= {texto.get_text() for texto in mapa.texts}
    assert {"ESTAÇÕES", "1", "Corumba", "2", "Dourados"} <= {texto.get_text() for texto in lista.texts}


def test_o_mapa_do_circulo_dos_raios(base):
    # O PNG do boletim do Agora: os flashes na cor da idade, com a contagem de cada faixa na legenda
    from app import raios
    flashes = pd.DataFrame({"longitude": [-54.5, -57.6, -51.2], "latitude": [-20.5, -25.3, -30.0],
                            "idade": [1.0, 20.0, 50.0]})
    espec = mapas.EspecMapa(tabela="", coluna="", titulo="Raios até 1.500 km de Campo Grande",
                            subtitulo="Flashes do GLM de 24/11/2026 06:00 a 07:00", arquivo="", cmap="", unidade="",
                            ranking="", credito=raios.CREDITO)
    regiao = mapas.carregar_brasil_e_vizinhos()
    assert len(regiao[0]) == 27 and "Paraguai" in set(regiao[1]["pais"])
    figura = mapas.mapa_do_circulo(flashes, raios.IDADES, [r for _, r in raios.rotulos_das_idades()], espec, base,
                                   regiao, raios.aneis(), config.CENTRO_DOS_RAIOS, "Campo Grande",
                                   raios.quadro_do_circulo())
    eixo = figura.axes[0]
    assert eixo.get_legend().get_title().get_text() == "Tempo"
    assert [texto.get_text() for texto in eixo.get_legend().get_texts()] == [
        "até 5 min (1)", "5 a 15 min (0)", "15 a 30 min (1)", "30 a 60 min (1)"]
    oeste, leste, sul, norte = raios.quadro_do_circulo()
    assert eixo.get_xlim() == pytest.approx((oeste, leste)) and eixo.get_ylim() == pytest.approx((sul, norte))
    assert "Dados: NOAA (GOES-19/GLM)/SEMADESC" in [t.get_text() for t in eixo.texts]
    # Os anéis são opcionais: sem eles, fica só a estrela de Campo Grande entre as linhas
    assert len(eixo.lines) == len(config.ANEIS_DOS_RAIOS_KM) + 1
    sem_aneis = mapas.mapa_do_circulo(flashes, raios.IDADES, [r for _, r in raios.rotulos_das_idades()], espec, base,
                                      regiao, raios.aneis().iloc[:0], config.CENTRO_DOS_RAIOS, "Campo Grande",
                                      raios.quadro_do_circulo()).axes[0]
    assert len(sem_aneis.lines) == 1
    assert not any(t.get_text().endswith(" km") for t in sem_aneis.texts)
    # Os municípios de MS também são opcionais: sem eles, uma coleção de linhas a menos
    sem_municipios = mapas.mapa_do_circulo(flashes, raios.IDADES, [r for _, r in raios.rotulos_das_idades()], espec,
                                           base, regiao, raios.aneis(), config.CENTRO_DOS_RAIOS, "Campo Grande",
                                           raios.quadro_do_circulo(), com_municipios=False).axes[0]
    assert len(sem_municipios.collections) == len(eixo.collections) - 1


def test_o_mapa_dos_flashes_no_quadro_do_estado(base):
    # O PNG do boletim do Agora com o alcance de MS: os flashes um a um sobre os municípios, no quadro
    # dos outros mapas do boletim
    from app import raios
    # O de -63° fica fora do quadro: não aparece e não entra na contagem
    flashes = pd.DataFrame({"longitude": [-54.5, -55.0, -53.0, -56.0, -63.0],
                            "latitude": [-20.5, -21.0, -19.0, -20.0, -20.0], "idade": [1.0, 7.0, 40.0, 50.0, 2.0]})
    espec = mapas.EspecMapa(tabela="", coluna="", titulo="Raios em MS", subtitulo="Flashes do GLM de 24/11/2026 "
                            "10:00 a 11:00", arquivo="", cmap="", unidade="", ranking="", credito=raios.CREDITO)
    eixo = mapas.mapa_de_flashes(flashes, raios.IDADES, [r for _, r in raios.rotulos_das_idades()], espec,
                                 base).axes[0]
    assert eixo.get_legend().get_title().get_text() == "Tempo"
    assert [texto.get_text() for texto in eixo.get_legend().get_texts()] == [
        "até 5 min (1)", "5 a 15 min (1)", "15 a 30 min (0)", "30 a 60 min (2)"]
    oeste, leste, sul, norte = base.recorte.limites
    assert eixo.get_xlim() == pytest.approx((oeste, leste)) and eixo.get_ylim() == pytest.approx((sul, norte))
    assert "Dados: NOAA (GOES-19/GLM)/SEMADESC" in [t.get_text() for t in eixo.texts]


def test_o_mapa_dos_raios_por_municipio(base):
    # Os raios por município do Período: cada um na cor da classe, o número em cima e, no boletim, o
    # quadro do ranking; na tela, sem o quadro e com a legenda à direita
    from app import raios
    municipios = base.municipios.head(3).assign(
        cor=["#fff7bc", None, "#49006a"], rotulo=["7", "0", "120.000"],
        lon_rotulo=lambda m: m.geometry.representative_point().x, lat_rotulo=lambda m: m.geometry.representative_point().y)
    espec = mapas.EspecMapa(tabela="", coluna="Flashes", titulo="Raios por município em MS", subtitulo="10/12/2026",
                            arquivo="", cmap="", unidade="Flashes", ranking="", credito=raios.CREDITO)
    legenda = [("#49006a", "acima de 100.000"), ("#ffffff", "sem flash")]
    eixo = mapas.mapa_de_municipios(municipios, espec, base, legenda, "Mais flashes:\n1. X: 120.000").axes[0]
    textos = [t.get_text() for t in eixo.texts]
    assert {"7", "0", "120.000", "Mais flashes:\n1. X: 120.000"} <= set(textos)
    assert eixo.get_legend().get_title().get_text() == "Flashes"
    assert [t.get_text() for t in eixo.get_legend().get_texts()] == ["acima de 100.000", "sem flash"]
    na_tela = mapas.mapa_de_municipios(municipios, espec, base, legenda, "quadro", tela=mapas.Tela()).axes[0]
    assert "quadro" not in [t.get_text() for t in na_tela.texts]
    assert na_tela.get_legend()._loc == 6    # center left, fora do mapa, à direita


def test_no_mapa_do_circulo_os_logos_vao_embaixo_e_a_legenda_acima_deles(base):
    # Pedido da equipe: no círculo dos raios, os logos ficam no canto de baixo à direita (sobre o
    # oceano), e não em cima do Brasil; nos outros mapas do boletim, continuam em cima
    from app import boletim, raios
    if not base.logos:
        pytest.skip("sem os logos em img/")
    flashes = pd.DataFrame({"longitude": [-54.5], "latitude": [-20.5], "idade": [1.0]})
    espec = mapas.EspecMapa(tabela="", coluna="", titulo="Raios", subtitulo="Agora", arquivo="", cmap="",
                            unidade="", ranking="", credito=raios.CREDITO)
    rotulos = [r for _, r in raios.rotulos_das_idades()]
    figura = mapas.mapa_do_circulo(flashes, raios.IDADES, rotulos, espec, base, mapas.carregar_brasil_e_vizinhos(),
                                   raios.aneis(), config.CENTRO_DOS_RAIOS, "Campo Grande", raios.quadro_do_circulo())
    # Medido depois de gravar como o boletim grava (no primeiro desenho os logos ainda não acompanham
    # o quadro, que se ajusta à proporção do mapa)
    boletim.png(figura)
    eixo = figura.axes[0]
    quadro = eixo.get_window_extent()
    logos = [filho.get_window_extent() for filho in eixo.child_axes]
    assert len(logos) == len(base.logos)
    assert all(logo.y1 < quadro.y0 + 0.3 * quadro.height for logo in logos)
    assert eixo.get_legend().get_window_extent().y0 >= max(logo.y1 for logo in logos)
    # No mapa de MS, em cima, como sempre
    estado = mapas.mapa_de_flashes(flashes, raios.IDADES, rotulos, espec, base)
    boletim.png(estado)
    quadro = estado.axes[0].get_window_extent()
    assert all(filho.get_window_extent().y0 > quadro.y0 + 0.6 * quadro.height for filho in estado.axes[0].child_axes)


def test_a_rede_da_estacao_sai_do_comeco_do_nome():
    nomes = ["CAMPO GRANDE", f"{config.PREFIXO_CEMADEN}Bonito (Centro)", f"{config.PREFIXO_ANA}Miranda (Fazenda Caiman)"]
    assert [mapas.rede(nome) for nome in nomes] == ["INMET", "CEMADEN", "ANA"]
    assert [mapas.sem_a_rede(nome) for nome in nomes] == ["CAMPO GRANDE", "Bonito (Centro)", "Miranda (Fazenda Caiman)"]
    assert mapas.sem_a_rede("ANALÂNDIA") == "ANALÂNDIA"      # a sigla só conta com o " · " depois
