/*
 * Nintendo Switch / Switch 2 USB Controller Emulator for Raspberry Pi Pico
 *
 * Arduino IDE 設定 (Tools メニュー):
 *   - Board:     Raspberry Pi Pico (Earle Philhower "arduino-pico" コア)
 *   - USB Stack: Adafruit TinyUSB  <-- 必須!
 *
 * 使い方:
 *   [Step 1] Pico 単体で Switch 2 に認識させるテスト:
 *     下の STANDALONE_TEST_MODE を 1 のまま書き込んで Switch 2 のドックに挿す。
 *     2秒おきに十字キーの「右」「左」を自動で押します。
 *
 *   [Step 2] PC -> Arduino UNO -> Pico で Switch 2 を操作:
 *     STANDALONE_TEST_MODE を 0 にして書き込み直す。
 *     UNO と UART 接続して PC からコマンド送信します。
 *
 * ※ 注意:
 *   Switch に純粋なコントローラーとして認識させるため、USB シリアル(CDC)を無効化しています。
 *   次回 Pico を書き直すときは、Pico 上の白い BOOTSEL ボタンを押しながら PC に接続してください。
 */

#include <Adafruit_TinyUSB.h>
#include <ctype.h>
#include <stdlib.h>
#include <string.h>

// ============================================================
// 設定切り替え
//   1 = Step 1: Pico 単体テストモード (2秒おきに 十字キー右 <-> 左 を押す)
//   0 = Step 2: PC (UNO経由 UART) 操作モード
// ============================================================
#define STANDALONE_TEST_MODE 0

// UART 設定 (UNO との通信用)
// Pico GP0 (Pin 1) = TX -> UNO D10 (RX) [省略可]
// Pico GP1 (Pin 2) = RX <- [抵抗分圧] <- UNO D11 (TX) [必須]
static const uint32_t UART_BAUD = 38400;

// ============================================================
// HORI ポッ拳コントローラー (VID: 0x0F0D, PID: 0x0092) HID 定義
// ============================================================
static const uint16_t SWITCH_VID = 0x0F0D;
static const uint16_t SWITCH_PID = 0x0092;

// ボタンビット定義
enum SwitchButton : uint16_t {
  BTN_NONE    = 0x0000,
  BTN_Y       = 0x0001,
  BTN_B       = 0x0002,
  BTN_A       = 0x0004,
  BTN_X       = 0x0008,
  BTN_L       = 0x0010,
  BTN_R       = 0x0020,
  BTN_ZL      = 0x0040,
  BTN_ZR      = 0x0080,
  BTN_MINUS   = 0x0100,
  BTN_PLUS    = 0x0200,
  BTN_LCLICK  = 0x0400,
  BTN_RCLICK  = 0x0800,
  BTN_HOME    = 0x1000,
  BTN_CAPTURE = 0x2000,
};

// 十字キー (Hat Switch) 定義
enum SwitchHat : uint8_t {
  HAT_UP         = 0x00,
  HAT_UP_RIGHT   = 0x01,
  HAT_RIGHT      = 0x02,
  HAT_DOWN_RIGHT = 0x03,
  HAT_DOWN       = 0x04,
  HAT_DOWN_LEFT  = 0x05,
  HAT_LEFT       = 0x06,
  HAT_UP_LEFT    = 0x07,
  HAT_CENTER     = 0x08,
};

// 8バイト HID レポート構造体
typedef struct __attribute__((packed)) {
  uint16_t buttons;
  uint8_t  hat;
  uint8_t  lx;
  uint8_t  ly;
  uint8_t  rx;
  uint8_t  ry;
  uint8_t  vendor;
} SwitchReport;

