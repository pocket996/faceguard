@echo off
setlocal
cd /d "%~dp0"
set "APP_PYTHON=.venv\Scripts\python.exe"
if not exist "%APP_PYTHON%" if /i "%CONDA_DEFAULT_ENV%"=="faceguard" set "APP_PYTHON=%CONDA_PREFIX%\python.exe"
if not exist "%APP_PYTHON%" (
    for %%I in (conda.exe) do if not "%%~$PATH:I"=="" (
        for %%J in ("%%~$PATH:I") do set "APP_PYTHON=%%~dpJ..\envs\faceguard\python.exe"
    )
)
if exist "%APP_PYTHON%" (
    "%APP_PYTHON%" run_app.py %*
) else (
    py -3 run_app.py %*
)
if errorlevel 1 pause
