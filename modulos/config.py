"""Configurações do projeto e definição do período de consulta.

Tudo o que pode precisar de ajuste (pastas, API, mapas, interpolação) está
concentrado aqui. As datas da consulta são definidas em main.py.
"""
import os
from dataclasses import dataclass
from functools import lru_cache
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

# =====================================================
# GERAL
# =====================================================
FUSO_UTC = ZoneInfo("UTC")

# =====================================================
# PASTAS E ARQUIVOS
# =====================================================
RAIZ = Path(__file__).resolve().parent.parent
PASTA_SHP = RAIZ / "shp"
PASTA_IMG = RAIZ / "img"
PASTA_SAIDA = RAIZ / "saida"


# =====================================================
# RECORTE — o estado que está sendo mapeado
# =====================================================
@dataclass(frozen=True)
class Recorte:
    uf: str
    nome: str
    shape_uf: Path
    shape_mun: Path
    limites: tuple[float, float, float, float]
    fuso: ZoneInfo


# Os números de MS são os que sempre valeram, escritos à mão: derivá-los da geometria mudaria o
# enquadramento por arredondamento, e com ele todos os mapas já publicados. Para as próximas UFs
# o caminho é a mesma tabela, com os limites vindos do contorno mais uma margem.
# O municipal é a versão simplificada (~100 m) gerada por ferramentas/simplificar_municipios.py:
# visualmente idêntica nos mapas e bem mais leve para desenhar.
RECORTES = {
    "MS": Recorte(uf="MS", nome="Mato Grosso do Sul",
                  shape_uf=PASTA_SHP / "MS_UF_2022.shp",
                  shape_mun=PASTA_SHP / "MS_mun_simplificado.shp",
                  limites=(-58.5, -50.5, -24.5, -17.0),
                  fuso=ZoneInfo("America/Campo_Grande")),
}
RECORTE = RECORTES["MS"]

# Nome e fuso de cada estado, para montar o recorte de quem ainda não tem entrada escrita à mão.
# Um fuso por estado é aproximação onde o estado tem mais de um — o oeste do Amazonas é GMT-05 e
# o resto GMT-04 —, mas o produto é estadual e o dia é o da capital.
ESTADOS = {
    "AC": ("Acre", "America/Rio_Branco"),            "AL": ("Alagoas", "America/Maceio"),
    "AP": ("Amapá", "America/Belem"),                "AM": ("Amazonas", "America/Manaus"),
    "BA": ("Bahia", "America/Bahia"),                "CE": ("Ceará", "America/Fortaleza"),
    "DF": ("Distrito Federal", "America/Sao_Paulo"), "ES": ("Espírito Santo", "America/Sao_Paulo"),
    "GO": ("Goiás", "America/Sao_Paulo"),            "MA": ("Maranhão", "America/Fortaleza"),
    "MT": ("Mato Grosso", "America/Cuiaba"),         "MS": ("Mato Grosso do Sul", "America/Campo_Grande"),
    "MG": ("Minas Gerais", "America/Sao_Paulo"),     "PA": ("Pará", "America/Belem"),
    "PB": ("Paraíba", "America/Fortaleza"),          "PR": ("Paraná", "America/Sao_Paulo"),
    "PE": ("Pernambuco", "America/Recife"),          "PI": ("Piauí", "America/Fortaleza"),
    "RJ": ("Rio de Janeiro", "America/Sao_Paulo"),   "RN": ("Rio Grande do Norte", "America/Fortaleza"),
    "RS": ("Rio Grande do Sul", "America/Sao_Paulo"), "RO": ("Rondônia", "America/Porto_Velho"),
    "RR": ("Roraima", "America/Boa_Vista"),          "SC": ("Santa Catarina", "America/Sao_Paulo"),
    "SP": ("São Paulo", "America/Sao_Paulo"),        "SE": ("Sergipe", "America/Maceio"),
    "TO": ("Tocantins", "America/Araguaina"),
}
# Folga entre o contorno do estado e a borda do desenho, ao derivar o enquadramento de uma UF
# nova. É a que MS tem: cerca de 0,3° sobrando de cada lado.
MARGEM_ENQUADRAMENTO = 0.35
# Ilha mais longe que isto do corpo principal do estado não conta para o enquadramento. A malha
# do IBGE traz o território inteiro: Trindade fica a 1.100 km do Espírito Santo e Fernando de
# Noronha a 545 km de Pernambuco. Enquadrar por elas dá um mapa de oceano com o estado no canto —
# o do ES sairia com 13° de largura para 3,4° de altura, quando o continental tem 2,2°. Ilha
# perto da costa continua entrando: Marajó, a Ilha de Santa Catarina, Ilhabela.
ILHA_DISTANTE = 1.0            # graus (~110 km)


