@echo off
start "Sova Server" cmd /k "cd /d B:\sova && py sowa_listener.py"
timeout /t 3 /nobreak >nul
start "Sova Pi" cmd /k "ssh -t altoku@192.168.1.15 ./start_sova.sh"