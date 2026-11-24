# Phase 2 real pilot collection

**Question.** Which fixtures and distances yield usable labels, sample timing, and interference measurements at 250 and 500 bps?

**Comparison.** Compare signal and LED-off logs from each fixture, distance, bit rate, and session. Compare the single-Uno signal with a blocked-light control to check for electrical leakage into A0. Keep single-Uno labeled runs for dataset development and two-Uno raw runs separate for testing.

**Checks.** Confirm timestamp cadence and continuity, measure LED swing and flicker, count samples at the amplifier and ADC ceilings, and verify usable labels for bits and frames. Check that an apparent recoverable single-Uno signal disappears when the optical path is blocked. Review the pilot before expanding the fixture list.

## What to provide

Send the existing hardware package if available, including the single-Uno labeled logger sketch, two-Uno receiver sketch, PRBS transmitter sketch, and Python logger. Include the firmware and logger version or source used for the recordings. With the logs, identify which columns contain ADC, receiver timestamps or sample counters, and labels. Include the timestamp unit, expected cadence, timer wrap behavior, and any dropped-row or buffering diagnostics the logger provides.

Start with two identifiable lamp fixtures and two ruler-measured emitter-to-receiver distances. Use both 250 and 500 bps and repeat each combination in two independent sessions. Keep the lamp setting, geometry, and receiver settings fixed within each comparison. A two-fixture pilot spans 16 fixture/distance/rate/session combinations. For each combination, collect:

| Setup | Recording |
| --- | --- |
| Single-Uno | Labeled signal, LED-off interference, and transmitter-running blocked-light control |
| Two-Uno | Raw signal and LED-off interference, plus separate transmitter truth |

For each signal run, start logging before the optical transmission. Aim for at least 0.75 s of designated LED-off calibration before the first frame, 24 complete no-pause frames, and at least 0.2 s of trailing idle. Preserve the timing and row order in the original CSV. A separate LED-off log of at least one second with the same fixture and receiver settings gives a stable period for the flicker measurement. In the blocked-light control, keep the transmitter and electronics running the same bit sequence while an opaque barrier blocks the optical path. Record how you placed the barrier and keep the fixture illumination at the receiver comparable.

For a first handoff, one complete 500 bps combination with the original two-Uno CSV and its associated truth is enough to check the file mapping and acquisition. The full phase needs the matrix and the single-Uno control described above.

## Metadata to send with each recording

- Capture filename, capture mode and setup, session ID, date, firmware/logger identifiers, and any restarts or logging errors.
- Fixture ID and lamp type, setting, measured lux and measurement method, ruler distance in cm, and optical geometry or a setup photo.
- Payload bit rate, modulation, no-pause protocol version, nominal and measured sample cadence if available, ADC resolution and channel, and analog gain or supply changes.
- LED-off calibration start and end in seconds relative to the first logged sample, plus the corresponding timestamp units and column names. Indicate if the logger used a sample counter instead of timestamps.
- For single-Uno files, label columns and what their transitions mean. For two-Uno files, provide the transmitter's first frame number, sent frame count or explicit frame numbers, and either payload bytes or confirmation of seed `0x5A3D` plus the reset/advance history. Record transmitter timing separately if available. Keep transmitted labels out of the decoder input.

Send original raw files outside Git. If a recording has missing samples, resets, clipping, or a failed control, keep it and note the issue in its metadata.

## First bench check

With actual ADC and timestamp column names, decode an original 500 bps two-Uno file using:

```sh
python wavesync_offline.py raw_capture.csv --adc-column adc_raw --time-column micros \
  --time-unit us --calibration 0 0.75 > /tmp/wavesync-pilot-decoded.csv
```

Use the recorded calibration boundaries in place of the example values. If the file lacks timestamps, use the measured cadence with `--sample-hz`. The offline decoder presently supports 500 bps. Preserve all 250 bps recordings for label checks and subsequent validation.

Phase 2 remains open until real recordings pass intake and control checks. A logger schema and firmware source, a first raw 500 bps log with truth, and the full capture matrix are the outstanding inputs.
