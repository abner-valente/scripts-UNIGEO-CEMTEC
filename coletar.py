"""Os coletores do banco da UNIGEO: buscam nas APIs e gravam no PostgreSQL.

Feitos para o Agendador de Tarefas do Windows, pelo servidor\\coletar.bat, e rodam também à mão:

    python coletar.py esquema                        # cria as tabelas que faltam (na instalação, e quando o esquema mudar)
    python coletar.py inmet                          # de hora em hora: o cadastro e os últimos 3 dias
    python coletar.py inmet --extras                 # uma vez por dia: a sensação térmica, a bateria e o processador
    python coletar.py inmet --revisar 30             # uma vez por semana: os últimos 30 dias, com as correções do INMET
    python coletar.py inmet --historico 2018-01-01   # uma vez só: as horas desde a data, retomando de onde parou
    python coletar.py inmet --historico 2018-01-01 --ate 2018-12-31   # só um trecho (o último dia entra inteiro)
    python coletar.py previsao                       # de hora em hora: as rodadas novas dos modelos, do EC46 e do MONAN
    python coletar.py cemaden                        # de hora em hora: o cadastro e os últimos 3 dias dos pluviômetros
    python coletar.py cemaden --historico 2015-03-01 # uma vez só: os dias desde a data, retomando de onde parou
    python coletar.py raios                          # de 10 em 10 minutos: a contagem dos raios do GOES por hora e célula
    python coletar.py glm                            # a cada minuto: os flashes do GOES, do bucket da NOAA para a glm_rt
    python coletar.py glm --dia 2026-11-26           # quando precisar: um dia de MS inteiro, só o que falta (pode repetir)
    python coletar.py glm --pedidos                  # a cada minuto: os dias pedidos pela página Raios do painel
    python coletar.py ana                            # de hora em hora: o que a ANA gravou nas telemétricas desde a última leitura
    python coletar.py ana --cadastro                 # uma vez por dia: as telemétricas de MS e dos vizinhos perto da divisa
    python coletar.py ana --historico 2015-01-01     # uma vez só: de hoje para trás até a data, retomando de onde parou
    python coletar.py ana --historico 2020-12-31 --ate 2015-01-01   # de 31/12/2020 para trás (as datas em qualquer ordem)

A conexão é a BANCO_GRAVACAO do .env, no schema BANCO_SCHEMA (padrão: climageo). Com --teste
(`python coletar.py inmet --teste`), é a BANCO_TESTE, no schema climageo_teste, que os testes
apagam e recriam: para experimentar sem tocar no banco de verdade.

Sai com código 1 quando o banco ou alguma consulta falham, para o Agendador marcar a execução.
A carga do histórico pode ser interrompida com Ctrl+C e retomada com o mesmo comando; se a conexão
com o banco cair no meio dela, ela reconecta e retoma sozinha.
O plano está em docs/plano_arquitetura.md (passos 4 e 5).
"""
import argparse
import sys
import time
from datetime import datetime, timedelta, timezone

import psycopg

from modulos import (ana, banco, cemaden, coletor_ana, coletor_cemaden, coletor_glm, coletor_inmet, coletor_previsao,
                     coletor_raios, config, glm, inmet)

SCHEMA_DE_TESTE = "climageo_teste"
# A carga do histórico leva horas sem ninguém olhando (~22 a do INMET, ~8 a do CEMADEN, ~4 a da
# ANA). Se a conexão cair (o servidor derruba a parada por 10 minutos, e a API pode demorar isso numa
# fase ruim; a máquina pode dormir), ela reconecta e retoma pelo que falta, até tantas vezes
RECONEXOES_NO_HISTORICO = 5
ESPERA_PARA_RECONECTAR = 60    # segundos
# Com a API fora do ar, a carga do histórico espera e retoma sozinha, por até 2 horas
ESPERAS_COM_A_API_FORA = 8
ESPERA_COM_A_API_FORA = 15 * 60   # segundos


