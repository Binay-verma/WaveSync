/* Cycle benchmark of one int8 inference of the Phase 4 tiny models (shapes from wavesync_ml.py),
 * for the instruction-level simulator. Weights are placeholders (cost does not depend on
 * their values). One call = normalise the window with the running mean/std of the previous
 * 80 samples, quantise to int8, run the model, return the centre decision.
 *   MODEL 1: MLP  L -> 16 -> 16 -> L (only the centre output is computed in the last layer)
 *   MODEL 2: CNN  1 -> 8 (k) -> 8 (k) -> 1 (1x1), only what the centre output needs
 * L = 12, k = 5 at 500 bps; L = 24, k = 9 at 250 bps.
 */
#include <stdint.h>
#include <avr/pgmspace.h>

#ifndef L
#define L 12
#endif
#ifndef K
#define K 5
#endif
#define H 16
#define C 8
#define BG 80

static const int8_t w1[H][L] PROGMEM = {{1}};
static const int8_t w2[H][H] PROGMEM = {{1}};
static const int8_t w3[H] PROGMEM = {1};
static const int8_t c1[C][K] PROGMEM = {{1}};
static const int8_t c2[C][C][K] PROGMEM = {{{1}}};
static const int8_t c3[C] PROGMEM = {1};
static const int32_t b1[H] PROGMEM = {0};

volatile uint16_t bench_input;
volatile int16_t bench_output;
volatile uint8_t bench_spb = 8;
static int16_t ring[BG + L];
static uint8_t pos;
static int32_t sum, sumsq;

static uint16_t isqrt32(uint32_t v)
{
    uint32_t r = 0, bit = 1UL << 30;
    while (bit > v) bit >>= 2;
    while (bit) {
        if (v >= r + bit) { v -= r + bit; r = (r >> 1) + bit; } else r >>= 1;
        bit >>= 2;
    }
    return (uint16_t)r;
}

static inline int8_t relu8(int32_t a) { a >>= 7; return a < 0 ? 0 : (a > 127 ? 127 : (int8_t)a); }

__attribute__((noinline)) int16_t bench_sample(uint16_t adc)
{
    int8_t x[L];
    uint8_t i, j;
    /* Running background statistics over the BG samples before the window (O(1) per sample). */
    int16_t old = ring[pos], leaving = ring[(uint8_t)((pos + BG) % (BG + L))];
    ring[pos] = (int16_t)adc;
    pos = (uint8_t)((pos + 1) % (BG + L));
    sum += leaving - old;
    sumsq += (int32_t)leaving * leaving - (int32_t)old * old;
    {
        int16_t mean = (int16_t)(sum / BG);
        uint16_t sd = isqrt32((uint32_t)(sumsq / BG - (int32_t)mean * mean)) + 1;
        int16_t scale = (int16_t)(2048 / sd);   /* int8 step = std / 16 */
        for (i = 0; i < L; i++) {
            int32_t v = ((int32_t)(ring[(uint8_t)((pos + BG + i) % (BG + L))] - mean) * scale) >> 7;
            x[i] = v > 127 ? 127 : (v < -127 ? -127 : (int8_t)v);
        }
    }
#if MODEL == 1
    {
        int8_t h1[H], h2[H];
        int32_t out = 0;
        for (j = 0; j < H; j++) {
            int32_t a = (int32_t)pgm_read_dword(&b1[j]);
            for (i = 0; i < L; i++) a += (int16_t)x[i] * (int8_t)pgm_read_byte(&w1[j][i]);
            h1[j] = relu8(a);
        }
        for (j = 0; j < H; j++) {
            int32_t a = 0;
            for (i = 0; i < H; i++) a += (int16_t)h1[i] * (int8_t)pgm_read_byte(&w2[j][i]);
            h2[j] = relu8(a);
        }
        for (i = 0; i < H; i++) out += (int16_t)h2[i] * (int8_t)pgm_read_byte(&w3[i]);
        return out > 0;
    }
#else
    {
        int8_t a1[C][K];
        int32_t out = 0;
        uint8_t ch, cin, t, kk;
        const uint8_t centre = L / 2, half = K / 2;
        for (ch = 0; ch < C; ch++)
            for (t = 0; t < K; t++) {          /* conv1 outputs at centre-half .. centre+half */
                int32_t a = 0;
                for (kk = 0; kk < K; kk++) {
                    int8_t p = (int8_t)(centre - half + t) + (int8_t)kk - (int8_t)half;
                    if (p >= 0 && p < L) a += (int16_t)x[(uint8_t)p] * (int8_t)pgm_read_byte(&c1[ch][kk]);
                }
                a1[ch][t] = relu8(a << 7);
            }
        for (ch = 0; ch < C; ch++) {           /* conv2 at the centre only */
            int32_t a = 0;
            for (cin = 0; cin < C; cin++)
                for (kk = 0; kk < K; kk++) a += (int16_t)a1[cin][kk] * (int8_t)pgm_read_byte(&c2[ch][cin][kk]);
            out += (int16_t)relu8(a) * (int8_t)pgm_read_byte(&c3[ch]);
        }
        return out > 0;
    }
#endif
}

int main(void)
{
    for (;;) bench_output = bench_sample(bench_input);
}
