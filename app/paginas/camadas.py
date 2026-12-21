"""O Mapa de camadas do CICOE: os produtos do painel empilhados como camadas de um SIG, com a linha do tempo
e o play, as fichas do que se clica no mapa e o quadro do imóvel do CAR.

O que ele divide com as outras páginas vem do app/comum.py; as camadas em si ficam no app/camadas.py.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import altair as alt
import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st

from app import camadas
from app import car
from app import chuva as chuva_calc
from app import dados as coleta
from app import interativo
from app import raios
from app import rios
from app import risco
from app import servicos
from app import superficie
from app import variaveis
from app.comum import (ATRASO_ACEITO_DOS_RAIOS, ATUALIZACAO_DOS_RAIOS, CAIXA_NA_TELA_CHEIA, CONVERSOES,
                       LINHA_NA_TELA_CHEIA, Play, _com_coordenadas, _em_utc, ana_sem_pluviometro, cabecalho_do_imovel,
                       camada_superficie, camadas_do_imovel, carregar_alcance_dos_raios, carregar_chuva_ana,
                       carregar_chuva_cemaden, carregar_estacoes, carregar_leituras, carregar_raios_do_periodo,
                       carregar_raios_do_quadro, carregar_raios_recentes, carregar_rios, cartao_do_painel, celulas_dele,
                       celulas_do_ponto, chave_do_mapa, com_o_maior_do_grupo, coordenadas_dos_mapas, credito_das_redes,
                       da_rede, devolvidas_da_chuva, dica_do_painel, estacoes_da_ana, estacoes_do_cemaden,
                       estacoes_no_mapa, estacoes_vizinhas, filtros_do_mapa, fluviometricas, gaveta_das_retiradas,
                       grade_do_ponto, grafico, imovel_da_barra, inteiro_br, juntas, legenda_dos_rios,
                       limites_por_endereco, linha_do_tempo_com_play, malha_fina, mapa_e_painel, mascara_das_datas,
                       na_tabela, niveis_da_escala, nota_das_retiradas, numero_br, numeros_do_painel,
                       paineis_dos_imoveis, retiradas_da_variavel, risco_avaliado, visao_do_imovel, visao_inicial)
from modulos import arcgis, config, fonte, mapas, retiradas
from modulos.produtos import risco_fogo


REGRA_DA_CHUVA_NO_CICOE = (f"Nas janelas de 96 h e 30 dias, sai sozinha da chuva do mapa e da ficha dos relatos a "
                           f"estação que mandou leitura em menos de {chuva_calc.FRACAO_MINIMA:.0%} das horas (o zero "
                           f"conta como leitura), ou que somou 0,0 mm enquanto pelo menos "
                           f"{'/'.join(map(str, chuva_calc.VIZINHAS_COM_CHUVA))} das vizinhas a até "
                           f"{chuva_calc.RAIO_DAS_VIZINHAS_KM:.0f} km mediram {chuva_calc.CHUVA_DAS_VIZINHAS_MM:.0f} mm "
                           "ou mais.")


# =====================================================
# OS RIOS (ANA)
# =====================================================
# O mapa de camadas lê para trás o bastante para a estação com a última leitura de até 6 h atrás ainda
# ter a de 24 h antes dela: a leitura mais nova no banco tem horas (em 02/12/2026, às 15:10 de MS, era a
# das 12:00), e com 27 h para trás 14 estações ficavam sem a variação
AGORA_DOS_RIOS = rios.PARA_TRAS


# A estação aberta na ficha do mapa de camadas: só ela, nos dias do gráfico
@st.cache_data(ttl=600, show_spinner=False, max_entries=20)
def carregar_um_rio(codigo: str, inicio: datetime, fim: datetime) -> pd.DataFrame:
    try:
        cadastro = fluviometricas()
        return rios.juntar(fonte.rio_ana(cadastro[cadastro["CD_ESTACAO"] == codigo], inicio, fim))
    except fonte.ErroFonte:
        return pd.DataFrame(columns=rios.COLUNAS_DAS_LEITURAS)


# =====================================================
# CICOE: O MAPA DE CAMADAS
# =====================================================
# Os produtos do painel empilhados como camadas de um SIG (app/camadas.py), num grupo do menu só do
# CICOE, que pediu o mapa (pedido de 26/11/2026). Só MS: os raios e os relatos do CICOE são do estado.
# A janela de tempo vale para a chuva, a densidade de raios e os relatos; os raios recentes contam
# para trás a partir de agora. Com a data e hora escolhidas (pedido de 30/11/2026, para pesquisar um
# evento), tudo conta para trás a partir delas, e não de agora. As janelas são as de horas da página Chuva e os últimos 30 dias (pedido
# de 26/11/2026), que a conta trata como 720 h para trás, e não como o mês do calendário, como o
# "Mensal" da Chuva. A chave é o que a tela mostra; o valor, o rótulo que app/chuva.py entende
JANELAS_DAS_CAMADAS = {**{rotulo: rotulo for rotulo in chuva_calc.rotulos() if rotulo.endswith(" h")},
                       "30 dias": f"{30 * 24} h"}
# As variáveis do observado que viram camada (pedido de 26/11/2026), com a regra "do período" da página
# Mapas aplicada à janela: a maior das máximas horárias, a menor das mínimas, a maior rajada
VARIAVEIS_DAS_CAMADAS = {"temperatura_maxima": "Temperatura máxima", "umidade_minima": "Umidade mínima",
                         "rajada_maxima": "Rajada máxima"}
# As estações de cada variável (pedido de 30/11/2026), com o valor escrito ao lado do ponto: cada uma
# num lado, para não se cobrirem com as da chuva (em cima) quando várias estão ligadas
ESTACOES_DAS_VARIAVEIS = {f"estacoes_{chave}": chave for chave in VARIAVEIS_DAS_CAMADAS}
LADO_DO_VALOR = {"temperatura_maxima": [0, 18], "umidade_minima": [-40, 0], "rajada_maxima": [40, 0]}
# A variação da cota em 24 h, embaixo da fluviométrica: em cima fica a chuva, e há fluviométrica a 1 km
# de estação (em Aquidauana, em Porto Murtinho)
LADO_DOS_RIOS = [0, 18]
# A ficha da estação de rio clicada (pedido de 07/12/2026): a cota e a vazão hora a hora nos 7 dias até o
# quadro mostrado, ou na janela de tempo, se ela for maior (os 30 dias). Gráficos baixos, que cabem na
# coluna estreita ao lado do mapa
DIAS_DA_FICHA_DO_RIO = 7
ALTURA_DO_GRAFICO_DA_FICHA = 200
# As camadas que precisam das leituras das estações na janela
DAS_LEITURAS = {"chuva", "estacoes_chuva", "risco_de_fogo", *VARIAVEIS_DAS_CAMADAS, *ESTACOES_DAS_VARIAVEIS}
GRANDEZAS_DAS_CAMADAS = ["Chuva", "Temperatura", "Umidade", "Vento", "Risco de Fogo"]
# As gavetas das retiradas, no fim do painel à direita (veja mapa_e_painel): ali elas não flutuam como
# nas outras páginas, porque cobririam o cartão do alto
LEGENDA_DAS_ESTACOES = [("rgb({}, {}, {})".format(*interativo.COR_DA_ESTACAO[:3]), "Estação do INMET"),
                        ("rgb({}, {}, {})".format(*interativo.COR_DO_CEMADEN), "Pluviômetro do CEMADEN"),
                        ("rgb({}, {}, {})".format(*interativo.COR_DA_ANA), "Telemétrica da ANA")]
# A linha do tempo com play, como as da página Raios (pedido de 04/12/2026): da data início à data fim
# escolhidas, ou os 30 dias até agora (camadas.linha_do_tempo_escolhida, quadros_da_linha_do_tempo).
# Cada quadro mostra a janela de tempo inteira terminando nele, e o passo é de quanto a linha anda. As
# leituras da linha inteira vêm de uma vez (chuva_das_camadas): um quadro novo só recorta, interpola e
# desenha
RITMOS_DAS_CAMADAS = {"Lento": 3.0, "Normal": 2.0, "Rápido": 1.5}
PLAY_DAS_CAMADAS = Play(
    tocando="camadas_tocando", quando="quando_camadas", mostrado="camadas_mostrado", passo="passo_camadas",
    ritmo="ritmo_camadas", botao="play_camadas",
    passos={f"{horas} h": horas * 60 for horas in camadas.PASSOS_DA_LINHA_DO_TEMPO},
    ritmos={f"{horas} h": RITMOS_DAS_CAMADAS for horas in camadas.PASSOS_DA_LINHA_DO_TEMPO}, padrao="24 h",
    ajuda_do_passo="De quanto a linha do tempo anda de um quadro para o outro. Cada quadro mostra a janela de tempo "
                   "inteira terminando nele: com a janela de 24 h e o passo de 6 h, as 24 h até as 00:00, até as "
                   "06:00, até as 12:00... O último quadro é o do fim da data fim ou, sem ela, o de agora.",
    pelo_fim=True)


def carga_das_camadas(inicio_da_linha: pd.Timestamp, fim_da_linha: pd.Timestamp,
                      rotulo: str) -> tuple[datetime, datetime]:
    # O trecho das leituras que vem do banco de uma vez: a janela do primeiro quadro da linha do tempo
    # (que termina depois do início dela), com a folga de 3 h de chuva_das_camadas, até a hora cheia do
    # último. Os 30 dias custam o mesmo que só 24 h (~1,5 s, quase tudo para abrir o cache de cada
    # estação), e a chave muda de hora em hora
    comeco, _ = chuva_calc.janela(inicio_da_linha.floor("h"), rotulo)
    return _em_utc(comeco - timedelta(hours=3)), _em_utc(fim_da_linha.floor("h"))


def carga_dos_rios(inicio_da_linha: pd.Timestamp, fim_da_linha: pd.Timestamp) -> tuple[datetime, datetime]:
    # Os rios da linha do tempo inteira, de uma vez, como a chuva (carga_das_camadas): o que a situação
    # do primeiro quadro precisa para trás dele até a hora cheia depois do último. Uns 2,4 s para as
    # ~250 mil leituras dos 30 dias (07/12/2026); a chave muda de hora em hora
    return _em_utc(inicio_da_linha.floor("h") - AGORA_DOS_RIOS), _em_utc(fim_da_linha.ceil("h"))


def chuva_das_camadas(rotulo: str, hora: pd.Timestamp, carga: tuple[datetime, datetime]) -> dict | None:
    # A chuva da janela até a última hora com leitura do INMET (a da hora cheia de agora pode ainda
    # não ter chegado): as estações do estado, as vizinhas, os pluviômetros do CEMADEN e as
    # telemétricas da ANA (pedido de 04/12/2026, como na página Chuva: as do estado, com o CEMADEN, são
    # "as outras redes", e as dos vizinhos seguram a borda com as vizinhas do INMET), sem as que a
    # equipe retirou dos mapas de chuva e, nas janelas de 96 h e 30 dias, sem as que a regra da chuva
    # tira (`pela_regra`, com o motivo) e a equipe não devolveu na gaveta (`automaticas`). As leituras
    # vêm da `carga` (carga_das_camadas), com cache, e a janela é recortada dela
    uf = config.UF
    comeco, _ = chuva_calc.janela(hora, rotulo)
    desde, fim = _em_utc(comeco - timedelta(hours=3)), _em_utc(hora)
    estacoes, vizinhas = carregar_estacoes(uf), estacoes_vizinhas(uf, avisar=False)
    da_carga, _ = carregar_leituras(tuple(estacoes["CD_ESTACAO"]), tuple(estacoes["Estação"]), *carga, uf,
                                    "Consultando a chuva")
    leituras = coleta.no_trecho(da_carga, desde, fim)
    if leituras.empty or chuva_calc.COLUNA not in leituras or leituras[chuva_calc.COLUNA].isna().all():
        return None
    apoio_da_carga, _ = carregar_leituras(tuple(vizinhas["CD_ESTACAO"]), tuple(vizinhas["Estação"]), *carga, uf,
                                          "Consultando a chuva das estações vizinhas")
    apoio = coleta.no_trecho(apoio_da_carga, desde, fim)
    ana_do_estado, ana_vizinhas = (coleta.no_trecho(dados, desde, fim) for dados in carregar_chuva_ana(*carga, uf))
    das_redes = juntas(coleta.no_trecho(carregar_chuva_cemaden(*carga, uf), desde, fim), ana_do_estado)
    apoio_da_chuva = juntas(apoio, ana_vizinhas)
    ate = leituras.loc[leituras[chuva_calc.COLUNA].notna(), "dt_local"].max()
    comeco, _ = chuva_calc.janela(ate, rotulo)
    pela_regra = (chuva_calc.invalidas([pd.concat([leituras, apoio_da_chuva], ignore_index=True), das_redes], comeco,
                                       ate, coordenadas_dos_mapas(uf))
                  if chuva_calc.validada(rotulo) else {})
    automaticas = chuva_calc.sem_as_devolvidas(pela_regra, devolvidas_da_chuva())
    fora = retiradas_da_variavel("Chuva") | set(automaticas)
    do_inmet, do_apoio, valores_das_redes = (retiradas.retirar(chuva_calc.acumulado(dados, ate, rotulo), fora)
                                             for dados in (leituras, apoio_da_chuva, das_redes))
    # As leituras inteiras do INMET ficam para as outras camadas (as variáveis e o risco), na mesma
    # janela: a ANA só tem a chuva
    return {"do_inmet": do_inmet, "apoio": do_apoio, "redes": valores_das_redes, "comeco": comeco, "ate": ate,
            "horas": chuva_calc.horas_da_janela(ate, rotulo), "fora": fora, "automaticas": automaticas,
            "pela_regra": pela_regra, "leituras": leituras,
            "leituras_apoio": apoio, "estacoes": estacoes, "vizinhas": vizinhas}


# Os serviços de fora (app/servicos.py). Uma falha do servidor não fica no cache: as funções com
# cache deixam o erro passar, e quem as chama o trata, para a próxima execução tentar de novo
@st.cache_data(ttl=86400, show_spinner=False, max_entries=10)
def _nomes_dos_tipos(chave: str) -> dict[str, str]:
    servico = servicos.por_chave(chave)
    return arcgis.dominio(servico.url, servico.campo_do_tipo)


def nomes_dos_tipos(chave: str) -> dict[str, str]:
    try:
        return _nomes_dos_tipos(chave)
    except arcgis.ErroArcgis:
        return {}


# Dez minutos, como o CEMADEN: um relato novo aparece no mapa em até dez minutos
@st.cache_data(ttl=600, show_spinner=False, max_entries=10)
def _pontos_do_servico(chave: str) -> pd.DataFrame:
    servico = servicos.por_chave(chave)
    pontos = arcgis.pontos(servico.url, servico.campos, servico.proibidos, id_do_ponto=servico.id_do_ponto)
    return servicos.pontos_do_servico(servico, pontos, nomes_dos_tipos(chave), config.recorte_de(config.UF).fuso)


def pontos_do_servico(chave: str) -> tuple[pd.DataFrame, str | None]:
    try:
        return _pontos_do_servico(chave), None
    except arcgis.ErroArcgis as erro:
        return pd.DataFrame(columns=servicos.COLUNAS_DOS_PONTOS), str(erro)


@st.cache_data(ttl=3600, show_spinner=False, max_entries=20)
def _foto_do_ponto(chave: str, objectid: int) -> bytes | None:
    return servicos.foto_sem_metadados(arcgis.primeira_foto(servicos.por_chave(chave).url, objectid))


def foto_do_ponto(chave: str, objectid: int) -> bytes | None:
    # Só a do ponto aberto, e só no clique
    try:
        return _foto_do_ponto(chave, objectid)
    except arcgis.ErroArcgis:
        return None


@st.cache_data(ttl=600, show_spinner=False, max_entries=30)
def condicoes_no_ponto(lon: float, lat: float, quando: str, fora: tuple[str, ...] = (),
                       fora_por_grandeza: tuple[tuple[str, tuple[str, ...]], ...] = ()) -> dict:
    # O tempo na hora da observação, para a ficha (servicos.ficha): as medidas interpoladas no ponto,
    # a leitura do INMET que cobre aquele horário na estação mais próxima (do estado ou vizinha), o
    # pluviômetro do CEMADEN mais próximo que tenha leitura, a até 50 km, e os flashes em volta nas horas
    # antes. `fora` são as estações retiradas dos mapas de chuva (as que estão em falha): a estação e o
    # pluviômetro mais próximos as pulam e vão aos seguintes. No interpolado, cada medida pula as da
    # lista da grandeza dela (`fora_por_grandeza`), como as camadas do mapa. Dez minutos de cache: num
    # relato de agora, a leitura da hora ainda pode chegar
    uf = config.UF
    fuso = config.recorte_de(uf).fuso
    hora = servicos.hora_da_leitura(quando, fuso)
    inicio, fim = _em_utc(hora - pd.Timedelta(hours=25)), _em_utc(hora)
    saida: dict = {}
    todas = pd.concat([carregar_estacoes(uf), estacoes_vizinhas(uf, avisar=False)],
                      ignore_index=True).drop_duplicates("CD_ESTACAO")
    estacoes = retiradas.retirar(todas, set(fora))
    for estacao, km in servicos.mais_perto(estacoes, lon, lat):
        leituras, _ = coleta.varias((estacao["CD_ESTACAO"],), (estacao["Estação"],), inicio, fim, fuso=fuso)
        linha = servicos.leitura_da_hora(leituras, hora)
        if linha is not None:
            rajada = linha.get("VEN_RAJ")
            saida["inmet"] = {"nome": estacao["Estação"], "codigo": estacao["CD_ESTACAO"], "km": km,
                              "leitura": linha["dt_local"], "temperatura": linha.get("TEM_INS"),
                              "umidade": linha.get("UMD_INS"),
                              "rajada": None if pd.isna(rajada) else float(rajada) * CONVERSOES["VEN_RAJ"],
                              "chuva_hora": servicos.chuva_ate(leituras, linha["dt_local"], 1),
                              "chuva_24h": servicos.chuva_ate(leituras, linha["dt_local"], 24)}
    todos_os_pluviometros = estacoes_do_cemaden(uf)
    cadastro_cemaden = todos_os_pluviometros[~todos_os_pluviometros["Estação"].isin(fora)]
    if not cadastro_cemaden.empty:
        saida["cemaden"] = None   # a ficha diz que não há pluviômetro com leitura perto
    for pluviometro, km in servicos.pluviometros_candidatos(cadastro_cemaden, lon, lat):
        try:
            coletados = fonte.chuva_cemaden(cadastro_cemaden.loc[[pluviometro.name]], inicio, fim, fuso)
        except fonte.ErroFonte:
            break
        do_cemaden = coleta.juntar_pluviometros(coletados, inicio, fim, fuso)
        if not do_cemaden.empty and do_cemaden[chuva_calc.COLUNA].notna().any():
            saida["cemaden"] = {"nome": pluviometro["Estação"], "km": km,
                                "chuva_hora": servicos.chuva_ate(do_cemaden, hora, 1),
                                "chuva_24h": servicos.chuva_ate(do_cemaden, hora, 24)}
            break
    # As medidas interpoladas no ponto, pelas mesmas estações e pela mesma conta da superfície do mapa
    saida["no_local"] = interpolado_no_ponto(lon, lat, hora, inicio, fim, todas, todos_os_pluviometros,
                                             dict(fora_por_grandeza))
    if fonte.tem_raios():
        try:
            por_celula, _ = carregar_raios_do_periodo(_em_utc(hora - pd.Timedelta(hours=servicos.HORAS_DOS_RAIOS)), fim)
            saida["raios"] = servicos.flashes_em_volta(raios.densidade(por_celula), lon, lat)
        except fonte.ErroFonte:
            pass
    return saida


# A grandeza da lista de estações retiradas de cada medida da ficha
GRANDEZA_DA_MEDIDA = {"temperatura": "Temperatura", "umidade": "Umidade", "rajada": "Vento", "chuva_hora": "Chuva",
                      "chuva_24h": "Chuva"}


def interpolado_no_ponto(lon: float, lat: float, hora: pd.Timestamp, inicio: datetime, fim: datetime,
                         estacoes: pd.DataFrame, cadastro_cemaden: pd.DataFrame, fora: dict[str, tuple]) -> dict:
    # As estações do estado e as vizinhas (`estacoes`), os pluviômetros do CEMADEN e as telemétricas da
    # ANA (as do estado e as dos vizinhos, só com a chuva), com a temperatura, a umidade e a rajada da
    # leitura mais recente até a `hora` que já chegou da maioria das estações
    # (servicos.hora_das_medidas) e a chuva na hora e nas 24 h até a `hora`, interpoladas no ponto
    # (servicos.no_local). Cada medida sai sem as estações da lista da grandeza dela em `fora`
    uf = config.UF
    fuso = config.recorte_de(uf).fuso
    leituras, _ = coleta.varias(tuple(estacoes["CD_ESTACAO"]), tuple(estacoes["Estação"]), inicio, fim, fuso=fuso)
    das_redes = juntas(carregar_chuva_cemaden(inicio, fim, uf), *carregar_chuva_ana(inicio, fim, uf))
    tabela = pd.DataFrame({"chuva_hora": pd.concat([chuva_calc.acumulado(dados, hora, "1 h")
                                                    for dados in (leituras, das_redes)]),
                           "chuva_24h": pd.concat([chuva_calc.acumulado(dados, hora, "24 h")
                                                   for dados in (leituras, das_redes)])})
    leitura = servicos.hora_das_medidas(leituras, hora)
    if leitura is not None:
        na_hora = leituras[leituras["dt_local"] == leitura].groupby("Estação").first()
        for coluna, original, fator in (("temperatura", "TEM_INS", 1), ("umidade", "UMD_INS", 1),
                                        ("rajada", "VEN_RAJ", CONVERSOES["VEN_RAJ"])):
            if original in na_hora:
                tabela = tabela.join((na_hora[original] * fator).rename(coluna), how="outer")
    for coluna in tabela.columns:
        tabela.loc[tabela.index.isin(fora.get(GRANDEZA_DA_MEDIDA[coluna], ())), coluna] = np.nan
    cadastro = (pd.concat([estacoes, cadastro_cemaden, estacoes_da_ana(uf)], ignore_index=True)
                .drop_duplicates("Estação"))
    pontos = (cadastro.set_index("Estação")[["VL_LONGITUDE", "VL_LATITUDE"]].astype(float)
              .rename(columns={"VL_LONGITUDE": "Longitude", "VL_LATITUDE": "Latitude"}).join(tabela, how="inner"))
    oeste, leste, sul, norte = config.recorte_de(uf).limites
    return {**servicos.no_local(pontos, lon, lat, ((oeste + leste) / 2, (sul + norte) / 2)), "leitura": leitura}


def ficha_do_ponto(servico: servicos.Servico, ponto: pd.Series, automaticas: tuple[str, ...] = ()) -> None:
    # `automaticas`: as que a regra da chuva tirou da janela do mapa, que a chuva da ficha também pula
    with st.spinner("Buscando o tempo na hora da observação e a foto..."):
        fora = tuple((grandeza, tuple(sorted(retiradas_da_variavel(grandeza)
                                             | (set(automaticas) if grandeza == "Chuva" else set()))))
                     for grandeza in sorted(set(GRANDEZA_DA_MEDIDA.values())))
        condicoes = (condicoes_no_ponto(float(ponto["longitude"]), float(ponto["latitude"]), ponto["quando"],
                                        dict(fora)["Chuva"], fora)
                     if ponto["quando"] else {})
        foto = foto_do_ponto(servico.chave, int(ponto["objectid"]))
    # A foto em cima da ficha (pedido de 30/11/2026)
    if foto:
        st.image(foto, caption=f"Foto anexada ao registro ({servico.credito})", width="stretch")
    st.html(servicos.ficha(servico, ponto, ponto["titulo"], condicoes))
    if st.button("Fechar a ficha", icon=":material/close:", key="fechar_ficha"):
        st.session_state.pop("ponto_aberto", None)
        st.rerun(scope="fragment")


def grafico_da_ficha(longo: pd.DataFrame, rotulo_y: str, casas: int, zero_na_base: bool) -> alt.Chart:
    # Uma linha só, sem legenda, para a coluna estreita da ficha; arrastar e Shift+roda, como nos outros
    navegar = alt.selection_interval(bind="scales", zoom="wheel![event.shiftKey]")
    eixo = dict(grid=True, gridOpacity=0.25, labelFontSize=12)
    return (grafico(longo).mark_line(strokeWidth=2, color="#" + "".join(f"{cor:02x}" for cor in camadas.COR_DOS_RIOS))
            .encode(x=alt.X("dt_local:T", title=None, axis=alt.Axis(**eixo, format="%d/%m", labelAngle=0, tickCount=4)),
                    y=alt.Y("valor:Q", title=rotulo_y, scale=alt.Scale(zero=zero_na_base), axis=alt.Axis(**eixo)),
                    tooltip=[alt.Tooltip("dt_local:T", title="Quando", format="%d/%m %H:%M"),
                             alt.Tooltip("valor:Q", title=rotulo_y, format=f".{casas}f")])
            .add_params(navegar).properties(height=ALTURA_DO_GRAFICO_DA_FICHA))


def ficha_do_rio(linha: pd.Series, ate: pd.Timestamp, periodo: timedelta) -> None:
    # A situação da estação, como no balão, e a cota e a vazão hora a hora no `periodo` até `ate`
    st.html(rios.ficha(linha))
    with st.spinner("Buscando as leituras da estação..."):
        leituras = carregar_um_rio(str(linha["CD_ESTACAO"]), _em_utc(ate - periodo), _em_utc(ate))
    for medida, casas, zero_na_base in ((rios.COTA, 0, False), (rios.VAZAO, 1, True)):
        longo = rios.serie(leituras, [linha["Estação"]], medida, variaveis.HORA)
        if longo.empty:
            st.caption(f"Sem {rios.SERIES[medida].split(' (')[0].lower()} nesses dias.")
            continue
        st.altair_chart(grafico_da_ficha(longo, rios.SERIES[medida], casas, zero_na_base), width="stretch")
    st.caption(f"Hora a hora, a média das leituras de cada hora, nos {periodo.days} dias até {ate:%d/%m %H:%M}. "
               "Arraste para deslocar e use **Shift + roda do mouse** para aproximar. Dados: ANA.")
    if st.button("Fechar a ficha", icon=":material/close:", key="fechar_ficha"):
        st.session_state.pop("ponto_aberto", None)
        st.rerun(scope="fragment")


def quadro_do_imovel_nas_camadas(imovel: car.Imovel, chuva: dict | None, legenda: str, quando: str, uf: str) -> None:
    # Embaixo do mapa, como nas outras páginas: a chuva da janela no imóvel, a média e a faixa das
    # células que ele toca, com o IDW das mesmas estações da superfície
    if chuva is None:
        st.info(f"**{imovel.titulo}**: sem chuva do INMET na janela, não há o que somar no imóvel.")
        return
    valores = pd.concat([chuva["do_inmet"], chuva["redes"]]).dropna()
    if len(valores) < config.MIN_ESTACOES_INTERPOLACAO:
        return
    celulas = celulas_do_ponto(valores, chuva["apoio"], "Chuva acumulada", quando, uf, nome=legenda)

    def quadro(escolhido: car.Imovel) -> None:
        dele = celulas_dele(celulas, escolhido, uf)
        if dele is not None:
            cabecalho_do_imovel(escolhido, dele, f"**{legenda} {escolhido.onde}, {quando}:** "
                                                 f"{car.resumo(dele['valor'], 1, 'mm')}",
                                uf, conta="Cada célula leva o IDW das estações, o mesmo que pinta o mapa.")

    paineis_dos_imoveis(imovel, celulas, uf, legenda, na_tabela(1, "mm"), quadro, "imovel_do_quadro_camadas",
                        com_grafico=False)


# No mapa de camadas, a seta ao passar o mouse e a mão só com o botão apertado, arrastando (pedido de
# 30/11/2026). O deck.gl põe o cursor no estilo do próprio canvas (a mão em todo o mapa, e o dedo em
# cima do que responde ao mouse); o !important passa por cima
CURSOR_DO_MAPA_DE_CAMADAS = """<style>
[class*="st-key-mapa_de_camadas"] canvas { cursor: default !important; }
[class*="st-key-mapa_de_camadas"] canvas:active { cursor: grabbing !important; }
</style>"""
# A tela cheia do Mapa de camadas (pedido de 14/12/2026), como a dos Raios (veja ESTILO_DA_TELA_CHEIA):
# com o mapa em tela cheia, a linha do tempo vai para o alto e as legendas, para o canto de baixo à
# esquerda. O sinal é o botão de sair da tela cheia dentro do próprio mapa: a de um gráfico ou de uma
# foto da ficha, ao lado, não traz nada junto. O expansor das legendas perde a borda, que a caixa já faz
# o papel, e rola só o corpo dele, se não couber: o título, que o recolhe, fica sempre à vista. A ficha
# do ponto clicado vai junto (pedido de 15/12/2026), numa caixa igual à direita, embaixo da linha do
# tempo, e as legendas deixam o lado dela livre
CAMADAS_NA_TELA_CHEIA = "body:has([class*='st-key-mapa_de_camadas'] button[aria-label='Close fullscreen'])"
LARGURA_DA_FICHA_NA_TELA_CHEIA = 360
ESTILO_DA_TELA_CHEIA_DAS_CAMADAS = f"""<style>
{CAMADAS_NA_TELA_CHEIA} .st-key-linha_do_tempo_camadas {{{LINHA_NA_TELA_CHEIA}}}
{CAMADAS_NA_TELA_CHEIA} .st-key-legendas_das_camadas {{
    position: fixed; left: 16px; bottom: 40px; width: auto !important; max-width: 70vw; {CAIXA_NA_TELA_CHEIA};
    padding: 0}}
{CAMADAS_NA_TELA_CHEIA} .st-key-ficha_das_camadas {{
    position: fixed; top: 108px; right: 72px; width: {LARGURA_DA_FICHA_NA_TELA_CHEIA}px !important;
    {CAIXA_NA_TELA_CHEIA}; padding: 0}}
{CAMADAS_NA_TELA_CHEIA}:has(.st-key-ficha_das_camadas) .st-key-legendas_das_camadas {{
    max-width: min(70vw, calc(100vw - {LARGURA_DA_FICHA_NA_TELA_CHEIA + 120}px))}}
{CAMADAS_NA_TELA_CHEIA} :is(.st-key-legendas_das_camadas, .st-key-ficha_das_camadas) details {{border: none}}
{CAMADAS_NA_TELA_CHEIA} .st-key-legendas_das_camadas [data-testid='stExpanderDetails'] {{
    max-height: 40vh; overflow-y: auto; padding: 4px 12px 10px}}
{CAMADAS_NA_TELA_CHEIA} .st-key-ficha_das_camadas [data-testid='stExpanderDetails'] {{
    max-height: calc(100vh - 200px); overflow-y: auto; padding: 4px 12px 10px}}
