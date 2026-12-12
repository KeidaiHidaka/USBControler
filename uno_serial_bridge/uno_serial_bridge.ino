/*
 * USB-to-UART Bridge for Arduino UNO
 * PC (USB Serial) <---> Arduino UNO <---> Raspberry Pi Pico (UART0)
 *
 * Arduino IDE 設定 (Tools メニュー):
 *   - Board: Arduino Uno
 *   - Port:  UNO が接続されている COM ポート
 *
 * 配線 (重要: UNO は 5V、Pico は 3.3V のため必ず抵抗分圧を入れること！):
 *   - UNO D11 (TX, 5V) --[ 抵抗 R1 ]--+--> Pico GP1 (Pin 2, RX, 3.3V以下)
 *                                     |
 *                                 [ 抵抗 R2 ]
 *                                     |
 *   - UNO GND ------------------------+--- Pico GND (Pin 3)
 *
 *   (任意: Pico からの応答 OK/PONG を受け取りたい場合のみ)
 *   - Pico GP0 (Pin 1, TX, 3.3V) --------> UNO D10 (RX)  ※ここは直結でOK
 *
 * おすすめの抵抗組み合わせ:
 *   - R1 = 1kΩ,  R2 = 2kΩ  (約 3.3V)
 *   - R1 = 10kΩ, R2 = 20kΩ (約 3.3V)
 *   - R1 = 1kΩ,  R2 = 1kΩ  (2.5V: 同じ抵抗2本でも安全に動作!)
 *   - R1 = 10kΩ, R2 = 10kΩ (2.5V: 同じ抵抗2本でも安全に動作!)
 */

#include <SoftwareSerial.h>

static const uint8_t PIN_PICO_RX = 10; // UNO D10 <- Pico GP0 (TX) [任意]
static const uint8_t PIN_PICO_TX = 11; // UNO D11 -> [抵抗分圧] -> Pico GP1 (RX) [必須]
static const uint32_t BAUD_RATE  = 38400;

SoftwareSerial picoSerial(PIN_PICO_RX, PIN_PICO_TX);

static char pcLineBuf[96];
static size_t pcLinePos = 0;
static uint32_t ledOffAtMs = 0;

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);

  Serial.begin(BAUD_RATE);
  picoSerial.begin(BAUD_RATE);
}

void loop() {
  uint32_t now = millis();

  // LED 自動消灯
  if (ledOffAtMs != 0 && (int32_t)(now - ledOffAtMs) >= 0) {
    digitalWrite(LED_BUILTIN, LOW);
    ledOffAtMs = 0;
  }

  // PC -> Pico (1行まとめて転送することで SoftwareSerial の衝突を防ぐ)
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r' || c == '\n') {
      if (pcLinePos > 0) {
        pcLineBuf[pcLinePos] = '\0';
        picoSerial.println(pcLineBuf);
        pcLinePos = 0;

        digitalWrite(LED_BUILTIN, HIGH);
        ledOffAtMs = now + 40;
      }
    } else if (pcLinePos < sizeof(pcLineBuf) - 1) {
      pcLineBuf[pcLinePos++] = c;
    }
  }

  // Pico -> PC (応答をそのまま返す)
  while (picoSerial.available() > 0) {
    Serial.write(picoSerial.read());
  }
}
