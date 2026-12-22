@echo off
setlocal EnableExtensions DisableDelayedExpansion

rem Builds dist\DeadZone-Setup-<version>.exe from the finished folder dist\Dead Zone.
set "APP_DIR=%~dp0..\dist\Dead Zone"
set "RESULT=1"

if not exist "%APP_DIR%\Dead Zone.exe" (
    echo [ERROR] The program is not built yet. Run dist\build_exe.bat first.
    goto :finish
)

rem Inno Setup 7 or 6: the folder is taken from its own uninstall entry, so any install location works.
set "ISCC="
for %%V in (7 6) do for %%K in (
    "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall"
    "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    "HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
) do for /f "tokens=2,*" %%A in ('reg query "%%~K\Inno Setup %%V_is1" /v InstallLocation 2^>nul ^| find "REG_SZ"') do (
    if not defined ISCC if exist "%%~BISCC.exe" set "ISCC=%%~BISCC.exe"
)
if not defined ISCC (
    echo [ERROR] Inno Setup 6 or 7 was not found. Install it from https://jrsoftware.org/isdl.php
    goto :finish
)
rem Wizard pictures are made from netops\assets\ico\icon.ico.
set "IMAGES=%~dp0..\dist\.wizard_images"
"%~dp0..\.venv\Scripts\python.exe" "%~dp0wizard_images.py" "%IMAGES%"
if errorlevel 1 (
    echo [ERROR] Could not make the wizard pictures from icon.ico.
    goto :finish
)
"%ISCC%" /Qp "%~dp0DeadZone.iss"
set "ISCC_EXIT=%ERRORLEVEL%"
rmdir /s /q "%IMAGES%"
if not "%ISCC_EXIT%"=="0" (
    echo [ERROR] Inno Setup could not build the installer.
    goto :finish
)
echo.
echo SUCCESS! The installer is in the dist folder:
dir /b /o-d "%~dp0..\dist\DeadZone-Setup-*.exe"
set "RESULT=0"

:finish
echo.
pause
exit /b %RESULT%
