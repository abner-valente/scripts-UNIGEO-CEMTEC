"""O mapa de camadas: as peças de pydeck dos mapas navegáveis, as legendas e o quadro que liga, desliga,
dá a opacidade e empilha as camadas."""
import json
from datetime import date

import numpy as np
import pandas as pd
import pydeck as pdk
import pytest

from app import camadas, interativo, servicos, superficie

VISAO = pdk.ViewState(latitude=-20.5, longitude=-54.6, zoom=5.5)


def no_navegador(*pilha: pdk.Layer) -> list[dict]:
    # As camadas como o navegador as recebe: o JSON do deck.gl, com os nomes em camelCase
    return json.loads(camadas.deck(list(pilha), VISAO, com_fundo=False).to_json())["layers"]


def celulas_dos_raios() -> pd.DataFrame:
    return pd.DataFrame({"Longitude": [-54.65, -54.55], "Latitude": [-20.45, -20.45], "cor": [[255, 0, 0]] * 2,
                         "titulo": ["Campo Grande"] * 2, "detalhe": ["3 flashes", "1 flash"], "flashes": [3, 1]})


def test_o_quadrado_sai_do_centro_da_celula():
    assert camadas.quadrado(0.05) == (
        "[[Longitude - 0.050000, Latitude - 0.050000], [Longitude + 0.050000, Latitude - 0.050000], "
        "[Longitude + 0.050000, Latitude + 0.050000], [Longitude - 0.050000, Latitude + 0.050000]]")
    assert "Longitude + 0.040000, Latitude + 0.030000" in camadas.quadrado(0.04, 0.03)


def test_a_imagem_da_superficie_vai_como_imagem_e_nao_como_expressao():
    uri = "data:image/png;base64,AAAA"

    camada, = no_navegador(camadas.imagem(uri, [-58.0, -24.0, -50.0, -17.0], id="chuva", opacidade=0.4))

    assert camada["@@type"] == "BitmapLayer" and camada["id"] == "chuva"
    assert camada["image"] == uri
    assert camada["bounds"] == [-58.0, -24.0, -50.0, -17.0] and camada["opacity"] == 0.4


def test_sem_opacidade_a_camada_sai_como_sempre_saiu():
    camada, = no_navegador(camadas.imagem("data:image/png;base64,AAAA", [0, 0, 1, 1]))

    assert "opacity" not in camada


def test_os_municipios_so_respondem_ao_mouse_quando_clicaveis():
    contornos = {"type": "FeatureCollection", "features": []}

    parados, clicaveis = no_navegador(camadas.municipios(contornos), camadas.municipios(contornos, clicaveis=True))

    assert parados["filled"] is False and "pickable" not in parados
    assert clicaveis["filled"] is True and clicaveis["pickable"] is True
    assert clicaveis["getFillColor"] == [255, 255, 255, 1]        # quase transparente: só responde ao mouse
    assert parados["id"] == clicaveis["id"] == "municipios"


def test_o_deck_vai_ao_navegador_sem_os_espacos_do_pydeck_e_com_o_mesmo_conteudo():
    quadrado = {"type": "Polygon", "coordinates": [[[-55, -21], [-54, -21], [-54, -20], [-55, -21]]]}
    contornos = {"type": "FeatureCollection",
                 "features": [{"type": "Feature", "properties": {"titulo": "Campo Grande"}, "geometry": quadrado}]}
    pilha = camadas.limites(contornos, contornos, clicaveis=True)

    compacto = camadas.deck(pilha, VISAO, com_fundo=False).to_json()
    do_pydeck = pdk.Deck(layers=pilha, map_provider=None, map_style=interativo.ESTILO_SEM_FUNDO,
                         initial_view_state=VISAO, tooltip=interativo.BALAO,
                         views=[pdk.View(type="MapView", controller=interativo.CONTROLE)]).to_json()

    assert "\n" not in compacto and len(compacto) < len(do_pydeck) / 2
    assert json.loads(compacto) == json.loads(do_pydeck)


