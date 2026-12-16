@echo off
REM SmartBI launcher - double-click to start the application.
cd /d "%~dp0"
if not exist ".env" (
    echo [SmartBI] No .env file found. Copy .env.example to .env and set GROQ_API_KEY to enable the AI assistant.
)
echo [SmartBI] Starting... the application will open at http://localhost:8501
python -m streamlit run app.py --server.port 8501 --server.headless false
pause
