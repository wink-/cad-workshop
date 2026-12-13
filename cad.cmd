@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".cad\venv\Scripts\python.exe" (
    echo Run setup\install.ps1 first. 1>&2
    popd
    exit /b 1
)
".cad\venv\Scripts\python.exe" -Es -m workshop %*
set "cad_exit=%errorlevel%"
popd
exit /b %cad_exit%
