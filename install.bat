@echo off
setlocal EnableExtensions DisableDelayedExpansion

set "SCRIPT_DIR=%~dp0"
set "TEMPLATE_PATH=%SCRIPT_DIR%native-host\com.ytconverter.host.json"
set "GENERATED_DIR=%SCRIPT_DIR%native-host\generated"
set "MANIFEST_PATH=%GENERATED_DIR%\com.ytconverter.host.json"
set "USER_CONFIG_DIR=%USERPROFILE%\.ytconverter-browser"
set "USER_CONFIG_FILE=%USER_CONFIG_DIR%\config.json"
set "EXTENSION_ID=%~1"

if not exist "%TEMPLATE_PATH%" (
  echo ERROR: Native host manifest template not found: "%TEMPLATE_PATH%"
  exit /b 1
)

if not defined EXTENSION_ID (
  set /p "EXTENSION_ID=Enter Chrome extension ID (32 lowercase letters a-p): "
)

if not defined EXTENSION_ID (
  echo ERROR: Extension ID is required.
  exit /b 1
)

for /f "delims= " %%I in ("%EXTENSION_ID%") do set "EXTENSION_ID=%%~I"

set "EXTENSION_ID_CHECK=%EXTENSION_ID%"
powershell -NoProfile -Command "$id = $env:EXTENSION_ID_CHECK.Trim(); if ($id -notmatch '^[a-p]{32}$') { exit 1 }"
if errorlevel 1 (
  echo ERROR: Extension ID must be exactly 32 lowercase letters a-p.
  exit /b 1
)

if not exist "%USER_CONFIG_DIR%" (
  mkdir "%USER_CONFIG_DIR%" || exit /b 1
)

if exist "%USER_CONFIG_FILE%" (
  del /f /q "%USER_CONFIG_FILE%" >nul 2>&1
)

if not exist "%GENERATED_DIR%" (
  mkdir "%GENERATED_DIR%" || exit /b 1
)

powershell -NoProfile -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$templatePath = $env:TEMPLATE_PATH;" ^
  "$manifestPath = $env:MANIFEST_PATH;" ^
  "$extensionId = $env:EXTENSION_ID_CHECK.Trim();" ^
  "$scriptDir = $env:SCRIPT_DIR.TrimEnd('\');" ^
  "$resolvedManifest = [System.IO.File]::ReadAllText($templatePath);" ^
  "$resolvedManifest = $resolvedManifest.Replace('__YTCONVERTER_INSTALL_ROOT__', $scriptDir.Replace('\', '\\'));" ^
  "$resolvedManifest = $resolvedManifest.Replace('__YTCONVERTER_EXTENSION_ID__', $extensionId);" ^
  "$utf8NoBom = New-Object System.Text.UTF8Encoding($false);" ^
  "[System.IO.File]::WriteAllText($manifestPath, $resolvedManifest, $utf8NoBom)"
if errorlevel 1 (
  echo ERROR: Failed to generate resolved native host manifest.
  exit /b 1
)

reg add "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.ytconverter.host" /ve /t REG_SZ /d "%MANIFEST_PATH%" /f >nul
if errorlevel 1 (
  echo ERROR: Failed to register Chrome native messaging host.
  exit /b 1
)

reg add "HKCU\Software\Chromium\NativeMessagingHosts\com.ytconverter.host" /ve /t REG_SZ /d "%MANIFEST_PATH%" /f >nul
if errorlevel 1 (
  echo ERROR: Failed to register Chromium native messaging host.
  exit /b 1
)

echo Registered native messaging host for Chrome and Chromium.
echo Generated manifest: "%MANIFEST_PATH%"
echo Extension ID: "%EXTENSION_ID_CHECK%"
echo First-run folder selection state initialized under "%USER_CONFIG_DIR%".
exit /b 0
