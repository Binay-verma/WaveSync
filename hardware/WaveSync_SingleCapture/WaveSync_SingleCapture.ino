#include <Arduino.h>
#include <avr/interrupt.h>
#include <util/atomic.h>
#include <util/crc16.h>
#include <string.h>

// WaveSync Phase 2: single-Uno optical capture with true bit labels.
// LM358 pin 1 -> A0. The receiver circuit and this Uno share GND.
// White LED: D3 -> 100 ohm resistor -> LED anode. LED cathode -> GND.
// Python starts the test. Its --ambient option keeps D3 low for the whole run.
constexpr uint32_t SERIAL_BAUD = 500000;  // Match Python --baud; 1000000 also supported.
constexpr uint8_t ADC_BITS = 10;          // 8 uses the upper eight ADC bits.
constexpr uint16_t SAMPLE_HZ = 4000;
constexpr uint16_t BIT_RATE = 250;  // Match Python --bit-rate, 250 or 500.
constexpr uint16_t REPORTED_BIT_RATE = BIT_RATE;
constexpr uint8_t SAMPLES_PER_SYMBOL = SAMPLE_HZ / BIT_RATE;
static_assert((BIT_RATE == 250 || BIT_RATE == 500) && SAMPLE_HZ % BIT_RATE == 0,
              "Select a supported optical rate.");
constexpr bool HAS_TRUTH = true;
static_assert(F_CPU == 16000000UL, "Use a 16 MHz Uno.");
static_assert(SERIAL_BAUD == 500000 || SERIAL_BAUD == 1000000,
              "Use 500000 or 1000000 baud.");
static_assert(ADC_BITS == 8 || ADC_BITS == 10, "Use 8- or 10-bit samples.");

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

uint8_t heldBit = 0;
uint8_t tickInSymbol = 0;

constexpr uint8_t PACKET_SAMPLES = 64;
constexpr uint8_t BLOCK_SLOTS = 3;
constexpr uint8_t ADC_BYTES = (ADC_BITS == 8) ? 1 : 2;
constexpr uint8_t ADC_PRESCALER = _BV(ADPS2) | _BV(ADPS1) | _BV(ADPS0);
constexpr uint16_t TIMER_TOP = F_CPU / 8UL / SAMPLE_HZ - 1;
constexpr uint16_t TRIGGER_COMPARE = F_CPU / 8UL / 20000UL - 1;  // About 50 us.
constexpr uint16_t TRUTH_MASK = 1U << 10;

struct SampleBlock {
  uint32_t firstSample;
  uint16_t words[PACKET_SAMPLES];
};

volatile SampleBlock blocks[BLOCK_SLOTS];
volatile uint8_t readSlot = 0;   // Only loop() advances the read slot.
volatile uint8_t writeSlot = 0;  // Only the timer ISR publishes a full block.
uint8_t nextWriteSlot = 0;
uint8_t blockPosition = 0;
uint32_t sampleIndex = 0;
bool keepBlock = false;
bool running = false;
bool ambientOnly = false;

uint8_t followingSlot(uint8_t slot) {
  ++slot;
  return slot == BLOCK_SLOTS ? 0 : slot;
}

ISR(TIMER1_COMPA_vect) {
  // Compare B triggered the ADC earlier in this tick. Clear its flag so the
  // next compare produces a fresh trigger edge. The result belongs to the LED
  // state that was held during that tick.
  TIFR1 = _BV(OCF1B);
  if (blockPosition == 0) {
    nextWriteSlot = followingSlot(writeSlot);
    keepBlock = nextWriteSlot != readSlot;
    if (keepBlock) {
      blocks[writeSlot].firstSample = sampleIndex;
    }
  }
  if (ADCSRA & _BV(ADIF)) {
    const uint16_t adc = ADC_BITS == 8 ? ADCH : ADC;  // 10-bit read is ADCL, then ADCH.
    ADCSRA |= _BV(ADIF);  // Write one to clear the conversion-complete flag.
    if (keepBlock) {
      blocks[writeSlot].words[blockPosition] = adc | (heldBit ? TRUTH_MASK : 0);
    }
  } else {
    keepBlock = false;
  }

  if (++blockPosition == PACKET_SAMPLES) {
    if (keepBlock) {
      writeSlot = nextWriteSlot;
    }
    blockPosition = 0;
  }
  // A dropped block still advances the index, so the host detects any loss.
  ++sampleIndex;

  // Advance only after recording the previous tick. D3 changes here, then
  // compare B samples A0 at a fixed delay into the new tick.
  if (++tickInSymbol == SAMPLES_PER_SYMBOL) {
    tickInSymbol = 0;
    heldBit = ambientOnly ? 0 : nextOpticalBit();
    setLed(heldBit);
  }
}

