# Phase 2 real pilot collection

**Question.** Which fixtures and distances yield usable labels, sample timing, and interference measurements at 250 and 500 bps?

**Comparison (v1; see the v2 revision below).** Compare signal and LED-off logs from each fixture, distance, bit rate, and session. Compare the single-Uno signal with a blocked-light control to check for electrical leakage into A0. Keep single-Uno labeled runs for dataset development and two-Uno raw runs separate for testing.

**Checks (v1; see the v2 revision below).** Confirm timestamp cadence and continuity, measure LED swing and flicker, count samples at the amplifier and ADC ceilings, and verify usable labels for bits and frames. Check that an apparent recoverable single-Uno signal disappears when the optical path is blocked. Review the pilot before expanding the fixture list.

## Correction (2026-12-05): L1 is a tube light, and the recordings were made in two rooms

**What was wrong.** L1 was described as a CFL ("CFL, ceiling, on" in the S1 settings and metadata; "CFL" in this document and the progress file). The user corrected this on 2026-12-05: there is no CFL. L1 is a tube light in room A. Recordings were also not all made in one room, which the earlier text assumed.

**Rooms.**
- Room A: L1 (tube light, type unknown) and L2 (table lamp). S1 was recorded here. S2 must be recorded here, with the same tube light and table lamp.
- Room B: L3 (Philips 18 W LED bulb) and L4, a second tube light on the wall opposite L3 (same type as L1, different fixture and room; brand and wattage unknown). E1, E2 and the L4 checks were recorded here.

**What was changed.**
- L1's description is now "tube light (type unknown), room A" in both settings files and in all 21 L1 metadata rows (old value "CFL, ceiling, on").
- A `room` column was added to both metadata files (S1 rows A; E1 and E2 rows B) and to the pilot script, which now refuses settings without a room.
- Wording that called L1 a CFL in this document and in `wavesync_progress.json` was corrected in place.
- The lamp ID `L1-CFL` is kept unchanged as a label, because it is part of file names, recording keys and committed results. It does not mean the lamp is a CFL.
- Raw captures were not changed: they hold only the lamp ID.

**Limitation.** Lamp and room are confounded: every L1 and L2 recording is from room A and every L3 recording from room B. A difference between L1/L2 and L3 results (flicker, background, decoder errors) can come from the lamp or from the room (other light sources, surfaces, distances to the lamp). Comparisons between S1 and E1/E2 must say so. Comparing L4 (room B tube light) with L1 (room A tube light) and with L3 (room B) can partly separate lamp type from room.

## Receiver orientation (recorded 2026-12-05)

**What happened.** After E2 the user turned the table so the receiver window faces the L4 tube light, with its back to L3. The Philips bulb (L3) did not change, and L4 was off during E1 and E2.

**Orientations.**
- S1 (room A): not recorded.
- E1 and E2 (room B): the original orientation, before the table was turned. The lamp it faced, the angle and a photo reference have not been given.
- Tonight's room B checks (all lamps off, L4 alone, L3 alone, L3 + L4): turned toward L4, window facing the L4 tube-light wall and back to L3 (Philips on the opposite wall). Angle not given. Photo reference: two photos shared by the user 2026-12-05 (folder not given).

**Effect.** With the receiver turned away, L3 alone gave 10.8 lx and 43-44 counts of flicker peak-to-peak at the 10 cm position, against 21.7-30.8 lx and 90-122 counts in E1 and E2: orientation changed L3's interference at the sensor by about 2.5 times.

**Rule.** Every recording now carries an `orientation` field (the lamp the receiver window faces, the rough angle and a photo reference). The pilot script refuses settings without one. Orientation must stay fixed within each lamp's sessions and be reported with every result.

## Room B recording conditions (from 2026-12-05)

- **Side doorway.** Room B has an open doorway on one side to a lit room. During every room B recording that door stays closed, or that room's light is off. Whether it was open during E1 and E2 is **unknown**; it was not recorded for tonight's room B checks either.
- **People.** People stay at least 1-2 m from the bench during recordings.
- **Orientation.** The receiver orientation stays fixed within each lamp's sessions (see "Receiver orientation").

## Protocol revision v2 (2026-12-05)

This revision replaces the single-Uno recordings. The v1 text below is kept unchanged for the record. Where it conflicts with this section, this section applies to recordings tagged `plan_version` v2 in the metadata.

**What changed.**

