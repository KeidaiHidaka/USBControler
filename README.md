# Switch 2 USB コントローラー操作環境 (Arduino UNO + Raspberry Pi Pico)

PC から **Arduino UNO（中継）＋ Raspberry Pi Pico（Switch 互換コントローラー）** を経由して、Nintendo Switch 2 を操作するための最小構成一式です。

```text
[PC (Python / Arduinoシリアルモニタ)]
       │ (USB)
       ▼
[Arduino UNO]  uno_serial_bridge.ino
       │ (UART + 抵抗分圧: 5V → 3.3V以下)
       ▼
[Raspberry Pi Pico]  pico_switch_controller.ino (HORI コントローラー偽装)
       │ (USB)
       ▼
[Nintendo Switch 2 ドック]
```

---

## 0. 事前準備

### Switch 2 側の設定（必須）
1. Switch 2 の **設定** → **コントローラーと周辺機器** を開く
2. **「Proコントローラーの有線通信」** を **ON** にする
3. Pico と Switch 2 をつなぐ microUSB ケーブルは、必ず **データ通信対応** のものを使う（充電専用ケーブルは認識されません）

### Arduino IDE の準備
1. Arduino IDE を開き、**ファイル → 基本設定** の「追加のボードマネージャの URL」に以下を追加：
   ```text
   https://github.com/earlephilhower/arduino-pico/releases/download/global/package_rp2040_index.json
   ```
2. **ツール → ボード → ボードマネージャ** で `pico` を検索し、**Raspberry Pi Pico/RP2040/RP2350 (by Earle F. Philhower, III)** をインストール

---

## Step 1: まず Pico 単体で Switch 2 に認識させるテスト（配線なし）

最初に UNO や配線なしで、**Pico が Switch 2 に USB コントローラーとして認識されるか**だけを確認します。

1. `pico_switch_controller/pico_switch_controller.ino` を Arduino IDE で開く
2. 先頭付近の `#define STANDALONE_TEST_MODE 1` が **`1`** になっていることを確認
3. Arduino IDE の **ツール** メニューを以下のように設定：
   - **ボード**: `Raspberry Pi Pico`
   - **USB Stack**: **`Adafruit TinyUSB`**（※ここを変え忘れるとコンパイルエラーになります！）
4. **Pico 上の白い `BOOTSEL` ボタンを押しながら** PC に USB 接続し、書き込み（マイコンボードに書き込む）を実行
5. 書き込みが終わったら PC から抜き、**Switch 2 のドックの USB ポート**に挿す
6. Switch 2 のホーム画面で **2秒おきにカーソルが右・左へ自動で動けば大成功！**

> [!NOTE]
> Switch に純粋なコントローラーとして認識させるため、このプログラムでは Pico の USB シリアルポートを無効化しています。
> **書き込み後、PC に挿しても Arduino IDE の「ポート」に Pico が出なくなりますが正常です。**
> 次回 Pico を書き直すときは、毎回 **`BOOTSEL` ボタンを押しながら PC に挿して** 書き込んでください。

---

## Step 2: Arduino UNO と Pico を配線して PC から操作する

Step 1 が動いたら、PC からの操作に切り替えます！

### 1. Pico を PC 操作モードにして書き込み直す
1. `pico_switch_controller/pico_switch_controller.ino` の 29 行目を以下に変更：
   ```cpp
   #define STANDALONE_TEST_MODE 0
   ```
2. **`BOOTSEL` ボタンを押しながら** Pico を PC に挿して書き込む

### 2. Arduino UNO に中継プログラムを書き込む
1. `uno_serial_bridge/uno_serial_bridge.ino` を Arduino IDE で開く
2. **ツール → ボード** を `Arduino Uno`、**ポート** を UNO の COM ポートに設定して書き込む

### 3. UNO と Pico を配線する（⚠️ 抵抗分圧必須）

UNO は **5V**、Pico は **3.3V（5V 非耐圧）** なので、**UNO D11 → Pico GP1** の間に抵抗2本で分圧回路を入れます。

