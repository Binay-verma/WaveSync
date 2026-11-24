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