1. **No single-Uno recordings.** For every fixture, distance, rate and session the pilot records a two-Uno signal run, a two-Uno LED-off run, and a **two-Uno blocked-light control**: the transmitter is reset and sends its 24 frames while an opaque barrier blocks the light path. The LED wires stay on the transmitter Uno. That gives 48 recordings instead of 80.
2. **Training labels come from two-Uno signal captures.** `wavesync_labels.py` aligns the known transmitted burst with the recording, without using any receiver's decisions, and labels every sample. Samples within one sample of an LED switch are marked uncertain. Test recordings must still be held out by whole recording and session before any training.
3. **The blocked-light control checks the two-Uno setup.** This is the setup whose data will now be used. With no leakage, no frames decode and the correlation between the recording and the sent bits stays at noise level.

**Why.** The single-Uno sketch could not record reliably. Observed on 2026-12-04/05 with the receiver Uno on COM9:

- With the committed sketch, which starts ADC conversions automatically from Timer1 compare B, the board sent no sample packets at all.
- With conversions started from a compare B interrupt, 3–8 sample blocks were dropped per 60 s, or the logger's label check stopped the run, but only while the transmit code ran.
- A diagnostic build measured a shortest gap of 56 µs between two sampling interrupts, which should be about 250 µs. The same happened with D3 never driven high, so the LED current is not the cause.
- The root cause was not found.
- The raw logger, measured the same way for 60 s, had the exact number of sampling interrupts, no gap over 260 µs and no dropped blocks.

**Label method check.** On the kept 10 cm, 500 bps signal recording (S1, L1-CFL, attempt 5):

- The whole-burst correlation is r = 0.971.
- All 1,912 LED switches were found. The crossing residual is 0.288 samples RMS (99% within 0.50, maximum 0.55). That equals the 1/√12 = 0.289 expected from one-sample quantisation alone, so no timing error beyond the sampling grid is visible.
- The labelled samples reproduce all 24 payloads with no bit errors, and every one of the 28,444 certain samples agrees with its label.
- The decoder's frame starts lie within 2.5 samples of the fitted starts.
- The method is so far checked on this one strong recording only. At weak signal, sample agreement will drop even with correct labels, so the residual and the correlation are the checks to use there.

**Blocked-light reference.** The same correlation search over a 0.2 s window on the real LED-off recording gives r = 0.034–0.040 and an on-minus-off difference of 0.15–0.19 ADC counts. The signal recording gives r = 0.971 and 163 counts.

## Protocol revision v2.1 (2026-12-05): calibration LED-off check

The intake's calibration LED-off check used to compare the raw calibration window's peak-to-peak range with half the median LED swing. It now applies the same rule after subtracting the lamp tones fitted on that window. The frame-0 conditions are unchanged.

**Reason.** At 20 cm the LED swing (52.5 counts) is close to the L1 tube light's flicker (49 counts peak-to-peak), so a flicker-only window failed the old rule although the LED was off. After subtracting the fitted tones, that window's range is 10.3 counts.

**Effect on kept recordings.** On all 8 kept recordings, the 10 cm verdicts are unchanged and only the 20 cm 500 bps signal changes, from fail to pass. Its old report is kept as `.intake.check_v1.json`.

**Still caught.** Synthetic tests: a 0.1 s LED-on step and a single 2 ms LED pulse in the window both fail the revised check, including at a weak 40-count swing.

**Limitation.** Clean real windows leave about 10–11 counts after subtraction, so at LED swings below about 20 counts the check can fail with the LED off.

## Protocol revision v3 (2026-12-05): third lamp L3, after the pilot

**Status.** Approved by the user on 2026-12-05, including both decisions at the end. It is an expansion that starts only after the pilot (S1 and S2) is complete and verified. The pilot plan v2 and its 48 recordings are unchanged.

**Lamp.** L3: 18 W white mains LED bulb (Philips), in a fixed position. Record the position (photo, height and distance from the bench) before the first L3 session.

**L3 flicker check (2026-12-05, about 19:45).** 10 s of A0 with only L3 on, the transmitter LED dark, the BPW34 in its pilot position. The BH1750 read 21.7 lx before and after. 40,000 samples, no dropped samples, ADC 6–96, no clipping. The file is outside Git in `WaveSync_pilot_data/checks/`. It is compared with the S1 L1 (tube light, room A) LED-off recording at 10 cm, 500 bps (attempt 2). Both were measured with `wavesync_flicker_profile.py`. Each lamp was at its own fixed position, so the amplitudes describe these fixtures at this bench, not lamp types in general.

