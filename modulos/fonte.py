"""De onde vêm os dados: as APIs públicas ou o banco da UNIGEO; depois, a API de leitura.

Os produtos e o painel pedem as estações e as leituras a este módulo, e não direto a quem as
busca. Cada instalação escolhe a fonte pela configuração (`FONTE_DADOS`, no `.env` do servidor
ou nos Secrets do Streamlit Cloud), e o resto do código não muda: as contas, os mapas e as
planilhas não sabem de onde as leituras vieram. É a costura descrita em
docs/plano_arquitetura.md (passo 7).

- "apis": cada função repassa o pedido ao `inmet.py`.
- "banco": lê o cadastro, as leituras e a previsão do `climageo`, com o usuário que só lê, e
  devolve as mesmas tabelas que o `inmet.py` e o `openmeteo.py` devolveriam, coluna por coluna. A
  grade da previsão é a do coletor (0,25°), e não a da busca sob demanda (0,5°).

Os pluviômetros do CEMADEN só vêm do banco (`estacoes_cemaden`, `chuva_cemaden`): com a fonte
"apis", a PED teria de ser consultada na hora, e o limite de 12 consultas por minuto é da conta,
dividido com o coletor. As tabelas deles têm as colunas das do INMET, só com a chuva.

As telemétricas da ANA também só vêm do banco: as estações com leitura na faixa de 100 km em volta
de MS (`estacoes_ana`), a chuva por hora, nas colunas da do CEMADEN (`chuva_ana`), e a cota e a vazão dos
rios (`rio_ana`). Só a leitura que a ANA dá como boa entra. A régua sem pluviômetro, que nunca passou
de 0,0 mm de chuva, sai dos mapas da chuva (`ana_sem_pluviometro`).

Os raios do GOES (GLM) também só vêm do banco (`tem_raios` diz se há): os recentes direto da glm_rt,
que o coletor do GLM alimenta, e os de um período da contagem por hora do coletor dos raios.

As funções procuram o `inmet` na hora de cada chamada, sem guardar referência às funções dele.
É o que deixa os testes trocarem a API do INMET por dados sintéticos, como sempre fizeram.
"""
import re
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import psycopg

from . import ana, banco, cemaden, config, inmet, openmeteo, retiradas

# As fontes que esta versão sabe usar
FONTES = ("apis", "banco")

# O CEMADEN nas listas e nas tabelas, ao lado do INMET: o nome da estação começa por aqui
PREFIXO_CEMADEN = config.PREFIXO_CEMADEN
COLUNAS_ESTACOES_CEMADEN = ["CD_ESTACAO", "DC_NOME", "SG_ESTADO", "VL_LATITUDE", "VL_LONGITUDE", "DT_INICIO_OPERACAO",
                            "CD_SITUACAO", "Estação"]
SITUACOES_CEMADEN = {False: "Operante", True: "Parada"}

# O erro que os produtos e o painel tratam, venha de qual fonte vier
ErroFonte = (inmet.ErroINMET, banco.ErroBanco)
ErroPrevisao = (openmeteo.ErroOpenMeteo, banco.ErroBanco)


def _conferir_fonte() -> None:
    if config.FONTE_DADOS not in FONTES:
        raise ValueError(f"FONTE_DADOS={config.FONTE_DADOS!r} não existe nesta versão; "
                         f"as fontes disponíveis são: {', '.join(FONTES)}")


def _do_banco() -> bool:
    _conferir_fonte()
    return config.FONTE_DADOS == "banco"


def estacoes(uf: str = config.UF) -> pd.DataFrame:
    if _do_banco():
        todas = _estacoes_do_banco()
        return todas[todas["SG_ESTADO"] == uf].reset_index(drop=True)
    return inmet.listar_estacoes(uf)


def estacoes_de_apoio(recorte: config.Recorte, lon_celulas, lat_celulas) -> pd.DataFrame:
    if _do_banco():
        return inmet.estacoes_de_apoio(recorte, lon_celulas, lat_celulas, estacoes=_estacoes_do_banco())
    return inmet.estacoes_de_apoio(recorte, lon_celulas, lat_celulas)


def leituras_da_estacao(codigo: str, inicio: datetime, fim: datetime,
                        fuso: ZoneInfo = config.FUSO_MS) -> pd.DataFrame | None:
    if _do_banco():
        cadastro = _estacoes_do_banco(so_em_operacao=False)
        return _leituras_do_banco(cadastro[cadastro["CD_ESTACAO"] == codigo], inicio, fim, fuso).get(codigo)
    return inmet.baixar_dados_estacao(codigo, inicio, fim, fuso)


