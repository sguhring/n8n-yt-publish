@echo off
rem Fills the free publish times from the queue folder now (docs\setup.md, section 7).
title Video queue
cd /d "%~dp0"
python scripts\queue_run.py %*
echo.
echo Done. This window closes in 30 seconds.
timeout /t 30 >nul