| | L3 (18 W Philips LED, room B) | L1 (tube light, room A) |
| --- | --- | --- |
| Main flicker frequency | 100.3 Hz (twice the 50.15 Hz mains) | 100.2 Hz (twice the 50.1 Hz mains) |
| Amplitude of the 100 Hz part | 37.8 counts | 16.5 counts |
| 200 Hz and 300 Hz parts | 12.2 and 11.4 counts (32% and 30% of 100 Hz) | 1.05 and 0.43 counts (6% and 3%) |
| Peak-to-peak | 90 counts | 41 counts |
| Shape | In every 10 ms half-cycle A0 sits at 7–8 counts for about 2.5 ms, rises within about 1 ms to about 90, dips to about 71 in the middle and falls back. 7–8 counts is below every S1 LED-off reading (the lowest was 13 counts at 5 lx), so the lamp appears to go nearly dark for part of each half-cycle. | Smooth and close to a sine; never dark. |
| Left after the receiver's two-tone flicker fit (`fit_idle_tones`, 0.75 s window) | 52 counts peak-to-peak (RMS 11.0) in the window; 85 (RMS 16.3) 8 s later | 10 counts (RMS 1.4) in the window; 16 (RMS 2.6) 8 s later |

**Proposed recordings.**

- Sessions E1 and E2 on different days, with the setup rebuilt between them, like S1 and S2.
- Distances 10 and 20 cm. 30 cm only if the 30 cm test below passes.
- 250 and 500 bps. For each combination: two-Uno signal, LED-off and blocked-light control, exactly as in v2. The barrier is placed only at the script's prompt, after the distance reading.
- 24 recordings without 30 cm, 36 with it.
- Unchanged: optical frame, packet format, firmware, logger, intake checks, HC-SR04 rule (reference per session and distance), evaluation rules. Data go to a separate folder (`WaveSync_L3_data`) with its own settings file (lamp L3, distances, sessions E1 and E2), run with the pilot script's `--data-dir`. No code change is needed.

**Why L3.** Its flicker differs from L1 (tube light) in the way that matters for this receiver: at a similar room light (about 22 vs 27 lx, measured in different rooms) its 100 Hz flicker is 2.3 times larger, and its strong 200 and 300 Hz parts and fast edges are not captured by the receiver's two-tone flicker model. At 20 cm the LED swing in S1 was 38–76 counts, below L3's 90-count flicker. It is therefore a harder, real interference condition. Decoder errors under L3 are a result to measure, not a reason to exclude a recording.

**Decision 1 (approved): 30 cm.** No 30 cm recording exists yet. A rough extrapolation from S1 (10 cm about 170 counts, 20 cm about 65) suggests about 30–40 counts at 30 cm; this is an estimate, not a measurement. At the start of E1, record one 30 cm, 500 bps signal test under L3. Include 30 cm in both sessions only if there is no clipping and `wavesync_labels.py` aligns the burst with all 24 payloads reproduced and a crossing residual below 0.5 samples RMS (half the one-sample uncertain-label margin). Otherwise record why and keep 10 and 20 cm only.

**Decision 2 (approved): the calibration LED-off check under L3.** After the two-tone subtraction, L3 leaves about 52 counts in the calibration window. The v2.1 rule needs that to be below half the LED swing, so it is expected to pass at 10 cm (swing about 140–220) but warn at 20 and 30 cm with the LED off. The rule is not changed and its warnings are accepted. L3 label usability is judged by the label alignment quality (correlation and crossing residual) and the frame-0 conditions. Every warning stays in its metadata row, and the L3 report counts them per condition. Changing the check would be a separate revision and needs the user's approval.

**Note for Phase 3.** L3's sharp flicker needs a stronger classical baseline for a fair comparison with the learned receivers: a flicker model with more harmonics, re-fitted during the burst. The current receiver fits at most two tones on the first 0.75 s. This is planned, not yet implemented or tested.

## Protocol revision v3.1 (2026-12-05): L3 session E1 before S2

**Change.** Only the order changes. L3 session E1 is recorded now, before pilot session S2. S2 has not been recorded yet; it stays part of the pilot and is still required before the pilot is complete. E2 follows on another day, with the setup rebuilt. Everything else in v2 and v3 is unchanged: recordings, checks, the 30 cm rule, the calibration-check decision and the evaluation rules.

**Reason.** The bench is set up and S1 has verified the recording pipeline (all 24 S1 recordings kept), so E1 can be recorded now without changing anything else.

