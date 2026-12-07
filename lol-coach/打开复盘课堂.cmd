@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto missing
".venv\Scripts\python.exe" -X utf8 -m scripts.run_classroom data/private/reasoning_sessions/course-red-edition-1207-r2 --narration data/private/course-red-audio-1207-r2 --model-api --latest red jungle --port 0 --open-browser
if errorlevel 1 pause
exit /b
:missing
echo The local Python environment is missing. See README.md.
pause
exit /b 1
