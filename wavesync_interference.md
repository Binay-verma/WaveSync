# WaveSync interference robustness at 500 bps

Run `python wavesync_interference.py` with NumPy installed to regenerate the 225-row CSV. Each LED jump and interference case uses seeds 10–14 with 24 paired OOK and Manchester frames per seed. The 25 and 50 ADC-count jumps are synthetic stress cases. The 199-count jump is a measured-range reference in the simulation.

All five receivers use supplied nominal frame timing. The subtraction receiver fits its template from the LED-off interval only. Within each seed the interference cases share payloads, noise, lamp phase, and timing offsets.

The 100 Hz control retains the simulator's default per-frame flicker. The two-tone cases add a 137 Hz sine whose unscaled amplitude is half the control's sampled payload peak-to-peak swing. Both tones are scaled together so their sum matches that swing in each nominal payload window before noise, clipping, and ADC rounding. The two interference cases therefore have identical payload waveforms. In the onset case the 137 Hz tone joins at a zero crossing at the nominal payload start. The 100 Hz tone keeps its scaled gain throughout that capture, so the LED-off and preamble swing can differ from the control. In the CSV, `flicker_hz` records the primary tone.

## Idle subtraction versus adaptive bit averaging

A win means fewer errors for idle subtraction. Each cell lists wins / ties / losses over the five paired seeds. The last two columns pool raw error counts across seeds and show adaptive averaging → idle subtraction.

| LED jump (counts) | Interference | BER W/T/L | FER W/T/L | Bit errors | Frame errors |
| ---: | --- | --- | --- | ---: | ---: |
| 25 | Steady 100 Hz | 5/0/0 | 5/0/0 | 5,415 → 0 | 120 → 0 |
| 25 | Steady 100 + 137 Hz | 5/0/0 | 0/5/0 | 3,139 → 1,755 | 120 → 120 |
| 25 | 137 Hz at payload onset | 5/0/0 | 1/4/0 | 3,149 → 1,743 | 120 → 119 |
| 50 | Steady 100 Hz | 5/0/0 | 5/0/0 | 1,905 → 0 | 110 → 0 |
| 50 | Steady 100 + 137 Hz | 5/0/0 | 5/0/0 | 524 → 0 | 93 → 0 |
| 50 | 137 Hz at payload onset | 5/0/0 | 5/0/0 | 502 → 0 | 90 → 0 |
| 199 | Steady 100 Hz | 0/5/0 | 0/5/0 | 0 → 0 | 0 → 0 |
| 199 | Steady 100 + 137 Hz | 0/5/0 | 0/5/0 | 0 → 0 | 0 → 0 |
| 199 | 137 Hz at payload onset | 0/5/0 | 0/5/0 | 0 → 0 | 0 → 0 |

At 25 counts, adding 137 Hz left idle subtraction with roughly 11.4% BER and nearly 100% FER, versus zero on the control. At 50 counts it stayed error-free even under two-tone interference. There were zero losses to adaptive averaging on either metric across the 45 paired comparisons.

Two runs produced byte-identical CSVs. The 100 Hz control also matched the corresponding rows of the earlier baseline sweep.