def leituras_do_estado(inicio: datetime, fim: datetime, uf: str = config.UF,
                       fuso: ZoneInfo = config.FUSO_MS) -> list[tuple[pd.Series, pd.DataFrame]]:
    if _do_banco():
        do_estado = estacoes(uf)
        print(f"✅ Encontradas {len(do_estado)} estações em {uf} (no banco)")
        coletados, sem_dados = _por_estacao(do_estado, inicio, fim, fuso)
        inmet.resumir_coleta(len(do_estado), len(coletados), sem_dados, [])
        return coletados
    return inmet.baixar_estacoes(inicio, fim, uf=uf, fuso=fuso)


def leituras_de_apoio(recorte: config.Recorte, lon_celulas, lat_celulas, inicio: datetime,
                      fim: datetime, fuso: ZoneInfo = config.FUSO_MS) -> list[tuple[pd.Series, pd.DataFrame]]:
    if _do_banco():
        try:
            vizinhas = estacoes_de_apoio(recorte, lon_celulas, lat_celulas)
            if vizinhas.empty:
                return []
            coletados, sem_dados = _por_estacao(vizinhas, inicio, fim, fuso)
        except banco.ErroBanco as erro:
            print(f"⚠️ Sem as estações vizinhas ({erro}); a borda sai só com as do estado.")
            return []
        estados = ", ".join(vizinhas["SG_ESTADO"].value_counts().index)
        print(f"🧭 {len(vizinhas)} estações vizinhas para a borda ({estados}), do banco: {len(coletados)} com dados"
              + (f", {len(sem_dados)} sem" if sem_dados else ""))
        return coletados
    return inmet.baixar_apoio(recorte, lon_celulas, lat_celulas, inicio, fim, fuso=fuso)


# =====================================================
# O CEMADEN
# =====================================================
def do_cemaden(nomes) -> list[str]:
    # As estações do CEMADEN numa lista que junta as duas redes, como a dos mapas de chuva
    return [nome for nome in nomes if isinstance(nome, str) and nome.startswith(PREFIXO_CEMADEN)]


def _nome_cemaden(municipio, nome: str) -> str:
    # O nome sozinho não diz onde a estação fica ("Centro", "Escola"), e Campo Grande tem quatro
    return f"{PREFIXO_CEMADEN}{municipio} ({nome})" if isinstance(municipio, str) and municipio else \
        f"{PREFIXO_CEMADEN}{nome}"


def estacoes_cemaden(uf: str = config.UF) -> pd.DataFrame:
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_ESTACOES_CEMADEN)
    with _conexao() as conexao:
        cadastro = banco.ler_cemaden_estacoes(conexao, uf)
    cadastro = cadastro.sort_values(["municipio", "nome", "codigo"], kind="stable", na_position="last")
    tabela = pd.DataFrame({
        "CD_ESTACAO": cadastro["codigo"], "DC_NOME": cadastro["nome"], "SG_ESTADO": cadastro["uf"],
        "VL_LATITUDE": cadastro["latitude"], "VL_LONGITUDE": cadastro["longitude"],
        "DT_INICIO_OPERACAO": cadastro["instalada_em"],   # sem fuso declarado, como a PED manda
        # A parada fica na lista: num período de antes da parada, ela tem leitura
        "CD_SITUACAO": cemaden.esta_parada(cadastro).map(SITUACOES_CEMADEN),
        "Estação": [_nome_cemaden(municipio, nome) for municipio, nome in zip(cadastro["municipio"], cadastro["nome"])],
    })
    return tabela.reset_index(drop=True)


