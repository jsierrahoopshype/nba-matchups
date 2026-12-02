@echo off
REM Daily matchup refresh: what the scheduled task runs once refresh_schedule.py
REM has switched it to daily. All the work is in build\daily_refresh.py, which
REM runs build\weekly-refresh.bat and then records the result. This file stays
REM this short on purpose: the run git-pulls, and cmd keeps reading a .bat by
REM position, so each command line below ends the script (& exit /b).
cd /d "%~dp0.."
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
where py >/dev/null 2>&1 && (py -3 "build\daily_refresh.py" & exit /b)
python "build\daily_refresh.py" & exit /b
