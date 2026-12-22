@echo off
setlocal EnableExtensions

rem Validate a PDF produced by to-cmyk.bat.
rem Usage:
rem   validate-cmyk.bat output-cmyk.pdf
rem   validate-cmyk.bat output-cmyk.pdf --all

if "%~1"=="" (
  echo Usage: validate-cmyk.bat output-cmyk.pdf [--all]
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

"%PYTHON%" "%SCRIPTDIR%validate-cmyk.py" %*
exit /b %ERRORLEVEL%