def chuva_cemaden(estacoes: pd.DataFrame, inicio: datetime, fim: datetime,
                  fuso: ZoneInfo = config.FUSO_MS) -> list[tuple[pd.Series, pd.DataFrame]]:
    # Como leituras_do_estado, para as estações pedidas (de estacoes_cemaden): uma tabela por
    # estação, com uma linha por hora cheia dos dias UTC de inicio a fim. A leitura entra na hora
    # que termina na hora cheia seguinte: a das 13:40 na das 14:00, como a leitura do INMET das 14:00
    # é a chuva das 13:00 às 14:00. A hora sem leitura fica sem dado, e não seca: a estação parada
    # não manda nada. A estação sem leitura nenhuma no período fica de fora
    if estacoes.empty or not _do_banco():
        return []
    primeiro, ultimo = _primeira_e_ultima_hora(inicio, fim)
    with _conexao() as conexao:
        # (primeiro − 1 h, último]: as leituras que caem nas horas de primeiro a último
        lidas = banco.ler_cemaden_chuva(conexao, primeiro - timedelta(hours=1), ultimo, list(estacoes["CD_ESTACAO"]))
    por_hora = {}
    if not lidas.empty:
        lidas = lidas.assign(dt_utc=lidas["leitura_utc"].dt.ceil("h"))
        somas = lidas.groupby(["estacao", "dt_utc"])["chuva"].sum(min_count=1).round(cemaden.CASAS_DA_CHUVA)
        por_hora = {codigo: serie.droplevel("estacao") for codigo, serie in somas.groupby(level="estacao")}
    horas = pd.DataFrame({"dt_utc": pd.date_range(primeiro, ultimo, freq="h")})
    coletados, sem_dados = [], []
    for _, estacao in estacoes.iterrows():
        dela = por_hora.get(estacao["CD_ESTACAO"])
        if dela is None:
            sem_dados.append(estacao["Estação"])
            continue
        dados = horas.merge(dela.rename("CHUVA").reset_index(), on="dt_utc", how="left")
        coletados.append((estacao, _com_a_estacao(dados, estacao, fuso)))
    print(f"🌧️ CEMADEN: {len(coletados)} de {len(estacoes)} estações com leitura no período"
          + (f"; sem leitura ({len(sem_dados)}): {', '.join(sem_dados)}" if sem_dados else ""))
    return coletados


# =====================================================
# A ANA
# =====================================================
PREFIXO_ANA = config.PREFIXO_ANA
COLUNAS_ESTACOES_ANA = ["CD_ESTACAO", "DC_NOME", "SG_ESTADO", "VL_LATITUDE", "VL_LONGITUDE", "VL_ALTITUDE",
                        "DT_INICIO_OPERACAO", "CD_SITUACAO", "TIPO", "MUNICIPIO", "RIO", "BACIA", "SUB_BACIA",
                        "AREA_DRENAGEM", "OPERADORA", "RESPONSAVEL", "Estação"]
FLUVIOMETRICA = "Fluviometrica"
# As siglas que ficam em maiúsculas no nome: PCH e UHE (as hidrelétricas), PZ (os piezômetros do
# SGB-CPRM, que medem a água subterrânea e têm pluviômetro), a rodovia (MT-738), o estado (/PR)
SIGLAS_ANA = {"PCH", "UHE", "CGH", "PZ", "SGB", "CPRM", "BR", "MS", "MT", "GO", "MG", "SP", "PR",
              "I", "II", "III", "IV"}


def do_ana(nomes) -> list[str]:
    return [nome for nome in nomes if isinstance(nome, str) and nome.startswith(PREFIXO_ANA)]


def _como_nome(texto) -> str:
    # A ANA escreve em maiúsculas: "PCH PORTO DAS PEDRAS BARRAMENTO" → "PCH Porto das Pedras Barramento"
    formatado = inmet.formatar_nome_estacao(" ".join(str(texto).replace("_", " ").split()))
    return re.sub(r"[^\W\d_]+", lambda palavra: palavra[0].upper() if palavra[0].upper() in SIGLAS_ANA
                  else palavra[0], formatado)


def _nome_ana(municipio, nome) -> str:
    # Como no CEMADEN, "Município (Nome)"; quando o nome já diz o município ("COXIM", "LADÁRIO (BASE
    # NAVAL)", "PZ_NIOAQUE"), só o nome
    nome = _como_nome(nome)
    if not isinstance(municipio, str) or not municipio.strip() \
            or re.search(rf"\b{re.escape(retiradas.sem_acento(municipio))}\b", retiradas.sem_acento(nome)):
        return f"{PREFIXO_ANA}{nome}"
    # Sem parênteses dentro dos parênteses: "Pousada Taiamã (Ex-Porto Jofre)" → "Pousada Taiamã, Ex-Porto Jofre"
    return f"{PREFIXO_ANA}{_como_nome(municipio)} ({re.sub(r'\s*\(([^)]*)\)', r', \1', nome)})"


