# WaveSync pause refresh with held-out validation

Run `python wavesync_pause_gate.py` with NumPy installed. The CSV contains 600 tuning rows and 250 evaluation rows. Each row covers 24 frames at 500 bps. The 25 and 50 ADC-count LED jumps are synthetic stress cases. The two pause receivers share each capture and use supplied nominal frame and pause timing.

The gated receiver starts with the preframe interference estimate. After each completed LED-off pause, it keeps the preframe DC and primary tone and fits a candidate secondary tone on alternating interior samples. The frequency search spans 70–200 Hz. It accepts the candidate only if the squared prediction error on the remaining samples improves over the current model by more than the tuned minimum, accounting for the ADC rounding noise floor. On rejection the current model remains active, including any earlier accepted update. Both receivers use the existing preamble-based adaptive bit-average decision. Neither receiver receives the interference onset time.

Seeds 20–24 tune one threshold for both pause lengths across all five onset cases and both LED jumps. The candidates are 10%, 25%, 50%, 75%, 90%, and 100% minimum error reduction. The 100% candidate freezes the estimate. Selection maximizes pooled goodput, with ties broken by fewer bit errors and then the stricter threshold. The tuning sweep selected 25%. Seeds 10–14 are reserved for evaluation of the gate. They also reproduce the previously committed current-refresh results.

The no-pause reference keeps the preframe estimate for the entire frame. Its pause-2-midpoint case moves to the corresponding block-3 boundary because the pause duration is zero. Goodput gives credit only to fully correct 128-bit payloads. The denominator is the total generated sample duration, including the preframe LED-off interval, guard, header, payload, any pauses, and the simulator's trailing samples. There are no retransmissions. The error-free ceilings are approximately 173.79, 163.16, and 153.75 bps for 0, 16, and 32 ms respectively.

## Held-out evaluation

Each cell reports BER, FER, and goodput in bps pooled over the five evaluation seeds.

| Pause (ms) | Jump (ADC counts) | Onset | Current refresh or no-pause reference | Gated refresh |
| ---: | ---: | --- | ---: | ---: |
| 0 | 25 | steady_two_tone | 0.00%, 0.00%, 173.79 | — |
| 0 | 25 | block_1_start | 11.48%, 99.17%, 1.45 | — |
| 0 | 25 | block_2_middle | 7.32%, 96.67%, 5.79 | — |
| 0 | 25 | pause_2_middle | 5.83%, 95.83%, 7.24 | — |
| 0 | 25 | block_4_start | 2.81%, 88.33%, 20.28 | — |
| 0 | 50 | steady_two_tone | 0.00%, 0.00%, 173.79 | — |
| 0 | 50 | block_1_start | 0.00%, 0.00%, 173.79 | — |
| 0 | 50 | block_2_middle | 0.00%, 0.00%, 173.79 | — |
| 0 | 50 | pause_2_middle | 0.00%, 0.00%, 173.79 | — |
| 0 | 50 | block_4_start | 0.00%, 0.00%, 173.79 | — |
| 16 | 25 | steady_two_tone | 0.14%, 7.50%, 150.92 | 0.00%, 0.00%, 163.16 |
| 16 | 25 | block_1_start | 2.89%, 84.17%, 25.83 | 3.36%, 88.33%, 19.04 |
| 16 | 25 | block_2_middle | 1.58%, 77.50%, 36.71 | 1.93%, 78.33%, 35.35 |
| 16 | 25 | pause_2_middle | 2.55%, 78.33%, 35.35 | 3.91%, 93.33%, 10.88 |
| 16 | 25 | block_4_start | 2.68%, 87.50%, 20.40 | 2.66%, 87.50%, 20.40 |
| 16 | 50 | steady_two_tone | 0.00%, 0.00%, 163.16 | 0.00%, 0.00%, 163.16 |
| 16 | 50 | block_1_start | 0.00%, 0.00%, 163.16 | 0.01%, 0.83%, 161.80 |
| 16 | 50 | block_2_middle | 0.00%, 0.00%, 163.16 | 0.00%, 0.00%, 163.16 |
| 16 | 50 | pause_2_middle | 0.00%, 0.00%, 163.16 | 0.01%, 1.67%, 160.44 |
| 16 | 50 | block_4_start | 0.00%, 0.00%, 163.16 | 0.00%, 0.00%, 163.16 |
| 32 | 25 | steady_two_tone | 0.00%, 0.00%, 153.75 | 0.00%, 0.00%, 153.75 |
| 32 | 25 | block_1_start | 2.69%, 86.67%, 20.50 | 2.69%, 86.67%, 20.50 |
| 32 | 25 | block_2_middle | 1.71%, 80.83%, 29.47 | 1.70%, 80.83%, 29.47 |
| 32 | 25 | pause_2_middle | 0.77%, 35.00%, 99.94 | 1.23%, 42.50%, 88.41 |
| 32 | 25 | block_4_start | 2.75%, 85.00%, 23.06 | 2.75%, 83.33%, 25.63 |
| 32 | 50 | steady_two_tone | 0.00%, 0.00%, 153.75 | 0.00%, 0.00%, 153.75 |
| 32 | 50 | block_1_start | 0.00%, 0.00%, 153.75 | 0.00%, 0.00%, 153.75 |
| 32 | 50 | block_2_middle | 0.00%, 0.00%, 153.75 | 0.00%, 0.00%, 153.75 |
| 32 | 50 | pause_2_middle | 0.00%, 0.00%, 153.75 | 0.00%, 0.00%, 153.75 |
| 32 | 50 | block_4_start | 0.00%, 0.00%, 153.75 | 0.00%, 0.00%, 153.75 |

The 25% gate eliminated the steady-control regression at 25 counts with 16 ms pauses. It reduced goodput in several changing-tone conditions, particularly when the tone appeared halfway through pause 2. The current refresh gave the highest goodput for that onset at both pause lengths. For final-block onset, no pause follows the change. Any differences there arise from decisions made using earlier pauses.

At 50 counts, the no-pause reference was error-free and had the highest goodput in every onset case. In this simulation, the gated receiver's error reduction in the steady control did not recover the airtime cost of pauses relative to that case's no-pause reference.

The current-refresh CSV reproduced byte for byte. The new tuning and evaluation CSV also reproduced byte for byte across two full runs. Replacing future samples from the start of any pause onward left earlier decoded bits unchanged.
