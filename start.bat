@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] .venv not found. Please install dependencies first.
    pause
    exit /b 1
)

echo Starting AroundMe...
rem No --reload on purpose: on some Windows setups uvicorn's reloader hangs on
rem multiprocessing named pipes. After code changes, close the API window and
rem run this file again.
start "AroundMe API" ".venv\Scripts\python.exe" -m uvicorn app.main:app --port 8000 --no-access-log
start "AroundMe UI" ".venv\Scripts\python.exe" -m streamlit run streamlit_app.py --server.port 8501 --server.headless true

echo Waiting for services...
ping -n 8 127.0.0.1 >nul

start "" http://127.0.0.1:8501

echo.
echo UI:       http://127.0.0.1:8501
echo API docs: http://127.0.0.1:8000/docs
echo Close the two new windows to stop the services.
pause