def test_todo_mapa_navegavel_vai_com_o_zoom_em_passos_menores():
    for com_fundo in (True, False):
        visao, = json.loads(camadas.deck([], VISAO, com_fundo).to_json())["views"]
        assert visao == {"@@type": "MapView", "controller": {
            "scrollZoom": {"speed": 0.005, "smooth": True}, "keyboard": {"zoomSpeed": pytest.approx(2 ** 0.5)}}}


def test_os_limites_sao_os_municipios_e_o_estado_com_a_borda_clara_por_baixo():
    vazio = {"type": "FeatureCollection", "features": []}

    pilha = no_navegador(*camadas.limites(vazio, vazio, opacidade=0.6))

    assert [camada["id"] for camada in pilha] == ["municipios", "estado_borda", "estado"]
    assert pilha[1]["getLineColor"] == camadas.BORDA_DO_ESTADO and pilha[2]["getLineColor"] == camadas.COR_DO_ESTADO
    assert pilha[1]["lineWidthMinPixels"] > pilha[2]["lineWidthMinPixels"]
    assert all(camada["opacity"] == 0.6 for camada in pilha)


def test_o_rotulo_leva_o_estilo_do_painel_e_a_fonte_pelo_nome():
    dados = pd.DataFrame({"Longitude": [-54.6], "Latitude": [-20.4], "rotulo": ["12,4"]})

    camada, = no_navegador(camadas.rotulos(dados, "rotulo", ["Longitude", "Latitude"], [0, -18], get_size=4000,
                                           size_units="meters"))

    assert camada["fontFamily"] == camadas.FONTE_DO_PAINEL               # o nome, e não "@@=..."
    assert camada["getText"] == "@@=rotulo" and camada["getPixelOffset"] == [0, -18]
    assert camada["getSize"] == 4000                                     # o que vem a mais vale sobre o estilo
    assert camada["background"] is True and camada["fontWeight"] == 600


def test_os_textos_puros_do_rotulo_nao_viram_expressao():
    # Viravam: os números em metros da chuva saíam com os 12 px de sempre
    dados = pd.DataFrame({"Longitude": [-54.6], "Latitude": [-20.4], "nome": ["Campo Grande"]})

    camada, = no_navegador(camadas.rotulos(dados, "nome", ["Longitude", "Latitude"], [11, 0], size_units="meters",
                                           get_text_anchor="start", get_alignment_baseline="center"))

    assert camada["sizeUnits"] == "meters"
    assert camada["getTextAnchor"] == "start" and camada["getAlignmentBaseline"] == "center"


def test_na_chuva_quem_nao_e_o_maior_do_grupo_vai_em_metros_por_baixo():
    escritas = pd.DataFrame({"Longitude": [-54.6, -54.62, -55.0], "Latitude": [-20.4, -20.45, -22.2],
                             "rotulo": ["42,0", "0,6", "12,0"], "maior_do_grupo": [True, False, True]})

    escondidos, maiores = no_navegador(*camadas.rotulos_dos_valores(escritas, opacidade=0.5))

    assert [linha["rotulo"] for linha in escondidos["data"]] == ["0,6"]
    assert escondidos["sizeUnits"] == "meters" and escondidos["getSize"] == camadas.TAMANHO_DOS_ESCONDIDOS_M
    assert escondidos["sizeMaxPixels"] == camadas.ESTILO_DOS_ROTULOS["get_size"]
    assert [linha["rotulo"] for linha in maiores["data"]] == ["42,0", "12,0"]
    assert "sizeUnits" not in maiores and maiores["opacity"] == escondidos["opacity"] == 0.5


def test_sem_o_grupo_todos_os_numeros_numa_camada_so():
    escritas = pd.DataFrame({"Longitude": [-54.6], "Latitude": [-20.4], "rotulo": ["31,2"], "altura": [500.0]})

    camada, = no_navegador(*camadas.rotulos_dos_valores(escritas, ["Longitude", "Latitude", "altura"],
                                                        parameters={"depthCompare": "always"}))

    assert camada["getPosition"] == "@@=[Longitude, Latitude, altura]"
    assert camada["parameters"] == {"depthCompare": "always"} and "opacity" not in camada


