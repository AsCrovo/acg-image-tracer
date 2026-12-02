@echo off
cd /d "%~dp0"
if exist "%~dp0dist\AcgImageTracerPC\AcgImageTracerPC.exe" (
  start "" "%~dp0dist\AcgImageTracerPC\AcgImageTracerPC.exe" %*
) else (
  start "" pythonw "%~dp0main.py" %*
)
