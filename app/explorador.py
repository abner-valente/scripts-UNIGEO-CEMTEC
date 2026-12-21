"""A entrada do painel meteorológico: o menu das páginas e o que vale para todas elas.

O Streamlit roda este arquivo de cima a baixo a cada interação. Desde a v0.6.0 ele só lembra os
filtros entre as páginas, põe o brasão e o zoom dos botões dos mapas, monta o menu (st.navigation) e
desliga os plays fora das suas páginas. As páginas ficam em app/paginas/, uma família por arquivo, e
o que elas dividem, no app/comum.py. Até a v0.5.5 elas eram todas aqui: a cada interação o Streamlit
relia as ~8.500 linhas e refazia a chave de cada um dos 68 caches.

Os produtos continuam sendo gerados pelo main.py, e nada aqui altera o que eles produzem.

Para abrir:  streamlit run app/explorador.py
"""
import io
import sys
from pathlib import Path

# O streamlit coloca a pasta do script no sys.path, e não a raiz do projeto
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import altair as alt
import streamlit as st
from PIL import Image

from app import interativo
from app.paginas.camadas import PLAY_DAS_CAMADAS, pagina_camadas
from app.paginas.observado import pagina_chuva, pagina_mapas, pagina_risco
from app.paginas.previsao import pagina_chuva_prevista, pagina_mapas_previstos, pagina_risco_previsto, pagina_semanas
from app.paginas.raios import (AVISOS_DOS_RAIOS, PEDIDOS_DA_SESSAO, PLAY_DO_AGORA, TOCANDO_OS_RAIOS, pagina_raios,
                               vigia_dos_pedidos_de_raios)
from app.paginas.rios import PLAY_DOS_RIOS, pagina_rios
from modulos import config, fonte

# O streamlit redireciona a saída dos módulos, e no Windows ela vai em cp1252: sem isto, o
# primeiro aviso com emoji (uma nova tentativa na API, por exemplo) derruba a tela inteira.
for _fluxo in (sys.stdout, sys.stderr):
    if hasattr(_fluxo, "reconfigure"):
        _fluxo.reconfigure(encoding="utf-8", errors="replace")

st.set_page_config(page_title="Painel Meteorológico", page_icon="🌡️", layout="wide")

# O Altair recusa, por padrão, mais de 5 mil linhas num gráfico — um limite pensado para
# caderno de notas, onde o dado fica embutido no arquivo. Aqui o spec vai pelo websocket e
# pesa cerca de 0,4 MB a cada 2,5 mil linhas. Doze estações numa semana de dado horário, com
# três séries cada, dão 6 mil linhas: sem isto a aba caía com MaxRowsError. O limite real é a
# legibilidade — trinta linhas no mesmo desenho já não se leem —, e não o tamanho do spec.
alt.data_transformers.enable("default", max_rows=20000)


# =====================================================
# O QUE VALE PARA TODAS AS PÁGINAS: OS FILTROS LEMBRADOS, O BRASÃO, O ZOOM E A NAVEGAÇÃO
# =====================================================
# O Streamlit apaga o que se escolheu num widget quando ele não aparece numa execução. Cada
# página aparece sozinha, então ir à previsão e voltar perderia as estações escolhidas no
# observado. Ficam as escolhas que valem para mais de uma página (o estado; as estações e as
# grandezas das séries; o modelo dos mapas da previsão, a estação e os modelos dos gráficos
# dela); as outras voltam ao padrão.
CHAVES_DOS_FILTROS = ("uf", "estacoes", "grandezas",
                      "previsao_estacao", "previsao_modelos", "previsao_grandezas", "previsao_modo",
                      "mapas_previstos_modelo")


def lembrar_filtros() -> None:
    for chave in CHAVES_DOS_FILTROS:
        if chave in st.session_state:
            st.session_state[chave] = st.session_state[chave]


# O brasão do estado com o nome dele no topo da barra lateral, acima do menu das páginas (pedido de
# 14/12/2026, no lugar das logos do IMASUL e da SEMADESC). É o lado direito da logo da SEMADESC dos
# boletins (img/brasao_ms.png). Só o st.logo fica acima do menu, mas o maior tamanho dele é pequeno
# demais para o nome do estado se ler: o estilo o aumenta. Num cartão branco, porque as letras
# azul-escuras sumiriam no fundo do tema escuro. No meio da barra: o botão de recolhê-la fica solto no
# canto, sem empurrar o brasão. Com a barra recolhida, o canto da página mostra só o brasão. Vão
# reduzidos ao dobro do tamanho em que aparecem, para as telas de alta densidade
BRASAO = config.PASTA_IMG / "brasao_ms.png"
ALTURA_DO_BRASAO = 110          # px, com o nome do estado
ALTURA_DO_ICONE = 32            # px, só o brasão, com a barra recolhida
ESTILO_DO_BRASAO = f"""<style>
[data-testid="stSidebarHeader"] {{height: auto; align-items: flex-start; justify-content: center; position: relative}}
[data-testid="stSidebarCollapseButton"] {{position: absolute; top: 0; right: 0}}
[data-testid="stSidebarLogo"] {{height: {ALTURA_DO_BRASAO}px; max-width: none; padding: 6px 10px; border-radius: 8px;
    background: #fff; box-sizing: content-box}}
[data-testid="stHeaderLogo"] {{height: {ALTURA_DO_ICONE}px; max-width: none}}
</style>"""


