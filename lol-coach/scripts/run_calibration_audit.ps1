$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
if (-not $env:LOL_GAME_LOG) { throw 'Set LOL_GAME_LOG to the r3dlog.txt path.' }
if (-not $env:LOL_REPLAY) { $env:LOL_REPLAY = Join-Path $env:USERPROFILE 'Documents\League of Legends\Replays\HN1-11363093470.rofl' }
$env:PYTHONIOENCODING = 'utf-8'
& "$projectRoot\.venv\Scripts\python.exe" "$PSScriptRoot\audit_calibration.py" `
  --log $env:LOL_GAME_LOG `
  --replay $env:LOL_REPLAY `
  --track "$projectRoot\..\controlled-11363093470-route-analysis.json" `
  --game-id 11363093470 --patch 16.20
exit $LASTEXITCODE