def _saida_em_utf8() -> None:
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="replace")


def ler_data(texto: str) -> datetime:
    for formato in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(texto, formato).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    raise argparse.ArgumentTypeError(f"data inválida: {texto!r} (use AAAA-MM-DD ou DD/MM/AAAA)")


def dias_positivos(texto: str) -> int:
    if not texto.isdigit() or int(texto) < 1:
        raise argparse.ArgumentTypeError(f"número de dias inválido: {texto!r}")
    return int(texto)


def argumentos(linha: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Coletores do banco da UNIGEO.")
    comum = argparse.ArgumentParser(add_help=False)
    comum.add_argument("--teste", action="store_true",
                       help=f"grava no {SCHEMA_DE_TESTE}, com a conexão BANCO_TESTE, e não no banco de verdade")
    trabalhos = parser.add_subparsers(dest="trabalho", required=True)
    trabalhos.add_parser("esquema", parents=[comum], help="cria as tabelas que faltam (banco/esquema.sql)")
    do_inmet = trabalhos.add_parser("inmet", parents=[comum],
                                    help="as leituras das estações do INMET (de hora em hora)")
    modo = do_inmet.add_mutually_exclusive_group()
    modo.add_argument("--extras", action="store_true",
                      help="a sensação térmica, a bateria e o processador, por estação (uma vez por dia)")
    modo.add_argument("--revisar", type=dias_positivos, metavar="DIAS",
                      help="rebusca os últimos DIAS dias, para o banco receber o que o INMET corrigiu "
                           "(uma vez por semana, 30 dias)")
    modo.add_argument("--historico", type=ler_data, metavar="DATA",
                      help="as horas desde DATA (UTC), pulando as que já estão no banco")
    do_inmet.add_argument("--ate", type=ler_data, metavar="DATA",
                          help="com --historico: até o fim do dia DATA (UTC), inclusive (padrão: agora)")
    trabalhos.add_parser("previsao", parents=[comum],
                         help="as rodadas das 00Z e 12Z dos modelos e o EC46, do Open-Meteo, e as do MONAN, do "
                              "CPTEC (de hora em hora)")
    do_cemaden = trabalhos.add_parser("cemaden", parents=[comum],
                                      help="a chuva dos pluviômetros do CEMADEN no estado (de hora em hora)")
    do_cemaden.add_argument("--historico", type=ler_data, metavar="DATA",
                            help="os dias desde DATA (UTC), pulando os que já estão no banco")
    do_cemaden.add_argument("--ate", type=ler_data, metavar="DATA",
                            help="com --historico: até o dia DATA (UTC), inclusive (padrão: hoje)")
    trabalhos.add_parser("raios", parents=[comum],
                         help="a contagem dos raios do GOES (GLM) no estado, por hora e célula de 0,1° "
                              "(de 10 em 10 minutos)")
    do_glm = trabalhos.add_parser("glm", parents=[comum],
                                  help="os flashes do GLM do GOES-19 a até 1.500 km de Campo Grande, do bucket da "
                                       "NOAA para a glm_rt: a hora corrente e a anterior (a cada minuto)")
    modo_glm = do_glm.add_mutually_exclusive_group()
    modo_glm.add_argument("--pedidos", action="store_true",
                          help="em vez do tempo real, os dias pedidos pela página Raios do painel, um por vez "
                               "(a cada minuto)")
    modo_glm.add_argument("--dia", type=ler_data, action="append", metavar="DATA",
                        help="em vez do tempo real, o dia DATA inteiro, no horário de MS (das 00h às 24h), só os "
                             "arquivos que faltam; pode repetir: --dia 2026-11-26 --dia 2026-11-27")
    do_ana = trabalhos.add_parser("ana", parents=[comum],
                                  help="as leituras das telemétricas da ANA em MS e na faixa da divisa (de hora em hora)")
    modo_ana = do_ana.add_mutually_exclusive_group()
    modo_ana.add_argument("--cadastro", action="store_true",
                          help=f"o inventário de MS e dos vizinhos, com as telemétricas a até {config.FAIXA_ANA_KM:g} km "
                               "da divisa (uma vez por dia)")
    modo_ana.add_argument("--historico", type=ler_data, metavar="DATA",
                          help="os dias entre DATA e o --ate (dias de Brasília; as duas datas em qualquer ordem), "
                               "do mais novo para o mais antigo, pulando os que já estão no banco")
    do_ana.add_argument("--ate", type=ler_data, metavar="DATA",
                        help="com --historico: a outra ponta do período, inclusive (padrão: hoje)")
    opcoes = parser.parse_args(linha)
    if getattr(opcoes, "ate", None) and not opcoes.historico:
        parser.error("--ate só vale com --historico")
    return opcoes


def _primeira_linha(erro: Exception) -> str:
    texto = str(erro).strip()
    return texto.splitlines()[0] if texto else type(erro).__name__


def carregar_historico(papel: str, schema: str, carga, api: str = "o INMET",
                       sob_demanda: bool = False) -> coletor_inmet.Coleta:
    # carga(conexao) é a carga do histórico de um coletor, que pula o que já está no banco. Com
    # sob_demanda (a da ANA), a carga recebe como abrir a conexão (banco.Conectar) e só abre para ler e
    # gravar: a conexão aberta aqui ficaria parada enquanto a API responde, e o servidor a derrubaria
    total = coletor_inmet.Coleta()
    quedas = esperas = 0
    while True:
        try:
            if sob_demanda:
                coleta = carga(lambda: banco.conectar(papel, schema=schema))
            else:
                with banco.conectar(papel, schema=schema) as conexao:
                    coleta = carga(conexao)
        except (banco.ErroBanco, psycopg.OperationalError) as erro:
            quedas += 1
            if quedas > RECONEXOES_NO_HISTORICO:
                raise
            print(f"⚠️ A conexão com o banco caiu ({_primeira_linha(erro)}). Reconectando em "
                  f"{ESPERA_PARA_RECONECTAR} s para retomar de onde parou ({quedas}/{RECONEXOES_NO_HISTORICO})...")
            time.sleep(ESPERA_PARA_RECONECTAR)
            continue
        total.somar(coleta)
        # As horas que falharam antes voltam a ser pedidas na retomada: valem as falhas da última volta
        total.falhas, total.interrompida = coleta.falhas, coleta.interrompida
        if not coleta.interrompida:
            return total
        esperas += 1
        if esperas > ESPERAS_COM_A_API_FORA:
            print(f"❌ {api[:1].upper()}{api[1:]} seguiu fora do ar. Rode de novo mais tarde; a carga retoma de "
                  "onde parou.")
            return total
        print(f"⏸️ Tento de novo em {ESPERA_COM_A_API_FORA // 60} min ({esperas}/{ESPERAS_COM_A_API_FORA})...",
              flush=True)
        time.sleep(ESPERA_COM_A_API_FORA)


def executar(opcoes: argparse.Namespace) -> int:
    if opcoes.trabalho == "inmet" and config.TOKEN_INMET in ("", config.TOKEN_EXEMPLO):
        print("❌ O token do INMET não está configurado no .env (modelo: .env.example).")
        return 1
    if opcoes.trabalho == "cemaden" and not (config.CEMADEN_EMAIL and config.CEMADEN_SENHA):
        print("❌ A conta da PED do CEMADEN não está configurada no .env (CEMADEN_EMAIL e CEMADEN_SENHA; "
              "modelo: .env.example).")
        return 1
    if opcoes.trabalho == "ana" and not (config.ANA_IDENTIFICADOR and config.ANA_SENHA):
        print("❌ A conta do HidroWebService da ANA não está configurada no .env (ANA_IDENTIFICADOR e ANA_SENHA; "
              "modelo: .env.example).")
        return 1
    papel, schema = ("teste", SCHEMA_DE_TESTE) if opcoes.teste else ("gravacao", config.BANCO_SCHEMA)
    try:
        if opcoes.trabalho == "inmet" and opcoes.historico:
            # --ate é o último dia, inteiro: até a 00:00 do dia seguinte, que fecha a última hora dele
            ate = opcoes.ate + timedelta(days=1) if opcoes.ate else None
            carga = lambda conexao: coletor_inmet.carregar_historico(conexao, opcoes.historico, ate)
            return 1 if carregar_historico(papel, schema, carga).falhas else 0
        if opcoes.trabalho == "cemaden" and opcoes.historico:
            ate = opcoes.ate.date() if opcoes.ate else None
            carga = lambda conexao: coletor_cemaden.carregar_historico(conexao, opcoes.historico.date(), ate)
            return 1 if carregar_historico(papel, schema, carga, "a PED").falhas else 0
        if opcoes.trabalho == "ana" and opcoes.historico:
            ate = opcoes.ate.date() if opcoes.ate else None
            carga = lambda conectar: coletor_ana.carregar_historico(conectar, opcoes.historico.date(), ate)
            return 1 if carregar_historico(papel, schema, carga, "a ANA", sob_demanda=True).falhas else 0
        # A previsão e a ANA abrem a conexão só para ler e gravar: entre uma coisa e outra elas esperam a
        # API, e o servidor derruba a conexão parada
        conectar = lambda: banco.conectar(papel, schema=schema)
        if opcoes.trabalho == "previsao":
            coleta = coletor_previsao.coletar(conectar)
            return 1 if coleta.falhas else 0
        if opcoes.trabalho == "ana":
            feito = (coletor_ana.atualizar_cadastro(conectar) if opcoes.cadastro
                     else coletor_ana.coletar_ultimas(conectar))
            return 1 if feito.falhas else 0
        with banco.conectar(papel, schema=schema) as conexao:
            if opcoes.trabalho == "esquema":
                banco.criar_esquema(conexao)
                print(f"✅ Esquema conferido no schema {schema}: as tabelas que faltavam foram criadas.")
                return 0
            if opcoes.trabalho == "raios":
                coletor_raios.coletar(conexao)
                return 0
            if opcoes.trabalho == "glm":
                if opcoes.pedidos:
                    coleta = coletor_glm.atender_pedidos(conexao)
                elif opcoes.dia:
                    coleta = coletor_glm.coletar_dias(conexao, [dia.date() for dia in opcoes.dia])
                else:
                    coleta = coletor_glm.coletar(conexao)
                return 1 if coleta.falhas else 0
            if opcoes.trabalho == "cemaden":
                coleta = coletor_cemaden.coletar_ultimos(conexao)
            elif opcoes.extras:
                coleta = coletor_inmet.coletar_extras(conexao)
            elif opcoes.revisar:
                coleta = coletor_inmet.revisar(conexao, opcoes.revisar)
            else:
                coleta = coletor_inmet.coletar_ultimas(conexao)
    except (banco.ErroBanco, psycopg.Error) as erro:
        print(f"❌ Banco: {erro}")
        return 1
    except inmet.ErroINMET as erro:
        print(f"❌ INMET: {erro}")
        return 1
    except cemaden.ErroCEMADEN as erro:
        print(f"❌ CEMADEN: {erro}")
        return 1
    except glm.ErroGLM as erro:
        print(f"❌ GLM: {erro}")
        return 1
    except ana.ErroANA as erro:
        print(f"❌ ANA: {erro}")
        return 1
    return 1 if coleta.falhas else 0


def main(linha: list[str] | None = None) -> int:
    _saida_em_utf8()
    try:
        return executar(argumentos(linha))
    except KeyboardInterrupt:
        print("\n⏹️ Interrompido. O que já foi gravado fica no banco; o trecho que estava no meio é "
              "desfeito. Rodando o mesmo comando, a carga do histórico retoma de onde parou.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
