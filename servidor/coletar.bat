@echo off
REM Roda um coletor do banco (coletar.py) no servidor Windows da unidade.
REM
REM Feito para o Agendador de Tarefas do Windows, uma tarefa para cada trabalho:
REM   coletar.bat inmet               de hora em hora, aos 50 minutos (leva ~75 s): as estacoes
REM                                   mandam a leitura da hora ao longo de uns 40 minutos
REM   coletar.bat inmet --extras      todo dia, as 03:00 (leva ~10 min)
REM   coletar.bat inmet --revisar 30  todo domingo, a 01:05 (leva ~13 min): as correcoes do INMET
REM   coletar.bat previsao            de hora em hora, aos 15 minutos (leva ate ~11 min)
REM   coletar.bat cemaden             de hora em hora, aos 5 minutos (leva ~20 s): os pluviometros
REM   coletar.bat raios               de 10 em 10 minutos (leva poucos segundos): a contagem dos
REM                                   raios do GOES, sem API, so no banco; apaga da glm_rt os
REM                                   flashes com mais de 30 dias, ja contados
REM   coletar.bat glm                 a cada minuto (leva poucos segundos): os flashes do GOES, do
REM                                   bucket da NOAA para a glm_rt
REM   coletar.bat glm --pedidos       a cada minuto (sem pedido, poucos segundos; ~10 min por dia
REM                                   pedido): os dias que o painel pediu na pagina Raios
REM   coletar.bat ana                 de hora em hora, aos 35 minutos (leva ~1 a 2 min): as
REM                                   telemetricas da ANA em MS e perto da divisa
REM   coletar.bat ana --cadastro      todo dia, as 04:10: o inventario da ANA (~45 MB)
REM As do INMET nunca devem rodar juntas: somadas, passariam das 100 consultas por minuto que o
REM INMET aceita de cada endereco. Os extras (03:00) e a revisao (01:05) terminam antes da execucao
REM de hora em hora seguinte, aos 50 minutos. O servidor\criar_tarefas.ps1 cria todas.
REM Em todas, "Executar estando o usuario conectado ou nao" e "Nao iniciar uma nova instancia"
REM (o padrao), para uma execucao demorada nao se sobrepor a seguinte. Tambem roda com dois
REM cliques, para testar.
REM
REM A saida vai para logs\coletor_<trabalho>.log (logs\coletor_inmet.log,
REM logs\coletor_inmet_extras.log, logs\coletor_inmet_revisao.log, logs\coletor_previsao.log,
REM logs\coletor_cemaden.log, logs\coletor_raios.log, logs\coletor_glm.log, logs\coletor_glm_pedidos.log,
REM logs\coletor_ana.log e
REM logs\coletor_ana_cadastro.log), porque pelo Agendador ninguem ve a janela. As
REM cargas do historico, que rodam uma vez so, e melhor rodar a mao, num terminal:
REM python coletar.py inmet --historico 2018-01-01
REM python coletar.py cemaden --historico 2015-03-01
REM python coletar.py ana --historico 2015-01-01
REM python coletar.py raios      (a primeira vez, ~20 min: conta o historico do GLM que ja esta no banco)
REM python coletar.py glm --dia 2026-11-26   (um dia do GLM que ficou para tras, ~10 min)

setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
    echo Ambiente virtual nao encontrado em %CD%\.venv
    echo Crie com: py -3.14 -m venv .venv
    echo e instale as dependencias com: .venv\Scripts\python.exe -m pip install -r requirements.txt
    exit /b 1
)

if "%~1"=="" (
    echo Diga o trabalho: coletar.bat inmet, coletar.bat previsao, coletar.bat cemaden, coletar.bat raios, coletar.bat glm ou coletar.bat ana
    exit /b 1
)
if not exist "logs" mkdir "logs"
set PYTHONUTF8=1

set "LOG=logs\coletor_%~1.log"
if /i "%~2"=="--extras" set "LOG=logs\coletor_%~1_extras.log"
if /i "%~2"=="--revisar" set "LOG=logs\coletor_%~1_revisao.log"
if /i "%~2"=="--cadastro" set "LOG=logs\coletor_%~1_cadastro.log"
if /i "%~2"=="--pedidos" set "LOG=logs\coletor_%~1_pedidos.log"
echo [%date% %time%] coletar.py %* >> "%LOG%"
".venv\Scripts\python.exe" coletar.py %* >> "%LOG%" 2>&1

REM Devolve o codigo de saida do coletor: 1 quando o banco ou alguma consulta falharam, e o
REM Agendador mostra a execucao como falha
exit /b %ERRORLEVEL%
