/* Streaming version of the through-burst harmonic receiver (Phase 3 stronger receiver),
 * written for the ATmega328P: integer only, no sample windows stored.
 *
 * Per sample:
 *   - flicker model: offset + NH mains harmonics (nominal 100 Hz fundamental) with sine and
 *     cosine from a 256-entry Q14 table, coefficients adapted by decision-directed LMS
 *     (block-free: each sample updates the model once);
 *   - LED regressor: the update for sample n is made half a bit later, with the LED state
 *     decided from the middle-half average around it (above half the tracked swing);
 *     during the LED-off calibration window the LED is known to be off; the swing tracker
 *     starts at (and never drops below) twice the largest settled LED-off average;
 *   - bit decisions: middle-half sum over a sliding bit for each of the spb sample phases,
 *     shifted into one 32-bit register per phase;
 *   - acquisition: a phase whose last 19 decisions equal 3 guard zeros + preamble 0xD5CB
 *     (Phase 1 also checks 3 guard bits; 8 failed on L3's edge spikes before frame 0)
 *     starts a frame; the centre of the run of matching phases is used; the next 144
 *     decisions at that phase are the frame number and payload.
 *
 * The same file is compiled for the laptop (wavesync_stream_host.c) and the Uno
 * (ws_stream.ino), so offline results and Uno measurements describe the same code.
 * Explicit int32_t casts keep the arithmetic identical on AVR (16-bit int) and the laptop.
 */
#ifndef WS_STREAM_H
#define WS_STREAM_H

#include <stdint.h>

#ifdef __AVR__
#include <avr/pgmspace.h>
#define WS_TABLE(i) ((int16_t)pgm_read_word(&ws_sine[(uint8_t)(i)]))
#define WS_CONST PROGMEM
#else
#define WS_TABLE(i) (ws_sine[(uint8_t)(i)])
#define WS_CONST
#endif

#ifndef WS_NH
#define WS_NH 10            /* mains harmonics modelled (100, 200, ... 1000 Hz) */
#endif
#ifndef WS_SPLIT
#define WS_SPLIT 1          /* 2: each sample updates alternate harmonics, with twice the step */
#endif
#define WS_MU_SHIFT (6 - WS_SPLIT) /* harmonic LMS step 2^-7 per update (2^-6 when split) */
#define WS_O_SHIFT 9        /* offset LMS step 2^-7 */
#define WS_S_SHIFT 10       /* swing tracker step 2^-6 */
#define WS_S_FAST_SHIFT 13  /* fast start: step 2^-3 for the first WS_S_FAST LED-on samples */
#define WS_S_FAST 64
#define WS_COEF_LIMIT 4095L /* coefficient limit in x16 counts (256 ADC counts) */
#define WS_MAXSPB 16
#define WS_PATTERN 0x0D5CBUL /* last 3 guard zeros then preamble 0xD5CB (as Phase 1) */
#define WS_PATTERN_MASK 0x7FFFFUL
#define WS_FRAME_DATA_BITS 144

extern const int16_t ws_sine[256] WS_CONST;

typedef struct {
    uint32_t ph[WS_NH], dph[WS_NH];
    int32_t a[WS_NH], b[WS_NH];
    int32_t o, s, s_floor;
    int32_t abs_max;
    uint8_t on_count;
    uint32_t ddel[WS_NH];
    uint32_t n, cal_end;
    uint8_t spb, q, phase;
    int16_t ring[WS_MAXSPB];
    uint8_t pos;
    int32_t mh;
    uint32_t reg[WS_MAXSPB];
    uint8_t decoding, sync_phase, nbits, run_phase;
    uint16_t run;
    uint32_t run_start;
    uint8_t data[WS_FRAME_DATA_BITS / 8];
    uint32_t frame_start;   /* sample index of the first preamble sample */
    uint8_t frame_ready;
} ws_t;

static inline int32_t ws_clamp(int32_t v)
{
    const int32_t lim = WS_COEF_LIMIT << 16;
    return v > lim ? lim : (v < -lim ? -lim : v);
}

static inline int16_t ws_ring(const ws_t *w, uint8_t back)
{
    int8_t i = (int8_t)w->pos - 1 - (int8_t)back;
    if (i < 0) i += w->spb;
    return w->ring[(uint8_t)i];
}

static void ws_init(ws_t *w, uint8_t spb, uint32_t cal_samples, uint32_t dphi)
{
    uint8_t k;
    uint8_t *p = (uint8_t *)w;
    uint16_t i;
    for (i = 0; i < sizeof(ws_t); i++) p[i] = 0;
    w->spb = spb;
    w->q = spb / 4;
    for (k = 0; k < WS_NH; k++) {
        w->dph[k] = dphi * (uint32_t)(k + 1);
        w->ddel[k] = w->dph[k] * (uint32_t)(2 * w->q);
    }
    w->cal_end = cal_samples;
}

