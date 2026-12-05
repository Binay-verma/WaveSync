# Phase 1 demo sketches (live demo on the website)

`WaveSync_TX` and `WaveSync_RX` are the Phase 1 text link from the build guide (`WaveSync_Guide`, section 5,
2026-11-22). They are copied here unchanged so that the website's live demo can upload them. They are not the
pilot sketches: the pilot uses `hardware/WaveSync_PRBS_TX` and `hardware/WaveSync_RawLogger`.

| Setting | Value |
| --- | --- |
| Bit time | 10 ms (100 bits/s) |
| Frame | 1 start bit (LED on), 8 data bits (least significant first), 1 stop bit (LED off), 1 gap |
| Message | "LIFI" + new line, or a typed message starting with ">" |
| Receiver | adaptive threshold (`ADAPTIVE = true`), `MIN_JUMP = 80`, `FIXED_THRESHOLD = 150` |
| Serial | 9600 baud on both boards |

Transmitter commands (one line each): any text = send it nonstop; `LIFI` = send "LIFI" nonstop; `STOP`;
`TEST` = send "LIFI" exactly 50 times (about 45 s).

Receiver output after each message: `<text>   | OK  | distance: 11 cm` (also `BAD`, `MSG`, distance `--` if no
echo), and a `----- TEST RESULT -----` block with the accuracy after a full TEST.

## Circuit (from the build guide, sections 3.1-3.4)

- Transmitter: Arduino D3 -> 100 ohm -> white LED long leg (anode); LED short leg -> GND.
- Receiver: BPW34 cathode -> 5 V; BPW34 anode -> LM358 pin 3 and a 10 kohm load to GND. 10 kohm feedback between
  LM358 pin 1 and pin 2; 1 kohm from pin 2 to GND. LM358 pin 1 -> Arduino A0. LM358 pin 8 -> 5 V, pin 4 -> GND;
  unused half: pin 5 -> GND, pin 6 joined to pin 7.
- Gain: non-inverting amplifier, Vout = V3 x (1 + 10k / 1k) = 11 x V3, where V3 = I x 10 kohm.
- Output ceiling: about 3.5 V on a single 5 V supply (about 715 counts).
- HC-SR04: VCC 5 V, GND, Trig D9, Echo D10. Distance (cm) = echo time (us) / 58.

## Upload (Windows, arduino-cli)

```
"C:\Program Files\Arduino CLI\arduino-cli.exe" compile --upload -b arduino:avr:uno -p COM7 hardware\demo\WaveSync_TX
"C:\Program Files\Arduino CLI\arduino-cli.exe" compile --upload -b arduino:avr:uno -p COM9 hardware\demo\WaveSync_RX
```

Uploading replaces the pilot sketch on that board. To go back to recording, upload `hardware/WaveSync_PRBS_TX`
(transmitter) and `hardware/WaveSync_RawLogger` (receiver) the same way.