// HORI ポッ拳コントローラー互換 HID レポートディスクリプタ
static const uint8_t desc_hid_report[] = {
  0x05, 0x01,        // Usage Page (Generic Desktop Ctrls)
  0x09, 0x05,        // Usage (Game Pad)
  0xA1, 0x01,        // Collection (Application)
  0x15, 0x00,        //   Logical Minimum (0)
  0x25, 0x01,        //   Logical Maximum (1)
  0x35, 0x00,        //   Physical Minimum (0)
  0x45, 0x01,        //   Physical Maximum (1)
  0x75, 0x01,        //   Report Size (1)
  0x95, 0x0E,        //   Report Count (14)
  0x05, 0x09,        //   Usage Page (Button)
  0x19, 0x01,        //   Usage Minimum (0x01)
  0x29, 0x0E,        //   Usage Maximum (0x0E)
  0x81, 0x02,        //   Input (Data,Var,Abs)
  0x95, 0x02,        //   Report Count (2) - padding
  0x81, 0x01,        //   Input (Const,Array,Abs)
  0x05, 0x01,        //   Usage Page (Generic Desktop Ctrls)
  0x25, 0x07,        //   Logical Maximum (7)
  0x46, 0x3B, 0x01,  //   Physical Maximum (315)
  0x75, 0x04,        //   Report Size (4)
  0x95, 0x01,        //   Report Count (1)
  0x65, 0x14,        //   Unit (System: English Rotation, Degrees)
  0x09, 0x39,        //   Usage (Hat switch)
  0x81, 0x42,        //   Input (Data,Var,Abs,Null State)
  0x65, 0x00,        //   Unit (None)
  0x95, 0x01,        //   Report Count (1) - padding
  0x81, 0x01,        //   Input (Const,Array,Abs)
  0x26, 0xFF, 0x00,  //   Logical Maximum (255)
  0x46, 0xFF, 0x00,  //   Physical Maximum (255)
  0x09, 0x30,        //   Usage (X)
  0x09, 0x31,        //   Usage (Y)
  0x09, 0x32,        //   Usage (Z)
  0x09, 0x35,        //   Usage (Rz)
  0x75, 0x08,        //   Report Size (8)
  0x95, 0x04,        //   Report Count (4)
  0x81, 0x02,        //   Input (Data,Var,Abs)
  0x06, 0x00, 0xFF,  //   Usage Page (Vendor Defined 0xFF00)
  0x09, 0x20,        //   Usage (0x20)
  0x95, 0x01,        //   Report Count (1)
  0x81, 0x02,        //   Input (Data,Var,Abs)
  0x0A, 0x21, 0x26,  //   Usage (0x2621)
  0x95, 0x08,        //   Report Count (8)
  0x91, 0x02,        //   Output (Data,Var,Abs)
  0xC0,              // End Collection
};

Adafruit_USBD_HID usb_hid;
SwitchReport currentReport;

// UART 行バッファ
static char lineBuf[96];
static size_t linePos = 0;

// TAP 自動リリース用タイマー
static bool autoReleaseActive = false;
static uint32_t autoReleaseAtMs = 0;

// LED フィードバック用
static uint32_t ledOffAtMs = 0;

// ホストからの OUT レポート受け取りコールバック (応答用ダミー)
void hid_set_report_callback(uint8_t report_id, hid_report_type_t report_type,
                             uint8_t const* buffer, uint16_t bufsize) {
  (void)report_id;
  (void)report_type;
  (void)buffer;
  (void)bufsize;
}

void resetReport() {
  currentReport.buttons = BTN_NONE;
  currentReport.hat     = HAT_CENTER;
  currentReport.lx      = 0x80;
  currentReport.ly      = 0x80;
  currentReport.rx      = 0x80;
  currentReport.ry      = 0x80;
  currentReport.vendor  = 0x00;
  autoReleaseActive     = false;
}

void sendCurrentReport() {
  if (TinyUSBDevice.mounted() && usb_hid.ready()) {
    usb_hid.sendReport(0, &currentReport, sizeof(currentReport));
  }
}

void pulseLed(uint32_t durationMs = 60) {
  digitalWrite(LED_BUILTIN, HIGH);
  ledOffAtMs = millis() + durationMs;
}

