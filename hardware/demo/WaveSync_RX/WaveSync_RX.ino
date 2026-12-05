// WaveSync receiver (no LCD)
// Photodiode receiver output (LM358 pin 1) -> A0
// HC-SR04: Trig -> D9, Echo -> D10, VCC -> 5V, GND -> GND
//
// After every received message it prints OK / BAD / MSG and the transmitter distance.
// MSG = a message typed in the transmitter's Serial Monitor (not counted in accuracy).
// After each 50-message test it prints a result block (with average distance)
// plus one CSV line you can paste into Excel.

const byte SENSOR_PIN = A0;
const byte TRIG_PIN = 9;
const byte ECHO_PIN = 10;

const unsigned int BIT_MS = 10;          // must match the transmitter
const int MESSAGES_PER_TEST = 50;        // must match the transmitter

const bool ADAPTIVE = true;              // true = adaptive threshold, false = fixed threshold
const int FIXED_THRESHOLD = 150;         // used only when ADAPTIVE = false (set from Step 4 readings)
const int MIN_JUMP = 80;                 // adaptive: must sit above the room-light flicker (measured ~70-90)

const int MIN_MSGS_FOR_REPORT = 10;     // fewer counted messages than this = stray fragments, not a TEST run
const int MAX_DISTANCE_CM = 60;          // readings above this are treated as false echoes

const unsigned long END_GAP_MS = 3000;   // no data for this long = test finished
const unsigned long TEST_TIMEOUT_MS = 60000UL;

float baseline = 0;                      // learned room-light level (LED off)
int threshold = 0;

char line[64];                           // long enough for typed messages
byte lineLen = 0;
byte lastMsgType = 0;                    // 0 = BAD, 1 = OK (LIFI), 2 = typed message
int goodMsgs = 0;
int typedMsgs = 0;                       // typed messages received (not counted in accuracy)
int badMsgs = 0;
int badFrames = 0;

long distSum = 0;                        // sum of valid distance readings in this test
int distCount = 0;                       // number of valid distance readings

bool testRunning = false;
unsigned long testStart = 0;
unsigned long lastByteTime = 0;

int readAmbient() {
  long sum = 0;
  for (int i = 0; i < 50; i++) {
    sum += analogRead(SENSOR_PIN);
    delay(2);
  }
  return sum / 50;
}

// One ultrasonic reading. Takes at most ~30 ms, which fits in the
// 300 ms pause the transmitter leaves between messages.
int readDistanceOnce() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(5);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long t = pulseIn(ECHO_PIN, HIGH, 30000UL);
  if (t == 0) return -1;                 // no echo
  return t / 58;                         // microseconds -> cm
}

void addToLine(char c) {
  if (c == '\n') {
    line[lineLen] = '\0';
    if (line[0] == '>') {
      lastMsgType = 2;                   // typed message: shown, not counted in accuracy
      typedMsgs++;
    } else if (strcmp(line, "LIFI") == 0) {
      lastMsgType = 1;
      goodMsgs++;
    } else {
      lastMsgType = 0;
      badMsgs++;
    }
    lineLen = 0;
  } else if (lineLen < sizeof(line) - 1) {
    line[lineLen++] = c;
  }
}

// Called when a message ends: prints OK/BAD and the distance on the same line.
void finishMessage() {
  addToLine('\n');
  int d = readDistanceOnce();
  if (d > MAX_DISTANCE_CM) d = -1;       // false echo, ignore it
  if (d > 0) {
    distSum += d;
    distCount++;
  }
  if (lastMsgType == 1)      Serial.print(F("   | OK  | distance: "));
  else if (lastMsgType == 2) Serial.print(F("   | MSG | distance: "));
  else                       Serial.print(F("   | BAD | distance: "));
  if (d > 0) {
    Serial.print(d);
    Serial.println(F(" cm"));
  } else {
    Serial.println(F("--"));
  }
}

void printAvgDistance() {
  if (distCount > 0) Serial.print(distSum / (float)distCount, 1);
  else Serial.print(-1);
}

void resetCounters() {
  goodMsgs = 0;
  badMsgs = 0;
  typedMsgs = 0;
  badFrames = 0;
  distSum = 0;
  distCount = 0;
  lineLen = 0;
}