def shapes_de(uf: str) -> tuple[Path, Path]:
    return PASTA_SHP / f"{uf}_UF_2022.shp", PASTA_SHP / f"{uf}_mun_simplificado.shp"


def ufs_disponiveis() -> list[str]:
    disponiveis = []
    for uf in sorted(ESTADOS):
        contorno, municipios = shapes_de(uf)
        if contorno.exists() and municipios.exists():
            disponiveis.append(uf)
    return disponiveis


@lru_cache(maxsize=None)
def recorte_de(uf: str) -> Recorte:
    if uf in RECORTES:
        return RECORTES[uf]
    if uf not in ESTADOS:
        raise KeyError(f"UF desconhecida: {uf}")
    contorno, municipios = shapes_de(uf)
    if not contorno.exists():
        raise FileNotFoundError(f"Sem shapefile para {uf}: esperado {contorno.name} em shp/")

    import geopandas as gpd  # só aqui: quem não desenha mapa não precisa carregar geopandas
    import shapely

    inteiro = shapely.union_all(gpd.read_file(contorno).to_crs("EPSG:4326").geometry.values)
    partes = list(shapely.get_parts(inteiro))
    principal = max(partes, key=lambda parte: parte.area)
    # O enquadramento sai do corpo principal mais o que estiver perto dele; ilha oceânica
    # distante continua no shapefile, só não estica o desenho (ver ILHA_DISTANTE).
    perto = [parte for parte in partes if parte.distance(principal) <= ILHA_DISTANTE]
    oeste, sul, leste, norte = shapely.union_all(perto).bounds
    nome, fuso = ESTADOS[uf]
    margem = MARGEM_ENQUADRAMENTO
    return Recorte(uf=uf, nome=nome, shape_uf=contorno, shape_mun=municipios,
                   # float() porque total_bounds devolve np.float64, e o enquadramento entra
                   # na chave de cache do painel: melhor que seja o tipo nativo.
                   limites=(round(float(oeste) - margem, 2), round(float(leste) + margem, 2),
                            round(float(sul) - margem, 2), round(float(norte) + margem, 2)),
                   fuso=ZoneInfo(fuso))

# Atalhos para o recorte padrão, nos lugares em que só ele faz sentido: o nome do estado nos
# títulos dos produtos e o fuso de quem não recebe recorte nenhum. O enquadramento e os
# shapefiles não têm atalho de propósito — quem desenha um mapa recebe o recorte e lê de lá,
# senão o parâmetro vira enfeite e o módulo volta a mandar no estado.
UF = RECORTE.uf
NOME_UF = RECORTE.nome
FUSO_MS = RECORTE.fuso

# =====================================================
# CREDENCIAIS
# =====================================================
# O token é lido do arquivo .env na raiz do projeto (modelo: .env.example).
# Uma variável de ambiente TOKEN_INMET já definida no sistema tem prioridade sobre o .env.
load_dotenv(RAIZ / ".env")
TOKEN_INMET = os.getenv("TOKEN_INMET", "").strip()
TOKEN_EXEMPLO = "seu_token_aqui"  # valor do .env.example, tratado como "não configurado"
# A conta da PED do CEMADEN (os pluviômetros): só a máquina do coletor precisa dela. A senha vai como
# está, sem tirar espaços
CEMADEN_EMAIL = os.getenv("CEMADEN_EMAIL", "").strip()
CEMADEN_SENHA = os.getenv("CEMADEN_SENHA", "")
# A conta do HidroWebService da ANA: também só a máquina do coletor. A senha vai como está
ANA_IDENTIFICADOR = os.getenv("ANA_IDENTIFICADOR", "").strip()
ANA_SENHA = os.getenv("ANA_SENHA", "")

# De onde vêm os dados (modulos/fonte.py), escolhido por instalação: no .env do servidor ou nos
# Secrets do Streamlit Cloud: "apis", as APIs públicas, ou "banco", o banco da UNIGEO (com a conexão
# BANCO_LEITURA). A API de leitura chega na v0.5 (docs/plano_arquitetura.md).
FONTE_DADOS = os.getenv("FONTE_DADOS", "apis").strip().lower()

