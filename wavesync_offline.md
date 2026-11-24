# Offline frame acquisition at 500 bps

## Milestone plan

**Research question.** Can an offline OOK decoder acquire and decode the no-pause WaveSync frames from a continuous ADC log with arbitrary capture offset and transmitter clock drift?

**Comparison.** Compare blind acquisition and an offline idle-only calibrated receiver against synthetic start locations and payload truth held by the scorer. Include a no-frame negative control and measured-range and weak-signal conditions. Feed the decoder only the CSV, 500 bps protocol settings, and a designated LED-off calibration interval if used.

**Success criteria.** Use the existing optical preamble and frame-number field without supplying start times, frame count, or payload truth. Recover all frames with zero payload errors and false detections in the measured-range synthetic reference. Require zero detections in the LED-off-only negative control. Report misses, false detections, matched BER, FER with misses counted, and full-capture goodput for all conditions. Weak-signal results characterize the receiver without blocking the reference milestone. Verify the public CSV entry point and reproduce the results byte for byte.

## Decoder and reproduction

The decoder reads one receiver ADC column and, by default, a monotonic timestamp column. The defaults are `adc` and `t_us`. Set the column names and timestamp unit to match the logger. If the CSV has no timestamps, supply its measured cadence with `--sample-hz`. The calibration bounds and returned start times are seconds relative to the first logged sample. Supply a designated LED-off interval of at least 0.2 s before the frames of interest.

```sh
python wavesync_offline.py capture.csv --adc-column adc_raw --time-column micros \
  --time-unit us --calibration 0 0.75 > decoded.csv
python wavesync_offline_experiment.py -o /tmp/wavesync_offline.csv
cmp wavesync_offline.csv /tmp/wavesync_offline.csv
```

The receiver subtracts an extrapolated interference fit from the calibration interval. It scans the resulting trace for the existing 16-bit optical preamble preceded by a quiet guard, then refines the start and clock period within ±2,000 ppm of 500 bps. The refinement uses observed sample levels and the known preamble. It reads the 16-bit frame number and chooses a time-feasible modulo sequence. The CLI emits start time, frame number, 128-bit payload in hex, and fit score.

The experiment writes continuous ADC logs to a temporary directory. Across seeds 10–14 it varies the initial optical offset, log timestamp origin, sampling cadence, signed transmitter drift, frame gaps and starting frame number. The onset case introduces the second tone midway through a payload and leaves it on for the rest of the stream. The decoder receives neither the onset timing nor simulator truth. The scorer matches detections one-to-one by frame number and start time within half a bit. A miss or a matched frame with any payload error counts toward FER. Unmatched detections are reported separately. Goodput counts fully correct matched payload bits divided by the full logged duration, including calibration, guards, and trailing samples.

## Results

Each nonempty row pools 120 transmitted frames from five continuous logs. BER uses matched frames only.

| Interference | Jump (ADC counts) | Matched | Missed | False | Matched BER | FER | Goodput (bps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Steady two-tone | 199 | 120 | 0 | 0 | 0% | 0% | 306.37 |
| Steady two-tone | 50 | 120 | 0 | 0 | 0% | 0% | 306.37 |
| Steady two-tone | 25 | 120 | 0 | 0 | 0% | 0% | 306.37 |
| Payload onset | 199 | 120 | 0 | 0 | 0% | 0% | 306.37 |
| Payload onset | 50 | 120 | 0 | 0 | 0% | 0% | 306.37 |
| Payload onset | 25 | 79 | 41 | 0 | 0.1978% | 36.67% | 194.04 |
| LED-off-only control | 0 | 0 | 0 | 0 | — | — | 0.00 |

The measured-range reference and negative control met the milestone criteria. Low matched BER in the 25-count onset case accompanies 41 misses and three corrupt matched frames. Two full runs produced byte-identical sweep CSVs. An independent CLI fixture with timestamp jitter, changed column names, frame-number wraparound and a missing on-air frame recovered all four present frames within half a bit and decoded their payloads exactly.

## Limitations and next milestone

This is synthetic validation of 500 bps no-pause OOK. The receiver assumes a single transmitter session with incrementing modulo frame numbers, a quiet guard, at least four ADC samples per bit, and a stable calibration fit. Timestamp gaps beyond the supported jitter, timer rollover, logger resets, dropped samples, and actual two-Uno CSV compatibility have yet to be characterized. At weak signal levels, a tone introduced after calibration can cause missed preambles or inconsistent frame numbers.

The next milestone is to validate the CSV mapping and timing assumptions against one unedited two-Uno capture. Record the timestamp units and designated LED-off interval, and retain the transmitter frame numbers and payloads separately for scoring.