```text
UNO D11 (TX, 5V) ──[ R1 ]──┬──▶ Pico GP1 (物理2番ピン / RX)
                           │
                         [ R2 ]
                           │
UNO GND ───────────────────┴─── Pico GND (物理3番ピン)

(任意: 応答 OK/PONG を受け取りたい場合のみ・直結OK)
Pico GP0 (物理1番ピン / TX) ───▶ UNO D10 (RX)
```

**おすすめの抵抗（R1 と R2）の組み合わせ：**
- `R1 = 1kΩ`, `R2 = 2kΩ`（約 3.3V）
- `R1 = 10kΩ`, `R2 = 20kΩ`（約 3.3V）
- **`R1 = 1kΩ`, `R2 = 1kΩ`** または **`R1 = 10kΩ`, `R2 = 10kΩ`**（2.5V：同じ抵抗2本でも安全に動作！）

> [!WARNING]
> **UNO D11 と Pico GP1 は絶対に直結しないでください（5V が入り Pico 破損の原因になります）。**
> また、UNO の 5V ピンと Pico の電源ピンは繋がず、電源はそれぞれの USB ケーブル（UNO は PC、Pico は Switch 2）から供給し、**GND 同士だけ共通接続**してください。

---

## Step 3: PC から Switch 2 を操作してみる

- **Arduino UNO** → USB で **PC** に接続
- **Raspberry Pi Pico** → USB で **Switch 2 ドック** に接続

### 方法A：Arduino IDE のシリアルモニタで即テスト（Python 不要）
1. Arduino IDE で UNO の COM ポートを選択し、**シリアルモニタ**を開く
2. ボーレートを **`38400`**、改行設定を **`LF のみ`（または `CR および LF`）** にする
3. 以下を打って Enter：
   - `demo` → 十字キー 右→左 が動く
   - `a` / `b` / `right` / `left` / `home` → 各ボタンを 100ms 押す
   - `ping` → GP0↔D10 を繋いでいれば `PONG MOUNTED` と返る

### 方法B：Python スクリプトから操作する
```powershell
pip install -r pc_controller/requirements.txt

# 1. UNO の COM ポートを確認
python pc_controller/switch_controller.py --list

# 2. コマンド入力モードで操作 (例: COM3)
python pc_controller/switch_controller.py --port COM3

# 3. キーボード即時操作モード (WASD + J/K などでそのまま操作!)
python pc_controller/switch_controller.py --port COM3 --keys
```

※将来キャプチャーボード（OpenCV 等）と連携するときは、`pc_controller/switch_controller.py` 内の `SwitchController` クラスを `import` して `ctrl.tap("A")` や `ctrl.set_state(...)` を呼ぶだけで操作できます！

---

## トラブルシューティング

- **Switch 2 でまったく反応しない（Step 1）**
  - Switch 2 の「Proコントローラーの有線通信」が ON か確認
  - Switch 2 の「コントローラー」→「持ちかた/順番を変える」画面を開いて確認（またはドックの別の USB ポートに挿し直す）
  - 充電専用ケーブルを使っていないか確認（Pico の LED が 0.5 秒周期で点滅しっぱなしなら USB 通信できていません）
- **Arduino IDE でコンパイルエラーが出る**
  - **ツール → USB Stack** が `Adafruit TinyUSB` になっているか確認
- **UNO 経由でコマンドを送っても Pico が反応しない（Step 2）**
  - UNO の LED がコマンド送信時に一瞬光るか確認（光らなければ PC↔UNO 間のポート・ボーレート `38400` を確認）
  - `UNO D11 → 抵抗 → Pico GP1 (物理2番ピン)` と `UNO GND ↔ Pico GND (物理3番ピン)` の配線を確認（Pico のピン番号は USB コネクタを上にして左上が 1番=GP0、その下が 2番=GP1、その下が 3番=GND です）
  - `pico_switch_controller.ino` の `UART_BAUD` と UNO 側 `BAUD_RATE` が両方 `38400` か確認
