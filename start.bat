@echo off
rem Double-click this file. It installs what is missing and starts Hearth.
title Hearth
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %*
if errorlevel 1 pause