def test_as_estacoes_e_os_pluviometros_em_camadas_proprias():
    pontos = pd.DataFrame({"Estação": ["A"], "Longitude": [-54.6], "Latitude": [-20.4], "cor": [[25, 25, 25, 215]],
                           "altura": [1000.0]})

    estacoes, pluviometros = no_navegador(
        camadas.estacoes(pontos, ["Longitude", "Latitude", "altura"], parameters={"depthCompare": "always"}),
        camadas.pluviometros(pontos))

    assert estacoes["id"] == "estacoes" and pluviometros["id"] == "cemaden"
    assert estacoes["getPosition"] == "@@=[Longitude, Latitude, altura]"
    assert estacoes["parameters"] == {"depthCompare": "always"}
    assert pluviometros["getPosition"] == "@@=[Longitude, Latitude]"
    assert pluviometros["getLineColor"] == interativo.COR_DO_CEMADEN
    assert pluviometros["radiusMaxPixels"] < estacoes["radiusMaxPixels"]
    assert estacoes["pickable"] is pluviometros["pickable"] is True


def test_as_telemetricas_da_ana_na_camada_delas_com_a_borda_roxa():
    pontos = pd.DataFrame({"Estação": ["ANA · Aquidauana"], "Longitude": [-55.8], "Latitude": [-20.5],
                           "cor": [[123, 31, 162, 235]]})

    ana, = no_navegador(camadas.pluviometros(pontos, id="ana", cor=interativo.COR_DA_ANA))

    assert ana["id"] == "ana" and ana["getLineColor"] == interativo.COR_DA_ANA and ana["pickable"] is True


def test_a_fluviometrica_vai_na_cor_da_tendencia_com_a_borda_azul():
    pontos = pd.DataFrame({"Estação": ["Miranda"], "Longitude": [-56.4], "Latitude": [-20.2], "rotulo": ["+12"],
                           "titulo": ["Miranda"], "detalhe": ["Subindo"], "cor": [[229, 57, 53, 235]]})

    rios, = no_navegador(camadas.fluviometricas(pontos, opacidade=0.9))

    assert rios["@@type"] == "ScatterplotLayer" and rios["id"] == "rios" and rios["pickable"] is True
    assert rios["getFillColor"] == "@@=cor" and rios["getLineColor"] == camadas.COR_DOS_RIOS
    assert rios["opacity"] == 0.9


def test_os_quadradinhos_dos_raios_levam_ao_navegador_so_o_que_desenham():
    camada, = no_navegador(camadas.quadradinhos(celulas_dos_raios(), "densidade", opacidade=0.8))

    assert camada["id"] == "densidade" and camada["opacity"] == 0.8
    assert set(camada["data"][0]) == set(camadas.COLUNAS_DOS_QUADRADINHOS)     # sem a contagem de flashes
    assert camada["getPolygon"] == "@@=" + camadas.quadrado(0.05)             # meia célula de 0,1°


def test_no_mapa_de_camadas_os_flashes_vao_numa_camada_por_cor_sem_a_cor_em_cada_um():
    # Na ordem de raios.pontos_por_idade: os mais velhos primeiro, e eles ficam por baixo
    velho, novo = [163, 0, 125, 255], [255, 242, 0, 255]
    pontos = pd.DataFrame({"longitude": [-54.6, -54.5, -54.4], "latitude": [-20.4] * 3, "cor": [velho, velho, novo],
                           "titulo": ["Flash"] * 3, "detalhe": ["há 50 min", "há 40 min", "há 2 min"]})

    pilha = no_navegador(*camadas.flashes_por_tempo(pontos, 0.9))

    assert [camada["id"] for camada in pilha] == ["flashes_0", "flashes_1"]
    assert [camada["getFillColor"] for camada in pilha] == [velho, novo]
    assert [len(camada["data"]) for camada in pilha] == [2, 1]
    assert all("cor" not in camada["data"][0] and camada["opacity"] == 0.9 for camada in pilha)
    assert camadas.flashes_por_tempo(pontos.iloc[0:0]) == []


