# WaveSync Phase 2 baseline sweep

Run the sweep with `python wavesync_sweep.py` from the checkout with NumPy installed. The committed CSV has 750 rows covering five receivers, 30 conditions, and seeds 10–14. Each seed and condition has 24 paired OOK and Manchester frames with shared payloads and simulated background. All receivers use supplied nominal frame timing. This sweep measures synthetic demodulation and excludes frame acquisition and physical-link validation.

The 25, 50, and 100 ADC-count LED jumps are synthetic stress cases outside the measured range of 199–650 counts. The payload ceiling fraction is the share of raw samples equal to the 715-count amplifier ceiling in the nominal payload windows. All four OOK receivers share the OOK fraction, and the Manchester receiver uses the Manchester fraction.

## Idle subtraction versus adaptive bit averaging

Each comparison covers both bit rates, all three flicker frequencies, and all five seeds.

| LED jump (ADC counts) | Comparisons | Effect of idle subtraction |
| ---: | ---: | --- |
| 25 | 30 | Lower BER and FER in all 30 |
| 50 | 30 | Lower BER and FER in all 30 |
| 100 | 30 | Tied at zero BER and FER in all 30 |
| 199 | 30 | Tied at zero BER and FER in all 30 |
| 650 | 30 | Tied at zero BER and FER in all 30 |

Idle subtraction yielded zero bit and frame errors in all 150 comparisons, with zero losses to adaptive bit averaging on either metric.

The two sweep runs produced byte-identical CSVs with Python 3.12.14 and NumPy 2.5.5.
