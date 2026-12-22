@echo off
setlocal EnableExtensions

rem Compress a PDF to a target size at the highest practical image quality.
rem Usage:
rem   compress-pdf.bat input.pdf
rem   compress-pdf.bat input.pdf output.pdf
rem   compress-pdf.bat input.pdf output.pdf --target-mb 100
rem   compress-pdf.bat input.pdf output.pdf --dpi 300 --qfactor 0.15

if "%~1"=="" (
  echo Usage: compress-pdf.bat input.pdf [output.pdf] [--target-mb 100] [--dpi 300] [--qfactor 0.15]
  exit /b 1
)

set "SCRIPTDIR=%~dp0"
set "PYTHON=python"
where python >nul 2>&1
if errorlevel 1 set "PYTHON=%USERPROFILE%\scoop\apps\miniconda3\current\python.exe"

if /I not "%PYTHON%"=="python" if not exist "%PYTHON%" (
  echo Python was not found.
  exit /b 1
)

"%PYTHON%" "%SCRIPTDIR%compress-pdf.py" %*
exit /b %ERRORLEVEL%