# O banco da UNIGEO (PostgreSQL 16, com PostGIS): o schema das tabelas e o nome da variável do .env
# com a conexão de cada papel. As conexões em si nunca ficam no código (modelo: .env.example).
BANCO_SCHEMA = os.getenv("BANCO_SCHEMA", "climageo").strip()
BANCO_CONEXOES = {"gravacao": "BANCO_GRAVACAO", "leitura": "BANCO_LEITURA", "teste": "BANCO_TESTE"}
BANCO_ESQUEMA = RAIZ / "banco" / "esquema.sql"
# As tabelas dos raios do GOES-19 (GLM) que um colega da unidade alimenta no mesmo banco, neste
# schema: a dos flashes (relampagos_glm_rt) e a de controle dos arquivos (controle_processamento_glm).
# Desde 27/11/2026 o painel lê a nossa, a glm_rt (FONTE_GLM, mais abaixo)
GLM_SCHEMA = os.getenv("GLM_SCHEMA", "eventos_atmosfericos_rt").strip()

# =====================================================
# API DO INMET
# =====================================================
URL_ESTACOES = "https://apitempo.inmet.gov.br/estacoes/T"
URL_DADOS = "https://apitempo.inmet.gov.br/token/estacao/{inicio}/{fim}/{codigo}/{token}"
# Todas as estações de uma hora (UTC) numa consulta só: é o que o coletor do banco usa. Não é
# documentado; foi conferido contra a consulta por estação em 09/10/2026 (plano, passo 4).
URL_DADOS_DA_HORA = "https://apitempo.inmet.gov.br/token/estacao/dados/{data}/{hora}/{token}"
TIMEOUT_ESTACOES = 20          # segundos
TIMEOUT_DADOS = 60             # segundos
PAUSA_ENTRE_REQUISICOES = 0.1  # segundos
# O INMET limita as consultas a 100 por minuto, contadas por endereço de rede, e não por token: a
# lista de estações, que nem usa token, é recusada junto (medido em 09/10/2026). Tudo o que sai do
# mesmo endereço divide as 100 — o painel, o main.py, o coletor. Passado o limite, ele responde
# HTTP 200 com este aviso no lugar do JSON, por até um minuto. A recusa não gasta tentativa:
# espera-se e pede-se de novo, com a espera dobrando (1, 2, 4, 8, 16, 16... s), até
# RECUSAS_NO_LIMITE vezes por consulta (~2 min).
AVISO_DE_LIMITE = "limite de requisi"
PAUSA_NO_LIMITE = 1            # segundos, a primeira espera
PAUSA_MAXIMA_NO_LIMITE = 16    # segundos
RECUSAS_NO_LIMITE = 12
# O coletor do banco faz no máximo uma consulta por segundo: 60 das 100 do minuto, e sobram 40
# para a equipe, se ela sair pelo mesmo endereço.
INTERVALO_DO_COLETOR = 1.0     # segundos entre o começo de uma consulta e o da seguinte
# Quantas consultas podem correr juntas, no processo inteiro. Medido contra a API: com 8 as
# 62 estações de uma semana saem em ~8 s (em fila levavam ~50 s); com 16 o INMET derruba a
# conexão. O limite é global de propósito — o painel é público, e cada pessoa que abre
# dispara o seu lote.
DOWNLOADS_SIMULTANEOS = 8
TENTATIVAS = 3                 # tentativas por requisição quando a API falha por um instante
PAUSA_ENTRE_TENTATIVAS = 2     # segundos antes de repetir; dobra a cada tentativa (2 s, 4 s, ...)
HORAS_BUSCA_TEMPO_REAL = 96    # histórico baixado no modo tempo real (cobre o acumulado de 72 h)

