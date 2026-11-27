@echo off
cd /d "%~dp0"
python chess_sync.py
if errorlevel 1 pause