def estacoes_ana(uf: str | None = None) -> pd.DataFrame:
    # As telemétricas do cadastro com alguma leitura no banco (a faixa inteira, ou só as de uma UF). O
    # código que nunca mandou nada fica de fora: o pluviométrico da estação de dois códigos, a de mesmo
    # nome que parou antes de 2015. Os códigos vão como texto, como os do INMET e os do CEMADEN
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_ESTACOES_ANA)
    with _conexao() as conexao:
        cadastro = banco.ler_ana_estacoes(conexao, uf, com_leitura=True)
    nomes = [_nome_ana(municipio, nome) for municipio, nome in zip(cadastro["municipio"], cadastro["nome"])]
    # Ainda assim há nome repetido: as duas fluviométricas de Ponte São Domingos, a 2 km uma da outra
    vezes = Counter(nomes)
    nomes = [f"{nome} · {codigo}" if vezes[nome] > 1 else nome for nome, codigo in zip(nomes, cadastro["codigo"])]
    tabela = pd.DataFrame({
        "CD_ESTACAO": cadastro["codigo"].astype(str), "DC_NOME": cadastro["nome"].map(_como_nome),
        "SG_ESTADO": cadastro["uf"], "VL_LATITUDE": cadastro["latitude"], "VL_LONGITUDE": cadastro["longitude"],
        "VL_ALTITUDE": cadastro["altitude"],
        "DT_INICIO_OPERACAO": cadastro["telemetrica_desde"],   # sem fuso, na hora de Brasília
        "CD_SITUACAO": cadastro["operando"].map({True: "Operante", False: "Parada"}),
        "TIPO": cadastro["tipo"], "MUNICIPIO": cadastro["municipio"].map(_como_nome, na_action="ignore"),
        "RIO": cadastro["rio"].map(_como_nome, na_action="ignore"), "BACIA": cadastro["bacia"],
        "SUB_BACIA": cadastro["sub_bacia"], "AREA_DRENAGEM": cadastro["area_drenagem"],
        "OPERADORA": cadastro["operadora"], "RESPONSAVEL": cadastro["responsavel"], "Estação": nomes,
    })
    return tabela.sort_values(["Estação"], key=lambda nome: nome.map(retiradas.sem_acento), kind="stable") \
        .reset_index(drop=True)


COLUNAS_COTAS_DE_REFERENCIA = ["CD_ESTACAO", "NOME", "RIO", "ORDEM", "ESTIAGEM", "ALERTA", "EMERGENCIA"]


def cotas_de_referencia() -> pd.DataFrame:
    # As cotas de estiagem, alerta e emergência das fluviométricas que a equipe acompanha (pedido de
    # 07/12/2026), na ordem do quadro "Nível dos rios", com o código em texto, como em estacoes_ana
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_COTAS_DE_REFERENCIA)
    with _conexao() as conexao:
        lidas = banco.ler_ana_cotas_de_referencia(conexao)
    tabela = lidas.rename(columns=str.upper).rename(columns={"CODIGO": "CD_ESTACAO"})
    tabela["CD_ESTACAO"] = tabela["CD_ESTACAO"].astype(str)
    for coluna in ("NOME", "RIO"):
        tabela[coluna] = tabela[coluna].map(lambda texto: texto.strip() if isinstance(texto, str) and texto.strip()
                                            else None)
    return tabela[COLUNAS_COTAS_DE_REFERENCIA].reset_index(drop=True)


def ana_sem_pluviometro(dias: int = config.ANA_SEM_PLUVIOMETRO_DIAS) -> set[str]:
    # Os códigos (como texto, os de estacoes_ana) das telemétricas cuja chuva nunca passou de 0,0 mm,
    # com leitura dela em `dias` dias ou mais: réguas sem pluviômetro, que ficam fora dos mapas da chuva
    if not _do_banco():
        return set()
    with _conexao() as conexao:
        return {str(codigo) for codigo in banco.ler_ana_sem_chuva(conexao, dias)}


def chuva_ana(estacoes: pd.DataFrame, inicio: datetime, fim: datetime,
              fuso: ZoneInfo = config.FUSO_MS) -> list[tuple[pd.Series, pd.DataFrame]]:
    # Como chuva_cemaden, para as estações pedidas (de estacoes_ana): uma tabela por estação, com uma
    # linha por hora cheia dos dias UTC de inicio a fim, e a chuva da hora que termina nela. A hora
    # sem leitura boa fica sem dado. Fica de fora a estação sem chuva no período: a fluviométrica sem
    # pluviômetro, o código pluviométrico cuja série vem no fluviométrico, a que parou
    if estacoes.empty or not _do_banco():
        return []
    primeiro, ultimo = _primeira_e_ultima_hora(inicio, fim)
    with _conexao() as conexao:
        # (primeiro − 1 h, último]: as leituras que caem nas horas de primeiro a último
        lidas = banco.ler_ana_chuva_por_hora(conexao, primeiro - timedelta(hours=1), ultimo,
                                             [int(codigo) for codigo in estacoes["CD_ESTACAO"]])
    por_hora = {codigo: dela.set_index("hora_utc")["chuva"] for codigo, dela in lidas.groupby("codigo")}
    horas = pd.DataFrame({"dt_utc": pd.date_range(primeiro, ultimo, freq="h")})
    coletados = []
    for _, estacao in estacoes.iterrows():
        dela = por_hora.get(int(estacao["CD_ESTACAO"]))
        if dela is None or dela.isna().all():
            continue
        dados = horas.merge(dela.rename("CHUVA").rename_axis("dt_utc").reset_index(), on="dt_utc", how="left")
        coletados.append((estacao, _com_a_estacao(dados, estacao, fuso)))
    print(f"🌧️ ANA: {len(coletados)} de {len(estacoes)} estações com chuva no período")
    return coletados


