@echo off
setlocal
cd /d "%~dp0"
if not exist ".runtime\Scripts\python.exe" (
  py -3.12 -m venv .runtime || python -m venv .runtime || goto failure
)
".runtime\Scripts\python.exe" -c "import sys; assert sys.version_info >= (3,11)" || goto failure
if not exist ".runtime\installed" (
  ".runtime\Scripts\python.exe" -m pip install -r requirements.txt || goto failure
  echo OK > ".runtime\installed"
)
".runtime\Scripts\python.exe" -B app.py
if errorlevel 1 goto failure
exit /b 0
:failure
echo Check Python 3.11+, Edge WebView2 and your connection on first launch.
pause
exit /b 1
