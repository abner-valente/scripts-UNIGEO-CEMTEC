"""Na nuvem, o painel só tem o que está em `app/requirements.txt`.

Este teste existe por causa de um app fora do ar: a aba de risco importa a regra do produto, o
produto carrega `modulos/excel.py` junto, e o `openpyxl` não estava declarado. Na máquina de
quem programa nada disso aparece — lá o venv tem as dependências dos dois lados.

A verificação roda num processo à parte porque o pytest já importou meio mundo antes: é preciso
ver o que os módulos do painel puxam **sozinhos**. E mesmo no processo novo conta só o que entrou
depois do import do painel: o Python carrega coisas ao iniciar, antes de qualquer linha nossa.
No 3.10 o setuptools vem instalado e tem um `.pth` que se importa a cada inicialização — o teste
acusava `setuptools` como dependência do painel, e passou de 30/09 a 01/10/2026 vermelho na CI
por isso, sem nenhuma dependência faltando de verdade.
"""
import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
REQUISITOS = RAIZ / "app" / "requirements.txt"

# Os módulos do painel que a tela importa. O explorador.py fica de fora: importá-lo executa a
# página inteira, que precisa do Streamlit rodando. O comum.py e as páginas de app/paginas/ entram:
# no import eles só definem.
MODULOS = ["animacao", "camadas", "chuva", "comum", "dados", "previsao", "qualidade", "rios", "risco", "servicos",
           "superficie", "variaveis",
           *(f"paginas.{caminho.stem}" for caminho in sorted((RAIZ / "app" / "paginas").glob("*.py"))
             if caminho.stem != "__init__")]
# As páginas e o que elas dividem: o explorador.py, o comum.py e, com a divisão da v0.6.0, o app/paginas/
PAGINAS = [RAIZ / "app" / "explorador.py", RAIZ / "app" / "comum.py", *sorted((RAIZ / "app" / "paginas").glob("*.py"))]

ESPIAO = f"""
import importlib
import sys
sys.path.insert(0, {str(RAIZ)!r})
antes = set(sys.modules)
for nome in {MODULOS!r}:
    importlib.import_module("app." + nome)
novos = set(sys.modules) - antes
import importlib.metadata as meta
mapa = meta.packages_distributions()
carregados = {{nome.split(".")[0] for nome in novos}}
pacotes = {{dist for nome in carregados if nome not in sys.stdlib_module_names
           for dist in mapa.get(nome, [])}}
print("\\n".join(sorted(pacotes)))
"""


def normalizar(nome: str) -> str:
    return re.sub(r"[-_.]+", "-", nome).lower()


def declarados() -> set[str]:
    import importlib.metadata as meta

    nomes = set()
    for linha in REQUISITOS.read_text(encoding="utf-8").splitlines():
        limpa = linha.split("#")[0].strip()
        if not limpa:
            continue
        nome = normalizar(re.split(r"[<>=!~\s\[]", limpa)[0])
        nomes.add(nome)
        # "pacote[extra]" declara também o que o extra traz (o psycopg[binary] traz o psycopg-binary)
        pedidos = re.search(r"\[([^\]]*)\]", limpa)
        if pedidos:
            extras = {extra.strip() for extra in pedidos.group(1).split(",")}
            for exigencia in meta.requires(nome) or []:
                if any(f'extra == "{extra}"' in exigencia for extra in extras):
                    nomes.add(normalizar(re.split(r"[<>=!;\s\[]", exigencia.strip())[0]))
    return nomes


def com_as_dependencias(pacotes: set[str]) -> set[str]:
    import importlib.metadata as meta

    vistos, fila = set(), list(pacotes)
    while fila:
        atual = normalizar(fila.pop())
        if atual in vistos:
            continue
        vistos.add(atual)
        try:
            exigencias = meta.requires(atual) or []
        except meta.PackageNotFoundError:
            continue
        for exigencia in exigencias:
            if "extra ==" in exigencia:      # só vem se alguém pedir o extra; não vem sozinho
                continue
            fila.append(re.split(r"[<>=!;\s\[]", exigencia.strip())[0])
    return vistos


