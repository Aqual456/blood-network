@echo off
rem Builds and starts Blood Network in Docker, then opens it. Safe to run again at any time.
cd /d "%~dp0"
title Blood Network
echo Blood Network start > start-log.txt
if exist "D:\Docker\Docker\resources\bin\docker.exe" set "PATH=D:\Docker\Docker\resources\bin;%PATH%"
rem Everything together: core, Kafka, n8n and the local inbox.
set "COMPOSE_FILE=docker-compose.yml;docker-compose.kafka.yml;docker-compose.messaging.yml"
where docker >nul 2>&1 || (echo Docker Desktop is not installed. Run install-docker.bat first. & echo NO DOCKER >> start-log.txt & pause & exit /b 1)

rem Docker runs as you, but D:\Docker was created by the administrator. Give your account the data folder only.
if exist "D:\Docker\Docker\Docker Desktop.exe" if not exist "D:\Docker\data" (
  echo Windows will ask for permission to create D:\Docker\data. Press Yes.
  powershell -NoProfile -Command "try { Start-Process cmd.exe -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList ('/c mkdir D:\Docker\data & icacls D:\Docker\data /grant '+[char]34+$env:USERDOMAIN+'\'+$env:USERNAME+':(OI)(CI)F'+[char]34) } catch { $_.Exception.Message }" >> start-log.txt 2>&1
)
if exist "D:\Docker\Docker\Docker Desktop.exe" if not exist "D:\Docker\data" (echo NO DATA FOLDER >> start-log.txt & echo Permission was not given. Run this again and press Yes. & timeout /t 30 & exit /b 1)

docker info >nul 2>&1 && goto ready
echo Starting Docker Desktop...
if exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
if exist "D:\Docker\Docker\Docker Desktop.exe" start "" "D:\Docker\Docker\Docker Desktop.exe"
set /a tries=0
:wait
timeout /t 5 /nobreak >nul
docker info >nul 2>&1 && goto ready
set /a tries+=1
if %tries% lss 48 goto wait
echo Docker did not start within 4 minutes. Open Docker Desktop, read its message, then run this again.
docker info >> start-log.txt 2>&1
pause
exit /b 1

:ready
echo Docker is running. The first build downloads about 4 GB and can take 10 minutes or more.
docker version >> start-log.txt 2>&1
docker compose build >> start-log.txt 2>&1 || goto failed
echo Built. Starting the services...
docker compose up -d --wait web worker kafka n8n mailpit >> start-log.txt 2>&1 || goto failed
docker compose ps -a >> start-log.txt 2>&1
echo STARTED OK >> start-log.txt
echo.
echo Blood Network is running at http://localhost:3000
echo   Email:    admin@bloodnet.example
echo   Password: Demo-Bl00d-Network
echo n8n:   http://localhost:5678  (same sign-in)
echo Inbox: http://localhost:8025
echo Run stop.bat to stop it. Your data is kept.
start "" http://localhost:3000
pause
exit /b 0

:failed
docker compose ps -a >> start-log.txt 2>&1
docker compose logs --tail 60 >> start-log.txt 2>&1
echo FAILED >> start-log.txt
echo Something went wrong. The details are in start-log.txt
pause
exit /b 1
