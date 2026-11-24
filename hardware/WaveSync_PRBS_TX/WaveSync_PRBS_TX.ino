#include <Arduino.h>
#include <avr/interrupt.h>
#include <util/atomic.h>

// WaveSync Phase 2: optical transmitter for the two-board experiment.
// White LED: D3 -> 100 ohm resistor -> LED anode. LED cathode -> GND.
// The transmitter starts on power-up. A nonzero FRAME_LIMIT ends in LED-off idle.
// Match BIT_RATE to --bit-rate in the Python logger and the offline decoder.
constexpr uint16_t BIT_RATE = 250;  // 250 or 500 for the first pilot.
constexpr uint16_t FRAME_LIMIT = 0;  // Continuous at 0; use 24 for a finite pilot.
static_assert(F_CPU == 16000000UL && (BIT_RATE == 250 || BIT_RATE == 500),
              "Use a 16 MHz Uno and a 250 or 500 bps pilot setting.");

// Optical frame: 8 LED-off symbols, 16-bit preamble 0xD5CB, 16-bit frame
// number, then 128 PRBS15 bits. Preamble and frame number are MSB first.
// Frame numbers start at 0 and wrap at 65536. PRBS15 starts at 0x5A3D
// and advances only through payload bits, continuously across frames.
constexpr uint8_t IDLE_SYMBOLS = 8;
constexpr uint8_t PREAMBLE_END = IDLE_SYMBOLS + 16;
constexpr uint8_t NUMBER_END = PREAMBLE_END + 16;
constexpr uint8_t FRAME_SYMBOLS = NUMBER_END + 128;
constexpr uint16_t PREAMBLE = 0xD5CB;
constexpr uint16_t PRBS_SEED = 0x5A3D;

uint8_t symbolInFrame = 0;
uint16_t frameNumber = 0;
uint16_t prbs = PRBS_SEED;

uint8_t nextOpticalBit() {
  uint8_t bit = 0;
  if (symbolInFrame >= NUMBER_END) {
    bit = prbs & 1;
    const uint16_t feedback = (prbs ^ (prbs >> 1)) & 1;
    prbs = (prbs >> 1) | (feedback << 14);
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
  if (FRAME_LIMIT != 0 && frameNumber == FRAME_LIMIT) {
    // The final payload symbol has just completed its full bit period.
    setLed(0);
    TIMSK1 &= ~_BV(OCIE1A);
    return;
  }
  setLed(nextOpticalBit());
}

void setup() {
  pinMode(3, OUTPUT);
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
}

void loop() {}