</style>"""


@dataclass
class QuadroDasCamadas:
    # O que um quadro do Mapa de camadas desenhou (montar_quadro, em corpo_das_camadas): as camadas do
    # deck.gl, de baixo para cima, a chuva da janela, as frases e as legendas embaixo do mapa, e os
    # pontos que abrem a ficha ao lado
    pecas: list
    chuva: dict | None
    automaticas: dict
    pela_regra: dict
    quando: str
    resumo: list[str]
    notas: list[str]
    avisos: list[str]
    legendas: dict[str, str]
    pontos_dos_servicos: dict[str, pd.DataFrame]
    rios_no_mapa: dict
    # Os números do quadro, nos cartões do painel à direita: (rótulo, valor em HTML, complemento)
    numeros: list[tuple[str, str, str]] = field(default_factory=list)


# Na Session State, o quadro seguinte do play do Mapa de camadas, montado de antemão, com a chave dele
QUADRO_SEGUINTE_DAS_CAMADAS = "quadro_seguinte_camadas"


def cartao_das_camadas(tempo_real: bool, agora: pd.Timestamp, escolha: str, quando: str) -> str:
    estado = ("Ao vivo · atualiza sozinho a cada minuto" if tempo_real
              else f"Quadro da linha do tempo · até {agora:%d/%m/%Y %H:%M}")
    return cartao_do_painel(f"CICOE · {config.NOME_UF}", "Mapa de camadas", estado, tempo_real,
                            f"Janela de {escolha}: {quando}")


def ficha_das_camadas(aberto: tuple | None, feito: QuadroDasCamadas, duracao: timedelta) -> bool:
    # A ficha do ponto clicado (um relato ou uma estação de rio), se ele está no quadro: some com a
    # camada desligada ou fora da janela. Diz se desenhou. Num expansor, como as legendas, para recolher
    # e liberar o mapa; na tela cheia, ele vira uma caixa à direita (pedido de 15/12/2026). A chave muda
    # com o ponto: a ficha de outro ponto abre aberta e do começo, mesmo com a anterior recolhida
    if not aberto:
        return False
    do_rio = aberto[0] == "rios"
    if do_rio:
        tabela = feito.rios_no_mapa.get("tabela")
        escolhido = tabela[tabela["Estação"] == aberto[1]] if tabela is not None else None
    else:
        pontos = feito.pontos_dos_servicos.get(aberto[0])
        escolhido = pontos[pontos["objectid"] == aberto[1]] if pontos is not None else None
    if escolhido is None or escolhido.empty:
        return False
    linha = escolhido.iloc[0]
    with st.container(key="ficha_das_camadas"):
        with st.expander(f"Ficha: {linha['Estação'] if do_rio else linha['titulo']}", expanded=True,
                         icon=":material/description:", key=f"expansor_da_ficha_{aberto[0]}_{aberto[1]}"):
            if do_rio:
                ficha_do_rio(linha, feito.rios_no_mapa["ate"], max(timedelta(days=DIAS_DA_FICHA_DO_RIO), duracao))
            else:
                ficha_do_ponto(servicos.por_chave(aberto[0]), linha, tuple(sorted(feito.automaticas)))
    return True


def corpo_das_camadas(com_raios: bool, catalogo: tuple[camadas.Camada, ...], imovel: car.Imovel | None,
                      passo: str, tocando: bool, ritmo: str) -> None:
    # Um fragmento feito na hora, em pagina_camadas: os filtros, a linha do tempo, as camadas, o mapa e
    # as legendas se refazem sozinhos a cada minuto, pelos raios recentes, ou a cada passo do play;
    # mexer neles refaz só este trecho. Cada camada só é carregada se estiver ligada
    # (camadas.montar). Pedidos de 26/11/2026: ao lado do mapa, só a ficha da ocorrência clicada;
    # embaixo, as legendas lado a lado. De 30/11/2026: os filtros numa linha só acima do mapa e, no
    # lugar do quadro de camadas, o botão "Camadas" com a lista (a alternativa C do protótipo). De
    # 16/12/2026, como o painel de clima da Aprosoja/MS: à esquerda, os filtros, a linha do tempo e o
    # mapa; à direita, o painel das informações, de cima para baixo: o cartão do quadro com os números,
    # a ficha, as legendas e o resto, e as gavetas das retiradas. Elas saem depois da chuva da janela
    # escolhida, com as que a regra da chuva tirar, mas o lugar delas é reservado aqui; no painel, elas
    # não flutuam como nas outras páginas (cobririam o cartão)
    uf = config.UF
    recorte = config.recorte_de(uf)
    st.html(CURSOR_DO_MAPA_DE_CAMADAS + ESTILO_DA_TELA_CHEIA_DAS_CAMADAS)
    lado, painel = mapa_e_painel("das_camadas")
    lugar_do_alto, lugar_da_ficha, lugar_do_resto = painel.container(), painel.container(), painel.container()
    lugar_da_gaveta = painel.container(key="retiradas_no_painel")
    filtros = filtros_do_mapa(lado, "das_camadas")
    inicio_tela = fim_tela = janela_tela = raios_tela = camadas_tela = filtros
    # As datas início e fim, os extremos da linha do tempo (pedido de 15/12/2026, para tocar em looping
    # só os dias de um evento). Vazias, são os 30 dias até agora, que anda sozinho a cada minuto; elas
    # mostram as datas desses extremos em cinza (mascara_das_datas)
    agora_da_tela = pd.Timestamp.now(tz=recorte.fuso)
    hoje = agora_da_tela.date()
    inicio_escolhido = inicio_tela.date_input(
        "Data início", value=None, max_value=hoje, format="DD/MM/YYYY", key="inicio_camadas", width=140,
        help="O começo da linha do tempo, à meia-noite. Vazia, ela começa 30 dias antes do fim. A linha do tempo vai "
             "até 30 dias.")
    fim_escolhido = fim_tela.date_input(
        "Data fim", value=None, max_value=hoje, format="DD/MM/YYYY", key="fim_camadas", width=140,
        help="O fim da linha do tempo, com o dia inteiro. Vazia ou hoje, ela vai até agora, e o mapa se atualiza "
             "sozinho a cada minuto.")
    linha = camadas.linha_do_tempo_escolhida(inicio_escolhido, fim_escolhido, agora_da_tela)
    # A data fim que vale sem ela é o último dia inteiro da linha do tempo: hoje, no tempo real
    ultimo_dia = hoje if linha.tempo_real else (linha.fim - timedelta(minutes=1)).date()
    lado.html(mascara_das_datas(None if inicio_escolhido else linha.inicio, None if fim_escolhido else ultimo_dia))
    escolha = janela_tela.selectbox(
        "Janela de tempo", list(JANELAS_DAS_CAMADAS), index=list(JANELAS_DAS_CAMADAS).index("24 h"),
        key="janela_camadas", width=140,
        help="A chuva" + (" e a densidade de raios contam" if com_raios else " conta")
             + " para trás a partir da última hora com leitura do INMET; os relatos do CICOE, a partir de agora, "
               "pela data e horário da observação. Num quadro de antes na linha do tempo, tudo conta a partir do "
               "fim dele. Os 30 dias são as últimas 720 h, e não o mês do calendário, como o Mensal da página "
               "Chuva. Na linha do tempo, cada quadro mostra a janela inteira terminando nele.")
    rotulo = JANELAS_DAS_CAMADAS[escolha]
    fim_da_tela, tempo_real_da_tela = linha.fim, linha.tempo_real
    janela_raios = None
    if com_raios:
        janela_raios = raios_tela.segmented_control(
            "Raios", raios.JANELAS_DO_AGORA, default=raios.JANELAS_DO_AGORA[-1],
            format_func=lambda minutos: f"{minutos} min", key="raios_camadas", width="content",
            help="Os flashes dos últimos minutos até o fim do quadro da linha do tempo (no último, sem a data fim, "
                 "até agora), com a cor pela idade.") or raios.JANELAS_DO_AGORA[-1]
    # O botão diz quantas estão ligadas antes de a lista ser desenhada: a conta vem do estado das
    # chaves (o clique já está nele quando o trecho se refaz) ou, na primeira vez, do catálogo
    ligadas = {camada.chave for camada in catalogo
               if not camada.sempre and st.session_state.get(f"camada_{camada.chave}", camada.ligada)}
    with camadas_tela.popover(f"Camadas · {len(ligadas)} ligada{'' if len(ligadas) == 1 else 's'}",
                              icon=":material/layers:", width="content",
                              help="Liga e desliga as camadas do mapa; os limites do estado e dos municípios ficam "
                                   "sempre. Os relatos, os raios, as estações e os rios ficam por cima das "
                                   "variáveis; entre as variáveis, a de cima na lista fica por cima no mapa."):
        # O mapa de fundo veio da linha dos filtros para cá (16/12/2026), para eles caberem numa linha só
        st.caption("**Fundo**")
        st.toggle(":material/public: Mapa de fundo", value=True, key="fundo_interativo",
                  help="Países, cidades, estradas e rios, da internet. Desligado, ficam só os limites do estado e dos "
                       "municípios.")
        for grupo, do_grupo in camadas.por_grupo(catalogo):
            st.caption(f"**{grupo}**")
            for camada in do_grupo:
                st.toggle(f":material/{camada.icone}: {camada.nome}", value=camada.ligada, key=f"camada_{camada.chave}")
    if linha.aviso:
        lado.warning(linha.aviso, icon=":material/date_range:")
    # A linha do tempo: o último quadro é o do fim da data fim, ou o agora, que anda a cada minuto (sem
    # os segundos, para a linha não mudar a cada passo do play, nem o começo dela, sem a data início);
    # os de antes são horas cheias, e neles tudo conta até o fim do quadro
    fim_da_linha, inicio_da_linha = fim_da_tela.floor("min"), linha.inicio.floor("min")
    quadros = camadas.quadros_da_linha_do_tempo(fim_da_linha, PLAY_DAS_CAMADAS.passos[passo] // 60, inicio_da_linha)
    duracao = timedelta(hours=chuva_calc.horas_da_janela(fim_da_linha, rotulo))
    with lado.container(key="linha_do_tempo_camadas"):
        quadro = linha_do_tempo_com_play(quadros, passo, tocando, ritmo, PLAY_DAS_CAMADAS,
                                         rotulo=lambda fim: f"{fim - duracao:%d/%m %H:%M} a {fim:%d/%m %H:%M}")
    agora, tempo_real = (fim_da_tela, tempo_real_da_tela) if quadro == quadros[-1] else (quadro, False)
    caixa_do_mapa = lado.container(key="caixa_do_mapa_das_camadas")
    pilha = camadas.empilhadas(ligadas, catalogo)
    produto, legenda_da_chuva = variaveis.por_nome("Chuva acumulada"), chuva_calc.legenda(escolha)

    def montar_quadro(agora: pd.Timestamp, tempo_real: bool) -> QuadroDasCamadas:
        # As camadas do quadro que termina em `agora` (no tempo real, o de agora mesmo), com as frases
        # e as legendas delas. Sem tela: o quadro da tela e, tocando, o seguinte (veja o fim deste
        # trecho) saem daqui do mesmo jeito
        hora = agora.floor("h")
        # Com o imóvel do CAR, a chuva vem mesmo com as camadas dela desligadas: o resumo do imóvel a usa
        chuva = (chuva_das_camadas(rotulo, hora, carga_das_camadas(inicio_da_linha, fim_da_linha, rotulo))
                 if ligadas & DAS_LEITURAS or imovel is not None else None)
        automaticas = chuva["automaticas"] if chuva is not None else {}
        pela_regra = chuva["pela_regra"] if chuva is not None else {}
        ate = chuva["ate"] if chuva is not None else hora
        comeco, _ = chuva_calc.janela(ate, rotulo)
        quando = f"{comeco:%d/%m %H:%M} a {ate:%d/%m %H:%M}"
        # O que cada camada desenhou (sob o mapa, de cima para baixo), as frases que vêm depois (o crédito
        # do CEMADEN, as estações retiradas), os avisos e a legenda de cada camada
        resumo, notas, avisos, legendas = [], [], [], {}
        # Os números dos cartões do painel, por camada (veja o fim deste trecho)
        numeros: dict[str, tuple[str, str, str]] = {}
        if ligadas & DAS_LEITURAS and chuva is None:
            avisos.append(f"Nenhuma estação do INMET mandou leitura na janela de {escolha}: o mapa sai sem as camadas "
                          "das estações.")
        if not tempo_real and janela_raios is not None and ligadas & {"densidade_raios", "raios_recentes"}:
            # Antes do começo da contagem dos raios no banco, as camadas deles saem vazias. A contagem dá a
            # primeira hora pelo fim dela
            try:
                primeira, _ = carregar_alcance_dos_raios()
            except fonte.ErroFonte:
                primeira = None
            if primeira is not None and comeco < primeira - timedelta(hours=1):
                comeco_dos_raios = primeira.tz_convert(recorte.fuso) - timedelta(hours=1)
                avisos.append(f"Os raios no banco começam em {comeco_dos_raios:%d/%m/%Y %H:%M}: antes disso, a densidade "
                              "e os raios ficam vazios.")

        def da_chuva(opacidade: float) -> list[pdk.Layer]:
            valores = pd.concat([chuva["do_inmet"], chuva["redes"]]).dropna()
            if len(valores) < config.MIN_ESTACOES_INTERPOLACAO:
                avisos.append(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram a chuva em {quando}.")
                return []
            niveis = niveis_da_escala(produto, chuva["horas"])
            if niveis is not None and len(niveis) <= mapas.MAX_CLASSES:
                legendas["chuva"] = camadas.legenda(camadas.itens_da_escala(niveis, produto.paleta, produto.unidade)[::-1],
                                                    f"{legenda_da_chuva} ({produto.unidade})")
            resumo.append(f"chuva de {quando} ({escolha}), de {estacoes_no_mapa(valores)}")
            notas.append(nota_das_retiradas(chuva["fora"], automaticas, pela_regra) + credito_das_redes(valores))
            imagem = camada_superficie(valores, produto.nome, quando, uf, niveis, chuva["apoio"])
            return [camadas.imagem(imagem, superficie.limites(recorte), id="chuva", opacidade=opacidade)]

        def das_estacoes(opacidade: float) -> list[pdk.Layer]:
            # As do INMET, os pluviômetros do CEMADEN em laranja e as telemétricas da ANA em roxo, como na
            # página Chuva
            do_inmet, das_redes = chuva["do_inmet"], chuva["redes"]
            pontos = interativo.pontos_de_valores(_com_coordenadas(do_inmet, produto.nome, uf), produto.nome,
                                                  legenda_da_chuva, produto.unidade, produto.decimais)
            pontos_cemaden, pontos_ana = (
                nos_pontos(_com_coordenadas(da_rede(das_redes, rede), produto.nome, uf), produto.nome, legenda_da_chuva,
                           produto.unidade, produto.decimais)
                for nos_pontos, rede in ((interativo.pontos_do_cemaden, "CEMADEN"), (interativo.pontos_da_ana, "ANA")))
            pontos, pontos_cemaden, pontos_ana = com_o_maior_do_grupo((pontos, do_inmet), (pontos_cemaden, das_redes),
                                                                      (pontos_ana, das_redes))
            # O número só onde choveu: com os raios por cima, os zeros encheriam o mapa (como no protótipo)
            escritas = pd.concat([pontos, pontos_cemaden, pontos_ana], ignore_index=True)
            choveu = escritas["Estação"].map(pd.concat([do_inmet, das_redes])).fillna(0).to_numpy(dtype=float) > 0
            legendas["estacoes_chuva"] = camadas.legenda(LEGENDA_DAS_ESTACOES, "Estações")
            redes = [camadas.pluviometros(tabela, id=id, cor=cor, opacidade=opacidade)
                     for tabela, id, cor in ((pontos_cemaden, "cemaden", interativo.COR_DO_CEMADEN),
                                             (pontos_ana, "ana", interativo.COR_DA_ANA))
                     if not tabela.empty]
            return [camadas.estacoes(pontos, opacidade=opacidade), *redes,
                    *camadas.rotulos_dos_valores(escritas[choveu], opacidade=opacidade, id="rotulos_chuva")]

        def na_janela(dados: pd.DataFrame) -> pd.DataFrame:
            if dados.empty:
                return dados
            return dados[(dados["dt_local"] > chuva["comeco"]) & (dados["dt_local"] <= chuva["ate"])]

        calculadas: dict[str, tuple] = {}

        def da_janela(chave: str) -> tuple:
            # A variável na janela, por estação (as do estado e as vizinhas), sem as da lista das retiradas
            # dela. A superfície e as estações da variável usam a mesma conta, feita uma vez
            if chave not in calculadas:
                variavel = variaveis.por_nome(VARIAVEIS_DAS_CAMADAS[chave])
                fora = retiradas_da_variavel(variavel.grandeza)
                valores, apoio = (retiradas.retirar(variaveis.por_estacao(variavel, na_janela(dados)), fora).dropna()
                                  for dados in (chuva["leituras"], chuva["leituras_apoio"]))
                calculadas[chave] = (variavel, fora, valores, apoio)
            return calculadas[chave]

        def resumo_da_variavel(variavel: variaveis.Produto, fora: set[str], valores: pd.Series) -> str:
            # A regra do catálogo, sem o que fala da seta da rajada: aqui não há seta
            return (f"{variavel.nome.lower()} de {quando} ({variavel.regra.split(';')[0]}), de {estacoes_no_mapa(valores)}"
                    + (f", sem {', '.join(sorted(fora))}" if fora else ""))

        def da_variavel(chave: str, opacidade: float) -> list[pdk.Layer]:
            # A superfície da variável na janela, com as vizinhas na borda. As estações com o valor vêm na
            # camada delas, em Referência (pedido de 30/11/2026)
            variavel, fora, valores, apoio = da_janela(chave)
            if len(valores) < config.MIN_ESTACOES_INTERPOLACAO:
                avisos.append(f"Menos de {config.MIN_ESTACOES_INTERPOLACAO} estações mediram {variavel.nome.lower()} "
                              f"em {quando}.")
                return []
            niveis = niveis_da_escala(variavel, chuva["horas"])
            if niveis is not None:
                legendas[chave] = camadas.legenda(camadas.itens_da_faixa(niveis, variavel.paleta, variavel.unidade)[::-1],
                                                  f"{variavel.nome} ({variavel.unidade})")
            resumo.append(resumo_da_variavel(variavel, fora, valores))
            imagem = camada_superficie(valores, variavel.nome, quando, uf, niveis, apoio)
            return [camadas.imagem(imagem, superficie.limites(recorte), id=chave, opacidade=opacidade)]

        def das_estacoes_da_variavel(chave: str, opacidade: float) -> list[pdk.Layer]:
            # As estações do estado com o valor da variável na janela escrito ao lado (com a unidade, para
            # não se confundir com a chuva) e no balão
            variavel, fora, valores, _ = da_janela(chave)
            if valores.empty:
                avisos.append(f"Nenhuma estação mediu {variavel.nome.lower()} em {quando}.")
                return []
            if chave not in ligadas:   # sem a superfície, a frase da variável vem daqui
                resumo.append(resumo_da_variavel(variavel, fora, valores))
            if "estacoes_chuva" not in ligadas:
                legendas.setdefault("estacoes_chuva", camadas.legenda(LEGENDA_DAS_ESTACOES[:1], "Estações"))
            pontos = interativo.pontos_de_valores(_com_coordenadas(valores, variavel.nome, uf), variavel.nome,
                                                  f"{variavel.nome} ({escolha})", variavel.unidade, variavel.decimais)
            pontos["rotulo"] = pontos["rotulo"] + f" {variavel.unidade}"
            return [camadas.estacoes(pontos, id=f"estacoes_{chave}", opacidade=opacidade),
                    *camadas.rotulos_dos_valores(pontos, opacidade=opacidade, deslocamento=LADO_DO_VALOR[chave],
                                                 id=f"rotulos_{chave}")]

        def do_valor_no_ponto(_opacidade: float) -> list[pdk.Layer]:
            # O balão do valor interpolado no ponto do mouse, com uma linha para cada variável ligada (a
            # chuva primeiro), pela mesma conta e pelas mesmas estações da superfície dela
            tabelas = []
            if "chuva" in ligadas:
                valores = pd.concat([chuva["do_inmet"], chuva["redes"]]).dropna()
                if len(valores) >= config.MIN_ESTACOES_INTERPOLACAO:
                    tabelas.append(celulas_do_ponto(valores, chuva["apoio"], produto.nome, quando, uf,
                                                    nome=legenda_da_chuva))
            for chave in VARIAVEIS_DAS_CAMADAS:
                if chave in ligadas:
                    variavel, _, valores, apoio = da_janela(chave)
                    if len(valores) >= config.MIN_ESTACOES_INTERPOLACAO:
                        tabelas.append(celulas_do_ponto(valores, apoio, variavel.nome, quando, uf))
            tabelas = [tabela for tabela in tabelas if not tabela.empty]
            if not tabelas:
                return []
            return [camadas.grade_do_mouse(camadas.juntar_no_ponto(tabelas),
                                           camadas.quadrado(*grade_do_ponto(uf).meio_passo))]

        def do_risco(opacidade: float) -> list[pdk.Layer]:
            # A regra 30-30-30 hora a hora, como na página Risco de Fogo, com o pior nível da janela em cada
            # célula e em cada estação do estado. A avaliação tem cache (risco_avaliado)
            fora = retiradas_da_variavel("Risco de Fogo")
            leituras = retiradas.retirar(pd.concat([na_janela(chuva["leituras"]), na_janela(chuva["leituras_apoio"])],
                                                   ignore_index=True), fora)
            cadastro = retiradas.retirar(pd.concat([chuva["estacoes"], chuva["vizinhas"]], ignore_index=True), fora)
            _, avaliadas = risco_avaliado(leituras, cadastro, uf)
            if not avaliadas:
                avisos.append(f"Nenhuma hora de {quando} teve {config.MIN_ESTACOES_INTERPOLACAO} estações com a "
                              "temperatura, a umidade e a rajada: o mapa sai sem o risco de fogo.")
                return []
            do_estado = set(chuva["estacoes"]["Estação"])
            piores = (pd.concat([avaliada.estacoes for avaliada in avaliadas.values()], ignore_index=True)
                      .groupby(["Estação", "Latitude", "Longitude"], as_index=False)[risco_fogo.COLUNA_NIVEL_HORA].max())
            pontos = interativo.pontos_de_risco(piores[piores["Estação"].isin(do_estado)], risco_fogo.COLUNA_NIVEL_HORA,
                                                f"Pior nível ({escolha})")
            legendas["risco_de_fogo"] = camadas.legenda(list(zip(config.CORES_RISCO, config.ROTULOS_RISCO))[::-1],
                                                        "Risco de fogo (pior nível)")
            resumo.append(f"risco de fogo de {quando}: o pior nível das {inteiro_br(len(avaliadas))} horas avaliadas"
                          + (f", sem {', '.join(sorted(fora))}" if fora else ""))
            imagem = interativo.imagem_de_classes(risco.pior_nivel(avaliadas), malha_fina(uf).dentro)
            return [camadas.imagem(imagem, superficie.limites(recorte), id="risco_de_fogo", opacidade=opacidade),
                    camadas.estacoes(pontos, id="estacoes_risco", opacidade=opacidade)]

        def da_densidade(opacidade: float) -> list[pdk.Layer]:
            try:
                por_celula, _ = carregar_raios_do_periodo(_em_utc(comeco), _em_utc(ate))
            except fonte.ErroFonte as erro:
                avisos.append(f"Não foi possível ler a densidade de raios no banco ({erro}).")
                return []
            celulas = raios.celulas_do_mapa(por_celula)
            legendas["densidade_raios"] = camadas.legenda(
                list(zip(raios.CORES_DENSIDADE, raios.rotulos_das_classes()))[::-1],
                f"Densidade de raios ({raios.UNIDADE_DENSIDADE})")
            resumo.append(f"densidade de raios de {quando}, em {inteiro_br(len(celulas))} células de 0,1° com flash")
            return [camadas.quadradinhos(celulas, "densidade", opacidade)]

        def dos_raios_recentes(opacidade: float) -> list[pdk.Layer]:
            # Como o Agora da página Raios: um a um, e acima de raios.LIMITE_DE_PONTOS os mais velhos em
            # quadradinhos. Num quadro de antes na linha do tempo, ou no fim da data fim, os minutos contam
            # até o fim dele, e só eles vêm do banco, como num quadro do Agora
            try:
                if tempo_real:
                    minuto = datetime.now(config.FUSO_UTC)
                    flashes, ultimo, instante = carregar_raios_recentes(minuto.strftime("%Y%m%d%H%M"))
                else:
                    instante, ultimo = _em_utc(agora), None
                    flashes = carregar_raios_do_quadro(instante - timedelta(minutes=janela_raios), instante)
            except fonte.ErroFonte as erro:
                avisos.append(f"Não foi possível ler os raios no banco ({erro}).")
                return []
            if tempo_real and (ultimo is None or instante - ultimo > ATRASO_ACEITO_DOS_RAIOS):
                desde = (f"desde {ultimo.tz_convert(recorte.fuso):%d/%m %H:%M}" if ultimo is not None
                         else f"há mais de {raios.HORAS_DO_GRAFICO} h")
                avisos.append(f"O GLM não chega ao banco {desde}: os raios mostram o que chegou até lá.")
            legendas["raios_recentes"] = camadas.legenda(raios.rotulos_das_idades(),
                                                         f"Raios: {raios.LEGENDA_DO_TEMPO.lower()} desde o flash")
            pontos, resto = raios.um_a_um_e_o_resto(flashes, instante, janela_raios, recorte.fuso, ao_vivo=tempo_real)
            dos_minutos = (f"raios dos últimos {janela_raios} min" if tempo_real
                           else f"raios dos {janela_raios} min até {agora:%d/%m %H:%M}")
            numeros["raios_recentes"] = ("Raios", inteiro_br(len(pontos) + len(resto)),
                                         f"flashes nos {janela_raios} min até {agora:%H:%M}")
            resumo.append(f"{dos_minutos}: {inteiro_br(len(pontos) + len(resto))} flashes"
                          + (f", os {inteiro_br(len(resto))} mais velhos em quadradinhos" if not resto.empty else ""))
            pecas = camadas.flashes_por_tempo(pontos, opacidade, com_balao=not tocando)
            if not resto.empty:
                celulas = raios.celulas_da_janela(raios.em_celulas(resto, instante), instante, janela_raios, recorte.fuso,
                                                  ao_vivo=tempo_real)
                pecas = [camadas.quadradinhos(celulas, "raios_recentes_celulas", opacidade), *pecas]
            return pecas

        # A situação dos rios desenhada, para a ficha da estação clicada
        rios_no_mapa: dict = {}

        def dos_rios(opacidade: float, sem_usinas: bool = False) -> list[pdk.Layer]:
            # As fluviométricas da ANA na cor da tendência da cota nas 24 h até a última leitura de cada uma,
            # como o "Agora" da página Rios (pedido de 07/12/2026), com a variação escrita embaixo. No tempo
            # real, a mesma consulta da página, que fica no cache das duas; num quadro de antes, ou no fim
            # da data fim, a linha do tempo inteira vem de uma vez e cada quadro recorta a sua.
            # Sem as usinas, a mesma consulta e o mesmo desenho, só sem as estações delas
            chave, fora = ("rios_sem_usinas", " fora das usinas") if sem_usinas else ("rios", "")
            cadastro = fluviometricas()
            if sem_usinas:
                cadastro = cadastro[~cadastro["Estação"].map(rios.de_usina)].reset_index(drop=True)
            if tempo_real:
                ate_dos_rios = pd.Timestamp.now(tz=config.FUSO_UTC).floor("10min")
                leituras = carregar_rios(_em_utc(ate_dos_rios - AGORA_DOS_RIOS), _em_utc(ate_dos_rios))
            else:
                ate_dos_rios = agora
                leituras = rios.recortadas(carregar_rios(*carga_dos_rios(inicio_da_linha, fim_da_linha)), agora)
            ate_dos_rios = ate_dos_rios.tz_convert(recorte.fuso)
            tabela = rios.situacao(leituras, cadastro, ate_dos_rios)
            if tabela.empty:
                horas = AGORA_DOS_RIOS.total_seconds() / 3600
                avisos.append(f"Nenhuma fluviométrica da ANA{fora} mandou leitura nas {horas:.0f} h até "
                              f"{ate_dos_rios:%d/%m %H:%M}: o mapa sai sem os rios.")
                return []
            rios_no_mapa.update(tabela=tabela, ate=ate_dos_rios)
            legendas[chave] = legenda_dos_rios(rios.contagem(tabela), f"Rios{' sem as usinas' if sem_usinas else ''}: "
                                               "a cota em 24 h", sobre_o_mapa=False)
            resumo.append(f"rios: a cota de {inteiro_br(len(tabela))} fluviométricas da ANA{fora} nas 24 h até a "
                          f"última leitura antes de {ate_dos_rios:%d/%m %H:%M}")
            pontos = rios.pontos(tabela, "Variação")
            escritas = pontos[tabela["Variação (cm)"].notna().to_numpy()]
            escritas = escritas.assign(rotulo=escritas["rotulo"] + " cm")
            return [camadas.fluviometricas(pontos, opacidade),
                    *camadas.rotulos_dos_valores(escritas, opacidade=opacidade, deslocamento=LADO_DOS_RIOS,
                                                 id="rotulos_rios")]

        # Os pontos de cada serviço desenhado, para a ficha do que for clicado. A janela da barra lateral
        # vale também para eles, contada a partir de agora (ou do fim do quadro) pela data da
        # observação (pedido de 26/11/2026): um relato das 07:00 ficaria de fora da janela da chuva, que
        # termina na última hora do INMET
        pontos_dos_servicos: dict[str, pd.DataFrame] = {}
        inicio_dos_pontos, _ = chuva_calc.janela(agora, rotulo)
        desde_quando = (f"desde {inicio_dos_pontos:%d/%m %H:%M}" if tempo_real
                        else f"de {inicio_dos_pontos:%d/%m %H:%M} a {agora:%d/%m %H:%M}")

        def do_servico(servico: servicos.Servico, opacidade: float) -> list[pdk.Layer]:
            todos, erro = pontos_do_servico(servico.chave)
            if erro:
                avisos.append(f"{servico.nome}: {erro}. O mapa sai sem eles; a página tenta de novo no próximo minuto.")
                return []
            pontos = servicos.desde(todos, inicio_dos_pontos, None if tempo_real else agora)
            pontos_dos_servicos[servico.chave] = pontos
            numeros[servico.chave] = (servico.plural[:1].upper() + servico.plural[1:], inteiro_br(len(pontos)),
                                      f"na janela, de {inteiro_br(len(todos))} no serviço")
            legendas[servico.chave] = servicos.legenda_dos_tipos(servico, nomes_dos_tipos(servico.chave))
            resumo.append(f"{inteiro_br(len(pontos))} {servico.plural} observados {desde_quando} "
                          f"({inteiro_br(len(todos))} no serviço)")
            return [servicos.camada(servico, pontos, opacidade)] if not pontos.empty else []

        construtores = {"limites": lambda opacidade: camadas.limites(*limites_por_endereco(uf), opacidade=opacidade)}
        construtores |= {servico.chave: (lambda opacidade, servico=servico: do_servico(servico, opacidade))
                         for servico in servicos.SERVICOS}
        if chuva is not None:
            construtores |= {"chuva": da_chuva, "estacoes_chuva": das_estacoes, "risco_de_fogo": do_risco}
            construtores |= {chave: (lambda opacidade, chave=chave: da_variavel(chave, opacidade))
                             for chave in VARIAVEIS_DAS_CAMADAS}
            construtores |= {da_lista: (lambda opacidade, chave=chave: das_estacoes_da_variavel(chave, opacidade))
                             for da_lista, chave in ESTACOES_DAS_VARIAVEIS.items()}
            # A grade do valor no ponto só com o play parado: tocando, ninguém para o mouse num ponto, e
            # ela pesava um terço de cada quadro (0,9 MB, 11/12/2026)
            if not tocando:
                construtores["valor_no_ponto"] = do_valor_no_ponto
        if janela_raios is not None:
            construtores |= {"densidade_raios": da_densidade, "raios_recentes": dos_raios_recentes}
        if fonte.tem_ana():
            construtores["rios"] = dos_rios
            # Com as duas ligadas, a de todos os rios já traz as de fora das usinas: desenhá-las de novo
            # dobraria os pontos e os números. As duas desenham com os mesmos ids, e o clique abre a ficha
            if not any(camada.chave == "rios" for camada, _ in pilha):
                construtores["rios_sem_usinas"] = lambda opacidade: dos_rios(opacidade, sem_usinas=True)
        pecas = camadas.montar(pilha, construtores)
        # Os números da chuva, dos rios e das variáveis desenhadas, com o que as camadas já contaram: a
        # chuva sem as estações retiradas, como no mapa, e as variáveis só com as do estado
        if chuva is not None and ligadas & {"chuva", "estacoes_chuva"}:
            valores = pd.concat([chuva["do_inmet"], chuva["redes"]]).dropna()
            if not valores.empty:
                numeros["chuva"] = (f"Maior chuva ({escolha})",
                                    f"{numero_br(valores.max(), produto.decimais)} <small>{produto.unidade}</small>",
                                    str(valores.idxmax()))
                numeros["chuva_estacoes"] = ("Estações com chuva", inteiro_br(int((valores >= 1).sum())),
                                             f"de {inteiro_br(len(valores))}, com 1 mm ou mais")
        if rios_no_mapa:
            contagem = rios.contagem(rios_no_mapa["tabela"])
            numeros["rios"] = ("Rios subindo", inteiro_br(contagem[rios.SUBINDO]),
                               f"de {inteiro_br(len(rios_no_mapa['tabela']))} fluviométricas · "
                               f"{inteiro_br(contagem[rios.DESCENDO])} descendo")
        for chave, (variavel, _, valores, _) in calculadas.items():
            if not valores.empty:
                estacao = valores.idxmin() if chave == "umidade_minima" else valores.idxmax()
                numeros[chave] = (variavel.nome, f"{numero_br(valores[estacao], variavel.decimais)} "
                                                 f"<small>{variavel.unidade}</small>", str(estacao))
        ordem = [*(servico.chave for servico in servicos.SERVICOS), "raios_recentes", "chuva", "chuva_estacoes", "rios",
                 *VARIAVEIS_DAS_CAMADAS]
        return QuadroDasCamadas(pecas=pecas, chuva=chuva, automaticas=automaticas,
                                pela_regra=pela_regra, quando=quando, resumo=resumo, notas=notas, avisos=avisos,
                                legendas=legendas, pontos_dos_servicos=pontos_dos_servicos, rios_no_mapa=rios_no_mapa,
                                numeros=[numeros[chave] for chave in ordem if chave in numeros])

    def chave_do_quadro(agora: pd.Timestamp, tempo_real: bool) -> tuple:
        # Tudo o que montar_quadro lê: o quadro montado de antemão (veja o fim deste trecho) só vale se o
        # momento, as escolhas da página, as camadas, o imóvel e as estações retiradas ou devolvidas na
        # gaveta são os mesmos
        estado = st.session_state
        retiradas = tuple(sorted((grandeza, tuple(sorted(map(str, lista))))
                                 for grandeza, lista in estado.get("retiradas", {}).items()))
        return (agora, tempo_real, escolha, rotulo, inicio_da_linha, fim_da_linha, uf, tocando, janela_raios,
                tuple(pilha), frozenset(ligadas), imovel.chave if imovel is not None else None,
                frozenset(estado.get("devolvidas", set())), retiradas)

    pronto = st.session_state.pop(QUADRO_SEGUINTE_DAS_CAMADAS, None)
    feito = (pronto[1] if pronto is not None and pronto[0] == chave_do_quadro(agora, tempo_real)
             else montar_quadro(agora, tempo_real))
    chuva, automaticas, quando = feito.chuva, feito.automaticas, feito.quando
    with lugar_da_gaveta:
        gaveta_das_retiradas("camadas", GRANDEZAS_DAS_CAMADAS, carregar_estacoes(uf), estacoes_vizinhas(uf),
                             estacoes_do_cemaden(uf), feito.pela_regra, REGRA_DA_CHUVA_NO_CICOE,
                             cadastro_ana=estacoes_da_ana(uf), sem_pluviometro=ana_sem_pluviometro(uf))
    # O imóvel do CAR vai por cima de todas as camadas, fora da lista, e o mapa abre nele
    do_imovel = camadas_do_imovel(imovel) if imovel is not None else []
    visao = visao_inicial(recorte) if imovel is None else visao_do_imovel(imovel, False)
    deck = camadas.deck(feito.pecas + do_imovel, pdk.ViewState(**visao), st.session_state.get("fundo_interativo", True))
    # O que abre a ficha ao lado do mapa: os relatos e, com a camada dos rios, as estações dela
    o_que_clicar = " ou ".join(texto for texto, tem in (("num ícone de ocorrência", feito.pontos_dos_servicos),
                                                        ("numa estação de rio", feito.rios_no_mapa)) if tem)
    with caixa_do_mapa:
        # O mapa ocupa a caixa, que fica com o que sobra da altura da tela
        evento = st.pydeck_chart(deck, key=chave_do_mapa("mapa_de_camadas", imovel=imovel),
                                 height="stretch", on_select="rerun", selection_mode="single-object")
    with lugar_do_alto:
        st.html(cartao_das_camadas(tempo_real, agora, escolha, quando))
        if feito.numeros:
            st.html(numeros_do_painel(feito.numeros, "Neste quadro"))
    with lugar_do_resto:
        if feito.legendas:
            # Uma ao lado da outra, na ordem do catálogo, e quebrando a linha quando não cabem. Num expansor,
            # como as gavetas das retiradas, para recolher e liberar o mapa (pedido de 14/12/2026), aberto
            # de início; com a chave, ele fica como a pessoa o deixou enquanto o play passa os quadros
            with st.container(key="legendas_das_camadas"):
                st.expander("Legendas", expanded=True, icon=":material/legend_toggle:",
                            key="expansor_legendas_das_camadas").html(
                    '<div style="display:flex;flex-wrap:wrap;column-gap:2.5rem;row-gap:0.5rem;'
                    'align-items:flex-start">'
                    + "".join(feito.legendas[camada.chave] for camada in catalogo if camada.chave in feito.legendas)
                    + "</div>")
        for aviso in feito.avisos:
            st.warning(aviso)
        if imovel is not None:
            quadro_do_imovel_nas_camadas(imovel, chuva, legenda_da_chuva, quando, uf)
        with st.expander("O que está no mapa", icon=":material/info:", key="expansor_resumo_das_camadas"):
            st.caption((("No mapa: " + "; ".join(reversed(feito.resumo)) + ".") if feito.resumo
                        else "Nenhuma camada ligada.")
                       + "".join(feito.notas) + " **Passe o mouse** num ponto ou numa célula para ver o que ela tem"
                       + ((f"; **clique {o_que_clicar}** para abrir a ficha.") if o_que_clicar else "."))
            st.caption(f"Os produtos do painel como camadas de um SIG, em {config.NOME_UF}: ligue e desligue no botão "
                       "**Camadas**, acima do mapa. Ele se atualiza sozinho a cada minuto. A linha do tempo, logo acima "
                       "do mapa, vai da data início à data fim, até 30 dias; sem elas, são os 30 dias até agora. Cada "
                       "quadro mostra a janela de tempo inteira até ele, e o ▶ anda de passo em passo, em looping, até "
                       "você pausar."
                       + ("" if com_raios else " Os raios e os rios só vêm do banco: lendo das APIs, as camadas deles "
                                               "não aparecem."))
    # O ponto clicado fica aberto até outro clique num ponto de serviço ou o botão de fechar. A seleção
    # do mapa continua marcada depois de fechar a ficha: abre-se só quando ela muda, senão a ficha
    # fechada voltaria na execução seguinte. O clique se vê pela posição marcada em cada camada, e não
    # pelo ponto: quando os dados mudam (o play, a volta do minuto), o Streamlit troca o ponto marcado
    # pelo que ficou na mesma posição, sem clique nenhum, e a ficha pulava para outro relato ou outra
    # estação (visto em 15/12/2026, com a ficha na tela cheia)
    selecao = evento.selection if evento is not None else {}
    objetos = selecao.get("objects", {})
    marcado = sorted((camada, tuple(posicoes)) for camada, posicoes in selecao.get("indices", {}).items())
    clicado = next(((servico.chave, int(objetos[servico.chave][0]["objectid"])) for servico in servicos.SERVICOS
                    if objetos.get(servico.chave)), None)
    if clicado is None and objetos.get("rios"):
        clicado = ("rios", str(objetos["rios"][0]["Estação"]))
    if marcado != st.session_state.get("ponto_visto"):
        st.session_state["ponto_visto"] = marcado
        if clicado is not None:
            st.session_state["ponto_aberto"] = clicado
    with lugar_da_ficha:
        if not ficha_das_camadas(st.session_state.get("ponto_aberto"), feito, duracao) and o_que_clicar:
            st.html(dica_do_painel(f"Clique {o_que_clicar} no mapa para ver a ficha aqui."))
    # Tocando, o quadro seguinte se monta agora, com este já na tela, e fica na Session State: no passo
    # seguinte ele só se desenha. Montado na hora, um quadro mais pesado chegava atrasado e o seguinte,
    # colado (de 1,0 a 3,1 s entre um e outro no ritmo de 2 s, 11/12/2026). O último, no tempo real, é o
    # de agora mesmo e se monta na hora. Um erro aqui não apaga o quadro da tela: o seguinte se monta na
    # hora, e aí o mostra. Depois do último vem o primeiro (o play em looping), montado de antemão também
    seguinte = raios.parada_seguinte(quadros, quadro)
    if tocando and not (seguinte == quadros[-1] and tempo_real_da_tela):
        argumentos = (fim_da_tela, tempo_real_da_tela) if seguinte == quadros[-1] else (seguinte, False)
        try:
            st.session_state[QUADRO_SEGUINTE_DAS_CAMADAS] = (chave_do_quadro(*argumentos), montar_quadro(*argumentos))
        except Exception:  # noqa: BLE001
            pass


def pagina_camadas() -> None:
    # O título e a explicação ficam no painel à direita (16/12/2026): o cartão do alto e "O que está no
    # mapa"
    com_raios = fonte.tem_raios()
    # A mesma gaveta das outras páginas (pedido de 26/11/2026), com uma lista por grandeza das camadas:
    # a lista é da sessão e vale em todas as páginas; a ficha dos relatos pula as da lista da chuva. Ela
    # sai no corpo, que sabe a janela escolhida e as que a regra da chuva tirou
    # O imóvel do CAR, o mesmo das outras páginas (pedido de 26/11/2026): fica na barra lateral, fora
    # do trecho que se atualiza a cada minuto, porque o Streamlit não deixa esse trecho escrever nela
    with st.sidebar:
        imovel = imovel_da_barra()
    # Tocando, o corpo se refaz no ritmo do play; parado, a cada minuto (veja linha_do_tempo_com_play)
    estado = st.session_state
    passo = estado.get(PLAY_DAS_CAMADAS.passo) or PLAY_DAS_CAMADAS.padrao
    tocando = bool(estado.get(PLAY_DAS_CAMADAS.tocando))
    ritmo = estado.get(PLAY_DAS_CAMADAS.ritmo) or "Normal"
    corpo = st.fragment(corpo_das_camadas,
                        run_every=PLAY_DAS_CAMADAS.ritmos[passo][ritmo] if tocando else ATUALIZACAO_DOS_RAIOS)
    # Os raios e os rios vêm do banco: fonte.tem_raios e fonte.tem_ana dizem o mesmo
    corpo(com_raios, servicos.camadas_dos_servicos() + camadas.disponiveis(com_raios), imovel, passo, tocando, ritmo)