def rio_ana(estacoes: pd.DataFrame, inicio: datetime, fim: datetime,
            fuso: ZoneInfo = config.FUSO_MS) -> list[tuple[pd.Series, pd.DataFrame]]:
    # A cota (cm) e a vazão (m³/s) das fluviométricas pedidas, leitura a leitura (de 15 em 15 minutos
    # ou de hora em hora, como cada uma manda), de (inicio, fim]. A leitura que a ANA não dá como boa
    # fica sem dado. A pluviométrica fica de fora: a cota dos piezômetros (PZ) é a da água no subsolo
    if estacoes.empty or not _do_banco():
        return []
    fluviometricas = estacoes[estacoes["TIPO"] == FLUVIOMETRICA]
    if fluviometricas.empty:
        return []
    with _conexao() as conexao:
        lidas = banco.ler_ana_leituras(conexao, inicio, fim, [int(codigo) for codigo in fluviometricas["CD_ESTACAO"]])
    for medida in ("cota", "vazao"):
        lidas[medida] = lidas[medida].where(lidas[f"{medida}_situacao"].eq(ana.BOA).fillna(False).astype(bool))
    lidas = lidas.dropna(subset=["cota", "vazao"], how="all")
    por_estacao = dict(tuple(lidas.groupby("codigo")))
    coletados = []
    for _, estacao in fluviometricas.iterrows():
        dela = por_estacao.get(int(estacao["CD_ESTACAO"]))
        if dela is None:
            continue
        dados = pd.DataFrame({"dt_utc": dela["leitura_utc"].to_numpy(), "COTA": dela["cota"].to_numpy(),
                              "VAZAO": dela["vazao"].to_numpy()})
        dados["dt_utc"] = pd.to_datetime(dados["dt_utc"], utc=True)
        coletados.append((estacao, _com_a_estacao(dados, estacao, fuso)))
    print(f"🌊 ANA: {len(coletados)} de {len(fluviometricas)} fluviométricas com cota ou vazão no período")
    return coletados


def tem_ana() -> bool:
    # Os rios só vêm do banco, que o coletor da ANA enche: lendo das APIs, a página Rios não aparece
    return _do_banco()


# =====================================================
# OS RAIOS DO GOES (GLM)
# =====================================================
COLUNAS_RAIOS_RECENTES = ["hora_utc", "longitude", "latitude"]
COLUNAS_RAIOS_POR_CELULA = ["lon_celula", "lat_celula", "flashes"]
COLUNAS_COBERTURA_RAIOS = ["hora_utc", "arquivos", "sem_arquivo", "flashes", "pontos"]
COLUNAS_CELULAS_DO_CIRCULO = ["lon_celula", "lat_celula", "faixa", "flashes", "mais_novo"]


def tem_raios() -> bool:
    return _do_banco()


def raios_recentes(desde: datetime, ate: datetime) -> tuple[pd.DataFrame, pd.Timestamp | None]:
    # Os flashes de [desde, ate) na caixa do estado, e o arquivo processado mais novo: até ele, o
    # GLM está no banco (o tempo real chega com ~40 s de atraso)
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_RAIOS_RECENTES), None
    with _conexao() as conexao:
        return banco.ler_raios_recentes(conexao, desde, ate), banco.ultimo_arquivo_do_glm(conexao, desde)


def raios_da_caixa(desde: datetime, ate: datetime) -> pd.DataFrame:
    # Os flashes de [desde, ate) na caixa do estado: um quadro da linha do tempo do Agora
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_RAIOS_RECENTES)
    with _conexao() as conexao:
        return banco.ler_raios_recentes(conexao, desde, ate)


def ultimo_do_glm(desde: datetime) -> pd.Timestamp | None:
    # O arquivo processado mais novo do GLM desde então: até ele, os flashes estão no banco
    if not _do_banco():
        return None
    with _conexao() as conexao:
        return banco.ultimo_arquivo_do_glm(conexao, desde)


def celulas_do_circulo(desde: datetime, ate: datetime, idades: list[int]) -> pd.DataFrame:
    # Os flashes de [desde, ate) no círculo de Campo Grande e fora da caixa do estado, por célula de
    # 0,1° e faixa de idade
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_CELULAS_DO_CIRCULO)
    with _conexao() as conexao:
        return banco.ler_celulas_do_circulo(conexao, desde, ate, idades)


