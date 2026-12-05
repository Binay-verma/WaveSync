// WaveSync transmitter: type in the Serial Monitor (9600 baud)
// LED on pin 3 through a 100 ohm resistor to GND.
//
// On power-up it sends "LIFI" nonstop.
// Type any text + Enter  -> sends that text nonstop instead
// LIFI                   -> back to sending "LIFI" nonstop
// STOP                   -> stops sending
// TEST                   -> sends "LIFI" exactly 50 times (accuracy test), then stops

const byte LED_PIN = 3;
const unsigned int BIT_MS = 10;        // must match the receiver
const int MESSAGES_PER_TEST = 50;      // must match the receiver
const byte MAX_LEN = 60;               // longest message you can type

char input[MAX_LEN + 1];
byte inputLen = 0;
unsigned long lastCharTime = 0;

char message[MAX_LEN + 3] = "LIFI\n";  // what is being repeated (includes the ending)
bool sending = true;                     // true = repeat message nonstop

void sendByte(byte data) {
  digitalWrite(LED_PIN, HIGH);         // start bit
  delay(BIT_MS);

  for (byte i = 0; i < 8; i++) {       // 8 data bits, least significant first
    digitalWrite(LED_PIN, (data >> i) & 1);
    delay(BIT_MS);
  }

  digitalWrite(LED_PIN, LOW);          // stop bit
  delay(BIT_MS);
  delay(BIT_MS);                       // gap between characters
}

void sendText(const char *s) {
  for (byte i = 0; s[i] != '\0'; i++) {
    sendByte(s[i]);
  }
}

void runTest() {
  Serial.println(F("TEST: sending LIFI 50 times (about 45 s)..."));
  for (int n = 0; n < MESSAGES_PER_TEST; n++) {
    sendText("LIFI\n");
    delay(300);
  }
  Serial.println(F("TEST done"));
}

void handleInput() {
  input[inputLen] = '\0';
  inputLen = 0;
  if (input[0] == '\0') return;

  if (strcasecmp(input, "TEST") == 0) {
    sending = false;
    runTest();
  } else if (strcasecmp(input, "STOP") == 0) {
    sending = false;
    Serial.println(F("Stopped. Type a message, LIFI or TEST."));
  } else if (strcasecmp(input, "LIFI") == 0) {
    strcpy(message, "LIFI\n");
    sending = true;
    Serial.println(F("Sending LIFI nonstop. Type STOP to end."));
  } else {
    message[0] = '>';                  // marks a typed message (not counted in accuracy)
    strcpy(message + 1, input);
    strcat(message, "\n");
    sending = true;
    Serial.print(F("Sending nonstop: "));
    Serial.println(input);
    Serial.println(F("Type STOP to end, or type a new message."));
  }
}

void setup() {
  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
  Serial.begin(9600);
  Serial.println(F("WaveSync transmitter ready"));
  Serial.println(F("Sending LIFI nonstop."));
  Serial.println(F("Type a message + Enter to send it nonstop instead, or STOP / LIFI / TEST"));
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    lastCharTime = millis();
    if (c == '\r') continue;
    if (c == '\n') {
      handleInput();
    } else if (inputLen < MAX_LEN) {
      input[inputLen++] = c;
    }
  }

  // Works even if the Serial Monitor is set to "No line ending"
  if (inputLen > 0 && millis() - lastCharTime > 200) {
    handleInput();
  }

  if (sending) {
    sendText(message);
    delay(300);
  }
}
