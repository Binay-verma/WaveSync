# Offline questions before new recordings (2026-12-06)

Two questions, answered offline without new hardware recordings. Phase 4 is not started. Manchester stays simulation-only.

Evidence:
- `wavesync_uno_feasibility.json` (cycles, memory, design history)
- `wavesync_stress.json` / `.csv` / `.md` (stress tests)
- code: `hardware/ws_stream/`, `hardware/ws_stream_host/`, `hardware/ws_stream_bench/`, `wavesync_stream.py`, `wavesync_avr_cycles.py`, `wavesync_stress.py`
- tests: `test_wavesync_stream.py`

## 1. Can the stronger receiver run on the Uno in real time?

**The batch receiver cannot.** It fits 1 + 2×10 harmonics + LED regressor by least squares over 0.25 s windows.
- Memory: one window of 1,000 int16 samples is 2,000 bytes, essentially all of the Uno's 2,048 bytes of SRAM.
- Time: the solve costs on the order of 22² × 1,000 multiply-adds per window. That is about 2 million per second, against the Uno's 16 million cycles per second with no hardware multiply-accumulate and no FPU.

**The streaming version can.** Its design (`hardware/ws_stream/ws_stream.h`):
- **Model:** offset plus N mains harmonics. Sines and cosines come from a phase accumulator and a 256-entry Q14 table; no FPU is needed.
- **Adaptation:** decision-directed LMS (a recursive estimator, so no sample window is stored). The update for each sample is made half a bit later, with the LED state decided from the middle-half average around it.
- **Swing tracking:** a tracker with a fast start, floored at twice the largest LED-off excursion seen in calibration.
- **Acquisition:** streaming, using one 32-bit decision register per sample phase and checking for 3 guard zeros + preamble 0xD5CB (as in Phase 1).

The same C code is compiled for the laptop (to run on recordings) and for the Uno.

**How the cycles were counted:** in an instruction-level simulation of the avr-gcc output (ATmega328P datasheet timings), fed real L3 samples.
- The simulated AVR returned exactly the laptop build's output on 14,000 real samples (0 differences).
- **Not yet measured on a real Uno.**

### Streaming receiver: cycles per sample (budget 4,000 at 4 kS/s; the sampling interrupt adds about 90)

| Harmonics | Coefficient updates | Mean cycles (500 bps) | Max | Fits? | Real pilot recordings, frames (a) / (b) |
| ---: | --- | ---: | ---: | --- | --- |
| 10 | every sample | 6,657 | 7,298 | no (166 %) | 600 / 599 |
| 10 | alternate harmonics | 4,818 | 5,447 | no | 600 / 600 |
| 6 | every sample | 4,189 | 4,829 | no | 600 / 599 |
| 6 | alternate harmonics | 3,260 (250 bps: 3,260) | 3,903 | yes, about 85 % with the interrupt | 600 / 600 |
| 5 | alternate harmonics | 2,848 (250 bps: 2,848) | 3,644 | **yes, about 75 %** | 600 / 600 |
| 4 | alternate harmonics | 2,467 | 3,102 | yes, about 64 % | 600 / 600 |

**Reading the table:**
- "Alternate" means each sample updates every other harmonic, with twice the step size.
- The per-sample cost does not depend on the bit rate, so 250 and 500 bps cost the same. 1,000 bps is the same per sample too.
- The 32-sample queue absorbs occasional slow samples (the max column).

**Memory:**
- The receiver state is 262 bytes (5 harmonics) to 362 bytes (10), plus 56 bytes of stack. Flash is about 3.2 KB, including the 512-byte table.
- The whole Uno prototype sketch (`hardware/ws_stream/ws_stream.ino`, 10 harmonics, Arduino core and Serial) compiles to 5,704 bytes of flash (17 %) and 619 bytes of global RAM (30 %).

**Verdict:** the deployable variant (5 harmonics, alternate updates) runs in real time alongside sampling at 250 and 500 bps, with about 25 % margin, in simulation. It decodes all 600 pilot frames at both levels.

### Tiny learned receivers, same method (one inference per bit, plain C int8, not optimised)