def test_o_painel_declara_tudo_o_que_seus_modulos_importam():
    espiao = subprocess.run([sys.executable, "-c", ESPIAO], capture_output=True, text=True)
    assert espiao.returncode == 0, espiao.stderr

    carregados = {normalizar(linha) for linha in espiao.stdout.split() if linha}
    cobertos = com_as_dependencias(declarados())
    faltando = sorted(carregados - cobertos)

    assert not faltando, (f"o painel importa {faltando} e não os declara em app/requirements.txt "
                          "— na nuvem isso derruba a página inteira")


def test_a_regra_do_risco_arrasta_o_escritor_de_planilha():
    assert "openpyxl" in declarados()


def das_paginas() -> list[ast.Module]:
    return [ast.parse(caminho.read_text(encoding="utf-8")) for caminho in PAGINAS]


def test_todo_cache_resource_tem_teto_de_entradas():
    sem_teto = [
        no.name
        for arvore in das_paginas() for no in ast.walk(arvore) if isinstance(no, ast.FunctionDef)
        for enfeite in no.decorator_list
        if isinstance(enfeite, ast.Call) and ast.unparse(enfeite.func).endswith("cache_resource")
        and not any(chave.arg == "max_entries" for chave in enfeite.keywords)
    ]

    assert not sem_teto, f"@st.cache_resource sem max_entries: {', '.join(sem_teto)}"


def test_as_partes_que_se_atualizam_sozinhas_seguem_fragmentos():
    # As contagens e o gráfico do Agora da página Raios e o corpo do Mapa de camadas se refazem a cada
    # minuto sem refazer a página. Uma função posta entre o decorador e o corpo levaria o fragmento
    # para ela (aconteceu em 30/11/2026, com a máscara da data). Os quadros das linhas do tempo com
    # play viram fragmento na hora (st.fragment(quadro, run_every=...)), com o ritmo do play; o corpo
    # do Mapa de camadas também, desde que ganhou a linha do tempo (04/12/2026)
    nos = [no for arvore in das_paginas() for no in ast.walk(arvore)]

    fragmentos = {no.name for no in nos if isinstance(no, ast.FunctionDef)
                  for enfeite in no.decorator_list if "fragment" in ast.unparse(enfeite)}
    na_hora = {no.args[0].id for no in nos if isinstance(no, ast.Call)
               and ast.unparse(no.func).endswith("fragment") and no.args and isinstance(no.args[0], ast.Name)}

    assert {"cartoes_do_agora", "grafico_do_agora"} <= fragmentos
    assert {"quadro_do_agora", "quadro_dos_pontos", "corpo_das_camadas"} <= na_hora


def _do_escopo(funcao: ast.AST):
    # Os nós da própria função, sem descer nas funções, lambdas e classes de dentro (que têm escopo seu)
    fila = list(ast.iter_child_nodes(funcao))
    while fila:
        no = fila.pop()
        yield no
        if not isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            fila.extend(ast.iter_child_nodes(no))


@pytest.mark.parametrize("caminho", sorted((RAIZ / "app").rglob("*.py")),
                         ids=lambda caminho: caminho.relative_to(RAIZ / "app").as_posix())
def test_nenhuma_funcao_esconde_uma_funcao_do_modulo_que_ela_chama(caminho):
    # O explorador.py não é importado pelos testes, e um `grafico = grafico(dados)` dentro de uma
    # função faz do nome uma variável local: a chamada dá UnboundLocalError na tela (a régua das
    # séries temporais caiu assim em 30/11/2026). Desde a divisão da v0.6.0 a função chamada pode vir
    # de outro módulo (o `grafico` vem do comum.py): o nome importado conta como do módulo
    arvore = ast.parse(caminho.read_text(encoding="utf-8"))
    do_modulo = {no.name for no in arvore.body if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef))}
    do_modulo |= {apelido.asname or apelido.name for no in arvore.body if isinstance(no, ast.ImportFrom)
                  for apelido in no.names}
    escondidas = []
    for funcao in ast.walk(arvore):
        if not isinstance(funcao, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        nos = list(_do_escopo(funcao))
        globais = {nome for no in nos if isinstance(no, ast.Global) for nome in no.names}
        locais = {no.id for no in nos if isinstance(no, ast.Name) and isinstance(no.ctx, ast.Store)} - globais
        escondidas += [f"{funcao.name} (linha {no.lineno}): {no.func.id}" for no in nos
                       if isinstance(no, ast.Call) and isinstance(no.func, ast.Name)
                       and no.func.id in locais & do_modulo]

    assert not escondidas, f"variável local com o nome de uma função do módulo que a função chama: {escondidas}"
