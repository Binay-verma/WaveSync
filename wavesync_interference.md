# WaveSync interference robustness at 500 bps

Run `python wavesync_interference.py` with NumPy installed to regenerate the 270-row CSV. Each LED jump and interference case uses seeds 10–14 with 24 paired OOK and Manchester frames per seed. The 25 and 50 ADC-count jumps are synthetic stress cases. The 199-count jump is a measured-range reference in the simulation.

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

## Idle fit with up to two tones

The new receiver searches 70–200 Hz in the LED-off interval using a windowed FFT. It fits the strongest tone, searches the residual for a second peak, and jointly fits the selected sine and cosine coefficients with a DC term. A tone is kept only when it improves the idle Bayesian information criterion, counting three parameters per tone and flooring residual variance at the one-count ADC rounding variance. The receiver extrapolates the fit, subtracts it, and uses the same adaptive bit-average decision with supplied nominal frame timing.

Each new receiver row records the selected tone counts and frequencies in frame order as JSON arrays. The single-tone control selected one tone in all 360 frames. The steady two-tone case selected both tones in all 360 frames, with a frequency near 100 Hz and one near 137 Hz. In the payload-onset case it selected one tone in 357 of 360 frames. The same idle realization shared across all three LED jumps produced an extra candidate near 142.52 Hz. The 137 Hz tone starts after the fit interval and is unavailable to the estimator.

At 25 ADC counts, the new receiver eliminated all 1,755 bit errors and 120 frame errors that remained with the original subtraction receiver in the steady two-tone case. In the payload-onset case it had 1,751 bit errors out of 15,360 (11.40% BER) and 119 frame errors out of 120 (99.17% FER). The original subtraction receiver had 1,743 bit errors and the same frame error count there. The new receiver was error-free in all other cases.

The five original receivers reproduced all 225 committed rows on the same 45 paired captures. Two runs with all six receivers produced byte-identical CSVs.