/* One ADC sample (0..1023). Returns the flicker-corrected residual in 1/16 counts. */
static int16_t ws_sample(ws_t *w, uint16_t adc)
{
    int32_t p = 0;
    uint8_t k, d, bit, delay = (uint8_t)(2 * w->q);
    int16_t x = (int16_t)(adc << 4), r, e, rm;
    uint32_t m;

    /* Prediction for this sample with the current model. */
    for (k = 0; k < WS_NH; k++) {
        uint8_t i;
        w->ph[k] += w->dph[k];
        i = (uint8_t)(w->ph[k] >> 24);
        p += (int32_t)(int16_t)(w->a[k] >> 16) * WS_TABLE(i)
           + (int32_t)(int16_t)(w->b[k] >> 16) * WS_TABLE((uint8_t)(i + 64));
    }
    r = (int16_t)(x - (int16_t)(w->o >> 16) - (int16_t)(p >> 14));

    /* Sliding middle-half bit sum: samples n-3q+1 .. n-q, centred on sample n-2q. */
    w->ring[w->pos] = r;
    w->pos = (uint8_t)(w->pos + 1 == w->spb ? 0 : w->pos + 1);
    w->mh += (int32_t)ws_ring(w, w->q) - ws_ring(w, (uint8_t)(3 * w->q));
    bit = w->mh > (int32_t)(w->s >> 17) * delay;

    /* Delayed decision-directed LMS update for sample m = n - 2q. Its LED decision is the
     * middle-half average around it (robust to single-sample flicker spikes); its sines
     * and cosines are recomputed from the phase, so no history of regressors is kept. */
    if (w->n >= delay) {
        m = w->n - delay;
        rm = ws_ring(w, delay);
        d = (m >= w->cal_end) && bit;
        e = (int16_t)(rm - (d ? (int16_t)(w->s >> 16) : 0));
#if WS_SPLIT == 2
        for (k = (uint8_t)(w->n & 1); k < WS_NH; k += 2) {
#else
        for (k = 0; k < WS_NH; k++) {
#endif
            uint8_t i = (uint8_t)((w->ph[k] - w->ddel[k]) >> 24);
            w->a[k] = ws_clamp(w->a[k] + (((int32_t)e * WS_TABLE(i)) >> WS_MU_SHIFT));
            w->b[k] = ws_clamp(w->b[k] + (((int32_t)e * WS_TABLE((uint8_t)(i + 64))) >> WS_MU_SHIFT));
        }
        w->o += (int32_t)e << WS_O_SHIFT;
        if (m < w->cal_end) {
            if (m >= w->cal_end / 2) {      /* settled half of the LED-off window */
                int32_t a = w->mh < 0 ? -w->mh : w->mh;
                if (a > w->abs_max) w->abs_max = a;
            }
        } else if (m == w->cal_end) {
            /* Swing floor: twice the largest settled LED-off middle-half average, so the
             * decision threshold (half the swing) starts above every LED-off excursion. */
            int32_t floor = w->abs_max / w->q;
            if (floor < 64) floor = 64;      /* at least 4 ADC counts */
            w->s_floor = floor << 16;
            w->s = w->s_floor;
        }
        if (d) {
            /* Fast start, so the first frame's preamble is not decided against a swing
             * still near the floor (seen on the pilot's L3 10 cm recordings). */
            if (w->on_count < WS_S_FAST) {
                w->on_count++;
                w->s += (int32_t)(rm - (int16_t)(w->s >> 16)) << WS_S_FAST_SHIFT;
            } else {
                w->s += (int32_t)(rm - (int16_t)(w->s >> 16)) << WS_S_SHIFT;
            }
            if (w->s < w->s_floor) w->s = w->s_floor;
        }
    }

    /* One decision register per sample phase. */
    w->reg[w->phase] = (w->reg[w->phase] << 1) | bit;

    w->frame_ready = 0;
    if (!w->decoding) {
        if (w->n >= w->cal_end + 2 * w->q && (w->reg[w->phase] & WS_PATTERN_MASK) == WS_PATTERN) {
            if (!w->run) { w->run_start = w->n; w->run_phase = w->phase; }
            w->run++;
        } else if (w->run) {
            uint8_t centre = (uint8_t)((w->run - 1) / 2);
            w->sync_phase = (uint8_t)((w->run_phase + centre) % w->spb);
            w->frame_start = w->run_start + centre - 16UL * w->spb + 1;
            w->decoding = 1;
            w->nbits = 0;
            w->run = 0;
        }
    } else if (w->phase == w->sync_phase) {
        uint8_t j = w->nbits;
        if (bit) w->data[j >> 3] |= (uint8_t)(0x80 >> (j & 7));
        else w->data[j >> 3] &= (uint8_t)~(0x80 >> (j & 7));
        if (++w->nbits == WS_FRAME_DATA_BITS) {
            w->decoding = 0;
            w->frame_ready = 1;
        }
    }
    w->phase = (uint8_t)(w->phase + 1 == w->spb ? 0 : w->phase + 1);
    w->n++;
    return r;
}

#endif