def raios_do_circulo(desde: datetime, ate: datetime) -> pd.DataFrame:
    # Os flashes de [desde, ate) no círculo inteiro, um a um (para o PNG do boletim)
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_RAIOS_RECENTES)
    with _conexao() as conexao:
        return banco.ler_raios_do_circulo(conexao, desde, ate)


def raios_do_periodo(inicio: datetime, fim: datetime) -> tuple[pd.DataFrame, pd.DataFrame]:
    # A soma dos flashes de cada célula de 0,1° nas horas de (início, fim], e a cobertura das horas
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_RAIOS_POR_CELULA), pd.DataFrame(columns=COLUNAS_COBERTURA_RAIOS)
    with _conexao() as conexao:
        return banco.ler_raios_por_celula(conexao, inicio, fim), banco.cobertura_dos_raios(conexao, inicio, fim)


def pontos_de_raios(hora: datetime) -> pd.DataFrame:
    # Os flashes de dentro do estado da hora que termina em `hora`, um a um (a raios_glm_pontos)
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_RAIOS_RECENTES)
    with _conexao() as conexao:
        return banco.ler_pontos_de_raios(conexao, hora)


def pontos_do_periodo(inicio: datetime, fim: datetime) -> pd.DataFrame:
    # Os flashes de dentro do estado das horas de (início, fim]: a hora da contagem (o fim dela), a
    # longitude e a latitude
    if not _do_banco():
        return pd.DataFrame(columns=COLUNAS_RAIOS_RECENTES)
    with _conexao() as conexao:
        return banco.ler_pontos_do_periodo(conexao, inicio, fim)


# Os dias pedidos pela página Raios: o painel lê com a conexão de leitura e põe na fila com a de
# gravação dos coletores (decisão de 03/12/2026), só para isso
PEDIDO_PENDENTE = (banco.NA_FILA, banco.BUSCANDO)
PEDIDO_PRONTO, PEDIDO_FALHOU = banco.PRONTO, banco.FALHOU


def pedidos_de_raios(dias) -> tuple[pd.DataFrame, dict]:
    # Os pedidos dos dias (e dos outros dias pedidos junto com os que ainda não terminaram) e, dos que
    # estão sendo buscados, quantos arquivos de 20 s já entraram
    with _conexao() as conexao:
        pedidos = banco.pedidos_glm(conexao, dias, com_os_lotes=True)
        buscando = pedidos.loc[pedidos["situacao"] == banco.BUSCANDO, "dia"]
        return pedidos, banco.arquivos_dos_dias_da_glm_rt(conexao, buscando)


def pedir_raios(dias) -> int:
    try:
        with _conectar_para_gravar() as conexao:
            return banco.pedir_dias_glm(conexao, dias)
    except psycopg.Error as erro:
        motivo = str(erro).strip().splitlines()[0] if str(erro).strip() else type(erro).__name__
        raise banco.ErroBanco(f"falha ao gravar o pedido: {motivo}") from None


def alcance_dos_raios() -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    # A primeira e a última hora contadas (pelo fim delas)
    if not _do_banco():
        return None, None
    with _conexao() as conexao:
        return banco.alcance_dos_raios(conexao)


# =====================================================
# A PREVISÃO
# =====================================================
# Os conjuntos de pontos têm o nome do banco: "grade" e "estacao"
def origem_da_previsao() -> str:
    return "o banco" if _do_banco() else "o Open-Meteo"


def modelos_da_previsao() -> tuple[str, ...]:
    # Os de hora em hora (o MONAN, de 3 em 3). O MONAN só vem do banco: quem lê o CPTEC é o coletor
    return (*config.MODELOS_PREVISAO, config.MODELO_MONAN) if _do_banco() else config.MODELOS_PREVISAO


def pontos_da_grade(modelo: str | None = None) -> pd.DataFrame:
    # O MONAN fica na grade dele, de 0,1°; os do Open-Meteo, na do coletor ou na da busca sob demanda
    if modelo == config.MODELO_MONAN:
        return openmeteo.pontos_da_grade(passo=config.GRADE_MONAN)
    return openmeteo.pontos_da_grade(passo=config.GRADE_PREVISAO_BANCO if _do_banco() else config.GRADE_PREVISAO)


def pontos_da_grade_semanal() -> pd.DataFrame:
    return openmeteo.pontos_da_grade(passo=config.GRADE_PREVISAO)   # a do coletor e a do painel são a mesma


