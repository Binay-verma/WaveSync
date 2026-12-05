# WaveSync Phase 2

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

`py website\make_figures.py --extract` re-cuts the five short raw-trace excerpts in `website/data/trace_excerpts.csv`.
It needs the raw pilot captures, which are kept outside Git.
