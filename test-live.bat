@echo off
rem Proves Kafka and n8n for real, including stopping each of them while work goes on.
cd /d "%~dp0"
title Blood Network live tests
if exist "D:\Docker\Docker\resources\bin\docker.exe" set "PATH=D:\Docker\Docker\resources\bin;%PATH%"
set "COMPOSE_FILE=docker-compose.yml;docker-compose.kafka.yml;docker-compose.messaging.yml"
set "LOG=live-test-log.txt"
echo Live tests > %LOG%
echo Starting everything...
docker compose up -d --build --wait web worker kafka n8n mailpit >> %LOG% 2>&1 || goto failed
echo ==== kafka >> %LOG%
echo Kafka 1 of 3: normal operation
docker compose exec -T api python -m labs.kafka_live before >> %LOG% 2>&1
echo Kafka 2 of 3: stopping it while hospitals reserve blood
docker compose stop kafka >> %LOG% 2>&1
docker compose exec -T api python -m labs.kafka_live outage >> %LOG% 2>&1
echo Kafka 3 of 3: starting it again
docker compose start kafka >> %LOG% 2>&1
docker compose exec -T api python -m labs.kafka_live after >> %LOG% 2>&1
echo ==== n8n >> %LOG%
echo n8n 1 of 3: real messages into a real inbox
docker compose exec -T api python -m labs.messages_live before >> %LOG% 2>&1
echo n8n 2 of 3: stopping it while emergencies are sent
docker compose stop n8n >> %LOG% 2>&1
docker compose exec -T api python -m labs.messages_live outage >> %LOG% 2>&1
echo n8n 3 of 3: starting it again
docker compose start n8n >> %LOG% 2>&1
docker compose exec -T api python -m labs.messages_live after >> %LOG% 2>&1
echo ==== service logs >> %LOG%
docker compose logs --tail 25 worker n8n kafka >> %LOG% 2>&1
echo TEST FINISHED >> %LOG%
findstr /b "PASS FAIL PHASE" %LOG%
timeout /t 90
exit /b 0
:failed
docker compose ps -a >> %LOG% 2>&1
docker compose logs --tail 60 n8n kafka worker api mailpit >> %LOG% 2>&1
echo TEST FINISHED - could not start >> %LOG%
echo Could not start. See live-test-log.txt
timeout /t 90
exit /b 1
