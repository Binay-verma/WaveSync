# WaveSync pause refresh at 500 bps

Run `python wavesync_pause_refresh.py` to regenerate the 200-row CSV. The two receivers share each capture. Each condition uses seeds 10–14 with 24 frames per seed. The 25 and 50 ADC-count jumps are synthetic stress cases outside the measured range.

Four 32-bit payload blocks are separated by three LED-off pauses. Both receivers are given nominal frame and pause timing. The fixed receiver extrapolates the existing preframe fit over the header and all payload blocks. The updating receiver uses the same fit for the header and first block. For later blocks it retains the preframe DC and strongest tone, then searches 70–200 Hz for a secondary tone in the latest completed pause. It fits that tone to the residual, with a penalized residual-error test deciding whether to keep it. Two samples at each pause edge are discarded to avoid LED transitions under the simulated drift and launch offsets. Both receivers use the existing preamble-based adaptive bit-average decision.

The 100 Hz component is present throughout. The 137 Hz component is present throughout the steady control and switches on at the indicated position in the other cases. The simulator holds tone amplitudes fixed across onset schedules for each frame. Onset information goes only to the simulator and scorer. The scorer splits both receivers' errors at the start of the first block following a pause that completes after onset. The before count includes any pre-onset bits. The steady control uses the first pause as its split. Block 4 onset has no later pause, so all errors are in the before count and no bits are scored after refresh.

| Pause | Payload + pauses | With 32-bit header | With header, guard, and preframe LED-off interval |
| ---: | ---: | ---: | ---: |
| 16 ms | 421.05 bps | 347.83 bps | 163.27 bps |
| 32 ms | 363.64 bps | 307.69 bps | 153.85 bps |

These rates divide the 128 payload bits by the indicated nominal airtime and exclude retransmissions.

## Results at 25 ADC counts

Each row pools 15,360 bits and 120 frames per receiver. Before and after columns are bit-error counts with the fixed receiver first, then the updating receiver. BER and FER cover the full payload.

| Pause | Second-tone onset | Before errors, fixed → updating | After errors, fixed → updating | BER, fixed → updating | FER, fixed → updating |
| ---: | --- | ---: | ---: | ---: | ---: |
| 16 ms | Steady two-tone control | 0 → 0 | 0 → 22 | 0.00% → 0.14% | 0.00% → 7.50% |
| 16 ms | Block 1 start | 399 → 399 | 1,224 → 45 | 10.57% → 2.89% | 99.17% → 84.17% |
| 16 ms | Block 2 midpoint | 210 → 208 | 811 → 34 | 6.65% → 1.58% | 98.33% → 77.50% |
| 16 ms | Pause 2 midpoint | 0 → 0 | 811 → 392 | 5.28% → 2.55% | 97.50% → 78.33% |
| 16 ms | Block 4 start | 409 → 411 | — | 2.66% → 2.68% | 87.50% → 87.50% |
| 32 ms | Steady two-tone control | 0 → 0 | 0 → 0 | 0.00% → 0.00% | 0.00% → 0.00% |
| 32 ms | Block 1 start | 413 → 413 | 1,340 → 0 | 11.41% → 2.69% | 97.50% → 86.67% |
| 32 ms | Block 2 midpoint | 261 → 262 | 859 → 0 | 7.29% → 1.71% | 95.83% → 80.83% |
| 32 ms | Pause 2 midpoint | 0 → 0 | 859 → 119 | 5.59% → 0.77% | 94.17% → 35.00% |
| 32 ms | Block 4 start | 422 → 423 | — | 2.75% → 2.75% | 83.33% → 85.00% |

At 50 ADC counts, both receivers had zero bit and frame errors for every onset and pause length. At 25 counts, refresh helped most when a full pause followed the onset. A tone introduced halfway through a pause left more errors after the first refresh. A final-block onset had no opportunity to refresh, and trying to re-estimate a steady tone from 16 ms pauses introduced errors compared with the preframe fit.

Two complete runs produced byte-identical CSVs. A causality check also confirmed that changing samples from the start of a future pause onward leaves earlier decoded payload bits identical.
