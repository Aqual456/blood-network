@echo off
cd /d "%~dp0"
if exist "D:\Docker\Docker\resources\bin\docker.exe" set "PATH=D:\Docker\Docker\resources\bin;%PATH%"
set "COMPOSE_FILE=docker-compose.yml;docker-compose.kafka.yml;docker-compose.messaging.yml"
docker compose stop
pause