# =====================================================
# PED DO CEMADEN (PLUVIÔMETROS)
# =====================================================
# O token sai da conta (e-mail e senha) e vale 4 horas; ele carrega o usuário e a senha dentro, então
# nunca vai para log nem para arquivo. Conferido contra a API em 03/11/2026
URL_CEMADEN_TOKEN = "https://sgaa.cemaden.gov.br/SGAA/rest/controle-token/tokens"
URL_CEMADEN = "https://sws.cemaden.gov.br/PED/rest"
REDE_CEMADEN = "11"                  # a rede do CEMADEN, a única homologada na PED
SENSOR_CHUVA_CEMADEN = "chuva"       # a chuva desde a leitura anterior, em mm
VALIDADE_TOKEN_CEMADEN = 3.5 * 3600  # segundos: renova antes das 4 horas, numa carga longa
TIMEOUT_CEMADEN = 120                # segundos: um dia do estado inteiro vem em ~1 s, mas pode demorar
# O usuário externo da PED pode fazer até 12 consultas por minuto (o parceiro institucional, 180): o
# coletor faz no máximo 10, uma a cada 6 s. Recusado pelo limite (HTTP 429), espera o minuto virar
INTERVALO_CEMADEN = 6.0              # segundos entre o começo de uma consulta e o da seguinte
PAUSA_NO_LIMITE_CEMADEN = 60         # segundos
RECUSAS_NO_LIMITE_CEMADEN = 3

# =====================================================
# HIDROWEBSERVICE DA ANA (TELEMÉTRICAS)
# =====================================================
# A conta (identificador e senha) dá um token, que vai no "Authorization: Bearer". O login diz que
# ele vale 2 horas, mas o manual da ANA (versão de 20/02/2026) diz 60 minutos, e avisa que login
# repetido demais pode bloquear o endereço: o token é renovado aos 50 minutos, e só então. O
# serviço oscila: em 01/12/2026, em cinco minutos, o login esperou 30 s por um HTTP 504 e depois o
# serviço inteiro respondeu 503 por alguns minutos, antes de voltar a responder em ~1 s. Por isso
# as tentativas são mais e esperam mais que as das outras APIs (15, 30, 60 e 120 s)
URL_ANA = "https://www.ana.gov.br/hidrowebservice/EstacoesTelemetricas"
VALIDADE_TOKEN_ANA = 50 * 60         # segundos
TIMEOUT_ANA = 120                    # segundos
INTERVALO_ANA = 1.0                  # segundos entre o começo de uma consulta e o da seguinte (sem limite publicado)
TENTATIVAS_ANA = 5
PAUSA_ENTRE_TENTATIVAS_ANA = 15      # segundos; dobra a cada tentativa
ESTACOES_POR_CONSULTA_ANA = 10       # o máximo que a ANA aceita (HTTP 406 com 11)
# As horas da ANA são as de Brasília, com o horário de verão que valeu até 2019: na madrugada em que
# o relógio adiantou (16/10/2016) falta a hora da meia-noite, e na que atrasou (19/02/2017) a hora
# repetida aparece uma vez só
FUSO_ANA = ZoneInfo("America/Sao_Paulo")
# As estações dos estados vizinhos a até esta distância da divisa de MS entram no cadastro e na
# coleta, para a borda dos mapas (decidido em 02/12/2026: são 271 vizinhas, além das 239 de MS). A
# margem retangular do INMET (MARGEM_RECORTE) traria 1.533 estações, quase o Paraná inteiro
FAIXA_ANA_KM = 100
# A telemétrica da ANA que nunca passou de 0,0 mm no banco, com leitura de chuva em pelo menos tantos
# dias, fica fora dos mapas da chuva (decidido em 02/12/2026): é régua sem pluviômetro, quase sempre no
# barramento de uma PCH, que manda o campo da chuva zerado, e na chuva puxaria a superfície para o zero.
# Em 02/12/2026 eram 18. Com menos dias, pode ser a estação nova num período seco: fica (e a regra da
# chuva tira, nas janelas de 96 h, mensal e do período, a que somar 0,0 com as vizinhas chovendo)
ANA_SEM_PLUVIOMETRO_DIAS = 30
# As telemétricas da ANA de outro estado que entram nos mapas de chuva como as de MS: ponto no mapa,
# valor, barras e gaveta, e não só a borda da superfície, como as outras vizinhas. Pedido da equipe
# (08/12/2026): a da UHE Jupiá, em Castilho/SP, fica na barragem, do outro lado do rio Paraná, em
# frente a Três Lagoas
ANA_DE_FORA_COMO_DE_MS = {"63007080"}   # UHE Jupiá Barramento (Castilho/SP)

