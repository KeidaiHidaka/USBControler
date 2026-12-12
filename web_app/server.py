"""
Nintendo Switch 2 Web コントローラー サーバー (標準ライブラリ + pyserial のみ)

起動方法:
  .venv\Scripts\python.exe web_app\server.py
  ブラウザで http://127.0.0.1:8765 を開く
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# pc_controller/switch_controller.py を再利用
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "pc_controller"))

import serial
from serial.tools import list_ports
from switch_controller import SwitchController

WEB_DIR = Path(__file__).resolve().parent
INDEX_HTML_PATH = WEB_DIR / "index.html"


class ControllerManager:
    """シリアル接続をスレッドセーフに管理するマネージャ"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ctrl: SwitchController | None = None
        self._port: str | None = None
        self._baud: int = 38400
        self._last_cmd: str = ""
        self._last_reply: str = ""

    def list_ports(self) -> list[dict[str, Any]]:
        result = []
        for p in list_ports.comports():
            desc = p.description or ""
            is_arduino = any(
                k in desc.lower() for k in ("arduino", "uno", "ch340", "usb-serial", "cp210", "ftdi")
            )
            result.append(
                {
                    "device": p.device,
                    "description": desc,
                    "recommended": is_arduino,
                }
            )
        return result

    def status(self) -> dict[str, Any]:
        with self._lock:
            connected = self._ctrl is not None and self._ctrl.ser.is_open
            return {
                "connected": connected,
                "port": self._port if connected else None,
                "baud": self._baud,
                "last_cmd": self._last_cmd,
                "last_reply": self._last_reply,
            }

    def connect(self, port: str, baud: int = 38400) -> dict[str, Any]:
        with self._lock:
            self._close_locked()
            try:
                ctrl = SwitchController(port, baudrate=baud, timeout=0.35)
                reply = ctrl.ping()
                self._ctrl = ctrl
                self._port = port
                self._baud = baud
                self._last_cmd = "PING"
                self._last_reply = reply or "(応答なし: GP0未配線でも操作可能)"
                return {
                    "ok": True,
                    "port": port,
                    "baud": baud,
                    "ping": reply,
                    "message": f"{port} に接続しました" + (f" ({reply})" if reply else ""),
                }
            except serial.SerialException as e:
                err_msg = str(e)
                hint = ""
                if "PermissionError" in err_msg or "Access is denied" in err_msg or "アクセスが拒否" in err_msg:
                    hint = "（Arduino IDE のシリアルモニタが開いたままだとポートが使用中になります。閉じてから再接続してください！）"
                return {
                    "ok": False,
                    "error": f"{port} を開けませんでした: {err_msg} {hint}".strip(),
                }

    def disconnect(self) -> dict[str, Any]:
        with self._lock:
            self._close_locked()
            return {"ok": True, "message": "切断しました"}

    def _close_locked(self) -> None:
        if self._ctrl is not None:
            try:
                self._ctrl.close()
            except Exception:
                pass
            self._ctrl = None
            self._port = None

    def send_state(self, buttons: int, hat: int, lx: int, ly: int, rx: int, ry: int) -> dict[str, Any]:
        with self._lock:
            if self._ctrl is None or not self._ctrl.ser.is_open:
                return {"ok": False, "error": "未接続です。先に COM ポートへ接続してください。"}
            cmd = (
                f"S {int(buttons) & 0x3FFF:04X} {int(hat) & 0x0F:02X} "
                f"{int(lx) & 0xFF:02X} {int(ly) & 0xFF:02X} "
                f"{int(rx) & 0xFF:02X} {int(ry) & 0xFF:02X}"
            )
            try:
                # リアルタイム操作は待たずに即送信して低遅延にする
                self._ctrl.send_raw(cmd, wait_reply=False)
                self._last_cmd = cmd
                return {"ok": True, "cmd": cmd}
            except Exception as e:
                self._close_locked()
                return {"ok": False, "error": f"送信エラー: {e}"}

    def send_tap(self, name: str, duration_ms: int = 120) -> dict[str, Any]:
        with self._lock:
            if self._ctrl is None or not self._ctrl.ser.is_open:
                return {"ok": False, "error": "未接続です。先に COM ポートへ接続してください。"}
            ms = max(30, min(3000, int(duration_ms)))
            cmd = f"TAP {name.upper()} {ms}"
            try:
                self._ctrl.send_raw(cmd, wait_reply=False)
                self._last_cmd = cmd
                return {"ok": True, "cmd": cmd}
            except Exception as e:
                self._close_locked()
                return {"ok": False, "error": f"送信エラー: {e}"}

    def send_simple(self, cmd: str, wait_reply: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._ctrl is None or not self._ctrl.ser.is_open:
                return {"ok": False, "error": "未接続です。先に COM ポートへ接続してください。"}
            try:
                reply = self._ctrl.send_raw(cmd, wait_reply=wait_reply)
                self._last_cmd = cmd
                if wait_reply:
                    self._last_reply = reply
                return {"ok": True, "cmd": cmd, "reply": reply}
            except Exception as e:
                self._close_locked()
                return {"ok": False, "error": f"送信エラー: {e}"}


manager = ControllerManager()


class WebHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        # 毎回の state リクエストでコンソールが埋まらないように抑制
        pass

    def _send_json(self, data: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            return {}

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            if not INDEX_HTML_PATH.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "index.html not found")
                return
            html = INDEX_HTML_PATH.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html)
            return

        if self.path == "/api/ports":
            self._send_json(
                {
                    "ports": manager.list_ports(),
                    "status": manager.status(),
                }
            )
            return

        if self.path == "/api/status":
            self._send_json(manager.status())
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def do_POST(self) -> None:
        data = self._read_json()

        if self.path == "/api/connect":
            port = str(data.get("port", "")).strip()
            baud = int(data.get("baud", 38400))
            if not port:
                self._send_json({"ok": False, "error": "COM ポートを指定してください"}, HTTPStatus.BAD_REQUEST)
                return
            res = manager.connect(port, baud)
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/disconnect":
            self._send_json(manager.disconnect())
            return

        if self.path == "/api/state":
            res = manager.send_state(
                buttons=int(data.get("buttons", 0)),
                hat=int(data.get("hat", 8)),
                lx=int(data.get("lx", 128)),
                ly=int(data.get("ly", 128)),
                rx=int(data.get("rx", 128)),
                ry=int(data.get("ry", 128)),
            )
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/tap":
            name = str(data.get("name", "")).strip()
            duration_ms = int(data.get("duration_ms", 120))
            if not name:
                self._send_json({"ok": False, "error": "ボタン名が必要です"}, HTTPStatus.BAD_REQUEST)
                return
            res = manager.send_tap(name, duration_ms)
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/reset":
            res = manager.send_simple("RESET")
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/demo":
            res = manager.send_simple("DEMO")
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/ping":
            res = manager.send_simple("PING", wait_reply=True)
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")


def main() -> int:
    parser = argparse.ArgumentParser(description="Switch 2 Web コントローラー サーバー")
    parser.add_argument("--host", default="127.0.0.1", help="バインドホスト (デフォルト: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="ポート番号 (デフォルト: 8765)")
    parser.add_argument("--open", action="store_true", help="起動時にブラウザを自動で開く")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), WebHandler)
    url = f"http://{args.host}:{args.port}"
    print(f"==============================================")
    print(f" Switch 2 Web Controller 起動中!")
    print(f" ブラウザで開く: {url}")
    print(f" 終了するには Ctrl+C を押してください")
    print(f"==============================================", flush=True)

    if args.open:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n終了します...")
    finally:
        manager.disconnect()
        server.server_close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