def rodadas_da_previsao(conjunto: str, modelos: tuple[str, ...]) -> dict[str, datetime]:
    if _do_banco():
        with _conexao() as conexao:
            guardadas = banco.rodadas_guardadas(conexao, conjunto)
        return {modelo: guardadas[modelo].to_pydatetime() for modelo in modelos if modelo in guardadas}
    return openmeteo.rodadas(modelos)


# De quantas horas antes pode ser a rodada que completa o começo do dia: a anterior, e a de antes dela se
# a anterior não foi guardada
RODADAS_DE_ANTES = (12, 24)


def _com_o_comeco_do_dia(conexao: psycopg.Connection, conjunto: str, tabela: pd.DataFrame) -> pd.DataFrame:
    # O MONAN começa na hora da rodada: a das 12Z só tem hoje das 08:00 em diante, e sem o dia inteiro não
    # há o acumulado de hoje até dia nenhum. As horas de antes vêm da rodada anterior dele, como o
    # Open-Meteo já faz nos outros modelos. O banco fica como veio: isto é só na leitura
    if tabela.empty:
        return tabela
    modelo, rodada = tabela["modelo"].iloc[0], tabela["rodada_utc"].iloc[0]
    for horas in RODADAS_DE_ANTES:
        anterior = banco.ler_previsao(conexao, conjunto, modelo, rodada - timedelta(hours=horas), ate=rodada)
        if not anterior.empty:
            break
    else:
        return tabela
    anterior = anterior[anterior["ponto"].isin(tabela["ponto"].unique())].assign(rodada_utc=rodada)
    na_rodada = anterior["hora_prevista_utc"] == rodada
    # Na hora da rodada a chuva é vazia (o acumulado do modelo começa ali): vale a que a anterior previu
    chuva = tabela["ponto"].map(anterior[na_rodada].set_index("ponto")["chuva"])
    tabela = tabela.assign(chuva=tabela["chuva"].where(tabela["hora_prevista_utc"] != rodada,
                                                       tabela["chuva"].fillna(chuva)))
    return (pd.concat([anterior[~na_rodada], tabela], ignore_index=True)
            .sort_values(["ponto", "hora_prevista_utc"], ignore_index=True))


def previsao(conjunto: str, pontos: pd.DataFrame, modelo: str, rodada: datetime | None) -> pd.DataFrame:
    if _do_banco():
        with _conexao() as conexao:
            tabela = banco.ler_previsao(conexao, conjunto, modelo, rodada)
            if modelo == config.MODELO_MONAN:
                tabela = _com_o_comeco_do_dia(conexao, conjunto, tabela)
        return tabela[tabela["ponto"].isin(pontos["ponto"])].reset_index(drop=True)
    return openmeteo.buscar(pontos, (modelo,))


def rodada_das_semanas(conjunto: str) -> datetime | None:
    if _do_banco():
        with _conexao() as conexao:
            rodada = banco.rodadas_semanais_guardadas(conexao, conjunto).get(config.MODELO_SEMANAS)
        return None if rodada is None else rodada.to_pydatetime()
    return openmeteo.rodadas((config.MODELO_SEMANAS,))[config.MODELO_SEMANAS]


def semanas(conjunto: str, pontos: pd.DataFrame, rodada: datetime | None) -> pd.DataFrame:
    if _do_banco():
        with _conexao() as conexao:
            tabela = banco.ler_semanas(conexao, conjunto, rodada)
        return tabela[tabela["ponto"].isin(pontos["ponto"])].reset_index(drop=True)
    return openmeteo.buscar_semanas(pontos)


# =====================================================
# A FONTE "BANCO"
# =====================================================
def _conectar() -> psycopg.Connection:
    return banco.conectar("leitura")


def _conectar_para_gravar() -> psycopg.Connection:
    return banco.conectar("gravacao")


@contextmanager
def _conexao() -> Iterator[psycopg.Connection]:
    try:
        with _conectar() as conexao:
            yield conexao
    except psycopg.Error as erro:
        motivo = str(erro).strip().splitlines()[0] if str(erro).strip() else type(erro).__name__
        raise banco.ErroBanco(f"falha ao ler o banco: {motivo}") from None