# =====================================================
# RAIOS DO GOES (GLM)
# =====================================================
# O GLM manda um arquivo a cada 20 s, com os flashes do disco inteiro (raios dentro da nuvem e até o
# solo). O banco guarda a contagem por hora em células de 0,1° (~10 km, perto da resolução do GLM),
# na caixa do estado com ~1° de folga: oeste, sul, leste, norte, em múltiplos da célula
CAIXA_RAIOS = (-59.2, -25.1, -49.9, -16.1)
CELULAS_POR_GRAU_RAIOS = 10
ARQUIVOS_GLM_POR_HORA = 180
# O Agora também mostra o que vem de longe, num círculo em volta de Campo Grande: dá margem para ver
# o que se forma no sul (Paraguai, norte da Argentina, Sul do Brasil). Pedido da equipe, 24/11/2026:
# começou com 2.000 km e, no mesmo dia, a equipe preferiu 1.500 km
RAIO_DA_TERRA_KM = 6371.0088               # o raio médio, o mesmo do ST_DistanceSphere do PostGIS
CENTRO_DOS_RAIOS = (-54.6201, -20.4697)    # Campo Grande: longitude, latitude
NOME_DO_CENTRO_DOS_RAIOS = "Campo Grande"
RAIO_DOS_RAIOS_KM = 1500
ANEIS_DOS_RAIOS_KM = (500, 1000, 1500)
MARGEM_DO_QUADRO_DOS_RAIOS = 1.0           # graus em volta do círculo, no PNG do boletim
# A nossa tabela dos flashes (glm_rt, em banco/esquema.sql) guarda só os que caem a até 1.500 km de
# Campo Grande, o círculo do Agora: a do colega guardava o disco inteiro do GOES-19 (pedido de
# 26/11/2026, com 2.000 km; antes da carga, o usuário preferiu 1.500)
RAIO_DA_TABELA_GLM_KM = 1500
# Os flashes ficam 30 dias na glm_rt; a contagem por hora e célula (raios_glm_hora), que é o que o
# painel lê para qualquer período, fica para sempre. Decisão de 03/12/2026: a glm_rt crescia ~150 MB
# por dia, e o painel só lê os flashes das últimas 3 horas. Quem apaga é o coletar.py raios, e só a
# hora que já está contada. Os arquivos continuam no bucket da NOAA. 0 desliga a limpeza
DIAS_DOS_FLASHES_GLM = 30
# A hora cujo último arquivo entrou há menos que isso não é apagada: ela pode estar chegando (um dia
# buscado com --dia ou pedido pelo painel), e a contagem ainda não tem todos os arquivos dela
MINUTOS_PARA_A_HORA_ASSENTAR_GLM = 60
# O dia que falta na contagem pode ser pedido pela página Raios (pedido de 03/12/2026): o painel põe
# o dia na fila (a tabela pedidos_glm, com a conexão de gravação dos coletores) e o coletar.py glm
# --pedidos o busca no bucket, ~3 min e ~1,2 GB por dia. Até 7 dias por clique, e só desde que o
# GOES-19 tem GLM no bucket da NOAA
MAXIMO_DE_DIAS_POR_PEDIDO_GLM = 7
PRIMEIRO_DIA_DO_GLM = date(2025, 1, 15)
# Quem alimenta a glm_rt é o nosso coletor (coletar.py glm), com os arquivos de 20 s do bucket público
# da NOAA: sem conta nem chave, a listagem do S3 por hora e o download por HTTPS. O arquivo entra no
# bucket ~15 a 35 s depois de terminar e tem ~260 a 400 KB (medido em 27/11/2026)
URL_BUCKET_GLM = "https://noaa-goes19.s3.amazonaws.com"
PRODUTO_GLM = "GLM-L2-LCFA"
SEGUNDOS_DO_ARQUIVO_GLM = 20
TIMEOUT_GLM = 60                     # segundos
DOWNLOADS_SIMULTANEOS_GLM = 8        # na busca de um dia: ~4.300 arquivos em ~3 min, contra ~70 em fila
# O trecho de 20 s que não tem arquivo no bucket tanto tempo depois de a hora fechar foi perdido pela
# NOAA: vira "sem cena" no controle, e a hora fica com os 180 arquivos contados
MINUTOS_PARA_DAR_O_ARQUIVO_POR_PERDIDO = 15
# De onde o painel e o coletar.py raios leem os flashes: "nossa", a glm_rt e o controle_glm_rt (no
# BANCO_SCHEMA), ou "colega", as tabelas dele em GLM_SCHEMA. Voltar para a do colega pede zerar a
# raios_glm_coleta: os ids do nosso controle começam em 1 bilhão
FONTE_GLM = os.getenv("FONTE_GLM", "nossa").strip().lower()
# Os estados do Brasil e os países em volta, para os mapas do círculo (ferramentas/brasil_e_vizinhos.py)
SHAPE_BRASIL_E_VIZINHOS = PASTA_SHP / "brasil_e_vizinhos.gpkg"

