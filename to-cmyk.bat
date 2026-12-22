@echo off
setlocal EnableExtensions

rem Convert a PDF to CMYK with the PSO Coated v3 profile embedded.
rem Usage:
rem   to-cmyk.bat input.pdf
rem   to-cmyk.bat input.pdf output-cmyk.pdf

if "%~1"=="" (
  echo Usage: to-cmyk.bat input.pdf [output-cmyk.pdf]
  exit /b 1
)

set "INPUT=%~f1"
if not exist "%INPUT%" (
  echo Input PDF not found:
  echo   %INPUT%
  exit /b 1
)

if "%~2"=="" (
  for %%I in ("%INPUT%") do set "OUTPUT=%%~dpnI-cmyk.pdf"
) else (
  set "OUTPUT=%~f2"
)

set "SCRIPTDIR=%~dp0"
set "PROFILE=%SCRIPTDIR%PSOcoated_v3.icc"
set "INTENT=%SCRIPTDIR%pso-output-intent.ps"

if not exist "%PROFILE%" (
  echo PSO Coated v3 profile not found:
  echo   %PROFILE%
  exit /b 1
)

if not exist "%INTENT%" (
  echo Output-intent file not found:
  echo   %INTENT%
  exit /b 1
)

set "GS=gswin64c"
where gswin64c >nul 2>&1
if errorlevel 1 set "GS=%USERPROFILE%\scoop\apps\ghostscript\current\bin\gswin64c.exe"

if /I not "%GS%"=="gswin64c" if not exist "%GS%" (
  echo Ghostscript was not found. Install it with: scoop install ghostscript
  exit /b 1
)

echo Converting to CMYK with PSO Coated v3:
echo   %INPUT%
echo   %OUTPUT%

pushd "%SCRIPTDIR%"
"%GS%" -dSAFER -dBATCH -dNOPAUSE -dNOCACHE -sDEVICE=pdfwrite -dCompatibilityLevel=1.6 -dPDFSETTINGS=/prepress -dEmbedAllFonts=true -dSubsetFonts=true -sProcessColorModel=DeviceCMYK -sColorConversionStrategy=CMYK -sOutputICCProfile=PSOcoated_v3.icc --permit-file-read=PSOcoated_v3.icc -sOutputFile="%OUTPUT%" pso-output-intent.ps "%INPUT%"
set "GSERR=%ERRORLEVEL%"
popd

if not "%GSERR%"=="0" (
  echo CMYK conversion failed.
  exit /b 1
)

echo Done:
echo   %OUTPUT%
exit /b 0