**E1 settings.** Data folder `WaveSync_L3_data` (outside Git) with lamp `L3-Philips18W` (18 W white mains LED bulb, Philips, fixed position), distances 10, 20 and 30 cm, and sessions E1 and E2. The 30 cm, 500 bps test is recorded first as E1's 30 cm, 500 bps signal recording. If it passes the 30 cm rule, it is kept as that recording. If it fails, it is marked as rejected with the reason, and 30 cm is removed from the settings.

## Protocol revision v3.2 (2026-12-05): label validation for every signal recording

**Status.** Approved by the user on 2026-12-05. The thresholds below were frozen at approval and must not be adjusted after seeing results.

**Reason.** The 30 cm rule (24/24 payloads reproduced from the raw ADC, crossing residual below 0.5 samples) measures signal quality as well as label correctness. In a semi-synthetic test, where the true labels are known, the alignment recovered every certain label at a 30 cm swing (100% agreement, switch times within 0.42 samples) while the rule failed it (4/24 payloads, residual 1.3-1.4 samples). The checks below test the labels' timing instead.

**Checks** (`wavesync_label_validation.py`). A, B and C apply to every signal recording; D runs once per condition (lamp, session, distance, rate). Labels are usable only if all apply and pass.

| Check | What it tests | Frozen threshold |
| --- | --- | --- |
| A | Transmitter clock from the fitted line | within 10 ppm of -321.5 ppm, the median of the 11 strong reference recordings (S1 and E1 kept signals at 10 and 20 cm) |
| B | Fitted burst start minus the transmitter's own start report | 13.536-16.979 ms (the strong range 14.536-15.979 ms widened by 1 ms each side) |
| C | Lines fitted on the first and second half of the switch crossings predict the same switch times | largest difference below 0.5 samples |
| D | A same-session 10 cm recording scaled to the condition's swing plus the condition's real LED-off recording: alignment recovers the 10 cm labels | agreement at least 0.999 on certain samples and every switch within 0.5 samples |

B's spread (1.4 ms) is close to one bit at 500 bps (2 ms), so B only catches gross misalignment. D needs an LED-off recording long enough for the whole burst; with the 10 s LED-off recordings of S1 and E1 it runs only at 500 bps.

**Through-burst flicker option (2026-12-05).** For the pending E1 20 cm, 250 bps labels, `wavesync_labels.py --flicker burst` models the mains flicker as 10 harmonics of the 100 Hz line, measured on the whole recording, and re-fits it in 0.25 s segments through the burst, with the known LED pattern from a first alignment as an extra term (two passes). The default (`--flicker idle`) is unchanged. Results with the unchanged checks (`wavesync_label_validation_idle.json`, `wavesync_label_validation_burst.json`):

- Strong recordings (all 13 kept S1 and E1 signal recordings): A, B and C pass with both methods; residual 0.27-0.28 samples with the burst method vs 0.28-0.31 with idle; clocks within 0.6 ppm of the idle values except the E1 L3 recordings (up to 2.0 ppm, 5.7 ppm for 20 cm 250 bps).
- E1 L3 20 cm 250 bps: idle fails A (-311.1 ppm) with residual 2.50 and 12/24 payloads; burst passes A (-316.8), B (15.77 ms) and C (0.116) with residual 0.277 and 24/24 payloads. D cannot run for this condition (10 s LED-off), so its labels stay pending.
- D at 500 bps, every condition: passes with both methods (agreement 1.0); largest switch error at L3 20 cm 0.169 samples (idle) and 0.008 (burst).
- No LED light at A0 (21 LED-off and blocked-light recordings long enough for a burst, and the 30 cm setup-fault attempt): correlation 0.024-0.043 (idle) and at most 0.049 (burst), so the burst method does not create a burst where there is none.
- Synthetic tests (`test_wavesync_labels.py`): L3-like sharp, drifting flicker at a 45-count swing and 250 bps; the burst method recovers every certain label with residual below 0.5 samples and creates no burst from flicker alone.
- The rejected 30 cm test recording would now pass A, B and C with the burst method (residual 0.285, 24/24). The 30 cm decision was taken under the rule in force at the time and is unchanged; reopening it is the user's decision.

**Results with E2 (2026-12-05 evening).** Re-run on S1, E1 and E2 with both methods (18 signal recordings):