# =====================================================
# PREVISÃO (OPEN-METEO)
# =====================================================
# As decisões por trás destes números estão em docs/escopo_v0.3.1.md.
URL_OPENMETEO = "https://api.open-meteo.com/v1/forecast"
URL_OPENMETEO_RODADA = "https://api.open-meteo.com/data/{modelo}/static/meta.json"
# A rodada pela hora dela, e não só a mais recente: o ECMWF desde 2024, os outros desde abril de 2026
URL_OPENMETEO_RODADA_AVULSA = "https://single-runs-api.open-meteo.com/v1/forecast"
TIMEOUT_OPENMETEO = 120        # segundos: um pedido de centenas de pontos leva uns 2 s, mas pode demorar
# Os modelos que a equipe de meteorologia prefere (07/10/2026). O ICON só vai até o dia 7,5.
MODELOS_PREVISAO = ("ecmwf_ifs025", "gfs_seamless", "icon_seamless")
DIAS_PREVISAO = 14             # o 15º dia faria cada ponto pesar 15/14 na cota
GRADE_PREVISAO = 0.5           # graus entre os pontos da grade, na busca sob demanda
GRADE_PREVISAO_BANCO = 0.25    # a do coletor, que o banco guarda (modulos/coletor_previsao.py)
OPENMETEO_POR_MINUTO = 600     # limite gratuito de chamadas por minuto
# As semanas: a anomalia semanal do EC46, a previsão estendida do ECMWF, na média dos membros
URL_OPENMETEO_SAZONAL = "https://seasonal-api.open-meteo.com/v1/seasonal"
URL_OPENMETEO_SAZONAL_RODADA = "https://seasonal-api.open-meteo.com/data/{modelo}/static/meta.json"
MODELO_SEMANAS = "ecmwf_ec46_ensemble_mean"
DIAS_SEMANAS = 46              # o alcance do EC46; sem isto a API devolve 27 semanas e cobra por elas

# =====================================================
# PREVISÃO (MONAN, DO INPE)
# =====================================================
# O modelo do INPE, direto do servidor do CPTEC, e não do Open-Meteo (decisões de 21/12/2026, em
# modulos/monan.py): só no banco, guardado como vem, de 3 em 3 horas, na grade de 0,1° dele, sem rajada
URL_MONAN = "https://dataserver.cptec.inpe.br/dataserver_modelos/monan/10km/brutos"
TIMEOUT_MONAN = 120            # segundos
MODELO_MONAN = "monan"
GRADE_MONAN = 0.1              # graus: a grade em que o CPTEC publica a saída do modelo (~11 km)
# As horas entre duas saídas de cada modelo; o que não está aqui sai de hora em hora
PASSOS_DA_PREVISAO = {MODELO_MONAN: 3}

# =====================================================
# MAPAS
# =====================================================
# Até que distância do enquadramento uma estação de outro estado ainda ajuda a interpolar. Em MS
# as estações ficam a ~78 km umas das outras, e o IDW olha para as 8 mais próximas: numa célula
# da divisa, uma estação a 165 km do enquadramento pode estar entre elas. Sem essa margem, os 8
# vizinhos de quem está na borda ficam todos do lado de cá, e a superfície extrapola tendo dado
# do outro lado. Em MS isso traz 54 estações de PR, MT, GO, SP e MG.
MARGEM_RECORTE = 1.5           # graus (~165 km)
DPI = 300
DPI_GRAFICOS = 150  # gráficos são texto e barras: 150 dpi basta e deixa os arquivos leves

# Logos: (arquivo PNG com fundo transparente, retângulo [x, y, largura, altura] em fração da
# moldura do mapa — (0, 0) é o canto inferior esquerdo e (1, 1) o superior direito).
# Cada logo é ajustado ao seu retângulo mantendo a proporção e alinhado ao canto superior direito dele.
LOGOS = [
    (PASTA_IMG / "logo_semadesc.png", [0.705, 0.898, 0.28, 0.087]),
    (PASTA_IMG / "logo_cemtec.png", [0.845, 0.793, 0.14, 0.085]),
]