def _estacoes_do_banco(so_em_operacao: bool = True) -> pd.DataFrame:
    with _conexao() as conexao:
        cadastro = banco.ler_estacoes(conexao)
    # Na ordem da lista do INMET, pelo nome: é ela que desempata os rankings dos produtos
    cadastro = cadastro.sort_values(["nome", "codigo"], kind="stable")
    # As colunas da lista do INMET que o painel e os produtos usam
    tabela = pd.DataFrame({
        "CD_ESTACAO": cadastro["codigo"], "DC_NOME": cadastro["nome"], "SG_ESTADO": cadastro["uf"],
        "VL_LATITUDE": cadastro["latitude"], "VL_LONGITUDE": cadastro["longitude"],
        "VL_ALTITUDE": cadastro["altitude"], "CD_SITUACAO": cadastro["situacao"],
        "DT_INICIO_OPERACAO": cadastro["inicio_operacao"],   # a página "Localização Estações" mostra
    })
    if so_em_operacao:   # como o inmet.listar_estacoes: só as que a lista dá como operantes
        tabela = tabela[tabela["CD_SITUACAO"].fillna("").str.strip().str.casefold() == inmet.SITUACAO_OPERANTE]
    tabela = tabela.assign(Estação=tabela["DC_NOME"].map(inmet.formatar_nome_estacao))
    return tabela.reset_index(drop=True)


def _primeira_e_ultima_hora(inicio: datetime, fim: datetime) -> tuple[pd.Timestamp, pd.Timestamp]:
    # As horas dos dias UTC inteiros, de inicio a fim, como na consulta por estação do INMET
    primeiro = pd.Timestamp(inicio.astimezone(config.FUSO_UTC).date(), tz="UTC")
    return primeiro, pd.Timestamp(fim.astimezone(config.FUSO_UTC).date(), tz="UTC") + pd.Timedelta(hours=23)


def _com_a_estacao(dados: pd.DataFrame, estacao: pd.Series, fuso: ZoneInfo) -> pd.DataFrame:
    # As colunas da tabela do INMET que dizem de qual estação e de qual hora é cada linha
    return dados.assign(CD_ESTACAO=estacao["CD_ESTACAO"], DC_NOME=estacao["DC_NOME"], UF=estacao["SG_ESTADO"],
                        VL_LATITUDE=estacao["VL_LATITUDE"], VL_LONGITUDE=estacao["VL_LONGITUDE"],
                        DT_MEDICAO=dados["dt_utc"].dt.strftime("%Y-%m-%d"),
                        HR_MEDICAO=dados["dt_utc"].dt.strftime("%H%M"),
                        dt_local=dados["dt_utc"].dt.tz_convert(fuso))


def _leituras_do_banco(estacoes: pd.DataFrame, inicio: datetime, fim: datetime,
                       fuso: ZoneInfo) -> dict[str, pd.DataFrame]:
    # Como a consulta por estação do INMET: os dias UTC inteiros, de inicio a fim, com uma linha
    # por hora, mesmo as que não chegaram (vazias). A estação sem nenhuma leitura fica de fora.
    primeiro, ultimo = _primeira_e_ultima_hora(inicio, fim)
    if estacoes.empty:
        return {}
    with _conexao() as conexao:
        lidas = banco.ler_inmet(conexao, primeiro - timedelta(hours=1), ultimo, list(estacoes["CD_ESTACAO"]))
    horas = pd.DataFrame({"dt_utc": pd.date_range(primeiro, ultimo, freq="h")})
    medidas = {coluna: coluna.upper() for coluna in [*banco.COLUNAS_INMET, *banco.COLUNAS_INMET_EXTRAS]}
    resultado = {}
    for estacao in estacoes.itertuples(index=False):
        dela = lidas[lidas["estacao"] == estacao.CD_ESTACAO]
        if dela.empty:
            continue
        dados = horas.merge(dela.drop(columns="estacao").rename(columns={"hora_utc": "dt_utc", **medidas}),
                            on="dt_utc", how="left")
        dados = dados.assign(CD_ESTACAO=estacao.CD_ESTACAO, DC_NOME=estacao.DC_NOME, UF=estacao.SG_ESTADO,
                             VL_LATITUDE=estacao.VL_LATITUDE, VL_LONGITUDE=estacao.VL_LONGITUDE,
                             DT_MEDICAO=dados["dt_utc"].dt.strftime("%Y-%m-%d"),
                             HR_MEDICAO=dados["dt_utc"].dt.strftime("%H%M"),
                             dt_local=dados["dt_utc"].dt.tz_convert(fuso))
        resultado[estacao.CD_ESTACAO] = dados
    return resultado


def _por_estacao(estacoes: pd.DataFrame, inicio: datetime, fim: datetime,
                 fuso: ZoneInfo) -> tuple[list[tuple[pd.Series, pd.DataFrame]], list[str]]:
    lidas = _leituras_do_banco(estacoes, inicio, fim, fuso)
    coletados, sem_dados = [], []
    for _, estacao in estacoes.iterrows():
        dados = lidas.get(estacao["CD_ESTACAO"])
        if dados is None:
            sem_dados.append(estacao["Estação"])
        else:
            coletados.append((estacao, dados))
    return coletados, sem_dados
