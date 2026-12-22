@echo off
setlocal EnableExtensions EnableDelayedExpansion

set "PROJECT_ROOT=%~dp0.."
set "OUTPUT_DIR=%~dp0"
set "STAGE_DIR=%~dp0.build_staging"
set "STAGE_DIST=%STAGE_DIR%\dist"
set "STAGE_BUILD=%STAGE_DIR%\build"
set "PYTHON=%PROJECT_ROOT%\.venv\Scripts\python.exe"
set "STAGE_APP=%STAGE_DIST%\Dead Zone"
set "OUTPUT_APP=%OUTPUT_DIR%Dead Zone"
set "OLD_APP=%OUTPUT_DIR%Dead Zone.old"

echo ========================================================
echo    Building Dead Zone
echo ========================================================
echo.

if not exist "%PYTHON%" (
    echo [ERROR] Virtual environment Python was not found:
    echo         "%PYTHON%"
    goto :failed
)

pushd "%PROJECT_ROOT%" || (
    echo [ERROR] Could not open project folder:
    echo         "%PROJECT_ROOT%"
    goto :failed
)

rem A portable copy keeps user data inside the folder that this script replaces.
if exist "%OUTPUT_APP%\portable.txt" (
    echo [ERROR] A portable copy with user data is in:
    echo         "%OUTPUT_APP%"
    echo Move it to another folder and retry.
    popd
    goto :failed
)

rem Remove only this script's previous temporary build output.
if exist "%STAGE_DIR%" rmdir /s /q "%STAGE_DIR%"
if exist "%STAGE_DIR%" (
    echo [ERROR] Could not clear the temporary build folder:
    echo         "%STAGE_DIR%"
    popd
    goto :failed
)

echo Running PyInstaller with DeadZone.spec...
"%PYTHON%" -m PyInstaller --noconfirm --clean --distpath "%STAGE_DIST%" --workpath "%STAGE_BUILD%" "DeadZone.spec"
if errorlevel 1 (
    set "BUILD_EXIT=!ERRORLEVEL!"
    echo.
    echo [ERROR] PyInstaller failed with exit code !BUILD_EXIT!.
    popd
    goto :failed
)

popd

if not exist "%STAGE_APP%\Dead Zone.exe" (
    echo [ERROR] Build completed, but the expected executable was not created:
    echo         "%STAGE_APP%\Dead Zone.exe"
    goto :failed
)

rem Replace the old folder only after the staged build has succeeded.
rem Windows allows renaming the folder of a running program, so check that its exe can be opened for writing.
if not exist "%OUTPUT_APP%\Dead Zone.exe" goto :replace
2>nul (type nul >> "%OUTPUT_APP%\Dead Zone.exe") || goto :replace_failed

:replace
if exist "%OLD_APP%" rmdir /s /q "%OLD_APP%"
if exist "%OUTPUT_APP%" move "%OUTPUT_APP%" "%OLD_APP%" >nul
if exist "%OUTPUT_APP%" goto :replace_failed
move "%STAGE_APP%" "%OUTPUT_APP%" >nul
if errorlevel 1 (
    if exist "%OLD_APP%" move "%OLD_APP%" "%OUTPUT_APP%" >nul
    goto :replace_failed
)
if exist "%OLD_APP%" rmdir /s /q "%OLD_APP%"

rmdir /s /q "%STAGE_DIR%"
echo.
echo ========================================================
echo  SUCCESS! Updated program folder:
echo  "%OUTPUT_APP%"
echo  Start "Dead Zone.exe" inside it. Keep all files of the folder together.
echo ========================================================
goto :done

:replace_failed
echo [ERROR] Could not replace the program folder:
echo         "%OUTPUT_APP%"
echo Close any running Dead Zone.exe and retry.
echo The new build is preserved at:
echo         "%STAGE_APP%"

:failed
echo.
echo Build did not replace the existing program.
set "RESULT=1"
goto :finish

:done
set "RESULT=0"

:finish
echo.
pause
exit /b %RESULT%
