@echo off
rem Downloads Docker Desktop from docker.com and installs it, with its data, on drive D:.
rem It does not accept Docker's terms for you: Docker Desktop shows them on first start.
setlocal
cd /d "%~dp0"
title Install Docker Desktop on D:
set "LOG=%~dp0install-docker-log.txt"
set "DIR=D:\Docker"
rem Creating D:\Docker needs administrator rights, which only the installer gets. Download here instead.
set "GET=%~dp0_downloads"
set "EXE=%GET%\DockerDesktopInstaller.exe"
echo Install log > "%LOG%"
ver >> "%LOG%"
powershell -NoProfile -Command "'RAM GB: ' + [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,1); 'Virtualization in firmware: ' + (Get-CimInstance Win32_Processor).VirtualizationFirmwareEnabled; 'Hypervisor running: ' + (Get-CimInstance Win32_ComputerSystem).HypervisorPresent" >> "%LOG%" 2>&1
if exist "%DIR%\Docker\Docker Desktop.exe" (echo Docker is already installed in %DIR%\Docker & echo ALREADY INSTALLED >> "%LOG%" & timeout /t 20 & exit /b 0)
if not exist "%GET%" mkdir "%GET%"

rem A finished download is reused; its signature is checked again below.
if exist "%GET%\complete.txt" if exist "%EXE%" goto verify
echo Downloading Docker Desktop from desktop.docker.com, about 600 MB...
set "CURLERR=%TEMP%\bn-curl.txt"
curl.exe -fL --retry 5 --retry-delay 3 --stderr "%CURLERR%" -o "%EXE%" "https://desktop.docker.com/win/main/amd64/Docker%%20Desktop%%20Installer.exe"
if errorlevel 1 (echo DOWNLOAD FAILED >> "%LOG%" & findstr /b /c:"curl:" "%CURLERR%" >> "%LOG%" & curl.exe --version >> "%LOG%" & curl.exe -sSI -m 20 https://desktop.docker.com/ >> "%LOG%" 2>&1 & curl.exe -sSI -m 20 https://www.microsoft.com/ >> "%LOG%" 2>&1 & echo The download failed. Check the internet connection and run this again. & timeout /t 20 & exit /b 1)
echo DOWNLOADED >> "%LOG%"
echo done > "%GET%\complete.txt"
:verify

echo Checking the publisher's signature...
powershell -NoProfile -Command "$s=Get-AuthenticodeSignature -LiteralPath '%EXE%'; 'Signature: '+$s.Status+' | '+$s.SignerCertificate.Subject | Out-File -Append -Encoding ascii '%LOG%'; if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'O=\"?Docker Inc'){exit 1}"
if errorlevel 1 (echo BAD SIGNATURE >> "%LOG%" & echo The file is not correctly signed by Docker Inc. Nothing was installed. & timeout /t 20 & exit /b 1)

echo Installing to %DIR%. Windows will ask for permission: press Yes.
start "" /wait "%EXE%" install --backend=wsl-2 --installation-dir=%DIR%\Docker --wsl-default-data-root=%DIR%\data
echo Installer exit code %errorlevel% >> "%LOG%"
if exist "%DIR%\Docker\Docker Desktop.exe" (echo INSTALLED OK >> "%LOG%" & echo Installed. Now run start.bat.) else (call :why & echo NOT INSTALLED >> "%LOG%" & echo The installation did not finish.)
pause
exit /b

:why
rem Docker writes its own reasons here
for %%F in ("%LOCALAPPDATA%\Docker\install-log.txt" "%PROGRAMDATA%\DockerDesktop\install-log.txt" "%PROGRAMDATA%\DockerDesktop\install-log-admin.txt") do if exist %%F (
  echo ---- %%F >> "%LOG%"
  powershell -NoProfile -Command "Get-Content -LiteralPath '%%~F' -Tail 45" >> "%LOG%" 2>&1
)
echo ---- WSL >> "%LOG%"
powershell -NoProfile -Command "[Console]::OutputEncoding=[Text.Encoding]::Unicode; (wsl.exe --version) -join [Environment]::NewLine; (wsl.exe -l -v) -join [Environment]::NewLine" >> "%LOG%" 2>&1
echo ---- Registered install >> "%LOG%"
reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Docker Desktop" >> "%LOG%" 2>&1
exit /b
