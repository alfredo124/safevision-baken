@echo off
rem Backend con HTTPS en el puerto 8000 (necesario para la camara del celular u otro equipo).
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
rem Crea el certificado, o lo renueva si cambio la IP de este PC (otra red, datos del celular).
rem Si quedo abierto un backend anterior (otra ventana o una sesion que no se cerro), el puerto 8000 esta
rem ocupado y el nuevo no puede arrancar: se ofrece cerrarlo.
set "PID_OCUPADO="
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /R /C:":8000 .*LISTENING"') do set "PID_OCUPADO=%%p"
if defined PID_OCUPADO (
  echo.
  echo [AVISO] El puerto 8000 ya lo usa otro proceso ^(PID %PID_OCUPADO%^), probablemente un backend anterior.
  tasklist /FI "PID eq %PID_OCUPADO%" /FO LIST | findstr /B "Nombre Image"
  choice /C SN /M "Cerrarlo y continuar"
  if errorlevel 2 exit /b 1
  taskkill /PID %PID_OCUPADO% /F >nul
  timeout /t 1 /nobreak >nul
)
python tools\crear_certificado.py --si-cambia || (echo [ERROR] No se pudo crear el certificado & pause & exit /b 1)
echo Backend HTTPS: https://localhost:8000   (otros equipos: https://IP-DE-ESTE-PC:8000)
echo Si cambias de red, cierra y vuelve a abrir este archivo y despues el del frontend.
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --ssl-keyfile certs\safevision.key --ssl-certfile certs\safevision.crt
pause
