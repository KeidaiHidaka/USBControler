"""
Nintendo Switch 2 Web コントローラー サーバー (標準ライブラリ + pyserial のみ)
- リアルタイム手動操作 (クリック/長押し/アナログスティック/キーボード)
- 操作マクロの録画・保存・読み込み・ループ実行 (Pythonスレッドで高精度再生)

起動方法:
  .venv\Scripts\python.exe web_app\server.py --open
  ブラウザで http://127.0.0.1:8765 を開く
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

# pc_controller/switch_controller.py を再利用
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "pc_controller"))

import serial
from serial.tools import list_ports
from switch_controller import SwitchController

WEB_DIR = Path(__file__).resolve().parent
INDEX_HTML_PATH = WEB_DIR / "index.html"
MACROS_DIR = ROOT_DIR / "macros"


def sanitize_macro_name(name: str) -> str:
    """ファイル名として安全なマクロ名に整形する"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name.strip())
    cleaned = cleaned.strip(". ")
    return cleaned[:60]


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

    def is_connected(self) -> bool:
        with self._lock:
            return self._ctrl is not None and self._ctrl.ser.is_open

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


class MacroRunner:
    """バックグラウンドスレッドでマクロを高精度ループ実行するランナー"""

    def __init__(self, ctrl_manager: ControllerManager) -> None:
        self._mgr = ctrl_manager
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._running = False
        self._iteration = 0
        self._loop_count = 0  # 0 = 無限ループ
        self._total_ms = 0
        self._loop_started_at = 0.0
        self._current_index = -1
        self._current_event: dict[str, Any] | None = None
        self._last_error = ""

    def status(self) -> dict[str, Any]:
        with self._lock:
            elapsed_ms = 0
            if self._running and self._loop_started_at > 0:
                elapsed_ms = int((time.perf_counter() - self._loop_started_at) * 1000)
                if self._total_ms > 0:
                    elapsed_ms = min(elapsed_ms, self._total_ms)
            return {
                "running": self._running,
                "iteration": self._iteration,
                "loop_count": self._loop_count,
                "elapsed_ms": elapsed_ms,
                "total_ms": self._total_ms,
                "current_index": self._current_index,
                "current_event": self._current_event,
                "last_error": self._last_error,
            }

    def start(
        self,
        events: list[dict[str, Any]],
        total_ms: int,
        loop_gap_ms: int = 0,
        loop_count: int = 0,
    ) -> dict[str, Any]:
        if not self._mgr.is_connected():
            return {"ok": False, "error": "未接続です。先に Arduino UNO の COM ポートへ接続してください。"}
        if not events:
            return {"ok": False, "error": "記録された操作がありません。先に録画またはステップ追加をしてください。"}

        # イベントを正規化・時刻順ソート
        cleaned: list[dict[str, Any]] = []
        for ev in events:
            cleaned.append(
                {
                    "t_ms": max(0, int(ev.get("t_ms", 0))),
                    "buttons": int(ev.get("buttons", 0)) & 0x3FFF,
                    "hat": int(ev.get("hat", 8)) & 0x0F,
                    "lx": int(ev.get("lx", 128)) & 0xFF,
                    "ly": int(ev.get("ly", 128)) & 0xFF,
                    "rx": int(ev.get("rx", 128)) & 0xFF,
                    "ry": int(ev.get("ry", 128)) & 0xFF,
                    "label": str(ev.get("label", "")),
                }
            )
        cleaned.sort(key=lambda x: x["t_ms"])

        last_t = cleaned[-1]["t_ms"]
        cycle_ms = max(int(total_ms), last_t + 50) + max(0, int(loop_gap_ms))
        loops = max(0, int(loop_count))

        # 既存実行があれば安全停止
        self.stop(send_reset=False)

        with self._lock:
            self._stop_event.clear()
            self._running = True
            self._iteration = 0
            self._loop_count = loops
            self._total_ms = cycle_ms
            self._loop_started_at = time.perf_counter()
            self._current_index = -1
            self._current_event = None
            self._last_error = ""

            self._thread = threading.Thread(
                target=self._run_loop,
                args=(cleaned, cycle_ms, loops),
                daemon=True,
            )
            self._thread.start()

        return {"ok": True, "total_ms": cycle_ms, "loop_count": loops}

    def stop(self, send_reset: bool = True) -> dict[str, Any]:
        self._stop_event.set()
        thread = None
        with self._lock:
            thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        with self._lock:
            self._running = False
            self._current_index = -1
            self._current_event = None
        if send_reset and self._mgr.is_connected():
            self._mgr.send_simple("RESET")
        return {"ok": True}

    def _sleep_until(self, target_perf: float) -> bool:
        """target_perf まで高精度待機。停止要求が来たら False を返す。"""
        while True:
            if self._stop_event.is_set():
                return False
            remaining = target_perf - time.perf_counter()
            if remaining <= 0:
                return True
            if remaining > 0.02:
                self._stop_event.wait(0.015)
            elif remaining > 0.002:
                time.sleep(remaining - 0.001)
            else:
                # 残り2ms未満は軽くスピンして精度を出す
                pass

    def _run_loop(self, events: list[dict[str, Any]], cycle_ms: int, loop_count: int) -> None:
        iteration = 0
        try:
            while not self._stop_event.is_set():
                iteration += 1
                loop_start = time.perf_counter()
                with self._lock:
                    self._iteration = iteration
                    self._loop_started_at = loop_start
                    self._current_index = -1

                for idx, ev in enumerate(events):
                    target = loop_start + (ev["t_ms"] / 1000.0)
                    if not self._sleep_until(target):
                        return

                    res = self._mgr.send_state(
                        buttons=ev["buttons"],
                        hat=ev["hat"],
                        lx=ev["lx"],
                        ly=ev["ly"],
                        rx=ev["rx"],
                        ry=ev["ry"],
                    )
                    if not res.get("ok"):
                        with self._lock:
                            self._last_error = str(res.get("error", "送信エラー"))
                        return

                    with self._lock:
                        self._current_index = idx
                        self._current_event = ev

                # ループ末尾で押しっぱなしが残らないよう保険でニュートラルに戻す
                if events[-1]["buttons"] != 0 or events[-1]["hat"] != 8 or any(
                    events[-1][k] != 128 for k in ("lx", "ly", "rx", "ry")
                ):
                    self._mgr.send_simple("RESET")

                # 1サイクルの残り時間を待機
                cycle_end = loop_start + (cycle_ms / 1000.0)
                if not self._sleep_until(cycle_end):
                    return

                if loop_count > 0 and iteration >= loop_count:
                    break
        finally:
            if self._mgr.is_connected():
                self._mgr.send_simple("RESET")
            with self._lock:
                self._running = False
                self._current_index = -1
                self._current_event = None