# =====================================================
# INTERPOLAÇÃO (IDW)
# =====================================================
RESOLUCAO_GRADE = 100          # pontos por eixo
IDW_VIZINHOS = 8
IDW_POTENCIA = 2
MIN_ESTACOES_INTERPOLACAO = 3
# Nos mapas de chuva em PNG do painel, as estações a até isso umas das outras (em cadeia) mostram só
# o maior valor: o ponto, o número e o ranking. A superfície continua com todas. Pedido da equipe em
# 13/11/2026, para os pluviômetros do CEMADEN, que se juntam nas cidades (Campo Grande tem cinco
# estações num raio de 15 km), não se cobrirem no mapa
AGRUPAR_CHUVA_KM = 15.0
# O começo do nome das estações do CEMADEN nas listas que juntam as duas redes ("CEMADEN · Bonito
# (Centro)"). O ranking do mapa do boletim o tira: ali o nome longo cobria o mapa do estado
PREFIXO_CEMADEN = "CEMADEN · "
# O mesmo para as telemétricas da ANA ("ANA · Três Lagoas (Porto Velho)")
PREFIXO_ANA = "ANA · "
# As redes além do INMET pelo começo do nome, na ordem em que entram no crédito do mapa
REDES_POR_PREFIXO = {PREFIXO_CEMADEN: "CEMADEN", PREFIXO_ANA: "ANA"}
# Folga da poda das estações de apoio: quantas mais próximas olhar ao decidir se uma
# estação de fora pode entrar na conta de alguma célula. O IDW usa 8; olhar o dobro
# guarda a que só vira vizinha quando outra falta naquela hora — e falta: num dia comum
# até um quinto das estações fica sem alguma das variáveis. Sem essa folga a poda
# mudaria mapa; com ela, só corta requisição.
VIZINHOS_NA_PODA = 2 * IDW_VIZINHOS

# =====================================================
# RISCO DE FOGO (regra 30-30-30)
# =====================================================
# Cada condição atendida soma um nível: 0 (nenhuma), 1 (baixo), 2 (médio) e 3 (alto).
LIMIAR_TEMP_MAX = 30.0     # °C   — condição atendida com temperatura máxima >= este valor
LIMIAR_UMIDADE_MIN = 30.0  # %    — condição atendida com umidade relativa mínima <= este valor
LIMIAR_RAJADA = 30.0       # km/h — condição atendida com rajada >= este valor

CORES_RISCO = ["#bdbdbd", "#ffd54f", "#fb8c00", "#d32f2f"]  # cinza, amarelo, laranja, vermelho
ROTULOS_RISCO = ["Sem condição", "Risco baixo", "Risco médio", "Risco alto"]
NIVEL_MAPA_HORARIO = 3     # nível mínimo, em alguma estação, para gerar o mapa daquela hora (3 = risco alto)
# Pontos das condições atendidas nos mapas horários, na ordem temperatura, umidade e rajada (fora da paleta de risco)
CORES_CONDICOES = ["#7b1fa2", "#1565c0", "#1b5e20"]  # roxo, azul, verde-escuro


# =====================================================
# PERÍODO DA CONSULTA
# =====================================================
NOMES_MODO = {"dia": "Data específica", "periodo": "Período", "tempo_real": "Tempo real"}


def _gmt(momento: datetime) -> str:
    return f"GMT{momento.utcoffset().total_seconds() / 3600:+03.0f}"


