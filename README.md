# WaveSync

WaveSync sends data from one Arduino Uno to another with a white LED (LED on = 1, LED off = 0) under real room
lighting, where lamps flicker at 100 Hz on the same sensor. Phase 2 recorded a real pilot dataset, benchmarked
classical receivers on it, and estimated (by simulation) whether the best one fits on the Uno. The AI receivers
are prepared but not yet trained and evaluated, so no AI result is claimed.

## Status

| Phase | Status | Main evidence |
| --- | --- | --- |
| 0. Simulator and classical baselines | done (synthetic) | `wavesync_sweep.md` |
| 1. Offline frame acquisition | done (synthetic) | `wavesync_offline.md` |
| 2. Real pilot dataset | pilot done: 73 recordings kept of 110 attempts | `wavesync_real_pilot.md` |
| 3. Classical benchmark (real data) | done: best receiver 599/600 frames (same timing), 600/600 (own timing) | `wavesync_classical.md` |
| Uno feasibility and stress tests | answered offline (simulated / semi-synthetic) | `wavesync_uno_feasibility.md`, `wavesync_stress.md` |
| 4. Learned receivers | not started (pipeline check only) | `wavesync_ml_pipeline_check.json` |
| 5. Uno deployment | not started (prototype compiles, not run on the board) | `hardware/ws_stream/` |
| 6. External validation and report | not started | |

The full record (dates, commands, limitations) is in `wavesync_progress.json`.

## System architecture

```
 TRANSMITTER UNO                       RECEIVER UNO                              LAPTOP
 (WaveSync_PRBS_TX)                    (WaveSync_RawLogger)
                                                                             hardware/wavesync_pilot_run.py
 D3 -> 100 ohm -> white LED  ~~light~~>  BPW34 -> LM358 x11 -> A0             (guided recording, metadata)
                                         samples A0 at 4,000/s, 10-bit  --USB 500000 baud-->  raw CSV
 USB: settings, start report,            BH1750 lux (I2C A4/A5)                (outside Git)
 reset (DTR) from the laptop             HC-SR04 distance (D9/D10)                 |
                                                                                   v
                                         wavesync_pilot_intake.py   checks: dropped samples, clipping, swing, flicker
                                         wavesync_labels.py         true LED state per sample (known bits aligned)
                                         wavesync_classical.py      5 classical receivers, levels (a) and (b)
                                         wavesync_ml.py             ML windows, session split, MLP / CNN (not yet run)
                                                                                   |
                                                                                   v
                                         results (.json/.csv/.md) -> website/ (Flask site, docs/ static copy)
```

- **Optical frame (pilot):** 8 LED-off guard symbols, preamble `0xD5CB`, 16-bit frame number, 128 PRBS15 payload
  bits (seed `0x5A3D`); 24 frames per recording, 250 or 500 bits/s.
- **Receiver circuit:** BPW34 (cathode to 5 V) with a 10 kohm load; LM358 non-inverting amplifier, 10 kohm feedback
  and 1 kohm to ground, gain 11; output to A0. Details: `hardware/demo/README.md`.
- **Offline decoding:** the receiver Uno only records. All receivers run on the laptop on the same raw samples, so
  they are compared fairly.
- **Uno feasibility path (simulated):** `hardware/ws_stream/` (streaming receiver for the Uno),
  `hardware/ws_stream_host/` (same C code built for the laptop), `wavesync_stream.py`, `wavesync_avr_cycles.py`
  (instruction-level cycle count), `wavesync_stress.py` (semi-synthetic stress tests).
- **Live demo path:** `hardware/demo/WaveSync_TX` and `WaveSync_RX` (Phase 1 text link, 100 bits/s, decoding on the
  receiver Uno) driven from `website/demo_serial.py`.

## Files

| Path | What it is |
| --- | --- |
| `hardware/WaveSync_PRBS_TX`, `hardware/WaveSync_RawLogger` | Pilot sketches (transmitter, raw logger) |
| `hardware/wavesync_pilot_run.py`, `hardware/wavesync_log.py` | Guided pilot recording and the serial logger |
| `hardware/demo/` | Phase 1 demo sketches used by the live demo |
| `hardware/ws_stream*` | Streaming receiver for the Uno, laptop build, cycle benchmarks |
| `wavesync_synth.py`, `wavesync_baselines.py`, `wavesync_sweep.py` | Phase 0 simulator and classical baselines |
| `wavesync_offline.py` | Phase 1 frame acquisition and decoder |
| `wavesync_pilot_intake.py`, `wavesync_labels.py`, `wavesync_label_*.py` | Pilot checks, labels, label validation |
| `wavesync_classical.py` | Phase 3 benchmark |
| `wavesync_ml.py` | Phase 4 pipeline (windows, split, models) |
| `wavesync_stream.py`, `wavesync_avr_cycles.py`, `wavesync_stress.py` | Uno feasibility and stress tests |
| `test_*.py` | Tests (`python -m pytest -q`) |
| `website/`, `docs/` | Project website and its static copy |

Raw recordings are kept outside Git (`WaveSync_pilot_data`, `WaveSync_L3_data`).

## Phase 0: simulator

Python simulation and classical demodulators for the WaveSync visible-light link. Use Python 3.10 or newer.

```sh
python -m pip install -r requirements.txt
python wavesync_synth.py -o pilot250.npz --bit-rate 250
python wavesync_baselines.py pilot250.npz
python wavesync_synth.py -o weak500.npz --bit-rate 500 --led-jump 25
python wavesync_baselines.py weak500.npz
```

