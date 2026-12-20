@echo off
chcp 65001 >nul
setlocal

rem Переход в каталог проекта (путь может содержать пробелы и кириллицу)
cd /d "%~dp0"

set "PYTHON=.venv\Scripts\python.exe"

if not exist "%PYTHON%" (
    echo.
    echo [ОШИБКА] Не найдено виртуальное окружение: %PYTHON%
    echo Создайте окружение командой: python -m venv .venv
    echo.
    pause
    exit /b 1
)

if not exist "main.py" (
    echo.
    echo [ОШИБКА] В каталоге проекта нет main.py
    echo.
    pause
    exit /b 1
)

title J.A.R.V.I.S. v0.1
"%PYTHON%" "main.py" %*

set "EXITCODE=%ERRORLEVEL%"
echo.
echo Работа завершена (код %EXITCODE%).
pause
exit /b %EXITCODE%