@dataclass(frozen=True)
class Periodo:
    inicio: datetime  # UTC
    fim: datetime     # UTC
    modo: str         # "dia", "periodo" ou "tempo_real"
    # O fuso do recorte. Ele decide onde o dia começa e termina, então não pode ser uma
    # constante do módulo: um período de MT (GMT-04) e um do PR (GMT-03) partem o mesmo dia em
    # horas diferentes. Quem não informa recebe o do recorte padrão.
    fuso: ZoneInfo = FUSO_MS

    @classmethod
    def de_datas(cls, data_inicial: date, data_final: date, hora_inicial: int = 0, hora_final: int = 24,
                 fuso: ZoneInfo = FUSO_MS) -> "Periodo":
        for hora in (hora_inicial, hora_final):
            if not 0 <= hora <= 24:
                raise ValueError(f"Hora inválida: {hora} (use uma hora cheia de 0 a 24).")
        if data_final < data_inicial:
            raise ValueError("A data final deve ser igual ou posterior à data inicial.")
        inicio = datetime.combine(data_inicial, time.min, tzinfo=fuso) + timedelta(hours=hora_inicial)
        fim = datetime.combine(data_final, time.min, tzinfo=fuso) + timedelta(hours=hora_final)
        if fim <= inicio:
            raise ValueError("O fim da consulta precisa ser depois do início.")
        return cls(inicio.astimezone(FUSO_UTC), fim.astimezone(FUSO_UTC),
                   "dia" if data_inicial == data_final else "periodo", fuso)

    @classmethod
    def tempo_real(cls, agora: datetime | None = None, fuso: ZoneInfo = FUSO_MS) -> "Periodo":
        agora = (agora or datetime.now(FUSO_UTC)).astimezone(FUSO_UTC)
        return cls(agora - timedelta(hours=24), agora, "tempo_real", fuso)

    @property
    def nome_modo(self) -> str:
        return NOMES_MODO[self.modo]

    @property
    def primeiro_dia(self) -> date:
        return self.inicio.astimezone(self.fuso).date()

    @property
    def ultimo_dia(self) -> date:
        return (self.fim.astimezone(self.fuso) - timedelta(microseconds=1)).date()

    @property
    def num_dias(self) -> int:
        return (self.ultimo_dia - self.primeiro_dia).days + 1

    @property
    def horas(self) -> int:
        return round((self.fim - self.inicio).total_seconds() / 3600)

    @property
    def dias_inteiros(self) -> bool:
        return all(momento.astimezone(self.fuso).time() == time.min for momento in (self.inicio, self.fim))

    @property
    def inicio_do_dia(self) -> datetime:
        fim_local = self.fim.astimezone(self.fuso)
        return fim_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(FUSO_UTC)

    # ---------- Janelas ----------

    @property
    def janela(self) -> tuple[datetime, datetime]:
        return self.inicio, self.fim

    @property
    def janela_busca(self) -> tuple[datetime, datetime]:
        if self.modo == "tempo_real":
            return self.fim - timedelta(hours=HORAS_BUSCA_TEMPO_REAL), self.fim
        return self.inicio, self.fim

    # ---------- Textos e saída (no horário de MS) ----------

    @property
    def identificador(self) -> str:
        if self.modo == "tempo_real":
            return f"{self.fim.astimezone(self.fuso):%Y%m%d_%H%M}"
        if not self.dias_inteiros:
            inicio, fim = self.inicio.astimezone(self.fuso), self.fim.astimezone(self.fuso)
            return f"{inicio:%Y%m%d_%H}h_a_{fim:%Y%m%d_%H}h"
        if self.modo == "dia":
            return f"{self.primeiro_dia:%Y%m%d}"
        return f"{self.primeiro_dia:%Y%m%d}_a_{self.ultimo_dia:%Y%m%d}"

    @property
    def descricao(self) -> str:
        if self.modo == "tempo_real":
            return f"Últimas 24 horas: {self.descrever_janela(self.inicio, self.fim)}"
        if not self.dias_inteiros:
            inicio, fim = self.inicio.astimezone(self.fuso), self.fim.astimezone(self.fuso)
            return f"{inicio:%d/%m/%Y %H}h a {fim:%d/%m/%Y %H}h ({self.horas} horas, horário de MS)"
        if self.modo == "dia":
            return f"{self.primeiro_dia:%d/%m/%Y} (horário de MS)"
        return (
            f"Período: {self.primeiro_dia:%d/%m/%Y} a {self.ultimo_dia:%d/%m/%Y} "
            f"({self.num_dias} dias, horário de MS)"
        )

    def descrever_janela(self, inicio: datetime, fim: datetime) -> str:
        inicio, fim = inicio.astimezone(self.fuso), fim.astimezone(self.fuso)
        if inicio.time() == time.min and fim.time() == time.min:
            primeiro, ultimo = inicio.date(), (fim - timedelta(microseconds=1)).date()
            return f"{primeiro:%d/%m/%Y}" if primeiro == ultimo else f"{primeiro:%d/%m/%Y} a {ultimo:%d/%m/%Y}"
        return f"{inicio:%d/%m/%Y %H:%M} a {fim:%d/%m/%Y %H:%M} {_gmt(inicio)}"

    def pasta_saida(self, produto: str) -> Path:
        return PASTA_SAIDA / produto / self.modo / self.identificador
