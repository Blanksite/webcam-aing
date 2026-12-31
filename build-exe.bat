@echo off
title Build WebcamAing.exe
cd /d "%~dp0"
uv run python build_exe.py
pause