| Model | Cycles per inference | Budget per bit | Fits? | Flash / RAM |
| --- | ---: | ---: | --- | --- |
| MLP, 500 bps (12-16-16-12) | 41,357 | 32,000 | no (129 %) | 2.0 KB / 197 B + 70 B stack |
| MLP, 250 bps (24-16-16-24) | 60,541 | 64,000 | marginal (about 97 % with the interrupt) | 2.2 KB / 221 B |
| CNN, 500 bps, centre output only | 51,955 | 32,000 | no | 1.9 KB / 197 B |
| CNN, 250 bps, centre output only | 116,302 | 64,000 | no | 2.2 KB / 221 B + 126 B stack |

**Memory** fits easily for both models. **Time is the problem:**
- As written, only the MLP at 250 bps comes close to the budget.
- The C uses library 32-bit multiply calls, modulo indexing and an integer square root for the normalisation. Hand-optimised int8 kernels could be several times faster, but that is **not measured**.
- The streaming classical receiver has had only one optimisation (alternate updates). A fair comparison would optimise both equally.

## 2. Where does the stronger receiver break?

**Setup:**
- Semi-synthetic tests: real LED-off backgrounds plus a scaled real LED burst (S2 L2 10 cm). The 1,000 bps burst is synthetic, with ideal edges, so those results are optimistic.
- 121 cases, two levels: (a) supplied timing, (b) the receiver's own acquisition.
- Full tables are in `wavesync_stress.md`.
- Ratio means the LED swing divided by the background's flicker peak-to-peak (the pilot's definition).

| Stress | Idle two-tone (pilot receiver) | Through-burst batch | Streaming (10 harmonics) | Streaming, Uno variant (5, alternate) |
| --- | --- | --- | --- | --- |
| Swing scaled down, L1 / L3 / L3+L4 mix | fails from ratio 0.8 on L3 (e.g. 11/24 at 0.5), and at every ratio on L1 at 250 bps | 22-24/24 down to ratio 0.2 at (a). Level (b) fails on L1 at ratio 0.2: the Phase 1 acquisition rejects swings under 10 counts | 24/24 down to 0.3. Fails at 0.2 on L3 10 cm at 250 bps (15/24) and on the L3+L4 mix (5-7/24) | 24/24 down to 0.3, except 23/24 on the mix at 0.3. Fails at 0.2 on L3 10 cm (5-16/24) and the mix (7/24); 21-24/24 elsewhere at 0.2 |
| Lamp switches on/off mid-burst (dark recording spliced in; no tube start-up transient) | loses about half the frames at level (b) when ratio is 1 | loses 1-2 frames, around the switch | loses 0-2 frames | loses 0-2 frames |
| Shadow dip 30-90 % (0.25 s), hand 60 % (0.05 s) | loses 1-13 frames (mostly where it already fails at ratio 1 without a shadow) | loses 0-1 frame | 24/24 | 24/24 |
| Non-mains PWM square, 137 / 437 / 1,370 / 1,700 Hz | survives 137 Hz up to 1× the swing (its idle tone fit finds the 70-200 Hz fundamental; 4/24 at 2× at 500 bps) and 1,370 / 1,700 Hz. Fails 437 Hz at 500 bps from 1× | **0/24 at 137 Hz from 1× the swing** and at 1,370 Hz at 2×. 437 Hz at 1× fails at 500 bps only | same as batch | same, **plus 1,700 Hz fails from 0.5×**: updating alternate harmonics samples the error at 2 kHz, so 1,700 Hz aliases onto 300 Hz |
| 1,000 bps (synthetic, ideal edges) | fails from ratio 0.7 on L3 | 22-24/24 down to ratio 0.5 on L3; level (b) fails at small absolute swings (quiet background) | 24/24 down to 0.5 on L1/L3. On the quiet background (flicker about 9 counts p-p, so ratio 0.7 is a 6-count swing) 13-16/24 at 0.7, 0 at 0.5 | same on L1/L3; quiet background 8-11/24 at 0.7 |
| Flicker that doubles between calibration and burst (synthetic unit test) | fails | 24/24 | **4/24 (a), 5-7/24 (b)** | **4/24 (a), 5/24 (b)** |

**The real-data margin:**
- On the pilot recordings, the stronger receiver's worst ratio was 0.86 (L3 20 cm, 600/600 frames).
- In the stress tests it holds 24/24 down to about 0.3 (receiver-dependent), so there is a margin of roughly 3× in swing before mains-flicker interference alone breaks it.