def test_no_play_os_flashes_vao_sem_o_balao_e_nao_respondem_ao_mouse():
    pontos = pd.DataFrame({"longitude": [-54.6, -54.5], "latitude": [-20.4] * 2, "cor": [[255, 242, 0, 255]] * 2,
                           "titulo": ["Flash"] * 2, "detalhe": ["há 2 min", "há 1 min"]})

    com_balao, = no_navegador(*camadas.flashes_por_tempo(pontos, 0.9))
    sem_balao, = no_navegador(*camadas.flashes_por_tempo(pontos, 0.9, com_balao=False))

    assert set(sem_balao["data"][0]) == {"longitude", "latitude"} and sem_balao["pickable"] is False
    assert {"titulo", "detalhe"} <= set(com_balao["data"][0]) and com_balao["pickable"] is True
    assert sem_balao["id"] == com_balao["id"] and sem_balao["getFillColor"] == com_balao["getFillColor"]


def test_os_numeros_com_id_mantem_o_mesmo_id_de_um_mapa_para_o_outro():
    # Sem id, o pydeck sorteia um a cada vez, e o deck.gl recria a camada a cada passo do play
    escritas = pd.DataFrame({"Longitude": [-54.6, -54.62], "Latitude": [-20.4, -20.45], "rotulo": ["42,0", "0,6"],
                             "maior_do_grupo": [True, False]})

    escondidos, maiores = no_navegador(*camadas.rotulos_dos_valores(escritas, id="rotulos_chuva"))
    sorteados = [camada["id"] for camada in no_navegador(*camadas.rotulos_dos_valores(escritas))]

    assert (escondidos["id"], maiores["id"]) == ("rotulos_chuva_escondidos", "rotulos_chuva")
    assert sorteados != [camada["id"] for camada in no_navegador(*camadas.rotulos_dos_valores(escritas))]


def test_os_limites_podem_ir_pelo_endereco_de_um_arquivo():
    pilha = no_navegador(*camadas.limites("app/static/estado.json", "app/static/municipios.json"))

    assert [camada["data"] for camada in pilha] == ["app/static/municipios.json", "app/static/estado.json",
                                                    "app/static/estado.json"]


def test_o_arquivo_estatico_leva_o_hash_do_conteudo_e_tira_o_de_conteudo_velho(tmp_path):
    estado = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": (-54.6, -20.4)}}]}

    endereco = camadas.arquivo_estatico(estado, tmp_path / "static", "limites_ms_estado")
    arquivo = tmp_path / "static" / endereco.removeprefix("app/static/")

    assert endereco.startswith("app/static/limites_ms_estado_") and endereco.endswith(".json")
    assert json.loads(arquivo.read_text(encoding="utf-8")) == json.loads(json.dumps(estado))
    assert camadas.arquivo_estatico(estado, tmp_path / "static", "limites_ms_estado") == endereco
    outro = camadas.arquivo_estatico({**estado, "features": []}, tmp_path / "static", "limites_ms_estado")
    assert outro != endereco and not arquivo.exists()
    assert [caminho.name for caminho in (tmp_path / "static").iterdir()] == [outro.removeprefix("app/static/")]


def test_sem_o_mapa_de_fundo_nada_vem_da_internet():
    com_fundo = json.loads(camadas.deck([], VISAO, com_fundo=True).to_json())
    sem_fundo = json.loads(camadas.deck([], VISAO, com_fundo=False).to_json())

    assert com_fundo["mapProvider"] == "carto" and com_fundo.get("mapStyle") is None
    assert "mapProvider" not in sem_fundo and sem_fundo["mapStyle"] == interativo.ESTILO_SEM_FUNDO
    assert com_fundo["layers"] == sem_fundo["layers"] == []


def test_a_legenda_por_cima_do_mapa_e_a_de_sempre():
    # A dos Raios, que ia por cima do mapa antes de vir para cá
    itens = [("#fff200", "até 5 min"), ("#ff9900", "5 a 15 min")]
    antes = ('<div style="font-size:0.8rem;color:#e0e0e0"><b>Tempo</b>'
             + "".join(f'<span style="display:flex;align-items:center;margin-top:0.25rem">'
                       f'<span style="width:0.9rem;height:0.9rem;border-radius:2px;margin-right:0.35rem;'
                       f'background:{cor}"></span>{rotulo}</span>' for cor, rotulo in itens) + "</div>")

    assert camadas.legenda(itens, "Tempo", sobre_o_mapa=True) == antes


