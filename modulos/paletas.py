"""As paletas próprias do painel, registradas no matplotlib pelo nome, como as que vêm com ele.

Os mapas pedem a paleta pelo nome (`colormaps[nome]`), e quem usa um destes nomes importa este
módulo para pegá-lo: assim o registro sempre vem antes do primeiro desenho.
"""
import matplotlib
from matplotlib.colors import LinearSegmentedColormap

# A da chuva (03/12/2026, no lugar da Blues): do creme ao azul-marinho quase preto, passando pelo
# verde e pelo verde-azulado. As 14 cores são as das classes de uma legenda de chuva escolhida de
# referência; aqui elas viram uma rampa contínua, e cada classe do painel (variaveis.CLASSES_CHUVA_*)
# pega o seu ponto dela. O seco, abaixo da primeira classe, continua branco (superficie.BRANCO_DO_SECO),
# e por isso a rampa começa num creme, e não no branco
CHUVA = "chuva"
CORES_DA_CHUVA = ("#f6f9e6", "#ebf2cc", "#e1eabc", "#c2dca8", "#9ac996", "#6dbb9b", "#4ea5b2", "#377ead",
                  "#34619a", "#263a72", "#141e53", "#0c1134", "#080a20", "#030210")

if CHUVA not in matplotlib.colormaps:
    matplotlib.colormaps.register(LinearSegmentedColormap.from_list(CHUVA, CORES_DA_CHUVA, N=256))
