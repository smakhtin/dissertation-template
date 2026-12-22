@echo off
setlocal EnableExtensions

rem Convert a PDF to CMYK with the PSO Coated v3 profile embedded,
rem then center-crop page height to 246 mm.
rem Usage:
rem   to-cmyk.bat input.pdf
rem   to-cmyk.bat input.pdf output-cmyk.pdf
rem   to-cmyk.bat input.pdf --remove-cover
rem   to-cmyk.bat input.pdf output-cmyk.pdf --remove-cover

set "SCRIPTDIR=%~dp0"
set "INPUT="
set "OUTPUT="
set "REMOVECOVER=0"

:parse
if "%~1"=="" goto parsed
if /I "%~1"=="--remove-cover" goto flag_remove_cover
if /I "%~1"=="-remove-cover" goto flag_remove_cover
if /I "%~1"=="remove-cover" goto flag_remove_cover
if /I "%~1"=="/remove-cover" goto flag_remove_cover
if not defined INPUT (
  set "INPUT=%~f1"
) else if not defined OUTPUT (
  set "OUTPUT=%~f1"
) else (
  echo Unexpected argument: %~1
  exit /b 1
)
shift
goto parse

:flag_remove_cover
set "REMOVECOVER=1"
shift
goto parse

:parsed
if not defined INPUT (
  echo Usage: to-cmyk.bat input.pdf [output-cmyk.pdf] [--remove-cover]
  exit /b 1
)

if not exist "%INPUT%" (
  echo Input PDF not found:
  echo   %INPUT%
  exit /b 1
)

if not defined OUTPUT (
  for %%I in ("%INPUT%") do set "OUTPUT=%%~dpnI-cmyk.pdf"
) else (
  for %%I in ("%OUTPUT%") do set "OUTPUT=%%~fI"
)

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

where pdfinfo >nul 2>&1
if errorlevel 1 (
  echo pdfinfo was not found. It is needed to read the page size before cropping.
  exit /b 1
)

set "PAGEW="
set "PAGEH="
set "PAGES="
for /f "tokens=3,5" %%A in ('pdfinfo "%INPUT%" ^| findstr /C:"Page size"') do (
  set "PAGEW=%%A"
  set "PAGEH=%%B"
)
for /f "tokens=2" %%A in ('pdfinfo "%INPUT%" ^| findstr /C:"Pages:"') do (
  set "PAGES=%%A"
)

if not defined PAGEW (
  echo Could not read the PDF page size.
  exit /b 1
)
if not defined PAGEH (
  echo Could not read the PDF page size.
  exit /b 1
)
if not defined PAGES (
  echo Could not read the PDF page count.
  exit /b 1
)

set "PAGERANGE="
set "PAGEORDER="
if "%REMOVECOVER%"=="1" (
  if %PAGES% LSS 3 (
    echo The PDF has %PAGES% pages; --remove-cover needs at least 3.
    exit /b 1
  )
  rem PageList avoids FirstPage destination errors from cover bookmarks.
  set "PAGERANGE=-sPageList=3-%PAGES%"
  set "PAGEORDER=-dModifiesPageOrder=true"
)

set "TARGETH="
set "OFFSET="
set "DOCROP="
for /f "usebackq tokens=1-3" %%A in (`powershell -NoProfile -Command "$inv = [Globalization.CultureInfo]::InvariantCulture; $pageH = [double]::Parse('%PAGEH%', $inv); $target = 246.0 * 72.0 / 25.4; if ($pageH -le ($target + 0.01)) { '{0} 0 0' -f $pageH.ToString($inv) } else { $offset = ($pageH - $target) / 2.0; '{0} {1} 1' -f $target.ToString('0.######', $inv), $offset.ToString('0.######', $inv) }"`) do (
  set "TARGETH=%%A"
  set "OFFSET=%%B"
  set "DOCROP=%%C"
)

if not defined TARGETH (
  echo Could not calculate the 246 mm crop.
  exit /b 1
)

echo Converting to CMYK with PSO Coated v3:
echo   %INPUT%
echo   %OUTPUT%
if "%REMOVECOVER%"=="1" (
  echo Removing the first two pages ^(cover^).
  echo   Keeping pages 3-%PAGES%
)
if "%DOCROP%"=="1" (
  echo Center-cropping height to 246 mm:
  echo   %PAGEW% x %PAGEH% pts -^> %PAGEW% x %TARGETH% pts
) else (
  echo Page height is already 246 mm or less; skipping crop.
)

pushd "%SCRIPTDIR%"
if "%DOCROP%"=="1" (
  "%GS%" -dSAFER -dBATCH -dNOPAUSE -dNOCACHE -sDEVICE=pdfwrite -dCompatibilityLevel=1.6 -dPDFSETTINGS=/prepress -dEmbedAllFonts=true -dSubsetFonts=true -sProcessColorModel=DeviceCMYK -sColorConversionStrategy=CMYK -sOutputICCProfile=PSOcoated_v3.icc --permit-file-read=PSOcoated_v3.icc -dFIXEDMEDIA -dDEVICEWIDTHPOINTS=%PAGEW% -dDEVICEHEIGHTPOINTS=%TARGETH% -dModifiesPageSize=true %PAGERANGE% %PAGEORDER% -sOutputFile="%OUTPUT%" -c "<</PageOffset [0 -%OFFSET%]>> setpagedevice" -f pso-output-intent.ps "%INPUT%"
) else (
  "%GS%" -dSAFER -dBATCH -dNOPAUSE -dNOCACHE -sDEVICE=pdfwrite -dCompatibilityLevel=1.6 -dPDFSETTINGS=/prepress -dEmbedAllFonts=true -dSubsetFonts=true -sProcessColorModel=DeviceCMYK -sColorConversionStrategy=CMYK -sOutputICCProfile=PSOcoated_v3.icc --permit-file-read=PSOcoated_v3.icc %PAGERANGE% %PAGEORDER% -sOutputFile="%OUTPUT%" pso-output-intent.ps "%INPUT%"
)
set "GSERR=%ERRORLEVEL%"
popd

if not "%GSERR%"=="0" (
  echo CMYK conversion failed.
  exit /b 1
)

echo Done:
echo   %OUTPUT%
exit /b 0