@st.cache_data(show_spinner=False)
def brasao(altura: int, com_nome: bool) -> bytes:
    # O PNG no dobro de `altura`; sem o nome, só o brasão, que vai até a faixa vazia acima do nome
    with Image.open(BRASAO) as imagem:
        if not com_nome:
            imagem = imagem.crop(imagem.crop((0, 0, imagem.width, 300)).getbbox())
        largura = round(imagem.width * 2 * altura / imagem.height)
        reduzida = imagem.resize((largura, 2 * altura), Image.LANCZOS)
    buffer = io.BytesIO()
    reduzida.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def brasao_na_barra() -> None:
    st.logo(brasao(ALTURA_DO_BRASAO, True), size="large", icon_image=brasao(ALTURA_DO_ICONE, False))
    st.html(ESTILO_DO_BRASAO)


def zoom_dos_botoes() -> None:
    # O script que deixa os botões + e − dos mapas em meio nível (interativo.ZOOM_DOS_BOTOES), uma vez
    # por página, num contêiner escondido, com o invólucro dele: um script ocuparia uma linha vazia no
    # alto da página
    with st.container(key="zoom_dos_botoes"):
        st.html(interativo.ZOOM_DOS_BOTOES, unsafe_allow_javascript=True)


# A previsão não usa nenhum filtro do observado (estado, período, estações), e numa aba ela ficaria
# atrás deles; como página, ela só consulta o Open-Meteo quando alguém a abre. Desde a v0.4.5, uma
# página por assunto nos dois (veja app/paginas/observado.py e previsao.py): no observado, o
# Painel, os Mapas interativos e a Localização das estações viraram Mapas, Chuva e Risco de Fogo; na
# previsão, as Estações, os Mapas e os Mapas interativos viraram Mapas, Chuva e Risco de Fogo
lembrar_filtros()
pagina = st.navigation({
    "Observado": [
        st.Page(pagina_mapas, title="Mapas", icon=":material/map:", default=True),
        st.Page(pagina_chuva, title="Chuva", icon=":material/rainy:", url_path="chuva"),
        st.Page(pagina_risco, title="Risco de Fogo", icon=":material/local_fire_department:", url_path="risco-de-fogo"),
        # Os raios só vêm do banco: no Streamlit Cloud, que lê as APIs, a página não aparece
        *([st.Page(pagina_raios, title="Raios", icon=":material/bolt:", url_path="raios")] if fonte.tem_raios() else []),
        # Os rios também: o coletor da ANA grava no banco
        *([st.Page(pagina_rios, title="Rios", icon=":material/water:", url_path="rios")] if fonte.tem_ana() else []),
    ],
    "Previsão (MS)": [
        st.Page(pagina_mapas_previstos, title="Mapas", icon=":material/map:", url_path="previsao-mapas"),
        st.Page(pagina_chuva_prevista, title="Chuva", icon=":material/rainy:", url_path="previsao-chuva"),
        st.Page(pagina_risco_previsto, title="Risco de Fogo", icon=":material/local_fire_department:",
                url_path="previsao-risco-de-fogo"),
        st.Page(pagina_semanas, title="Semanas", icon=":material/date_range:", url_path="previsao-semanas"),
    ],
    # Um grupo só do CICOE (pedido de 26/11/2026): o que ele pediu fica aqui, e não no observado. O
    # "(em desenvolvimento)" fica no nome enquanto a equipe mexe na página (pedido do mesmo dia)
    "CICOE (em desenvolvimento)": [
        st.Page(pagina_camadas, title="Mapa de camadas", icon=":material/layers:", url_path="cicoe-camadas"),
    ],
})
# Os avisos dos dias de raios que terminaram enquanto a página Raios recarregava inteira
for _texto, _icone in st.session_state.pop(AVISOS_DOS_RAIOS, []):
    st.toast(_texto, icon=_icone, duration="long")
# Os plays não voltam tocando: o dos raios fora da página Raios, o do mapa de camadas fora dele e o dos
# rios fora da página Rios
if getattr(pagina, "url_path", "") != "raios":
    st.session_state[TOCANDO_OS_RAIOS] = st.session_state[PLAY_DO_AGORA.tocando] = False
if getattr(pagina, "url_path", "") != "cicoe-camadas":
    st.session_state[PLAY_DAS_CAMADAS.tocando] = False
if getattr(pagina, "url_path", "") != "rios":
    st.session_state[PLAY_DOS_RIOS.tocando] = False
brasao_na_barra()
zoom_dos_botoes()
pagina.run()
# Embaixo da página, onde o trecho vazio não empurra nada; só para quem tem dia na fila
if st.session_state.get(PEDIDOS_DA_SESSAO):
    vigia_dos_pedidos_de_raios()
