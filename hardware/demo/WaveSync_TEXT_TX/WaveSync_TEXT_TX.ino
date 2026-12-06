#include <Arduino.h>
#include <avr/interrupt.h>
#include <util/atomic.h>

// WaveSync live demo: optical transmitter that sends typed text in the pilot frame format.
// Made for the website's live comparison (normal vs improved receiver). The pilot sketches
// (hardware/WaveSync_PRBS_TX, WaveSync_RawLogger) are not changed.
//
// Same frame and timing as WaveSync_PRBS_TX: 8 LED-off guard symbols, 16-bit preamble 0xD5CB,
// 16-bit frame number (MSB first, starts at 0 after reset), then a 128-bit payload, nonstop at
// 500 bits/s. The only difference: the payload is 16 characters of text (ASCII, MSB first,
// padded with spaces) instead of the PRBS15 pattern.
// White LED: D3 -> 100 ohm resistor -> LED anode. LED cathode -> GND.
//
// USB serial, 115200 baud, one command per line:
//   at reset it prints "WSTX ready" and waits with the LED off (so the receivers can measure the
//   room light first, and the LED stays off when the laptop closes the port);
//   "G" starts sending from frame 0 and prints "WSTX start bit_rate=500 frame_limit=0 payload=text";
//   "X" stops: LED off, prints "WSTX stopped frames=<frames started>";
//   "T<text>" (up to 16 printable characters) changes the text; the change takes effect at the
//   next frame and is reported as "WSTX text from=<frame number> <text>".

constexpr uint16_t BIT_RATE = 500;
constexpr uint8_t IDLE_SYMBOLS = 8;
constexpr uint8_t PREAMBLE_END = IDLE_SYMBOLS + 16;
constexpr uint8_t NUMBER_END = PREAMBLE_END + 16;
constexpr uint8_t FRAME_SYMBOLS = NUMBER_END + 128;
constexpr uint16_t PREAMBLE = 0xD5CB;
constexpr uint8_t TEXT_LEN = 16;

uint8_t symbolInFrame = 0;
uint16_t frameNumber = 0;
char text[TEXT_LEN] = {'W', 'A', 'V', 'E', 'S', 'Y', 'N', 'C', ' ', 'L', 'I', 'V', 'E', ' ', ' ', ' '};
char pending[TEXT_LEN];
volatile bool hasPending = false;
volatile bool switched = false;
volatile uint16_t switchedAt = 0;
bool sending = false;

uint8_t nextOpticalBit() {
  uint8_t bit = 0;
  if (symbolInFrame == 0 && hasPending) {
    // New text starts at a frame boundary, so no frame mixes two texts.
    for (uint8_t i = 0; i < TEXT_LEN; i++) text[i] = pending[i];
    hasPending = false;
    switched = true;
    switchedAt = frameNumber;
  }
  if (symbolInFrame >= NUMBER_END) {
    const uint8_t j = symbolInFrame - NUMBER_END;
    bit = (text[j >> 3] >> (7 - (j & 7))) & 1;
  } else if (symbolInFrame >= PREAMBLE_END) {
    bit = (frameNumber >> (NUMBER_END - 1 - symbolInFrame)) & 1;
  } else if (symbolInFrame >= IDLE_SYMBOLS) {
    bit = (PREAMBLE >> (PREAMBLE_END - 1 - symbolInFrame)) & 1;
  }
  if (++symbolInFrame == FRAME_SYMBOLS) {
    symbolInFrame = 0;
    ++frameNumber;
  }
  return bit;
}

void setLed(uint8_t bit) {
  if (bit) {
    PORTD |= _BV(PD3);
  } else {
    PORTD &= ~_BV(PD3);
  }
}

ISR(TIMER1_COMPA_vect) {
  setLed(nextOpticalBit());
}

void startSending() {
  symbolInFrame = 0;
  frameNumber = 0;
  Serial.print(F("WSTX start bit_rate="));
  Serial.print(BIT_RATE);
  Serial.println(F(" frame_limit=0 payload=text"));
  Serial.flush();
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    TCCR1A = 0;
    TCCR1B = 0;
    TCNT1 = 0;
    OCR1A = F_CPU / 8UL / BIT_RATE - 1;
    TIFR1 = _BV(OCF1A);
    setLed(nextOpticalBit());
    TIMSK1 = _BV(OCIE1A);
    TCCR1B = _BV(WGM12) | _BV(CS11);  // CTC, timer clock = F_CPU / 8.
  }
  sending = true;
}

void stopSending() {
  uint16_t frames;
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    TIMSK1 = 0;
    TCCR1B = 0;
    setLed(0);
    frames = frameNumber + (symbolInFrame ? 1 : 0);
  }
  sending = false;
  Serial.print(F("WSTX stopped frames="));
  Serial.println(frames);
}

void setup() {
  pinMode(3, OUTPUT);
  setLed(0);
  Serial.begin(115200);
  Serial.println(F("WSTX ready"));
}

void loop() {
  static char line[TEXT_LEN + 2];
  static uint8_t len = 0;
  while (Serial.available()) {
    const char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      if (len == 1 && line[0] == 'G') {
        if (sending) stopSending();
        startSending();
      } else if (len == 1 && line[0] == 'X') {
        if (sending) stopSending();
      } else if (len >= 1 && line[0] == 'T' && !hasPending) {
        for (uint8_t i = 0; i < TEXT_LEN; i++) {
          const char ch = (i + 1 < len) ? line[i + 1] : ' ';
          pending[i] = (ch >= 32 && ch <= 126) ? ch : '?';
        }
        hasPending = true;
      }
      len = 0;
    } else if (len < sizeof(line)) {
      line[len++] = c;
    }
  }
  if (switched) {
    uint16_t at;
    char copy[TEXT_LEN + 1];
    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
      switched = false;
      at = switchedAt;
      for (uint8_t i = 0; i < TEXT_LEN; i++) copy[i] = text[i];
    }
    copy[TEXT_LEN] = 0;
    Serial.print(F("WSTX text from="));
    Serial.print(at);
    Serial.print(' ');
    Serial.println(copy);
  }
}
