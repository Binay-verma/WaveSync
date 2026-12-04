# WaveSync Phase 2 workflow

Work directly on `main` in `Binay-verma/WaveSync`. Follow the published WaveSync Cloud environment and the Phase 2 research plan. This file turns the research plan into milestones and records the project decisions made since it was drafted. Read `wavesync_progress.json`, recent commits, and the relevant source and results before starting.

## How to advance

- Start at the first phase whose completion checks have not passed. Verify each prerequisite against its recorded commit, artifacts, and reproduction command. Use a focused smoke check for an unchanged prerequisite and rerun the full affected experiment when its code, data, protocol, or evaluation changes.
- State the phase question, inputs, comparison, and evaluation checks before running it. Use an experiment-runner subagent if available. The lead reviews the code and evidence independently, resolves issues, updates the progress file, and is the only agent that commits or pushes. Run the roles in sequence when delegation is unavailable.
- When a check fails, determine whether the cause is implementation, experimental design, unavailable evidence, or an observed result. Reproduce the problem and consult primary sources or official documentation when needed. Fix the cause and rerun the affected checks. Preserve protocol versions and keep failed or superseded runs identifiable.
- A valid negative result can complete an experiment. Keep the evaluation criteria and test split fixed during evaluation. Revise a protocol explicitly when the original design cannot answer the research question. Retain the previous results and explain the revision.
- Record each phase's status, evidence paths, current commit, reproduction commands, limitations, and blockers in `wavesync_progress.json`. After verification, commit and push the completed milestone directly to `main`. Preserve remote changes. Keep generated raw captures and local environments out of Git.
- Continue through ready phases in order. When hardware, captures, or access are missing, mark the blocked checks and continue any independent software preparation. Report the exact input needed when the remaining work depends on it. A phase stays open until its evidence is available. Keep synthetic, offline real-data, and live embedded results distinguishable.

## Phases and completion checks

### 0. Synthetic simulator and classical baselines

Reproduce the committed simulation sweeps as needed. Keep the fixed threshold, adaptive receivers, waveform subtraction, and Manchester comparison. Use the idle-fitted two-frequency receiver as a strong no-pause candidate. The 25- and 50-count LED jumps are synthetic stress cases. Existing sweeps used supplied nominal frame timing. This phase is complete when the scripts and committed aggregates reproduce with their documented configuration.

### 1. Offline frame acquisition

Build and test a no-pause offline receiver for the two-Uno raw logger CSV at 500 bps first. The optical frame has eight LED-off symbols, a 16-bit MSB-first preamble `0xD5CB`, a 16-bit MSB-first frame number, and 128 PRBS15 payload bits. The transmitter uses seed `0x5A3D` and advances the PRBS only during payloads, across frames. The nominal logger rate is 4,000 samples/s. Use the capture's timing metadata and explicitly designated LED-off reference if needed.

Test continuous synthetic streams with unknown capture offsets, clock drift, and idle-only controls. Give the decoder ADC samples and receiver-available metadata. Use true frame locations and payloads only in the evaluator. Report acquisition misses, false and duplicate detections, BER for matched frames, frame failures including misses, and goodput over the full capture. Verify a clean-link test, ensure corrupted data can produce errors, and reproduce the evaluation output. Prepare the command and capture metadata needed for the physical pilot.

### 2. Real pilot and dataset

Start with two or three fixtures, two ruler distances, 250 and 500 bps, and two independent sessions per condition. Record signal and LED-off interference captures. Check for dropped samples, measured LED swing, flicker, clipping, and usable bit and frame labels. The sketches, Python logger and guided pilot script are in `hardware/`. Follow `wavesync_real_pilot.md` for the capture procedure and file mapping.

Pilot plan v2 (decided 2026-12-05) applies. It is recorded in `wavesync_real_pilot.md` and `wavesync_progress.json`.
- **Recordings.** All recordings use the two-Uno setup. Each combination records a signal run, an LED-off run and a blocked-light control. In the control the transmitter is reset and sends its burst while an opaque barrier blocks the light path. It checks whether the transmitted bits reach A0 by any path other than light: no frames should decode, and the correlation with the sent bits should stay at noise level.
- **Training labels.** Labels come from two-Uno signal captures. `wavesync_labels.py` aligns the known PRBS15 burst with each capture without using any receiver's decisions, and marks samples within one sample of an LED switch as uncertain. Check each capture's alignment residual and correlation before using its labels. Split training and test data by whole recording and session before making windows.
- **Open limitation.** The single-Uno sketch has an unresolved fault, recorded in `wavesync_progress.json` with only what was observed. With ADC auto-triggering from Timer1 compare B it sent no packets. With interrupt-started conversions it dropped samples or shifted labels while transmitting, because the sampling interrupt sometimes ran twice in one tick. Do not use single-Uno captures unless that fault is fixed and verified.
- **Plan v1.** The earlier plan used single-Uno labelled captures for training and a single-Uno blocked-light control, with two-Uno captures kept for testing. It stays documented in `wavesync_real_pilot.md`, and its metadata rows are tagged `plan_version` v1.

Complete the pilot only after real recordings pass these checks. Use the pilot to decide which additional fixtures and conditions justify expanding toward the original research plan. Record fixture identity, session, lux and measurement method, ruler distance, bit rate, sample rate, ADC resolution, and calibration intervals.

### 3. Classical benchmark on real interference

Run the classical receivers on paired real OOK captures with the same acquisition information. Treat Manchester as a separate modulation condition and report its effective payload throughput. Report per-condition BER, FER, and goodput. Identify whether failures arise from acquisition, clipping, changing interference, or weak signal before choosing conditions for ML. Complete this phase when the data split, scoring method, matched comparison, and reproduction commands can be checked.

### 4. Learned receivers and held-out evaluation

Train the small MLP and 1D CNN proposed in the research plan. Split by full recording and session before making windows, and hold out complete lamp types for generalization. Keep held-out recordings and their LED-off traces out of training, threshold tuning, and augmentation. Compare against the strongest classical receiver using paired results and uncertainty based on runs or blocks. Run the 0%, 10%, 50%, and 100% real-data study and the planned ablations where data support them. Verify that the reported comparisons can be reproduced. Report a null result if it is what the held-out data show.

### 5. Uno deployment

Measure the int8 receiver using plain C on the ATmega328P. Record flash, SRAM, inference time, and live decoding rate while acquisition and inference run together. Compare integer predictions with the reference implementation and verify the result with the actual optical link. Report measured limitations if the model cannot meet the Uno budget.

### 6. External validation and research report

Verify external dataset access, labels, and compatibility before using it. Record an unavailable benchmark as a limitation. Recheck the novelty claim against primary literature. Prepare the paper and viva material in Word or PDF, with reproducible code, results, and a dataset release package. State precisely which claims are synthetic, real-data, or embedded. Leave publication submission and public dataset release to the user's approval.