def test_a_legenda_ao_lado_do_mapa_mostra_o_branco_e_escapa_o_texto():
    texto = camadas.legenda([("rgb(255,255,255)", "abaixo de 1 mm"), ("#1e88e5", "<b>Alagamento</b>")],
                            "Chuva & raios")

    assert "border:1px solid" in texto and "color:#e0e0e0" not in texto
    assert "&lt;b&gt;Alagamento&lt;/b&gt;" in texto and "Chuva &amp; raios" in texto


def test_a_escala_da_chuva_nas_cores_da_superficie():
    niveis = [1, 5, 10, 25]

    itens = camadas.itens_da_escala(niveis, "Blues", "mm")

    assert [rotulo for _, rotulo in itens] == ["abaixo de 1 mm", "1 a 5 mm", "5 a 10 mm", "10 a 25 mm",
                                              "acima de 25 mm"]
    assert itens[0][0] == "rgb(255,255,255)"                                   # o seco, em branco
    pintura, _ = superficie.cores(np.array([3.0, 7.5, 17.5, 26.0]), "Blues", niveis, opacidade=1.0)
    assert [cor for cor, _ in itens[1:]] == [f"rgb({r},{g},{b})" for r, g, b, _ in pintura.tolist()]


def test_a_escala_continua_em_pontos_igualmente_espacados():
    niveis = np.linspace(0.0, 45.0, 21)

    itens = camadas.itens_da_faixa(niveis, "RdYlBu_r", "°C")

    assert [rotulo for _, rotulo in itens] == ["0 °C", "9 °C", "18 °C", "27 °C", "36 °C", "45 °C"]
    pintura, _ = superficie.cores(np.linspace(0.0, 45.0, 6), "RdYlBu_r", niveis, opacidade=1.0)
    assert [cor for cor, _ in itens] == [f"rgb({r},{g},{b})" for r, g, b, _ in pintura.tolist()]
    assert [rotulo for _, rotulo in camadas.itens_da_faixa(np.linspace(0, 130, 21), "turbo", "km/h", 3)] == [
        "0 km/h", "65 km/h", "130 km/h"]


def test_a_escala_que_comeca_no_zero_nao_tem_o_branco():
    itens = camadas.itens_da_escala([0, 0.5, 1.5], "YlOrRd", "flashes/km²")

    assert [rotulo for _, rotulo in itens] == ["0 a 0,5 flashes/km²", "0,5 a 1,5 flashes/km²",
                                              "acima de 1,5 flashes/km²"]


def test_o_catalogo_abre_com_a_selecao_da_equipe():
    # A densidade de raios, as variáveis do observado e o risco de fogo abrem desligados, acima da chuva
    desligadas = [camada.nome for camada in camadas.CATALOGO if not camada.ligada]

    assert desligadas == ["Estações (temperatura máxima)", "Estações (umidade mínima)", "Estações (rajada máxima)",
                          "Rios (cota em 24 h)", "Rios sem as usinas (cota em 24 h)", "Densidade de raios",
                          "Temperatura máxima", "Umidade mínima", "Rajada máxima", "Risco de fogo (pior nível)"]
    assert camadas.CATALOGO[-1].nome == "Chuva acumulada"


def test_a_lista_do_botao_vem_em_tres_grupos_na_ordem_do_catalogo():
    catalogo = servicos.camadas_dos_servicos() + camadas.CATALOGO

    grupos = {grupo: [camada.chave for camada in dele] for grupo, dele in camadas.por_grupo(catalogo)}

    assert list(grupos) == ["Ocorrências e raios", "Referência", "Variáveis"]
    assert grupos["Ocorrências e raios"] == ["cicoe", "raios_recentes", "densidade_raios"]
    # Os limites ficam sempre no mapa, fora da lista (pedido de 30/11/2026)
    assert grupos["Referência"] == ["estacoes_chuva", "estacoes_temperatura_maxima", "estacoes_umidade_minima",
                                    "estacoes_rajada_maxima", "rios", "rios_sem_usinas", "valor_no_ponto"]
    assert grupos["Variáveis"] == ["temperatura_maxima", "umidade_minima", "rajada_maxima", "risco_de_fogo", "chuva"]


