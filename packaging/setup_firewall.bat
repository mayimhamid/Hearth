@echo off
rem Asks for administrator rights, then allows Hearth on the local network.
powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"%~dp0scripts\setup_firewall.ps1\"'"
