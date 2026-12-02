#!/usr/bin/env python3
"""Switch the PC's scheduled refresh from weekly to daily, once, by itself.

build/install-weekly-refresh.bat registered the Windows scheduled task
"HoopsMatic matchups weekly refresh": build/weekly-refresh.bat every Monday at
09:00. The first time the refresh runs with this file present (fetch_matchup_
data.py --verify-slug calls ensure_daily() right after the run's git pull),
the same task is changed in place to:

    action   cmd.exe /c "<repo>\\build\\daily-refresh.bat"
    trigger  every day at 09:41 UTC (10:41 Madrid in winter, 11:41 in summer)

Changed in place (Set-ScheduledTask), not deleted and re-created: the run that
makes the change keeps going, and the task keeps its settings (runs as soon as
the PC is available if 09:41 UTC was missed, never two at once, 4-hour limit).
The task keeps its name. Nothing happens when the task does not exist (a PC
that never double-clicked install-weekly-refresh.bat) or already points at
daily-refresh.bat.

    python build/refresh_schedule.py      # print what it would do / did
"""

import os
import subprocess
from pathlib import Path

TASK = "HoopsMatic matchups weekly refresh"
UTC_TIME = "09:41"
LOCAL_FALLBACK = "10:41"   # only if Windows refuses a UTC start time

# PowerShell, run with the repo folder in HM_REPO. Prints one word.
PS = r"""
$ErrorActionPreference = 'Stop'
$n = $env:HM_TASK
$t = Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
if (-not $t) { 'no task'; exit 0 }
if ((($t.Actions | ForEach-Object { $_.Arguments }) -join ' ') -match 'daily-refresh\.bat') { 'already daily'; exit 0 }
$bat = Join-Path $env:HM_REPO 'build\daily-refresh.bat'
if (-not (Test-Path $bat)) { 'daily-refresh.bat missing'; exit 0 }
$a = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument ('/c ' + [char]34 + $bat + [char]34) -WorkingDirectory $env:HM_REPO
$tr = New-ScheduledTaskTrigger -Daily -At $env:HM_LOCAL
# A start boundary ending in Z is UTC ("synchronize across time zones"), so the
# run stays at 09:41 UTC through the summer time change.
$tr.StartBoundary = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd') + 'T' + $env:HM_UTC + ':00Z'
try { Set-ScheduledTask -TaskName $n -Action $a -Trigger $tr | Out-Null; $how = 'daily ' + $env:HM_UTC + ' UTC' }
catch {
  $tr = New-ScheduledTaskTrigger -Daily -At $env:HM_LOCAL
  Set-ScheduledTask -TaskName $n -Action $a -Trigger $tr | Out-Null; $how = 'daily ' + $env:HM_LOCAL + ' local time'
}
$next = (Get-ScheduledTaskInfo -TaskName $n).NextRunTime
'switched to ' + $how + ', next run ' + $next.ToString('yyyy-MM-dd HH:mm')
"""


def ensure_daily(repo: Path) -> str:
    """One line saying what happened. Windows only; raises on anything odd
    (the caller prints it and carries on)."""
    if os.name != "nt":
        return "not Windows, nothing to do"
    env = dict(os.environ, HM_TASK=TASK, HM_REPO=str(Path(repo).resolve()),
               HM_UTC=UTC_TIME, HM_LOCAL=LOCAL_FALLBACK)
    out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", PS],
                         env=env, capture_output=True, text=True, timeout=60)
    text = (out.stdout or "").strip().splitlines()
    if out.returncode != 0 or not text:
        raise RuntimeError((out.stderr or "powershell failed").strip().splitlines()[-1][:200])
    return text[-1]


def next_run() -> str:
    """The task's next run time as Windows reports it (local time), or ""."""
    if os.name != "nt":
        return ""
    ps = ("$i = Get-ScheduledTaskInfo -TaskName '%s' -ErrorAction SilentlyContinue; "
          "if ($i) { $i.NextRunTime.ToUniversalTime().ToString('yyyy-MM-ddTHH:mmZ') }" % TASK)
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=60)
        return (out.stdout or "").strip()
    except Exception:                                 # noqa: BLE001
        return ""


if __name__ == "__main__":
    print(ensure_daily(Path(__file__).resolve().parent.parent))