| E2 signal recording | Method | A clock (ppm) | B start (ms) | C half-burst (samples) | D | Residual |
| --- | --- | --- | --- | --- | --- | --- |
| 20 cm, 500 bps | idle | -314.2 pass | 15.519 pass | 0.331 pass | pass (error 0.016) | 0.625 |
| 20 cm, 500 bps | burst | -315.6 pass | 15.520 pass | 0.158 pass | pass (0.004) | 0.281 |
| 20 cm, 250 bps | idle | -304.1 **fail** | 14.975 pass | 1.031 **fail** | **fail** (agreement 1.0, error 0.867) | 2.579 |
| 20 cm, 250 bps | burst | -316.5 pass | 14.926 pass | 0.064 pass | pass (0.002) | 0.284 |
| 10 cm, 500 bps | idle | -319.0 pass | 15.283 pass | 0.119 pass | pass (0.035) | 0.290 |
| 10 cm, 500 bps | burst | -319.3 pass | 15.282 pass | 0.133 pass | pass (0.002) | 0.279 |
| 10 cm, 250 bps | idle | -318.9 pass | 15.406 pass | 0.079 pass | pass (0.011) | 0.340 |
| 10 cm, 250 bps | burst | -318.3 pass | 15.410 pass | 0.061 pass | pass (0.001) | 0.282 |

With the burst method all 18 signal recordings pass A, B and C, and D passes for every condition where it can run. The two 20 cm 250 bps recordings under L3 fail with the idle method. E1 20 cm 250 bps stays pending because D cannot run for it. For 10 cm conditions D's source is the same 10 cm recording, so there it is a weaker test.

## Protocol revision v3.3 (2026-12-05): 25 s LED-off recordings from S2 and E2

**Change.** LED-off recordings last 25 s at both rates from S2 and E2 on (`plan_version` v3.3 in the metadata). S1 and E1 keep their 10 s LED-off recordings. Nothing else changes.

**Reason.** Check D needs a real LED-off recording that covers a whole burst plus the calibration window. A 250 bps burst lasts about 16.2 s, so 10 s is too short.

## Protocol revision v3.4 (2026-12-05, updated the same evening): E2 tonight, S2 on a separate day

**Change.** Scheduling only. After E1 the setup is fully rebuilt and L3 session E2 is recorded tonight on it: E2 is recorded the same day as E1, but on a fully rebuilt setup, with L3 (Philips 18 W) in its E1 holder. E2 uses the E1 plan: 20 cm then 10 cm, 500 and 250 bps, each signal, LED-off (25 s, revision v3.3) and blocked-light control. L3 is on; L4 (the second tube light in room B) is off. L1 and the table lamp are in room A. A slow-blink aim check (500 ms on, 500 ms off, A0 jump shown live) runs at the start and after the LED move. S2 is recorded later, on a separate day, with its own rebuild. Recordings, checks and evaluation rules are unchanged.

**Superseded wording.** The first version of v3.4 (same day) recorded S2 and E2 together tonight (L1 20 then 10 cm, table lamp 10 then 20 cm, then L3 20 then 10 cm; as written then, it wrongly assumed one room). The user changed this before any recording.

**Limitation.** E1 and E2 share the day: the same mains conditions, the same lamp unit and its warm-up state, and the same room. The rebuild makes the geometry independent, but day-to-day variation is not sampled between E1 and E2.

## Protocol revision v3.6 (2026-12-06): evaluation rules before any Phase 4 result

**Status.** Decided by the user on 2026-12-06. The number v3.5 stays reserved for the L4 plan, which is decided after Phase 3.

**Order.** Phase 3 (classical benchmark, including the stronger classical receiver) comes first. No Phase 4 result is reported before it.

**1. Timing fairness.** ML windows are placed with oracle timing from the label alignment, while the classical decoder finds its own timing. Results are therefore reported at two levels:
- (a) *Bit decisions with identical timing:* every receiver, classical and ML, gets the same bit timing and decides the bits.
- (b) *End to end:* each receiver does its own synchronisation. The ML receivers get a synchronisation front end (for example the classical preamble search).

**2. Selection bias.** The recordings excluded by the label checks are the hard ones (L3, 20 cm, 250 bps in E1 and E2), so results on the remaining recordings are biased toward easy conditions.
- A constrained alignment is tried: the transmitter's start report and the stable transmitter clock (about -321 ppm) are used as priors to narrow the search.
- It is validated on the semi-synthetic test (check D) and the strong recordings, then the unchanged A-C checks are re-run.
- Every result reports the excluded recordings by condition.

**3. Ablation.** Subtraction-only window normalisation (running mean subtracted, no division by the running standard deviation) is added as an ablation of the Phase 4 pipeline.

