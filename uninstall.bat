@echo off
setlocal EnableExtensions DisableDelayedExpansion

set "SCRIPT_DIR=%~dp0"
set "GENERATED_MANIFEST=%SCRIPT_DIR%native-host\generated\com.ytconverter.host.json"
set "GENERATED_DIR=%SCRIPT_DIR%native-host\generated"

reg query "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.ytconverter.host" >nul 2>&1
if not errorlevel 1 (
  reg delete "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.ytconverter.host" /f >nul
  if errorlevel 1 (
    echo ERROR: Failed to remove Chrome native messaging host.
    exit /b 1
  )
) else (
  echo Native messaging host key was already absent: "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.ytconverter.host"
)

reg query "HKCU\Software\Chromium\NativeMessagingHosts\com.ytconverter.host" >nul 2>&1
if not errorlevel 1 (
  reg delete "HKCU\Software\Chromium\NativeMessagingHosts\com.ytconverter.host" /f >nul
  if errorlevel 1 (
    echo ERROR: Failed to remove Chromium native messaging host.
    exit /b 1
  )
) else (
  echo Native messaging host key was already absent: "HKCU\Software\Chromium\NativeMessagingHosts\com.ytconverter.host"
)

if exist "%GENERATED_MANIFEST%" (
  del /f /q "%GENERATED_MANIFEST%" >nul 2>&1
  if errorlevel 1 (
    echo ERROR: Failed to remove generated native host manifest: "%GENERATED_MANIFEST%"
    exit /b 1
  )
)

if exist "%GENERATED_DIR%" (
  rmdir "%GENERATED_DIR%" >nul 2>&1
)

echo Removed native messaging host registrations from Chrome and Chromium.
echo Removed generated manifest artifact if present.
exit /b 0
