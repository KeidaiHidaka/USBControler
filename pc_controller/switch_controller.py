"""
PC から Arduino UNO -> Raspberry Pi Pico 経由で Nintendo Switch / Switch 2 を操作するツール

使い方:
  1) ポート一覧を見る:
       python switch_controller.py --list

  2) コマンド入力モードで操作テスト:
       python switch_controller.py --port COM3

  3) キーボード即時操作モード (Windows):
       python switch_controller.py --port COM3 --keys
"""

from __future__ import annotations

import argparse
import sys
import time
from enum import IntEnum, IntFlag

import serial
from serial.tools import list_ports


class Button(IntFlag):
    NONE = 0x0000
    Y = 0x0001
    B = 0x0002
    A = 0x0004
    X = 0x0008
    L = 0x0010
    R = 0x0020
    ZL = 0x0040
    ZR = 0x0080
    MINUS = 0x0100
    PLUS = 0x0200
    LCLICK = 0x0400
    RCLICK = 0x0800
    HOME = 0x1000
    CAPTURE = 0x2000


class Hat(IntEnum):
    UP = 0x00
    UP_RIGHT = 0x01
    RIGHT = 0x02
    DOWN_RIGHT = 0x03
    DOWN = 0x04
    DOWN_LEFT = 0x05
    LEFT = 0x06
    UP_LEFT = 0x07
    CENTER = 0x08


class SwitchController:
    """Arduino UNO ブリッジ経由で Pico (Switch コントローラー) を操作するクラス"""

    def __init__(self, port: str, baudrate: int = 38400, timeout: float = 0.5) -> None:
        self.ser = serial.Serial(port, baudrate=baudrate, timeout=timeout)
        # Arduino UNO はシリアル接続時に自動リセットされるため少し待つ
        time.sleep(2.0)
        self.ser.reset_input_buffer()

    def close(self) -> None:
        try:
            self.reset()
        except Exception:
            pass
        if self.ser.is_open:
            self.ser.close()

    def __enter__(self) -> "SwitchController":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def send_raw(self, command: str, wait_reply: bool = True) -> str:
        line = command.strip() + "\n"
        self.ser.reset_input_buffer()
        self.ser.write(line.encode("ascii"))
        self.ser.flush()
        if not wait_reply:
            return ""
        reply = self.ser.readline().decode("ascii", errors="ignore").strip()
        return reply

    def ping(self) -> str:
        """Pico の疎通確認 (Pico GP0 -> UNO D10 を配線している場合 PONG が返る)"""
        return self.send_raw("PING")

    def reset(self) -> str:
        """全ボタン解放・スティック中央戻し"""
        return self.send_raw("RESET")

    def demo(self) -> str:
        """十字キー 右 -> 左 の動作確認"""
        return self.send_raw("DEMO")

    def tap(self, name: str, duration_ms: int = 100) -> str:
        """指定ボタンまたは十字キーを一定時間押して離す"""
        return self.send_raw(f"TAP {name.upper()} {duration_ms}")

    def hold(self, name: str) -> str:
        """指定ボタンまたは十字キーを押し続ける (解除は reset())"""
        return self.send_raw(f"HOLD {name.upper()}")

    def set_state(
        self,
        buttons: int = 0,
        hat: int = Hat.CENTER,
        lx: int = 128,
        ly: int = 128,
        rx: int = 128,
        ry: int = 128,
        wait_reply: bool = False,
    ) -> str:
        """コントローラーの全状態を直接指定 (画像認識・自動操作ループ向け)"""
        cmd = (
            f"S {int(buttons) & 0x3FFF:04X} {int(hat) & 0x0F:02X} "
            f"{lx & 0xFF:02X} {ly & 0xFF:02X} {rx & 0xFF:02X} {ry & 0xFF:02X}"
        )
        return self.send_raw(cmd, wait_reply=wait_reply)


