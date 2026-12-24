@echo off
rem Runs all automated tests in a throw-away container, on the separate database bloodnet_test.
rem Your demo data is not touched. Needs the project running (start.bat).
cd /d "%~dp0"
title Blood Network tests
if exist "D:\Docker\Docker\resources\bin\docker.exe" set "PATH=D:\Docker\Docker\resources\bin;%PATH%"
set "COMPOSE_FILE=docker-compose.yml;docker-compose.kafka.yml;docker-compose.messaging.yml"
set "LOG=test-log.txt"
echo Tests > %LOG%
docker compose up -d --wait db >> %LOG% 2>&1 || goto failed
echo Installing the test tools, then running the tests. About 3 minutes...
docker run --rm --network blood-network_default -v "%~dp0backend:/src:ro" -w /src -e BN_TEST_HOST=db:5432 -e PYTHONDONTWRITEBYTECODE=1 python:3.12-slim sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check -r requirements-dev.txt && python -m pytest -q -p no:cacheprovider" >> %LOG% 2>&1 || goto failed
echo TESTS PASSED >> %LOG%
findstr "passed" %LOG%
timeout /t 60
exit /b 0
:failed
echo TESTS FAILED >> %LOG%
echo Something failed. See test-log.txt
timeout /t 60
exit /b 1
