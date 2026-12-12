@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [初回セットアップ] Python 仮想環境を作成して pyserial をインストールします...
  python -m venv .venv
  .venv\Scripts\pip.exe install -r pc_controller\requirements.txt
)
echo Switch 2 Web Controller を起動します...
.venv\Scripts\python.exe web_app\server.py --open
pause
