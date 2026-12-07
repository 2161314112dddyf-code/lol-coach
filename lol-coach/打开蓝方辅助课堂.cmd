@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto missing
set "lesson=data/private/reasoning_sessions/blue-blind-delivery-1207-combined-class"
set "voice=data/private/blue-blind-delivery-1207-combined-audio"
if not exist "%voice%/course-binding.json" set "voice=data/private/blue-blind-delivery-1207-combined-system-audio"
if not exist "%voice%/course-binding.json" (
    set "lesson=data/private/reasoning_sessions/course-blue-edition-1207-r2"
    set "voice=data/private/course-blue-audio-1207-r2"
)
".venv\Scripts\python.exe" -X utf8 -m scripts.run_classroom "%lesson%" --narration "%voice%" --local-answers --latest blue support --port 0 --open-browser
if errorlevel 1 pause
exit /b
:missing
echo The local Python environment is missing. See README.md.
pause
exit /b 1
