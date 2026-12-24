@echo off
rem Starts unity-extractor with the Python beside it: a double click opens the window, and so does a game folder dropped
rem on this file; anything else is the command line.
setlocal
set PYTHONHOME=
set PYTHONPATH=
set PYTHONNOUSERSITE=1
set PYTHONUTF8=1
if "%~1"=="" goto window
if "%~2"=="" if exist "%~1" goto window
"%~dp0python\python.exe" "%~dp0app\unity_extractor.py" %*
exit /b %errorlevel%
:window
start "" "%~dp0python\pythonw.exe" "%~dp0app\unity_extractor.py" %1
