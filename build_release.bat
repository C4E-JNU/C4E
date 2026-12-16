@echo off
chcp 65001 >nul
cd /d "%~dp0"
title C4EAI Build Release

echo ========================================================
echo    C4EAI Build Release - package current code as the latest installer exe
echo ========================================================
echo.
echo Python in use:
where python
echo.
echo  [1/3] Take the latest code from the current project directory (no git commit needed)
echo  [2/3] Inject the shared-library address and run package self-checks
echo  [3/3] Compile the installer (about 3-6 minutes; progress prints line by line)
echo.
echo --------------------------------------------------------
python _private\c4eai_release.py team --bump patch
if errorlevel 1 (
    echo.
    echo ========================================================
    echo  [FAILED] Packaging did not succeed - scroll up and look for "!!" or a Traceback.
    echo  Common causes: ^<BUILD-DIR^>\payload was removed (re-run payload),
    echo                 or ^<BUILD-DIR^>\inno\ISCC.exe is missing (re-run inno).
    echo ========================================================
    pause
    exit /b 1
)
echo.
echo ========================================================
echo  Done! The file below can be sent to others (double-click to install; desktop icon is created):
echo --------------------------------------------------------
dir /b "dist\C4EAI-Setup-*.exe"
echo ========================================================
start "" explorer "%~dp0dist"
pause