**It breaks in five ways:**
1. **Interference not at mains harmonics, at amplitude ≥ about the swing.** This is a model failure: its flicker model is mains harmonics only.
2. **Very small absolute swings:** noise-limited, plus the Phase 1 acquisition's 10-count minimum swing.
3. **Swing/flicker around 0.2** on sharp or mixed flicker.
4. **For the streaming version, interference that grows between calibration and the first LED-on bit.** The decision-directed loop locks onto wrong decisions.
5. **For the Uno variant, a square wave near 1,700 Hz** (an aliasing artefact of its alternate updates).

**Lamp switching and shadows cost at most 1-2 frames.**

## 3. Recommendation

**What the evidence says:**
- On mains flicker, the stronger classical receiver leaves almost no room for a learned receiver to show a gain. It decodes every pilot recording and has about a 3× swing margin in the stress tests.
- Where it fails, a classical fix also exists. For the PWM case, estimate the interferer's frequency in the LED-off window, as the idle two-tone fit already does for 70-200 Hz, and model its harmonics. For the start-up failure, delay decision-directed updates until the first preamble is found.
- A learned receiver only shows a real advantage if it beats those fixed classical versions.
- On the Uno, the classical receiver fits the time budget and the learned models (as written) do not, except the MLP at 250 bps.

**Recommended reframed question:**
> Within the ATmega328P's budget, how far does a model-based streaming interference canceller take no-pause OOK under real indoor lighting? Where its lighting model is wrong (non-mains periodic interference such as PWM-dimmed LED lighting, and lamp changes), does a tiny learned receiver add anything over an equally budgeted classical extension?

- The primary result becomes the streaming canceller and its measured limits.
- The learned-receiver comparison is secondary and may well be null; that would be reported as it is.
- If you want ML to stay central, the alternative is: "Can a tiny learned receiver match the model-based receiver on mains flicker and beat it on non-mains interference within the Uno's budget?" That needs optimised int8 kernels before the 500 bps condition is feasible.

**Smallest set of new hardware recordings** (two-Uno; signal + 25 s LED-off + blocked-light; orientation fixed and recorded):

| | Purpose | Condition | Recordings |
| --- | --- | --- | ---: |
| A | Verify feasibility on the real Uno (no new lighting) | Upload `ws_stream.ino` (5 harmonics, alternate updates) as the receiver. Run the cycle benchmark, then decode live from the transmitter in the E2 setup (L3 10 cm) at 500 and 250 bps. Compare the frames with the transmitter's PRBS | 1 benchmark + 2 live runs |
| B | **The question's new condition:** non-mains periodic interference | One PWM-dimmed LED light source. First a 10 s LED-off check to measure its frequency and size, then 20 cm, 250 and 500 bps, 2 sessions | 1 check + 12 |
| C | Confirm the mains-flicker margin on real data | L3 at a distance that gives ratio about 0.4-0.5 (e.g. 30 cm, from a check first), 250 and 500 bps, 2 sessions | 1 check + 12 |
| D | Lamp change between calibration and burst (the known streaming failure) and mid-burst | L4 switched on at a script prompt, about 1 s into the recording, and once mid-burst; 250 and 500 bps | 4 signal recordings |

- **Total:** about 33 recordings.
- **Essential: B and A.** C and D strengthen the claims.
- **Before B:** I need to know what PWM-dimmed light source you have (for example a dimmable LED lamp, an LED strip with a PWM dimmer, or a third Uno driving an LED with `analogWrite`).
- **Before D:** the pilot script needs a timed "switch the lamp now" prompt (not written yet).

## Limitations

- **Cycle counts** come from simulation, not hardware. The simulator models only the instructions avr-gcc emitted for these programs.
- **Design iterations on evaluation data:** the streaming receiver went through five design iterations, each made after seeing failures on the real pilot recordings (which are also the Phase 3 evaluation data). The stress tests were run once, on the frozen design.
- **Stress tests are semi-synthetic.**
  - They use a single strong source recording, and the switch cases have no tube start-up transient.
  - The PWM interferer is an ideal square wave.
  - The 1,000 bps edges are ideal, and the dark background is from room B.
- **The ML cycle counts** use unoptimised C and placeholder weights.
- **No Manchester results** (simulation-only by decision).