def test_sem_o_banco_as_camadas_dos_raios_e_dos_rios_saem_do_catalogo():
    sem_raios = camadas.disponiveis(com_o_banco=False)

    assert [camada.chave for camada in sem_raios] == ["estacoes_chuva", "estacoes_temperatura_maxima",
                                                      "estacoes_umidade_minima", "estacoes_rajada_maxima", "limites",
                                                      "valor_no_ponto", "temperatura_maxima", "umidade_minima",
                                                      "rajada_maxima", "risco_de_fogo", "chuva"]
    assert camadas.disponiveis(com_o_banco=True) == camadas.CATALOGO
    assert [grupo for grupo, _ in camadas.por_grupo(sem_raios)] == ["Referência", "Variáveis"]


def chaves(pilha) -> list[str]:
    return [camada.chave for camada, _ in pilha]


def ao_abrir() -> set[str]:
    return {camada.chave for camada in camadas.CATALOGO if camada.ligada}


def test_as_camadas_vao_ao_mapa_de_baixo_para_cima():
    pilha = camadas.empilhadas(ao_abrir())

    assert chaves(pilha) == ["chuva", "valor_no_ponto", "limites", "estacoes_chuva", "raios_recentes"]
    assert all(opacidade == 1.0 for _, opacidade in pilha)


def test_desligada_a_camada_sai_do_mapa_e_a_ligada_entra_com_a_opacidade_do_catalogo():
    ligadas = ao_abrir() - {"raios_recentes"} | {"densidade_raios", "estacoes_temperatura_maxima"}

    pilha = camadas.empilhadas(ligadas)

    # O balão do mouse fica por cima das variáveis e por baixo da densidade, que tem o seu
    assert chaves(pilha) == ["chuva", "valor_no_ponto", "densidade_raios", "limites", "estacoes_temperatura_maxima",
                             "estacoes_chuva"]
    assert dict((camada.chave, opacidade) for camada, opacidade in pilha)["densidade_raios"] == 0.8


def test_os_limites_ficam_sempre_no_mapa():
    assert "limites" in chaves(camadas.empilhadas(set()))
    assert chaves(camadas.empilhadas({"chuva"})) == ["chuva", "limites"]


def test_o_valor_da_estacao_pode_ir_para_outro_lado_do_ponto():
    escritas = pd.DataFrame({"Longitude": [-54.6], "Latitude": [-20.4], "rotulo": ["31,2 °C"]})

    em_cima, = no_navegador(*camadas.rotulos_dos_valores(escritas))
    embaixo, = no_navegador(*camadas.rotulos_dos_valores(escritas, deslocamento=[0, 18]))

    assert em_cima["getPixelOffset"] == [0, -18] and embaixo["getPixelOffset"] == [0, 18]


def test_uma_chave_que_o_catalogo_nao_tem_e_ignorada():
    assert "outra" not in chaves(camadas.empilhadas(ao_abrir() | {"outra"}))


def test_so_a_camada_ligada_e_construida_com_a_sua_opacidade():
    chamadas = []

    def construtor(chave):
        def construir(opacidade):
            chamadas.append((chave, opacidade))
            return [f"{chave}_1", f"{chave}_2"] if chave == "limites" else [chave]
        return construir

    pilha = camadas.empilhadas(ao_abrir() - {"chuva"} | {"densidade_raios"})

    montadas = camadas.montar(pilha, {chave: construtor(chave) for chave in ("chuva", "densidade_raios", "limites")})

    assert montadas == ["densidade_raios", "limites_1", "limites_2"]   # de baixo para cima; sem construtor, fora
    assert chamadas == [("densidade_raios", 0.8), ("limites", 1.0)]    # a chuva desligada nem foi construída


