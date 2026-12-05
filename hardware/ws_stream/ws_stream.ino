// WaveSync Phase 5 feasibility prototype: the streaming stronger receiver on the Uno.
// Not yet run on hardware. Sampling is the raw logger's method (Timer1 compare A at
// 4 kHz starts each conversion and reads the previous one); the receiver code is the
// same ws_stream.h that is tested offline on the pilot recordings.
//
// Serial (115200 baud):
//   '2' / '5' : start live decoding at 250 / 500 bps (the first 0.75 s must be LED-off)
//   'X'       : stop
//   'B'       : benchmark: cycles per ws_sample() call on a synthetic input with sampling
//               stopped (Timer1 at F_CPU, prescaler 1); prints mean and maximum
// Live output: "F <first preamble sample> <frame number> <payload hex>", and
//   "O <samples dropped>" if processing fell behind the sampling interrupt.
#include <Arduino.h>
#include <util/atomic.h>
#include "ws_stream.h"

constexpr uint16_t SAMPLE_HZ = 4000;
constexpr uint16_t TIMER_TOP = F_CPU / 8UL / SAMPLE_HZ - 1;
constexpr uint8_t ADC_CONFIG = _BV(ADEN) | _BV(ADPS2) | _BV(ADPS1) | _BV(ADPS0);
constexpr uint32_t DPHI_100HZ = 107374182UL;  // 100 Hz at 4 kHz, 2^32 per cycle
constexpr uint16_t CAL_SAMPLES = 3000;        // 0.75 s LED-off window
constexpr uint8_t QUEUE = 32;                 // power of two

static ws_t rx;
volatile uint16_t queue[QUEUE];
volatile uint8_t head = 0;
volatile uint16_t dropped = 0;
uint8_t tail = 0;
bool running = false;

ISR(TIMER1_COMPA_vect) {
  const bool ready = ADCSRA & _BV(ADIF);
  const uint16_t adc = ADC;
  ADCSRA = ADC_CONFIG | _BV(ADIF) | _BV(ADSC);
  if (!ready) return;
  const uint8_t next = (head + 1) & (QUEUE - 1);
  if (next == tail) { ++dropped; return; }  // tail is only read here: one-byte access
  queue[head] = adc;
  head = next;
}

void startTimer() {
  ADMUX = _BV(REFS0);
  DIDR0 |= _BV(ADC0D);
  ADCSRB = 0;
  ADCSRA = ADC_CONFIG | _BV(ADSC);
  while (ADCSRA & _BV(ADSC)) {}
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    TCCR1A = 0; TCCR1B = 0; TCNT1 = 0;
    OCR1A = TIMER_TOP;
    TIFR1 = _BV(OCF1A);
    TIMSK1 = _BV(OCIE1A);
    ADCSRA = ADC_CONFIG | _BV(ADIF) | _BV(ADSC);
    TCCR1B = _BV(WGM12) | _BV(CS11);
  }
}

void stopTimer() { TIMSK1 = 0; TCCR1B = 0; ADCSRA = 0; running = false; }

void printFrame() {
  Serial.print(F("F "));
  Serial.print(rx.frame_start);
  Serial.print(' ');
  Serial.print((uint16_t)((rx.data[0] << 8) | rx.data[1]));
  Serial.print(' ');
  for (uint8_t j = 2; j < WS_FRAME_DATA_BITS / 8; j++) {
    if (rx.data[j] < 16) Serial.print('0');
    Serial.print(rx.data[j], HEX);
  }
  Serial.println();
}

void benchmark() {
  stopTimer();
  ws_init(&rx, 8, CAL_SAMPLES, DPHI_100HZ);
  uint32_t total = 0;
  uint16_t worst = 0;
  uint16_t lfsr = 0x5A3D;
  TCCR1A = 0; TCCR1B = _BV(CS10);  // free-running at F_CPU
  for (uint16_t n = 0; n < 8000; n++) {
    if ((n & 7) == 0) lfsr = (lfsr >> 1) ^ (-(lfsr & 1u) & 0xB400u);
    const uint16_t adc = 60 + (n > CAL_SAMPLES && (lfsr & 1) ? 120 : 0) + ((n / 20) & 1 ? 25 : 0);
    const uint16_t t0 = TCNT1;
    ws_sample(&rx, adc);
    const uint16_t dt = TCNT1 - t0;
    total += dt;
    if (dt > worst) worst = dt;
  }
  TCCR1B = 0;
  Serial.print(F("B cycles per sample: mean "));
  Serial.print(total / 8000);
  Serial.print(F(", max "));
  Serial.print(worst);
  Serial.print(F(" of "));
  Serial.println(F_CPU / SAMPLE_HZ);
}

void setup() {
  Serial.begin(115200);
  Serial.println(F("WSRX ready"));
}

void loop() {
  if (Serial.available()) {
    const char c = Serial.read();
    if (c == '2' || c == '5') {
      ws_init(&rx, c == '2' ? 16 : 8, CAL_SAMPLES, DPHI_100HZ);
      tail = head; dropped = 0;
      startTimer();
      running = true;
    } else if (c == 'X') {
      stopTimer();
    } else if (c == 'B') {
      benchmark();
    }
  }
  while (running && tail != head) {
    const uint16_t adc = queue[tail];
    tail = (tail + 1) & (QUEUE - 1);
    ws_sample(&rx, adc);
    if (rx.frame_ready) printFrame();
  }
  if (dropped) {
    uint16_t d;
    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { d = dropped; dropped = 0; }
    Serial.print(F("O "));
    Serial.println(d);
  }
}