**4. CNN settings.** The tiny CNN's settings are revisited later (its training loss stayed higher than the MLP's in the pipeline check).

## Label method decision and pilot review (2026-12-06)

### Through-burst label method: validated and adopted

The user's rule was: validate first, and apply the method to all recordings only if it passes. Thresholds stayed frozen.
- **Semi-synthetic test (check D):** passes in all 24 conditions. The largest switch error is 0.008 samples and the label agreement is 1.0 (`wavesync_label_validation_burst.json`). The 250 bps conditions of S1 and E1 use the 25 s LED-off recording of the same lamp and room from S2 or E2 (user decision; `--ledoff-from S1=S2 E1=E2`). The orientation may differ between those sessions.
- **Strong recordings unchanged:** 22 of 22 (`wavesync_label_method_check.json`). Strong means the original method reproduces all 24 payloads and passes A, B and C. On these recordings both methods agree on every certain sample, and the switch times differ by at most 0.057 samples.
- **Checks A-C, all signal recordings:** none fail with the through-burst method. With the original method, E1 and E2 at 20 cm / 250 bps fail, as does the E1 30 cm check recording.
- **Result:** the through-burst method (`--flicker burst`) is now the label method for all recordings. `wavesync_ml.py` uses it.

**Inclusion count** (two-Uno signal recordings eligible for labels, out of 25: 24 planned plus the S1 light-stability check):

| Method | Included | Excluded, by condition |
| --- | ---: | --- |
| Original (idle) | 23 | E1 L3 20 cm 250 bps (A); E2 L3 20 cm 250 bps (A, C) |
| Through-burst (adopted) | 25 | none |

### Constrained alignment (revision v3.6, item 2)

The constrained alignment uses two priors to narrow the coarse search: the burst must start 10-20 ms after the transmitter's start report, and the clock must be within ±50 ppm of -321.5 ppm. The final fit is unconstrained.
- **Tests:** 2 new unit tests pass. It recovers the labels of a weak synthetic burst, and finds no burst in flicker alone.
- **Original method:** with or without constraints, the same three recordings fail A-C. D passes everywhere when constrained (it failed for E2 20 cm / 250 bps without).
- **Through-burst method:** all checks pass, with or without constraints.
- **Conclusion:** the constraints do not change which recordings are included. The selection bias is removed by the flicker method, not by the priors. Results are in `wavesync_label_validation_*_constrained.json`. The constrained alignment is kept as an option and not used for labels.

### Pilot review

**Data:** 73 kept recordings, out of 110 attempts. The other attempts are 16 failed, 18 rejected by the user and 3 marked invalid; all are kept in the metadata.
- **S1** (room A): 25 kept, including the light-stability check.
- **S2** (room A): 24 kept.
- **E1, E2** (room B, L3): 12 each.

**Checks:**

| Check | Result |
| --- | --- |
| Dropped samples | every kept recording has exactly the expected row count |
| Clipping | no sample at 1023 or at/above the Phase 1 ceiling (715) |
| LED swing and flicker | in the metadata and `wavesync_swing_flicker_summary.md` |
| False detections in LED-off runs | 0 |
| Blocked-light controls | 0 frames decoded; r 0.005-0.039 (noise about 0.04). One S2 attempt at r 0.18 (light around the barrier) was rejected and redone |
| Labels | all 25 pass A-C (through-burst method); D passes in all 24 conditions |
| Metadata on every row | fixture, session, room, orientation, lux and method, ruler distance, rate, sample rate, ADC bits, calibration window |

**What the pilot shows:**
- **Pilot decoder errors:** only where the swing-to-flicker ratio is below about 1.1, which is L3 at 20 cm. There, correct frames were 22 and 16 out of 24 at 500 bps, and 8 and 9 at 250 bps.
- **Smallest error:** S1 L1 20 cm 250 bps, 23/24 at ratio 1.406. (Corrected 2026-12-06: this line first gave ratio 1.07, which is the S1 L1 20 cm 500 bps recording; 1.406 is the value in `wavesync_swing_flicker_summary.csv`.)
- **Everything else:** 24/24.
- **Where classical and learned receivers can differ:** near ratio 1.

**Limitations:**
- Lamp and room are confounded.
- S1 and E1/E2 orientation was not recorded; the E1/E2 photo has not been identified. Orientation changes L3's interference about 2.5x.
- Swings differ between sessions by up to about 30%, because aiming is by hand.
- The HC-SR04 readings are unreliable at 20 cm.
- Three lamps only.

