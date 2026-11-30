@echo off
rem Opens Handy, plus the bridge window if it isn't running yet. Handy's own shortcuts point here.
chcp 65001 >nul
start "" "%LOCALAPPDATA%\Handy\handy.exe"
netstat -ano -p tcp | findstr /c:"127.0.0.1:8484" | findstr LISTENING >nul && exit /b 0
start "" "%LOCALAPPDATA%\Microsoft\WindowsApps\wt.exe" -w handy-bridge --size 120,34 --title "Handy × Claude" -d "%~dp0." py -3.12 -X utf8 "%~dp0bridge.py"