// ボタン名 / 方向名を解析して currentReport にセット
bool applyNamedInput(const char* name) {
  resetReport();
  if      (strcasecmp(name, "Y")       == 0) currentReport.buttons = BTN_Y;
  else if (strcasecmp(name, "B")       == 0) currentReport.buttons = BTN_B;
  else if (strcasecmp(name, "A")       == 0) currentReport.buttons = BTN_A;
  else if (strcasecmp(name, "X")       == 0) currentReport.buttons = BTN_X;
  else if (strcasecmp(name, "L")       == 0) currentReport.buttons = BTN_L;
  else if (strcasecmp(name, "R")       == 0) currentReport.buttons = BTN_R;
  else if (strcasecmp(name, "ZL")      == 0) currentReport.buttons = BTN_ZL;
  else if (strcasecmp(name, "ZR")      == 0) currentReport.buttons = BTN_ZR;
  else if (strcasecmp(name, "MINUS")   == 0) currentReport.buttons = BTN_MINUS;
  else if (strcasecmp(name, "PLUS")    == 0) currentReport.buttons = BTN_PLUS;
  else if (strcasecmp(name, "LCLICK")  == 0) currentReport.buttons = BTN_LCLICK;
  else if (strcasecmp(name, "RCLICK")  == 0) currentReport.buttons = BTN_RCLICK;
  else if (strcasecmp(name, "HOME")    == 0) currentReport.buttons = BTN_HOME;
  else if (strcasecmp(name, "CAPTURE") == 0) currentReport.buttons = BTN_CAPTURE;
  else if (strcasecmp(name, "UP")      == 0) currentReport.hat = HAT_UP;
  else if (strcasecmp(name, "RIGHT")   == 0) currentReport.hat = HAT_RIGHT;
  else if (strcasecmp(name, "DOWN")    == 0) currentReport.hat = HAT_DOWN;
  else if (strcasecmp(name, "LEFT")    == 0) currentReport.hat = HAT_LEFT;
  else return false;
  return true;
}

void runBlockingTap(const char* name, uint32_t pressMs, uint32_t waitMs) {
  if (!applyNamedInput(name)) return;
  uint32_t t0 = millis();
  while (millis() - t0 < pressMs) {
    sendCurrentReport();
    delay(8);
  }
  resetReport();
  t0 = millis();
  while (millis() - t0 < waitMs) {
    sendCurrentReport();
    delay(8);
  }
}

void processCommandLine(char* line) {
  // 前後の空白除去
  while (*line == ' ' || *line == '\t') line++;
  size_t len = strlen(line);
  while (len > 0 && (line[len - 1] == ' ' || line[len - 1] == '\t')) {
    line[--len] = '\0';
  }
  if (len == 0) return;

  pulseLed(50);

  // 1) PING -> 接続確認 (USB マウント状態も返す)
  if (strcasecmp(line, "PING") == 0) {
    if (TinyUSBDevice.mounted()) {
      Serial1.println("PONG MOUNTED");
    } else {
      Serial1.println("PONG WAITING_USB");
    }
    return;
  }

  // 2) RESET -> 全解除
  if (strcasecmp(line, "RESET") == 0) {
    resetReport();
    Serial1.println("OK");
    return;
  }

  // 3) DEMO -> 十字キー 右 -> 左 の簡単テスト
  if (strcasecmp(line, "DEMO") == 0) {
    runBlockingTap("RIGHT", 120, 300);
    runBlockingTap("LEFT",  120, 300);
    Serial1.println("OK");
    return;
  }

  // 4) S <BTN_HEX> <HAT_HEX> <LX_HEX> <LY_HEX> <RX_HEX> <RY_HEX>
  //    例: S 0004 08 80 80 80 80  (Aボタン押下)
  if ((line[0] == 'S' || line[0] == 's') && line[1] == ' ') {
    unsigned int btn = 0, hat = 8, lx = 0x80, ly = 0x80, rx = 0x80, ry = 0x80;
    if (sscanf(line + 2, "%x %x %x %x %x %x", &btn, &hat, &lx, &ly, &rx, &ry) == 6) {
      currentReport.buttons = (uint16_t)(btn & 0x3FFF);
      currentReport.hat     = (uint8_t)(hat & 0x0F);
      currentReport.lx      = (uint8_t)(lx & 0xFF);
      currentReport.ly      = (uint8_t)(ly & 0xFF);
      currentReport.rx      = (uint8_t)(rx & 0xFF);
      currentReport.ry      = (uint8_t)(ry & 0xFF);
      currentReport.vendor  = 0x00;
      autoReleaseActive     = false;
      Serial1.println("OK");
      return;
    }
    Serial1.println("ERR");
    return;
  }

  // 5) TAP <NAME> [MS]
  //    例: TAP A  /  TAP RIGHT 150
  if (strncasecmp(line, "TAP ", 4) == 0) {
    char name[16] = {0};
    unsigned int ms = 100;
    int parsed = sscanf(line + 4, "%15s %u", name, &ms);
    if (parsed >= 1 && applyNamedInput(name)) {
      if (ms < 20) ms = 20;
      if (ms > 5000) ms = 5000;
      autoReleaseActive = true;
      autoReleaseAtMs   = millis() + ms;
      Serial1.println("OK");
      return;
    }
    Serial1.println("ERR");
    return;
  }

  // 6) HOLD <NAME>
  if (strncasecmp(line, "HOLD ", 5) == 0) {
    char name[16] = {0};
    if (sscanf(line + 5, "%15s", name) == 1 && applyNamedInput(name)) {
      autoReleaseActive = false;
      Serial1.println("OK");
      return;
    }
    Serial1.println("ERR");
    return;
  }

  // 7) 単体ボタン名だけでも 100ms タップとして受け付け (シリアルモニタ用)
  if (applyNamedInput(line)) {
    autoReleaseActive = true;
    autoReleaseAtMs   = millis() + 100;
    Serial1.println("OK");
    return;
  }

  Serial1.println("ERR");
}

