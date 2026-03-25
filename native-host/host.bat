@echo off
setlocal EnableExtensions DisableDelayedExpansion

set "SCRIPT_DIR=%~dp0"
set "PROJECT_ROOT=%SCRIPT_DIR%.."

pushd "%PROJECT_ROOT%" >nul || exit /b 1

set "HOST_CMD="

python -c "import yt_dlp" >nul 2>&1
if not errorlevel 1 set "HOST_CMD=python"

if not defined HOST_CMD (
  py -3 -c "import yt_dlp" >nul 2>&1
  if not errorlevel 1 set "HOST_CMD=py -3"
)

if not defined HOST_CMD (
  echo ERROR: No Python interpreter with yt-dlp available.
  popd >nul
  exit /b 1
)

%HOST_CMD% -m host.host

set "EXIT_CODE=%errorlevel%"
popd >nul
exit /b %EXIT_CODE%