On Windows, use `py` if `python` is unavailable. The generator uses a reproducible seed and refuses to overwrite captures. Use a new output path to run it again.

The pilot uses the Phase 1 ranges of 46–67 ADC counts peak-to-peak flicker at about 100 Hz and a 199–650 count LED jump, with a 715-count amplifier ceiling before 10-bit quantization. The sinusoidal lamp shape, background level, Gaussian noise and clock drift are simulation assumptions. The 25-count jump is a synthetic stress case outside the measured range.

The baseline script reports payload BER and frame error rate on supplied nominal frame windows. It compares fixed and adaptive OOK thresholds, adaptive sample averaging, idle-waveform subtraction with averaging, and Manchester half-bit comparison. Manchester has the same payload bitrate and twice the optical symbol rate. These runs assess synthetic demodulation. Frame acquisition and physical-link performance require hardware captures.

For blind acquisition from a continuous 500 bps OOK ADC log, see the
[offline decoder instructions and synthetic results](wavesync_offline.md).

## Website and live demo (Windows)

The project website lives in `website/`. It runs on the laptop with Flask, and its live demo talks to the two
Phase 1 demo boards (`hardware/demo/`).

**1. Install (once).** In a terminal in the `WaveSync` folder:

```
py -m pip install -r requirements.txt flask matplotlib pyserial
```

**2. Information pages only (no boards needed):**

```
py website\app.py --no-demo
```

Then open http://127.0.0.1:5000 in a browser. Press Ctrl+C in the terminal to stop.

**3. With the live demo.**

1. Plug in both Unos.
2. Close the Arduino IDE Serial Monitor and anything else using the ports.
3. If the boards still have the pilot sketches, upload the demo sketches (transmitter on COM7, receiver on COM9):

```
"C:\Program Files\Arduino CLI\arduino-cli.exe" compile --upload -b arduino:avr:uno -p COM7 hardware\demo\WaveSync_TX
"C:\Program Files\Arduino CLI\arduino-cli.exe" compile --upload -b arduino:avr:uno -p COM9 hardware\demo\WaveSync_RX
py website\app.py
```

4. Open http://127.0.0.1:5000/demo.

**Two demo modes.** The demo page has a switch at the top. Each mode needs its own sketches; switching uploads them
(about 30 s):

- **Text demo:** `hardware/demo/WaveSync_TX` and `WaveSync_RX` (LIFI, typed messages, TEST).
- **Live comparison (real time):** `hardware/demo/WaveSync_TEXT_TX` (the pilot frame format at 500 bits/s, nonstop,
  with 16 characters of typed text as the payload) and `hardware/WaveSync_RawLogger`. Press *Start*: the receiver Uno streams 4,000 light samples a second to the laptop,
  and two receivers decode them as they arrive (`website/live_stream.py`). Both are the streaming receiver
  `hardware/ws_stream/ws_stream.h`; the **improved** one removes the lamp flicker (10 mains harmonics), the
  **normal** one has flicker removal off (0 harmonics), everything else the same. Each tracks the LED level itself,
  so the transmitter can be moved while it runs; no distance is entered. Every frame (frame number and text, 144 bits) is checked bit by bit
  against what was sent, and the page shows the text each receiver read. The text transmitter waits with the LED off
  after a reset; the site starts it after 1 s of room light only ("G") and turns the LED off at Stop ("X", confirmed
  by the board). **After Stop, a report of the run is written automatically** (`website/live_report.py`, page
  `/live-reports/<run>`): totals, the ratio and every frame over time, results by ratio, the frames only one
  receiver got right, close-ups of what each receiver saw in those frames, and every frame's text. The run data
  is kept in `C:\Users\Binay\WaveSync_live\runs`, outside Git. Nothing is saved. Offline check on the 25 pilot recordings (`website/check_live_receivers.py`,
  `website/data/live_receivers_check.json`): improved 599/600, normal 504/600; on the L3 bulb at 20 cm 96/96 vs 0/96.
  With steady light both get every frame; the difference shows when the lamp flicker is about as strong as the LED
  signal. Needs gcc (MinGW) on the laptop.

**How the demo starts the boards.** The site opens both ports once at start-up and keeps them open. Opening a port
restarts that Uno, so the order is fixed:

1. The transmitter (COM7) is opened first and told to STOP, so its LED stays off.
2. The receiver (COM9) is opened next. While it starts up it measures the room light, so keep the LED off and the
   light steady for those first seconds.

**Other port numbers.** Use `py website\app.py --tx COM5 --rx COM6`, or set `WAVESYNC_TX_PORT` and
`WAVESYNC_RX_PORT`. Run `arduino-cli board list` to see which ports Windows has assigned.

**If a port is missing or busy,** the demo page shows the reason. Fix it (plug the board in, or close the other
program), then press **Reconnect boards**. If a board answers but doesn't print the demo sketch's "ready" line,
the page tells you to upload the demo sketch.

**Static copy for GitHub Pages** (every page except the live demo):

```
py website\make_figures.py       # figures from the committed results
py website\export_static.py      # writes docs\
```

To publish it, go to GitHub: Settings > Pages > Deploy from a branch > `main`, folder `/docs`.

`py website\make_comparison.py` re-makes `website/data/comparison.json` (the Normal vs improved page: what the
normal and the improved receiver decided on two real recordings, checked against `wavesync_classical.json`).
It also needs the raw pilot captures.

`py website\make_figures.py --extract` re-cuts the five short raw-trace excerpts in `website/data/trace_excerpts.csv`.
It needs the raw pilot captures, which are kept outside Git.