manager = ControllerManager()
macro_runner = MacroRunner(manager)


def list_saved_macros() -> list[dict[str, Any]]:
    if not MACROS_DIR.exists():
        return []
    items = []
    for p in sorted(MACROS_DIR.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            items.append(
                {
                    "name": data.get("name", p.stem),
                    "file": p.stem,
                    "event_count": len(data.get("events", [])),
                    "total_ms": int(data.get("total_ms", 0)),
                }
            )
        except Exception:
            continue
    return items


class WebHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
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
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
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

        if path == "/api/ports":
            self._send_json(
                {
                    "ports": manager.list_ports(),
                    "status": manager.status(),
                    "macro": macro_runner.status(),
                }
            )
            return

        if path == "/api/status":
            self._send_json({"controller": manager.status(), "macro": macro_runner.status()})
            return

        if path == "/api/macro/status":
            self._send_json(macro_runner.status())
            return

        if path == "/api/macros":
            self._send_json({"ok": True, "macros": list_saved_macros()})
            return

        if path == "/api/macros/load":
            qs = parse_qs(parsed.query)
            raw_name = qs.get("name", [""])[0]
            safe = sanitize_macro_name(raw_name)
            file_path = MACROS_DIR / f"{safe}.json"
            if not safe or not file_path.exists():
                self._send_json({"ok": False, "error": "マクロが見つかりません"}, HTTPStatus.NOT_FOUND)
                return
            try:
                data = json.loads(file_path.read_text(encoding="utf-8"))
                self._send_json({"ok": True, "macro": data})
            except Exception as e:
                self._send_json({"ok": False, "error": f"読み込みエラー: {e}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        data = self._read_json()

        if path == "/api/connect":
            port = str(data.get("port", "")).strip()
            baud = int(data.get("baud", 38400))
            if not port:
                self._send_json({"ok": False, "error": "COM ポートを指定してください"}, HTTPStatus.BAD_REQUEST)
                return
            macro_runner.stop(send_reset=False)
            res = manager.connect(port, baud)
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/disconnect":
            macro_runner.stop(send_reset=True)
            self._send_json(manager.disconnect())
            return

        if path == "/api/state":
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

        if path == "/api/tap":
            name = str(data.get("name", "")).strip()
            duration_ms = int(data.get("duration_ms", 120))
            if not name:
                self._send_json({"ok": False, "error": "ボタン名が必要です"}, HTTPStatus.BAD_REQUEST)
                return
            res = manager.send_tap(name, duration_ms)
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/reset":
            macro_runner.stop(send_reset=False)
            res = manager.send_simple("RESET")
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/demo":
            macro_runner.stop(send_reset=False)
            res = manager.send_simple("DEMO")
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/ping":
            res = manager.send_simple("PING", wait_reply=True)
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/macro/start":
            events = data.get("events", [])
            total_ms = int(data.get("total_ms", 0))
            loop_gap_ms = int(data.get("loop_gap_ms", 0))
            loop_count = int(data.get("loop_count", 0))
            res = macro_runner.start(events, total_ms=total_ms, loop_gap_ms=loop_gap_ms, loop_count=loop_count)
            self._send_json(res, HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/macro/stop":
            res = macro_runner.stop(send_reset=True)
            self._send_json(res)
            return

        if path == "/api/macros/save":
            name = str(data.get("name", "")).strip()
            safe = sanitize_macro_name(name)
            if not safe:
                self._send_json({"ok": False, "error": "マクロ名を入力してください"}, HTTPStatus.BAD_REQUEST)
                return
            events = data.get("events", [])
            if not isinstance(events, list) or len(events) == 0:
                self._send_json({"ok": False, "error": "保存する操作が空です"}, HTTPStatus.BAD_REQUEST)
                return
            MACROS_DIR.mkdir(parents=True, exist_ok=True)
            payload = {
                "name": name,
                "total_ms": int(data.get("total_ms", 0)),
                "loop_gap_ms": int(data.get("loop_gap_ms", 0)),
                "events": events,
            }
            (MACROS_DIR / f"{safe}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self._send_json({"ok": True, "file": safe, "macros": list_saved_macros()})
            return

        if path == "/api/macros/delete":
            safe = sanitize_macro_name(str(data.get("name", "")))
            file_path = MACROS_DIR / f"{safe}.json"
            if safe and file_path.exists():
                file_path.unlink()
            self._send_json({"ok": True, "macros": list_saved_macros()})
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
    print("==============================================")
    print(" Switch 2 Web Controller 起動中!")
    print(f" ブラウザで開く: {url}")
    print(" 終了するには Ctrl+C を押してください")
    print("==============================================", flush=True)

    if args.open:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n終了します...")
    finally:
        macro_runner.stop(send_reset=True)
        manager.disconnect()
        server.server_close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
