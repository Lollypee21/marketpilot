@echo off
title MarketPilot
cd /d %~dp0
echo Working folder: %CD%
if not exist "app.py" (
  echo.
  echo ERROR: app.py is not in this folder.
  echo Move this .bat file into the inner folder that contains app.py,
  echo the one inside Downloads\marketpilot\marketpilot, and try again.
  pause
  exit /b 1
)
if not exist ".streamlit" mkdir ".streamlit"
if exist "config.toml" copy /y "config.toml" ".streamlit\config.toml" >nul
set PY=python
if exist "..\venv\Scripts\python.exe" set PY=..\venv\Scripts\python.exe
echo.
echo Starting MarketPilot with: %PY%
echo If the browser does not open by itself, go to http://localhost:8501
echo.
%PY% -m streamlit run app.py
echo.
echo MarketPilot stopped. If you saw an error above, screenshot it and send it to me.
pause
