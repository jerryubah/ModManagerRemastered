@echo off
rem Mod Manager Remastered - double-click to start.
rem Anything typed after the file name is passed on, for example:  "Mod Manager.bat" --browser
setlocal
set "HERE=%~dp0"

if not exist "%HERE%app\main.py" goto incomplete
if not exist "%HERE%runtime\pythonw.exe" goto no_runtime

start "" "%HERE%runtime\pythonw.exe" "%HERE%app\main.py" %*
exit /b 0

:no_runtime
rem The bundled runtime is missing: use a Python 3 that is installed on this PC, if there is one.
where pyw >nul 2>nul
if errorlevel 1 goto try_pythonw
start "" pyw -3 "%HERE%app\main.py" %*
exit /b 0

:try_pythonw
where pythonw >nul 2>nul
if errorlevel 1 goto no_python
start "" pythonw "%HERE%app\main.py" %*
exit /b 0

:no_python
echo.
echo   Mod Manager Remastered cannot start: its "runtime" folder is missing.
echo   Unzip the whole download again and keep all of its folders together.
echo.
pause
exit /b 1

:incomplete
echo.
echo   Mod Manager Remastered cannot start: its "app" folder is missing.
echo   Unzip the whole download first (right-click the zip, Extract All),
echo   then start "Mod Manager.bat" from the unzipped folder.
echo.
pause
exit /b 1
