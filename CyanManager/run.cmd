@echo off
rem CyanManager from a fresh clone: run (the tray) or run COMMAND...
rem The first run makes .venv and installs; later runs again only when pyproject.toml changed.
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    py -3.14 -c "" >nul 2>&1 || (echo CyanManager needs Python 3.14: py -3.14 not found 1>&2 & exit /b 1)
    py -3.14 -m venv .venv || exit /b 1
)
fc /b pyproject.toml .venv\pyproject.installed >nul 2>&1
if errorlevel 1 (
    .venv\Scripts\python -m pip install -e ".[dev]" || exit /b 1
    copy /y pyproject.toml .venv\pyproject.installed >nul
)
if "%~1"=="" (
    .venv\Scripts\python -m cyanmanager tray
) else (
    .venv\Scripts\python -m cyanmanager %*
)