void startCapture(bool ambient) {
  ambientOnly = ambient;
  readSlot = 0;
  writeSlot = 0;
  blockPosition = 0;
  sampleIndex = 0;
  symbolInFrame = 0;
  frameNumber = 0;
  prbs = PRBS_SEED;
  tickInSymbol = 0;
  heldBit = ambientOnly ? 0 : nextOpticalBit();
  setLed(heldBit);

  ADMUX = _BV(REFS0) | (ADC_BITS == 8 ? _BV(ADLAR) : 0);  // AVcc reference, ADC0/A0.
  DIDR0 |= _BV(ADC0D);
  ADCSRB = 0;
  // Warm up once before starting the timer. The first ADC conversion is longer.
  ADCSRA = _BV(ADEN) | _BV(ADSC) | ADC_PRESCALER;
  while (ADCSRA & _BV(ADSC)) {}

  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    TCCR1A = 0;
    TCCR1B = 0;
    TCNT1 = 0;
    OCR1A = TIMER_TOP;
    OCR1B = TRIGGER_COMPARE;
    TIFR1 = _BV(OCF1A) | _BV(OCF1B);
    ADCSRB = _BV(ADTS2) | _BV(ADTS0);  // Trigger source 5: Timer1 compare B.
    ADCSRA = _BV(ADEN) | _BV(ADATE) | _BV(ADIF) | ADC_PRESCALER;
    TIMSK1 = _BV(OCIE1A);
    TCCR1B = _BV(WGM12) | _BV(CS11);  // CTC, timer clock = F_CPU / 8.
  }
  running = true;
}

void stopCapture() {
  TIMSK1 = 0;
  TCCR1B = 0;
  ADCSRA = 0;
  setLed(0);
  running = false;
}

// Use little-endian fields even when preparing packets on a different host.
void append16(uint8_t*& out, uint16_t value) {
  *out++ = uint8_t(value);
  *out++ = uint8_t(value >> 8);
}

void sendBlock(uint8_t slot) {
  const uint8_t headerBytes = 15;
  const uint8_t labelBytes = HAS_TRUTH ? PACKET_SAMPLES / 8 : 0;
  uint8_t packet[headerBytes + ADC_BYTES * PACKET_SAMPLES + labelBytes + 2];
  uint8_t* out = packet;
  *out++ = 'W';
  *out++ = 'S';
  *out++ = 0xA5;
  *out++ = 0x5A;
  *out++ = 1;  // Packet protocol version.
  *out++ = (HAS_TRUTH ? 1 : 0) | (ADC_BITS == 8 ? 2 : 0) | (ambientOnly ? 4 : 0);
  append16(out, SAMPLE_HZ);
  append16(out, REPORTED_BIT_RATE);
  const uint32_t firstSample = blocks[slot].firstSample;
  append16(out, uint16_t(firstSample));
  append16(out, uint16_t(firstSample >> 16));
  *out++ = PACKET_SAMPLES;

  uint8_t* labels = out + ADC_BYTES * PACKET_SAMPLES;
  memset(labels, 0, labelBytes);
  for (uint8_t i = 0; i < PACKET_SAMPLES; ++i) {
    const uint16_t word = blocks[slot].words[i];
    if (ADC_BITS == 8) {
      *out++ = uint8_t(word);
    } else {
      append16(out, word & 0x03FF);
    }
    if (HAS_TRUTH && (word & TRUTH_MASK)) {
      labels[i / 8] |= uint8_t(1U << (i % 8));
    }
  }
  out += labelBytes;
  // The serial buffer may block. Release the copied block before writing.
  readSlot = followingSlot(slot);
  uint16_t crc = 0xFFFF;
  for (const uint8_t* byte = packet; byte != out; ++byte) {
    crc = _crc_xmodem_update(crc, *byte);
  }
  append16(out, crc);
  Serial.write(packet, sizeof(packet));
}

void setup() {
  pinMode(3, OUTPUT);
  setLed(0);
  Serial.begin(SERIAL_BAUD);
}

void loop() {
  while (Serial.available() > 0) {
    const int command = Serial.read();
    if (command == 'X' && running) {
      stopCapture();
    } else if (!running && (command == 'S' || command == 'D')) {
      startCapture(command == 'D');
    }
  }
  if (running && readSlot != writeSlot) {
    sendBlock(readSlot);
  }
}
