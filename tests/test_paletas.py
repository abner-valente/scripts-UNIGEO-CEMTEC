"""As paletas próprias do painel: o registro no matplotlib e onde a da chuva aparece."""
import importlib

import numpy as np
from matplotlib import colormaps
from matplotlib.colors import to_hex

from app import previsao, superficie, variaveis
from modulos import paletas


def test_a_da_chuva_vai_do_creme_ao_azul_marinho_quase_preto():
    paleta = colormaps[paletas.CHUVA]

    assert to_hex(paleta(0.0)) == paletas.CORES_DA_CHUVA[0]
    assert to_hex(paleta(1.0)) == paletas.CORES_DA_CHUVA[-1]


def test_importar_de_novo_nao_registra_duas_vezes():
    importlib.reload(paletas)

    assert to_hex(colormaps[paletas.CHUVA](1.0)) == paletas.CORES_DA_CHUVA[-1]


def test_a_chuva_do_observado_e_da_previsao_sai_na_paleta_da_chuva():
    observado = [produto.paleta for produto in variaveis.PRODUTOS if produto.grandeza == "Chuva"]
    previsto = [mapa.paleta for mapa in [*previsao.MAPAS.values(), *previsao.MAPAS_DA_HORA.values()]
                if mapa.grandeza == "Chuva"]

    assert len(observado) == 2 and len(previsto) == 3
    assert set(observado + previsto) == {paletas.CHUVA}


def test_o_seco_continua_branco_e_a_primeira_classe_sai_no_creme():
    niveis = variaveis.CLASSES_CHUVA_CURTA
    pintura, vazio = superficie.cores(np.array([0.0, 0.5, 150.0]), paletas.CHUVA, niveis, opacidade=1.0)

    assert vazio.tolist() == [True, False, False]
    assert tuple(pintura[0][:3]) == superficie.BRANCO_DO_SECO
    r, g, b = pintura[1][:3]
    assert min(r, g, b) > 200 and b < r                          # claro, puxado para o creme
    assert max(pintura[2][:3]) < 60                              # o topo, quase preto
