"""O imóvel do CAR nos mapas interativos: o arquivo (shapefile, GeoJSON, GeoPackage ou KML) ou
as coordenadas que a pessoa sobe, e as células da grade que ele ocupa.

Tudo na memória: o arquivo que vem do navegador não é gravado em disco. Só cálculo, sem tela,
para poder ser testado.
"""
import hashlib
import io
import re
import warnings
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely

CRS_DO_SICAR = "EPSG:4674"      # SIRGAS 2000, o dos arquivos do SICAR: vale quando vem sem o .prj
CRS_DA_AREA = "EPSG:5880"       # o Policônico SIRGAS, em metros, para a área quando ela não vem
PARTES = (".shp", ".shx", ".dbf", ".prj", ".cpg")
OBRIGATORIAS = {".shp", ".shx", ".dbf"}
PROFUNDIDADE_DOS_ZIPS = 2       # o .zip do SICAR pode trazer outro .zip dentro
# Os nomes das colunas do SICAR, em minúsculas (os arquivos vêm ora em maiúsculas, ora não)
COLUNAS_DO_CODIGO = ("cod_imovel", "cod_car", "car", "codigo", "recibo", "name", "nome")
COLUNAS_DO_MUNICIPIO = ("nom_munici", "municipio", "nom_municipio")
COLUNAS_DA_AREA = ("num_area", "area_ha", "area")


class ErroDoArquivo(Exception):
    pass


@dataclass(frozen=True)
class Imovel:
    titulo: str
    detalhe: str
    forma: shapely.Geometry   # em graus (EPSG:4326)
    municipio: str = ""
    partes: tuple["Imovel", ...] = ()   # os imóveis escolhidos juntos (veja juntos)

    @property
    def chave(self) -> str:
        # Curta e estável, para as chaves dos mapas: imóvel novo, mapa novo, centrado nele
        return hashlib.md5(shapely.to_wkb(self.forma)).hexdigest()[:10]

    @property
    def ponto(self) -> bool:
        return isinstance(self.forma, shapely.Point)

    @property
    def onde(self) -> str:
        return "no ponto" if self.ponto else "no imóvel"

    @property
    def centro(self) -> tuple[float, float]:
        # Um ponto dentro do imóvel (o centroide de um imóvel em "U" cairia fora dele)
        ponto = self.forma.representative_point()
        return ponto.x, ponto.y


# =====================================================
# OS ARQUIVOS
# =====================================================
FORMATOS = {"geojson": "GeoJSON", "gpkg": "GeoPackage", "kml": "KML"}


@dataclass(frozen=True)
class Fonte:
    # Uma camada que se pode ler: um shapefile (com as partes dele) ou uma camada de um GeoJSON, de
    # um GeoPackage ou de um KML
    nome: str
    formato: str
    partes: tuple[tuple[str, bytes], ...]   # (".shp", bytes)...; nos outros, uma só, sem sufixo
    camada: str | None = None


@contextmanager
def _da_memoria():
    # Lido da memória, o GeoPackage não tem a extensão .gpkg, e o leitor avisa a cada leitura
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*non conformant file extension", category=RuntimeWarning)
        yield