FUSO_MS = "America/Campo_Grande"
AGORA = pd.Timestamp("2026-11-30 10:42", tz=FUSO_MS)


def em_ms(texto: str) -> pd.Timestamp:
    return pd.Timestamp(texto, tz=FUSO_MS)


def test_sem_datas_a_linha_do_tempo_e_os_30_dias_ate_agora():
    assert camadas.linha_do_tempo_escolhida(None, None, AGORA) == camadas.LinhaDoTempo(
        AGORA - pd.Timedelta(days=30), AGORA, True)


def test_as_datas_escolhidas_sao_dias_inteiros_no_fuso_do_estado():
    linha = camadas.linha_do_tempo_escolhida(date(2026, 11, 13), date(2026, 11, 20), AGORA)

    assert linha == camadas.LinhaDoTempo(em_ms("2026-11-13 00:00"), em_ms("2026-11-21 00:00"), False)


def test_so_com_a_data_fim_a_linha_do_tempo_volta_30_dias():
    linha = camadas.linha_do_tempo_escolhida(None, date(2026, 11, 20), AGORA)

    assert linha == camadas.LinhaDoTempo(em_ms("2026-10-22 00:00"), em_ms("2026-11-21 00:00"), False)


@pytest.mark.parametrize("fim", [None, date(2026, 11, 30)])
def test_sem_a_data_fim_ou_com_ela_hoje_a_linha_do_tempo_vai_ate_agora(fim):
    # O pedido de 15/12/2026: tocar em looping do dia 13 até hoje, com o fim andando no tempo real
    linha = camadas.linha_do_tempo_escolhida(date(2026, 11, 28), fim, AGORA)

    assert linha == camadas.LinhaDoTempo(em_ms("2026-11-28 00:00"), AGORA, True)


def test_a_linha_do_tempo_mais_longa_que_30_dias_fica_nos_30_dias_a_partir_do_inicio():
    linha = camadas.linha_do_tempo_escolhida(date(2026, 9, 1), None, AGORA)

    assert (linha.inicio, linha.fim, linha.tempo_real) == (em_ms("2026-09-01 00:00"), em_ms("2026-10-01 00:00"), False)
    assert "termina em 01/10/2026 00:00" in linha.aviso


def test_com_o_inicio_depois_do_fim_a_linha_do_tempo_fica_nos_30_dias_ate_o_fim():
    linha = camadas.linha_do_tempo_escolhida(date(2026, 11, 25), date(2026, 11, 20), AGORA)

    assert (linha.inicio, linha.fim, linha.tempo_real) == (em_ms("2026-10-22 00:00"), em_ms("2026-11-21 00:00"), False)
    assert "depois da data fim" in linha.aviso


def test_a_meia_noite_que_o_horario_de_verao_pulou_vai_para_a_01h():
    # 04/11/2018: em MS, o relógio pulou da meia-noite para a 01:00
    linha = camadas.linha_do_tempo_escolhida(date(2018, 11, 4), date(2018, 11, 10), AGORA)

    assert linha == camadas.LinhaDoTempo(em_ms("2018-11-04 01:00"), em_ms("2018-11-11 00:00"), False)


@pytest.mark.parametrize("horas, quantos, primeiro, penultimo", [
    (1, 721, "2026-10-31 11:00", "2026-11-30 10:00"),
    (3, 241, "2026-10-31 12:00", "2026-11-30 09:00"),
    (6, 121, "2026-10-31 12:00", "2026-11-30 06:00"),
    (24, 31, "2026-11-01 00:00", "2026-11-30 00:00"),
])
def test_os_quadros_da_linha_do_tempo_seguem_o_relogio_do_estado_e_terminam_agora(horas, quantos, primeiro,
                                                                                    penultimo):
    # 30 dias para trás de 30/11 10:42: de passo em passo pelo relógio de MS, e o último é o agora
    quadros = camadas.quadros_da_linha_do_tempo(AGORA, horas)

    assert len(quadros) == quantos
    assert quadros[0] == pd.Timestamp(primeiro, tz=FUSO_MS)
    assert quadros[-2:] == [pd.Timestamp(penultimo, tz=FUSO_MS), AGORA]
    assert {depois - antes for antes, depois in zip(quadros[:-2], quadros[1:-1])} == {pd.Timedelta(hours=horas)}