void reportIfDone() {
  if (!testRunning) return;
  unsigned long now = millis();
  if (now - lastByteTime < END_GAP_MS && now - testStart < TEST_TIMEOUT_MS) return;

  // Not a TEST run (typed messages or a few stray fragments): no accuracy report.
  if (now - lastByteTime >= END_GAP_MS && goodMsgs + badMsgs < MIN_MSGS_FOR_REPORT) {
    resetCounters();
    testRunning = false;
    return;
  }

  // Transmitter still sending after 60 s = it is in DEMO_MODE (continuous).
  // The number of messages sent is unknown, so print counts only, no accuracy.
  if (now - lastByteTime < END_GAP_MS) {
    Serial.println();
    Serial.print(F("[Demo: last 60 s -> correct "));
    Serial.print(goodMsgs);
    Serial.print(F(", corrupted "));
    Serial.print(badMsgs);
    Serial.print(F(", typed "));
    Serial.print(typedMsgs);
    Serial.print(F(", avg distance "));
    printAvgDistance();
    Serial.println(F(" cm]"));
    resetCounters();
    testStart = now;
    return;
  }

  // Far fewer than 50 messages = interrupted run (or LIFI mode stopped with STOP):
  // dividing by 50 would be wrong, so report counts only.
  if (goodMsgs + badMsgs < MESSAGES_PER_TEST - 10) {
    Serial.println();
    Serial.print(F("[Incomplete run: "));
    Serial.print(goodMsgs + badMsgs);
    Serial.print(F(" of 50 messages arrived ("));
    Serial.print(goodMsgs);
    Serial.print(F(" correct). Not a full TEST, no accuracy. Avg distance "));
    printAvgDistance();
    Serial.println(F(" cm]"));
    resetCounters();
    testRunning = false;
    return;
  }

  int ambient = readAmbient();
  float accuracy = goodMsgs * 100.0 / MESSAGES_PER_TEST;

  Serial.println();
  Serial.println(F("----- TEST RESULT -----"));
  Serial.print(F("Mode: "));                 Serial.println(ADAPTIVE ? F("adaptive") : F("fixed"));
  Serial.print(F("Avg distance (cm): "));    printAvgDistance();
  Serial.print(F("  (from "));               Serial.print(distCount);
  Serial.println(F(" readings)"));
  Serial.print(F("Ambient (ADC): "));        Serial.println(ambient);
  Serial.print(F("Correct: "));              Serial.print(goodMsgs);
  Serial.print(F(" / "));                    Serial.println(MESSAGES_PER_TEST);
  Serial.print(F("Corrupted msgs: "));       Serial.println(badMsgs);
  Serial.print(F("Bad frames: "));           Serial.println(badFrames);
  Serial.print(F("Accuracy (%): "));         Serial.println(accuracy, 1);
  Serial.print(F("CSV,"));
  Serial.print(ADAPTIVE ? F("adaptive") : F("fixed")); Serial.print(',');
  printAvgDistance();              Serial.print(',');
  Serial.print(distCount);         Serial.print(',');
  Serial.print(ambient);           Serial.print(',');
  Serial.print(goodMsgs);          Serial.print(',');
  Serial.print(MESSAGES_PER_TEST); Serial.print(',');
  Serial.println(accuracy, 1);
  Serial.println(F("-----------------------"));

  resetCounters();
  testRunning = false;
}

void setup() {
  Serial.begin(9600);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  baseline = readAmbient();              // start with the transmitter LED off
  Serial.println(F("WaveSync receiver ready"));
  Serial.print(F("Mode: "));
  Serial.println(ADAPTIVE ? F("adaptive") : F("fixed"));
  Serial.print(F("Starting room light (ADC): "));
  Serial.println((int)baseline);
  Serial.println(F("CSV columns: mode,avg_distance_cm,distance_readings,ambient_ADC,correct,total,accuracy_%"));
}

void loop() {
  reportIfDone();

  int reading = analogRead(SENSOR_PIN);
  int detectLevel = ADAPTIVE ? (int)baseline + MIN_JUMP : FIXED_THRESHOLD;

  // Idle: LED is off, keep learning the room-light level
  if (reading <= detectLevel) {
    baseline = 0.99 * baseline + 0.01 * reading;
    return;
  }

  // Possible start bit: check again halfway through it
  delay(BIT_MS / 2);
  int peak = analogRead(SENSOR_PIN);
  if (peak <= detectLevel) return;       // just a flicker

  // Decision level for this byte
  threshold = ADAPTIVE ? ((int)baseline + peak) / 2 : FIXED_THRESHOLD;

  delay(BIT_MS);                         // middle of the first data bit

  byte received = 0;
  for (byte i = 0; i < 8; i++) {
    if (analogRead(SENSOR_PIN) > threshold) received |= (1 << i);
    delay(BIT_MS);
  }

  if (!testRunning) {
    testRunning = true;
    testStart = millis();
  }
  lastByteTime = millis();

  // Stop bit should be LOW
  if (analogRead(SENSOR_PIN) <= threshold) {
    if ((char)received == '\n') {
      finishMessage();                   // end of message: OK/BAD + distance
    } else {
      Serial.write(received);
      addToLine((char)received);
    }
  } else {
    badFrames++;
    Serial.print('#');
    addToLine('?');                      // marks this message as corrupted
  }
}