def reconhecer(nome: str, conteudo: bytes) -> str | None:
    # O tipo pelo conteúdo, não pelo nome: um GeoJSON salvo como .txt também vale. As partes do
    # shapefile, que não têm assinatura própria (o .dbf, o .prj), vão pelo nome
    sufixo = PurePosixPath(nome).suffix.lower()
    if sufixo in PARTES:
        return sufixo
    inicio = conteudo[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    if conteudo[:4] == b"PK\x03\x04":
        return "zip"                      # também o .kmz, que é um .zip com o .kml dentro
    if conteudo[:16] == b"SQLite format 3\x00":
        return "gpkg"
    if inicio[:1] == b"{":
        return "geojson"
    if inicio[:1] == b"<" and b"<kml" in inicio:
        return "kml"
    return None


def fontes(arquivos: list[tuple[str, bytes]]) -> tuple[dict[str, Fonte], list[str]]:
    # As camadas que vieram, de um .zip (com pastas, ou com outro .zip dentro, como os do SICAR) ou
    # dos arquivos soltos, e o que ficou de fora, com o porquê. O shapefile só entra com as três
    # partes obrigatórias; os outros formatos, uma fonte por camada
    achadas: dict[str, Fonte] = {}
    partes: dict[str, dict[str, bytes]] = {}
    de_fora: list[str] = []

    def guardar(nome: str, conteudo: bytes, profundidade: int = 0, pacote_de: str | None = None) -> None:
        caminho = PurePosixPath(nome.replace("\\", "/"))
        tipo = reconhecer(caminho.name, conteudo)
        if tipo == "zip":
            if profundidade >= PROFUNDIDADE_DOS_ZIPS:
                de_fora.append(f"{caminho.name}: .zip dentro de .zip dentro de .zip")
                return
            try:
                with zipfile.ZipFile(io.BytesIO(conteudo)) as pacote:
                    for membro in pacote.infolist():
                        if not membro.is_dir():
                            guardar(membro.filename, pacote.read(membro), profundidade + 1, caminho.stem)
            except zipfile.BadZipFile as erro:
                raise ErroDoArquivo(f"{caminho.name} não é um .zip que se abra.") from erro
        elif tipo in PARTES:
            partes.setdefault(caminho.stem, {})[tipo] = conteudo
        elif tipo in FORMATOS:
            # O .kml de dentro do .kmz se chama "doc": o nome que diz algo é o do .kmz
            base = pacote_de if caminho.stem.lower() == "doc" and pacote_de else caminho.stem
            formato = FORMATOS[tipo]
            try:
                # As tabelas sem desenho de um GeoPackage não têm tipo de geometria e ficam de fora
                with _da_memoria():
                    camadas = pyogrio.list_layers(io.BytesIO(conteudo))
                nomes = [str(camada) for camada, geometria in camadas if geometria is not None]
            except Exception:
                de_fora.append(f"{caminho.name}: parece {formato}, mas não se abriu")
                return
            for camada in nomes:
                rotulo = f"{base} ({formato})" if len(nomes) == 1 else f"{base} ({formato}: {camada})"
                # O GeoJSON tem uma camada só, e o nome dela é o "name" do arquivo; sem ele, é o do
                # arquivo temporário da leitura, que muda a cada vez, e a leitura seguinte não o acharia
                achadas[rotulo] = Fonte(rotulo, formato, (("", conteudo),), None if tipo == "geojson" else camada)
        else:
            de_fora.append(f"{caminho.name}: não é um formato de mapa")

    for nome, conteudo in arquivos:
        guardar(nome, conteudo)
    for base, dele in partes.items():
        faltam = sorted(OBRIGATORIAS - set(dele))
        if faltam:
            de_fora.append(f"{base}: shapefile sem o {' e o '.join(faltam)}")
        else:
            rotulo = f"{base} (shapefile)"
            achadas[rotulo] = Fonte(rotulo, "shapefile", tuple(sorted(dele.items())))
    return achadas, de_fora


def camada_padrao(nomes: list[str]) -> str:
    # O .zip de um imóvel do SICAR traz uma camada por tema (APP, reserva legal...): a que interessa
    # é a da área do imóvel
    return next((nome for nome in sorted(nomes) if "area_imovel" in nome.lower()), sorted(nomes)[0])


def _codificacao(dbf: bytes) -> bytes | None:
    # Sem o .cpg, o leitor toma o .dbf por Latin-1, e o "Corumbá" de um .dbf em UTF-8 (o do SICAR)
    # sairia "CorumbÃ¡". Se os registros (depois do cabeçalho) se leem como UTF-8 e têm acento, são
    if len(dbf) < 32:
        return None
    registros = dbf[int.from_bytes(dbf[8:10], "little"):]
    try:
        registros.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return b"UTF-8" if any(byte > 127 for byte in registros) else None


def ler(fonte: Fonte) -> gpd.GeoDataFrame:
    # Lido da memória. O shapefile vai num .zip montado aqui, sem pasta, que é o que o leitor abre
    # direto dos bytes. Sai em graus e em 2D, sem geometria vazia e com a inválida consertada
    if fonte.formato == "shapefile":
        partes = dict(fonte.partes)
        if ".cpg" not in partes and (codificacao := _codificacao(partes[".dbf"])):
            partes[".cpg"] = codificacao
        pacote = io.BytesIO()
        with zipfile.ZipFile(pacote, "w") as saida:
            for sufixo, conteudo in partes.items():
                saida.writestr(f"camada{sufixo}", conteudo)
        dados = pacote.getvalue()
    else:
        dados = fonte.partes[0][1]
    try:
        with _da_memoria():
            tabela = gpd.read_file(io.BytesIO(dados), layer=fonte.camada)
    except Exception as erro:
        raise ErroDoArquivo(f"não se abriu ({erro})") from erro
    if not isinstance(tabela, gpd.GeoDataFrame):
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")   # uma tabela sem desenho
    if tabela.crs is None:
        tabela = tabela.set_crs(CRS_DO_SICAR)
    tabela = tabela[tabela.geometry.notna() & ~tabela.geometry.is_empty].to_crs("EPSG:4326")
    return tabela.set_geometry(shapely.force_2d(tabela.geometry.make_valid().values)).reset_index(drop=True)


def _coluna(tabela: pd.DataFrame, candidatas: tuple[str, ...]) -> str | None:
    minusculas = {str(coluna).lower(): coluna for coluna in tabela.columns}
    return next((minusculas[nome] for nome in candidatas if nome in minusculas), None)


def _numero(valor: float, casas: int = 1) -> str:
    # À brasileira: 3.400,5
    return f"{valor:,.{casas}f}".replace(",", "§").replace(".", ",").replace("§", ".")


def areas_em_ha(tabela: gpd.GeoDataFrame) -> pd.Series:
    # A declarada no CAR quando vem; senão, a do desenho
    coluna = _coluna(tabela, COLUNAS_DA_AREA)
    declarada = pd.to_numeric(tabela[coluna], errors="coerce") if coluna else pd.Series(np.nan, index=tabela.index)
    return declarada.fillna(tabela.to_crs(CRS_DA_AREA).area / 10_000)


def rotulos(tabela: gpd.GeoDataFrame) -> list[str]:
    # O que aparece na escolha do imóvel: o código do CAR, o município e a área, o que vier
    codigo, municipio = _coluna(tabela, COLUNAS_DO_CODIGO), _coluna(tabela, COLUNAS_DO_MUNICIPIO)
    areas = areas_em_ha(tabela)
    saida = []
    for posicao, (indice, linha) in enumerate(tabela.iterrows()):
        partes = [str(linha[codigo]) if codigo and pd.notna(linha[codigo]) else f"Imóvel {posicao + 1}"]
        if municipio and pd.notna(linha[municipio]):
            partes.append(str(linha[municipio]))
        partes.append(f"{_numero(areas[indice])} ha")
        saida.append(" · ".join(partes))
    return saida


def imovel_da_linha(tabela: gpd.GeoDataFrame, posicao: int) -> Imovel:
    codigo, municipio = _coluna(tabela, COLUNAS_DO_CODIGO), _coluna(tabela, COLUNAS_DO_MUNICIPIO)
    linha = tabela.iloc[posicao]
    titulo = str(linha[codigo]) if codigo and pd.notna(linha[codigo]) else f"Imóvel {posicao + 1}"
    area = areas_em_ha(tabela.iloc[[posicao]]).iloc[0]
    return Imovel(titulo=titulo, detalhe=f"{_numero(area)} ha", forma=linha.geometry,
                  municipio=str(linha[municipio]) if municipio and pd.notna(linha[municipio]) else "")


def juntos(imoveis: list[Imovel]) -> Imovel | None:
    # Vários imóveis do mesmo arquivo de uma vez (pedido de 02/12/2026): para o mapa, um imóvel só,
    # com a coleção das formas (sem fundir as divisas de dois vizinhos), e cada um nas `partes`, para
    # o painel embaixo do mapa dar o valor de cada
    if len(imoveis) <= 1:
        return imoveis[0] if imoveis else None
    return Imovel(titulo=f"{len(imoveis)} imóveis", detalhe="",
                  forma=shapely.GeometryCollection([imovel.forma for imovel in imoveis]), partes=tuple(imoveis))


# =====================================================
# AS COORDENADAS
# =====================================================
# Graus, minutos e segundos, com o hemisfério: 20°28'11,5" S. Minutos e segundos são opcionais
_GMS = re.compile(r"(\d+(?:[.,]\d+)?)\s*°\s*(?:(\d+(?:[.,]\d+)?)\s*['′’]\s*)?"
                  r"(?:(\d+(?:[.,]\d+)?)\s*(?:\"|″|”|''|′′)\s*)?([NSLOEW])?", re.IGNORECASE)
_DECIMAL = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def _real(texto: str | None) -> float:
    return float(texto.replace(",", ".")) if texto else 0.0


def ler_coordenadas(texto: str) -> tuple[float, float]:
    # A latitude e a longitude, nessa ordem, como saem do Google Maps (-20.4697, -54.6201), com
    # ponto ou vírgula decimal; ou em graus, minutos e segundos. Sem o hemisfério, os graus
    # minutos e segundos ficam no sul e no oeste, onde está o estado
    texto = texto.replace("−", "-").strip()
    if "°" in texto:
        achados = _GMS.findall(texto)
        if len(achados) != 2:
            raise ValueError("Não achei duas coordenadas em graus: escreva, por exemplo, 20°28'11\" S 54°37'12\" O.")
        latitude = longitude = None
        for ordem, (graus, minutos, segundos, hemisferio) in enumerate(achados):
            valor = _real(graus) + _real(minutos) / 60 + _real(segundos) / 3600
            hemisferio = hemisferio.upper()
            if hemisferio in ("N", "S") or (not hemisferio and ordem == 0 and latitude is None):
                latitude = -valor if hemisferio != "N" else valor
            else:
                longitude = valor if hemisferio in ("L", "E") else -valor
        if latitude is None or longitude is None:
            raise ValueError("As duas coordenadas vieram com o mesmo eixo: uma deve ser a latitude (N/S) e a "
                             "outra a longitude (L/O).")
    else:
        numeros = _DECIMAL.findall(texto)
        if len(numeros) != 2:
            raise ValueError("Escreva a latitude e a longitude, por exemplo -20.4697, -54.6201.")
        latitude, longitude = (_real(numero) for numero in numeros)
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("A latitude vai de -90 a 90 e a longitude de -180 a 180: confira a ordem (latitude primeiro).")
    return latitude, longitude


def imovel_do_ponto(latitude: float, longitude: float) -> Imovel:
    return Imovel(titulo="Ponto informado", detalhe="", forma=shapely.Point(longitude, latitude))


# =====================================================
# AS CÉLULAS DO IMÓVEL
# =====================================================
def celulas_do_imovel(grade, forma: shapely.Geometry) -> np.ndarray:
    # As células da grade do ponto (interativo.GradeDoPonto) que o imóvel toca, nos índices
    # achatados de celulas_do_ponto, só as de dentro do estado. Um ponto fica na célula dele
    dentro = np.flatnonzero(grade.dentro)
    lon, lat = np.ravel(grade.lon)[dentro], np.ravel(grade.lat)[dentro]
    dx, dy = grade.meio_passo
    if isinstance(forma, shapely.Point):
        na_celula = (np.abs(lon - forma.x) <= dx) & (np.abs(lat - forma.y) <= dy)
        if not na_celula.any():
            return np.array([], dtype=int)
        candidatas = np.flatnonzero(na_celula)
        perto = candidatas[np.argmin(np.hypot(lon[candidatas] - forma.x, lat[candidatas] - forma.y))]
        return dentro[[perto]]
    oeste, sul, leste, norte = forma.bounds
    perto = (lon + dx >= oeste) & (lon - dx <= leste) & (lat + dy >= sul) & (lat - dy <= norte)
    quadrados = shapely.box(lon[perto] - dx, lat[perto] - dy, lon[perto] + dx, lat[perto] + dy)
    return dentro[perto][shapely.intersects(forma, quadrados)]


def resumo(valores: pd.Series, casas: int, unidade: str) -> str:
    # O valor do imóvel nas células dele: a média, e a faixa quando são várias
    media = _numero(valores.mean(), casas)
    if len(valores) == 1:
        return f"{media} {unidade}"
    return (f"{media} {unidade} em média (de {_numero(valores.min(), casas)} a {_numero(valores.max(), casas)} "
            f"nas {len(valores)} células)")


def resumo_curto(valores: pd.Series, casas: int, unidade: str) -> str:
    # O mesmo, para a tabela dos imóveis: a média e, entre parênteses, a faixa das células
    media = f"{_numero(valores.mean(), casas)} {unidade}"
    if len(valores) == 1:
        return media
    return f"{media} ({_numero(valores.min(), casas)} a {_numero(valores.max(), casas)})"
