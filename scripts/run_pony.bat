@echo off
setlocal
set "INSTALL_DIR=%~1"
if not defined INSTALL_DIR set "INSTALL_DIR=%~dp0"
pushd "%INSTALL_DIR%" || exit /b 1
if not exist "python_embeded\python.exe" (
  echo Укажите корень переносимой установки ComfyUI первым аргументом.
  popd
  exit /b 1
)
".\python_embeded\python.exe" -s ComfyUI\main.py --windows-standalone-build --lowvram
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
