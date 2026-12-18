@echo off
rem Tangirala Terminal - opens the live board; starts the local gateway first if it is not running.
title Tangirala Terminal
cd /d "%~dp0"
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8730/api/v1/health -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
if %errorlevel%==0 (
  start "" "http://127.0.0.1:8730/tt"
  exit /b 0
)
if not exist "apps\web\dist\tangirala.html" (
  pushd apps\web
  call npm run build
  popd
)
start "" cmd /c "timeout /t 10 >nul & start "" http://127.0.0.1:8730/tt"
cd services\api
echo Tangirala Terminal -^> http://127.0.0.1:8730/tt   (close this window to stop)
uv run python -m nexus.main