def test_o_fim_na_hora_do_passo_nao_sai_duas_vezes_na_linha_do_tempo():
    fim = pd.Timestamp("2026-11-20 18:00", tz=FUSO_MS)

    quadros = camadas.quadros_da_linha_do_tempo(fim, 6)

    assert quadros[0] == pd.Timestamp("2026-10-22 00:00", tz=FUSO_MS)   # o primeiro que termina depois do começo
    assert quadros[-2:] == [pd.Timestamp("2026-11-20 12:00", tz=FUSO_MS), fim]


@pytest.mark.parametrize("horas, quantos, primeiro", [
    (1, 59, "2026-12-13 01:00"),
    (24, 3, "2026-12-14 00:00"),
])
def test_do_dia_13_a_hoje_os_quadros_vao_do_inicio_ate_agora(horas, quantos, primeiro):
    # O pedido de 15/12/2026: de 24 em 24 h, com a janela de 24 h, o dia 13, o 14 e hoje até agora
    agora = pd.Timestamp("2026-12-15 10:42", tz=FUSO_MS)
    linha = camadas.linha_do_tempo_escolhida(date(2026, 12, 13), date(2026, 12, 15), agora)

    quadros = camadas.quadros_da_linha_do_tempo(linha.fim, horas, linha.inicio)

    assert len(quadros) == quantos
    assert quadros[0] == pd.Timestamp(primeiro, tz=FUSO_MS)
    assert quadros[-1] == agora


def test_na_linha_do_tempo_a_meia_noite_que_o_horario_de_verao_pulou_vai_para_a_01h():
    quadros = camadas.quadros_da_linha_do_tempo(pd.Timestamp("2018-11-10 00:00", tz=FUSO_MS), 24)

    assert pd.Timestamp("2018-11-04 01:00", tz=FUSO_MS) in quadros
    assert pd.Timestamp("2018-11-05 00:00", tz=FUSO_MS) in quadros


def celulas_de(nome: str, valores: list[float], mais_proxima: str) -> pd.DataFrame:
    # Como interativo.celulas_do_ponto: o valor na primeira linha do balão e a estação na última
    return pd.DataFrame({"celula": [7, 8], "Longitude": [-54.6, -54.5], "Latitude": [-20.4, -20.4],
                         "titulo": ["Campo Grande", "Ponto no mapa"],
                         "detalhe": [f"{nome}: {valor} (interpolado){interativo.QUEBRA}Estação mais próxima: "
                                     f"{mais_proxima}" for valor in valores]})


def test_o_balao_do_mouse_junta_as_variaveis_ligadas():
    chuva = celulas_de("Chuva 24 h", [26.0, 3.0], "Nhumirim, a 24 km")
    temperatura = celulas_de("Temperatura máxima", [31.2, 30.0], "Corumbá, a 40 km")

    juntas = camadas.juntar_no_ponto([chuva, temperatura])

    assert list(juntas.columns) == interativo.COLUNAS_DA_CAMADA
    assert juntas.loc[0, "detalhe"].split(interativo.QUEBRA) == [
        "Chuva 24 h: 26.0 (interpolado)", "Temperatura máxima: 31.2 (interpolado)",
        "Estação mais próxima: Nhumirim, a 24 km"]
    assert juntas["titulo"].tolist() == ["Campo Grande", "Ponto no mapa"]


def test_a_grade_do_mouse_e_quase_transparente_e_responde_ao_mouse():
    camada, = no_navegador(camadas.grade_do_mouse(celulas_de("Chuva 24 h", [1.0, 2.0], "X"), camadas.quadrado(0.05)))

    # Sem id, o clique num ponto vazio não vira escolha do Streamlit, que apagaria as outras camadas
    assert camada["id"] == "" and camada["pickable"] is True
    assert camada["getFillColor"][3] == 2 and set(camada["data"][0]) == set(interativo.COLUNAS_DA_CAMADA)
