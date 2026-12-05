@echo off
setlocal
set ACTION=%1
if "%ACTION%"=="" set ACTION=run
set BACKEND_VAL=%EVENT_BUS_BACKEND%
if "%BACKEND_VAL%"=="" set BACKEND_VAL=kafka
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\apms.ps1" -Action %ACTION% -Backend %BACKEND_VAL%
exit /b %ERRORLEVEL%