**Expansion:** decided by the user. L4 is decided after Phase 3 (v3.5 reserved). The pilot suggests that more recordings near ratio 1 (L3 or L4 at 20 cm, fixed orientation) would give the benchmark more information than more strong conditions would.

## What to provide

Use the [versioned acquisition sources](hardware/) for the single-Uno logger, two-Uno receiver, PRBS transmitter, and Python logger. Record the commit and any setting overrides used for each recording. With the logs, identify which columns contain ADC, receiver timestamps or sample counters, and labels. Include the timestamp unit, expected cadence, timer wrap behavior, and any dropped-row or buffering diagnostics the logger provides.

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

## Guided pilot script

`hardware/wavesync_pilot_run.py` runs the whole pilot and replaces the manual steps below. Install `arduino-cli` (`winget install ArduinoSA.CLI`) and close the Arduino IDE. Find the ports with `arduino-cli board list`, then run from the repository root:

```powershell
py hardware/wavesync_pilot_run.py --plan                                   # show the 80-recording order
py hardware/wavesync_pilot_run.py --rx-port COM5 --tx-port COM6 --only two_uno/signal --rate 500 --distance 10 --limit 1
py hardware/wavesync_pilot_run.py --rx-port COM5 --tx-port COM6            # the full pilot; resumes if restarted
```

At the start it asks for two lamp IDs with their type and setting, two ruler distances and two session IDs. It stores them, the captures, the intake JSON files and `pilot_metadata.csv` in `..\WaveSync_pilot_data`, outside Git. It refuses to upload sketches with uncommitted changes in `hardware/`, so every row names the exact firmware commit.

For each lamp, distance, bit rate and session it records a two-Uno signal (20 s at 500 bps, 25 s at 250 bps), a two-Uno LED-off (10 s), a single-Uno signal (20 s), a single-Uno LED-off (10 s) and a single-Uno blocked-light control (20 s). Combinations alternate the order of the two setups, so the LED wires move once per combination. In the single-Uno setup both LED wires (D3 and GND) go to the receiver Uno, so the LED current returns through the receiver board as it does in the leakage question. Before every recording the script prints the lamp, the distance, where the LED wires go, and whether a barrier is needed, and waits for Enter.

- **Firmware.** The script uploads `WaveSync_RawLogger` or `WaveSync_SingleCapture` (`-DWAVESYNC_BIT_RATE=250|500`) to the receiver and `WaveSync_PRBS_TX` (`-DWAVESYNC_BIT_RATE=250|500 -DWAVESYNC_FRAME_LIMIT=24`) to the transmitter with arduino-cli build flags. Nobody edits a sketch.
- **Room readings.** The receiver sketches answer `L` (BH1750, continuous high-resolution mode, lux = raw / 1.2) and `U` (median of five HC-SR04 echoes at 343 m/s) only when no capture is running, with CRC-checked replies. The BH1750 is powered down between readings. Lux is read before and after each recording with the transmitter LED off. The before value is passed to the logger as `--lux`. The script warns if the two differ by more than 10%. The ruler distance is the official distance. The HC-SR04 echoes off the nearest object, which on this bench is the LED's breadboard 1–2 cm behind the LED tip, so it is not compared with the ruler. Each reading is compared with the first kept reading at the same session and ruler distance, and the script warns if it has shifted by more than 2 cm, which would mean the transmitter moved. The difference from the ruler is still saved for information. For the blocked-light run the distance is read before you place the barrier.
- **Transmitter reset.** For two-Uno signal runs the script starts the logger, waits 1 s after `Capture started`, then opens the transmitter port. Opening the port resets the Uno through DTR. The transmitter prints `WSTX start bit_rate=… frame_limit=24` just before its first bit and `WSTX done frames=24` after the last. The run fails unless the reported settings match, there is exactly one start, all 24 frames are reported, and the start came at least 0.75 s after the capture started. The intake also checks that frame 0 is the first decoded frame, after the calibration window, and that the window shows no LED step.
- **Checks after each recording.** Two-Uno files go through `wavesync_pilot_intake.py`. Single-Uno files are checked by the logger against the expected label sequence, and the script prints the mean ADC difference between LED-on and LED-off labelled samples. For the blocked-light control it should be near zero. Each attempt gets one metadata row, including failed and rejected attempts. A failed recording keeps its `.partial` file and can be retried. Restarting skips recordings marked `ok`.

The single-Uno sketch starts sending frames as soon as the capture starts, after only the 8 idle symbols of frame 0. Its labels give the truth, and the matching LED-off recording gives the interference.

