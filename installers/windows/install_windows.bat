@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ========================================================
echo   Macro Data Agent - Windows Kurulumu (Windows 10 / 11)
echo ========================================================
echo.

set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
    if !errorlevel!==0 set "PY_CMD=py -3"
)
if "%PY_CMD%"=="" (
    where python >nul 2>&1
    if %errorlevel%==0 (
        python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
        if !errorlevel!==0 set "PY_CMD=python"
    )
)
if "%PY_CMD%"=="" (
    echo [HATA] Python 3.11 veya uzeri bulunamadi!
    echo Lutfen https://www.python.org/downloads/windows/ adresinden Python kurun
    echo ve kurulumda "Add python.exe to PATH" kutusunu isaretleyin.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Sanal ortam (.venv) olusturuluyor...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [HATA] .venv olusturulamadi.
        pause
        exit /b 1
    )
)

echo [2/4] Paket ve bagimliliklar yukleniyor...
call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pip
pip install -e .
if errorlevel 1 (
    echo [HATA] Bagimlilik kurulumu basarisiz oldu.
    pause
    exit /b 1
)

echo.
echo [3/4] Tek Kilitli Guvenli Klasor Belirleme:
set /p WORKSPACE_DIR="Hangi klasoru guvenli calisma klasoru yapmak istersiniz? [Arayuzde secmek icin Enter]: "
if "%WORKSPACE_DIR%"=="" (
    set "WORKSPACE_DIR=%USERPROFILE%\DataAgentWorkspace"
    .venv\Scripts\macro-agent.exe init --workspace "!WORKSPACE_DIR!" --pending-onboarding
) else (
    .venv\Scripts\macro-agent.exe init --workspace "!WORKSPACE_DIR!" --pending-onboarding
)

echo [4/4] Windows komutu ('data_agent') ve Masaustu kisayolu olusturuluyor...
set "LOCAL_BIN=%USERPROFILE%\.local\bin"
if not exist "%LOCAL_BIN%" mkdir "%LOCAL_BIN%"
(
    echo @echo off
    echo "%~dp0.venv\Scripts\data_agent.exe" %%*
) > "%LOCAL_BIN%\data_agent.cmd"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$bin = '%LOCAL_BIN%';" ^
  "$cur = [Environment]::GetEnvironmentVariable('Path','User');" ^
  "if (-not $cur) { $cur = '' };" ^
  "if (($cur -split ';') -notcontains $bin) { [Environment]::SetEnvironmentVariable('Path', ($cur.TrimEnd(';') + ';' + $bin).TrimStart(';'), 'User') };" ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$lnk = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\Data Agent.lnk');" ^
  "$lnk.TargetPath = '%~dp0data_agent.bat';" ^
  "$lnk.WorkingDirectory = '%~dp0';" ^
  "$lnk.Description = 'Kurumsal Finansal Istihbarat Ajanı';" ^
  "$lnk.Save();" ^
  "$sm = [Environment]::GetFolderPath('Programs') + '\Data Agent.lnk';" ^
  "$lnk2 = $ws.CreateShortcut($sm);" ^
  "$lnk2.TargetPath = '%~dp0data_agent.bat';" ^
  "$lnk2.WorkingDirectory = '%~dp0';" ^
  "$lnk2.Save()"

echo.
echo ========================================================
echo   Kurulum Tamamlandi!
echo   - Yeni bir CMD/PowerShell penceresinde sadece 'data_agent' yazabilirsiniz.
echo   - Masaustunuzdeki 'Data Agent' kisayoluna cift tiklayabilirsiniz.
echo   - Acilan ilk ekranda guvenli klasorunuzu onaylayip AI OAuth girisi yapabilirsiniz.
echo ========================================================
set /p LAUNCH_NOW="Simdi baslatilsin mi? (E/H) [E]: "
if /i "%LAUNCH_NOW%"=="" set "LAUNCH_NOW=E"
if /i "%LAUNCH_NOW%"=="E" (
    "%~dp0.venv\Scripts\data_agent.exe"
)
endlocal
