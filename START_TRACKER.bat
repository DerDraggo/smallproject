@echo off
title DE Hardware Live Deal-Tracker
cd /d "%~dp0"
echo Starte DE Hardware Live Deal-Tracker...
echo Dashboard oeffnet sich gleich im Browser: http://localhost:8765
start "" http://localhost:8765
python tracker.py
pause