## First bench check

1. Upload [the raw logger sketch](hardware/WaveSync_RawLogger/WaveSync_RawLogger.ino) to the receiver Uno. Keep its 10-bit ADC and 500,000-baud defaults. Upload [the PRBS transmitter sketch](hardware/WaveSync_PRBS_TX/WaveSync_PRBS_TX.ino) to the other Uno with `BIT_RATE = 500` and `FRAME_LIMIT = 24`, then power that board off. Set these with build flags instead of editing the sketch: `arduino-cli compile --fqbn arduino:avr:uno --build-property "compiler.cpp.extra_flags=-DWAVESYNC_BIT_RATE=500 -DWAVESYNC_FRAME_LIMIT=24" hardware/WaveSync_PRBS_TX`. The transmitter reports its settings at 115200 baud when it starts and `WSTX done frames=24` when it finishes. Close the Arduino Serial Monitor.
2. From the repository root, run the following on Windows. Set the COM port to the receiver and replace the fixture, lux, distance, and session example values with the actual measurements and labels.

```powershell
py -m pip install pyserial
py hardware/wavesync_log.py --port COM5 --mode raw --bit-rate 500 --lamp LED-bulb-01 --lux 120 --distance-cm 10 --session S1 --seconds 20 --output first-two-uno.csv
```

3. When the logger displays `Capture started`, wait at least one full second with the transmitter off. Then power it on once and leave both boards still until the logger finishes. The transmitter sends exactly 24 frames from a reset and leaves its LED off after the last bit. A clean 20-second CSV has 80,000 sample rows. Keep any `.partial` output and note the error if the run stops.
4. Keep the original CSV and a separate metadata note. Record the designated LED-off calibration interval `0.00–0.75 s`, frame numbers `0–23`, PRBS15 seed `0x5A3D`, and that the transmitter was powered on once with no restart. This reset and advance history is enough to reconstruct the expected payloads independently. Record the ruler distance, fixture and lux method, and firmware settings.

Use `adc` for ADC counts and `time_us` for nominal receiver time in microseconds, starting at the first sample. `sample_index` advances by one per sample and `time_us` advances by 250 µs at the default 4,000 samples/s. The logger stops on a detected gap or reset and preserves a `.partial` file. Raw mode leaves transmitter labels blank.

```powershell
py wavesync_offline.py first-two-uno.csv --adc-column adc --time-column time_us --time-unit us --calibration 0 0.75 > decoded-first-two-uno.csv
```

Install NumPy from `requirements.txt` for the offline decoder. Use the recorded calibration boundaries. The decoder supports 250 and 500 bps; pass `--bit-rate 250` for 250 bps recordings. `time_us` is now the default time column.

### First-capture intake

Install the project dependencies and run the intake tool from the repo folder.

```sh
python -m pip install -r requirements.txt
python wavesync_pilot_intake.py first-two-uno.csv --calibration 0 0.75 > first-two-uno-check.json
```

Use `.venv/bin/python` on macOS if you followed the Mac guide, or `py` on Windows. Use the actual designated LED-off bounds. If the logger requested a duration other than 20 seconds, pass it as `--seconds`.

The intake accepts the original 250 or 500 bps, 10-bit raw signal or LED-off CSV, reads the bit rate from the CSV, and checks the row count, unchanged settings, contiguous sample indices, nominal timestamp cadence, and ADC range. A failed integrity check reports an error and preserves the input. The report records the flicker peak-to-peak range and frequencies (the calibration window for signal runs, the whole file for LED-off runs), the decoder's median LED swing, a check that the LED stayed off through the calibration window, ADC rail counts, and how many samples reach the Phase 1 amplifier-ceiling reference. Sample timestamps come from the counter and nominal sample rate, so these checks do not estimate the actual oscillator error.

After confirming the separate note documents one transmitter reset and frames 0–23 sent in full, use the frame scores. The intake compares recovered payloads with the expected PRBS sequence. It matches by frame number before checking payloads. An independent transmitter timing trace is unavailable for this procedure. The report counts missing or corrupt expected frames in FER, gives BER on matched payloads, and lists unexpected and duplicate frame numbers separately. Goodput includes the entire capture. A CSV can pass integrity checks and still have frame errors. Keep the original CSV and the capture note outside Git.

Phase 2 remains open until real recordings pass intake and control checks. The first physical 500 bps capture with separate truth and the remaining pilot matrix are the outstanding inputs.