void pollUart() {
  while (Serial1.available() > 0) {
    char c = (char)Serial1.read();
    if (c == '\r' || c == '\n') {
      if (linePos > 0) {
        lineBuf[linePos] = '\0';
        processCommandLine(lineBuf);
        linePos = 0;
      }
    } else if (linePos < sizeof(lineBuf) - 1) {
      lineBuf[linePos++] = c;
    }
  }
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);

  resetReport();

  // Hardware UART0 (GP0=TX, GP1=RX) を開始
  Serial1.setTX(0);
  Serial1.setRX(1);
  Serial1.begin(UART_BAUD);

  // TinyUSB を純粋な Switch 互換 HID コントローラーとして再構成
  if (!TinyUSBDevice.isInitialized()) {
    TinyUSBDevice.begin(0);
  }
  if (TinyUSBDevice.mounted()) {
    TinyUSBDevice.detach();
    delay(20);
  }

  // デフォルトの USB シリアル(CDC)を除去し、純粋な HID のみにする
  TinyUSBDevice.clearConfiguration();

  // HORI ポッ拳コントローラーの VID / PID に偽装
  TinyUSBDevice.setID(SWITCH_VID, SWITCH_PID);
  TinyUSBDevice.setManufacturerDescriptor("HORI CO.,LTD.");
  TinyUSBDevice.setProductDescriptor("POKKEN CONTROLLER");

  usb_hid.setPollInterval(2);
  usb_hid.setReportDescriptor(desc_hid_report, sizeof(desc_hid_report));
  usb_hid.setReportCallback(NULL, hid_set_report_callback);
  usb_hid.begin();

  TinyUSBDevice.attach();
}

void loop() {
  uint32_t now = millis();

  // UNO (PC) からのシリアルコマンドを常に監視
  pollUart();

  // USB 未接続の間は LED をゆっくり点滅
  if (!TinyUSBDevice.mounted()) {
    digitalWrite(LED_BUILTIN, (now / 500) % 2 ? HIGH : LOW);
    delay(10);
    return;
  }

  // LED パルス自動消灯
  if (ledOffAtMs != 0 && (int32_t)(now - ledOffAtMs) >= 0) {
    digitalWrite(LED_BUILTIN, LOW);
    ledOffAtMs = 0;
  }

#if STANDALONE_TEST_MODE
  // Step 1: Pico 単体テストモード
  // Switch 2 のホーム画面でカーソルが「右」→「左」と2秒おきに動きます
  static uint32_t lastStepMs = 0;
  static bool moveRight = true;

  if (now - lastStepMs >= 2000) {
    lastStepMs = now;
    pulseLed(150);
    if (moveRight) {
      applyNamedInput("RIGHT");
    } else {
      applyNamedInput("LEFT");
    }
    autoReleaseActive = true;
    autoReleaseAtMs   = now + 120;
    moveRight = !moveRight;
  }
#endif

  // TAP の自動リリース処理
  if (autoReleaseActive && (int32_t)(now - autoReleaseAtMs) >= 0) {
    resetReport();
  }

  // 8ms ごと (約 125Hz) に現在のコントローラー状態を送信
  static uint32_t lastReportMs = 0;
  if (now - lastReportMs >= 8) {
    lastReportMs = now;
    sendCurrentReport();
  }
}