def print_ports() -> None:
    ports = list(list_ports.comports())
    if not ports:
        print("シリアルポートが見つかりませんでした。Arduino UNO が PC に接続されているか確認してください。")
        return
    print("利用可能なシリアルポート:")
    for p in ports:
        print(f"  {p.device:8s} : {p.description}")


def run_interactive_cli(ctrl: SwitchController) -> None:
    print("=== Switch 2 操作テスト (コマンド入力モード) ===")
    print("入力例: a / b / x / y / up / down / left / right / home / plus / minus / l / r / zl / zr")
    print("特殊コマンド: ping / demo / reset / tap a 300 / quit")
    print()

    reply = ctrl.ping()
    if reply:
        print(f"[PING応答] {reply}")
    else:
        print("[情報] PING応答なし (Pico GP0 -> UNO D10 が未配線の場合は正常です。そのまま送信テストできます)")

    while True:
        try:
            cmd = input("switch> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not cmd:
            continue
        if cmd.lower() in ("quit", "exit", "q"):
            break

        res = ctrl.send_raw(cmd)
        if res:
            print(f"  <- {res}")
        else:
            print("  (送信完了)")


def run_keyboard_mode(ctrl: SwitchController) -> None:
    try:
        import msvcrt
    except ImportError:
        print("--keys モードは Windows 専用です。通常のコマンド入力モードを使ってください。")
        return

    print("=== Switch 2 キーボード即時操作モード (Windows) ===")
    print("  W/A/S/D : 十字キー 上/左/下/右")
    print("  J / K   : Aボタン / Bボタン")
    print("  U / I   : Xボタン / Yボタン")
    print("  Q / E   : L / R")
    print("  H       : HOME")
    print("  P / M   : PLUS (+) / MINUS (-)")
    print("  R       : RESET (全解除)")
    print("  ESC     : 終了")
    print()

    key_map = {
        b"w": "UP",
        b"s": "DOWN",
        b"a": "LEFT",
        b"d": "RIGHT",
        b"j": "A",
        b"k": "B",
        b"u": "X",
        b"i": "Y",
        b"q": "L",
        b"e": "R",
        b"h": "HOME",
        b"p": "PLUS",
        b"m": "MINUS",
    }

    while True:
        ch = msvcrt.getch()
        if ch == b"\x1b":  # ESC
            break
        if ch in (b"\x00", b"\xe0"):
            # 矢印キー対応
            ext = msvcrt.getch()
            arrow_map = {b"H": "UP", b"P": "DOWN", b"K": "LEFT", b"M": "RIGHT"}
            if ext in arrow_map:
                btn = arrow_map[ext]
                print(f"TAP {btn}")
                ctrl.tap(btn, 100)
            continue

        low = ch.lower()
        if low == b"r":
            print("RESET")
            ctrl.reset()
        elif low in key_map:
            btn = key_map[low]
            print(f"TAP {btn}")
            ctrl.tap(btn, 100)


def main() -> int:
    parser = argparse.ArgumentParser(description="PC から Switch 2 を操作するテストツール")
    parser.add_argument("--list", action="store_true", help="利用可能な COM ポート一覧を表示")
    parser.add_argument("--port", type=str, help="Arduino UNO の COM ポート (例: COM3)")
    parser.add_argument("--baud", type=int, default=38400, help="ボーレート (デフォルト: 38400)")
    parser.add_argument("--keys", action="store_true", help="キーボード即時操作モード (Windows)")
    args = parser.parse_args()

    if args.list or not args.port:
        print_ports()
        if not args.port:
            print("\n例: python switch_controller.py --port COM3")
        return 0

    try:
        with SwitchController(args.port, baudrate=args.baud) as ctrl:
            if args.keys:
                run_keyboard_mode(ctrl)
            else:
                run_interactive_cli(ctrl)
    except serial.SerialException as e:
        print(f"シリアルポートを開けませんでした: {e}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
