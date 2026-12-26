@echo off
rem Starts da'vinci on Windows. Needs Python 3.11 or newer and Node.js 20 or newer.
setlocal
cd /d "%~dp0backend"
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv || python -m venv .venv || goto :nopython
)
.venv\Scripts\python.exe -m pip install -q -r requirements.txt || goto :failed
start "da'vinci backend" cmd /k .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

cd /d "%~dp0frontend"
if not exist node_modules (
  call npm install || goto :nonode
)
echo.
echo da'vinci is starting at http://localhost:5173
echo Close this window and the "da'vinci backend" window to stop it.
call npm run dev
goto :eof

:nopython
echo Python wasn't found. Install it from python.org, then run this again.
pause
goto :eof
:nonode
echo Node.js wasn't found, or npm install failed. Install it from nodejs.org, then run this again.
pause
goto :eof
:failed
echo The Python packages couldn't be installed. The reason is above.
pause
