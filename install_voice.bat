@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run start.bat at least once before installing local voice support.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install "faster-whisper>=1.1,<2"
pause
