@echo off
setlocal EnableExtensions EnableDelayedExpansion

set "PROJECT_ROOT=%~dp0.."
set "OUTPUT_DIR=%~dp0"
set "STAGE_DIR=%~dp0.build_staging"
set "STAGE_DIST=%STAGE_DIR%\dist"
set "STAGE_BUILD=%STAGE_DIR%\build"
set "PYTHON=%PROJECT_ROOT%\.venv\Scripts\python.exe"
set "OUTPUT_EXE=%OUTPUT_DIR%Dead Zone.exe"

echo ========================================================
echo    Building Dead Zone.exe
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

if not exist "%STAGE_DIST%\Dead Zone.exe" (
    echo [ERROR] Build completed, but the expected executable was not created:
    echo         "%STAGE_DIST%\Dead Zone.exe"
    goto :failed
)

rem Replace the old executable only after the staged build has succeeded.
move /Y "%STAGE_DIST%\Dead Zone.exe" "%OUTPUT_EXE%" >nul
if errorlevel 1 (
    echo [ERROR] Could not replace the executable in:
    echo         "%OUTPUT_DIR%"
    echo Close any running Dead Zone.exe and retry.
    echo The new build is preserved at:
    echo         "%STAGE_DIST%\Dead Zone.exe"
    goto :failed
)

rmdir /s /q "%STAGE_DIR%"
echo.
echo ========================================================
echo  SUCCESS! Updated executable:
echo  "%OUTPUT_EXE%"
echo ========================================================
goto :done

:failed
echo.
echo Build did not replace the existing executable.
set "RESULT=1"
goto :finish

:done
set "RESULT=0"

:finish
echo.
pause
exit /b %RESULT%
