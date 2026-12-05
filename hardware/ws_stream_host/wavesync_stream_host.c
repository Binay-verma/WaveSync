/* Laptop build of the streaming receiver: same ws_stream.h as the Uno sketch.
 * Usage: wavesync_stream_host IN.i16 OUT.i16 SPB CAL_SAMPLES DPHI
 *   IN.i16  raw ADC samples, little-endian uint16
 *   OUT.i16 flicker-corrected residual per sample, int16 in 1/16 counts
 * Prints one line per decoded frame: first_preamble_sample frame_number payload_hex
 */
#include <stdio.h>
#include <stdlib.h>
#include "../ws_stream/ws_stream.h"

int main(int argc, char **argv)
{
    FILE *in, *out;
    ws_t w;
    uint16_t adc;
    int16_t r;
    if (argc != 6) { fprintf(stderr, "usage: IN OUT SPB CAL DPHI\n"); return 2; }
    in = fopen(argv[1], "rb");
    out = fopen(argv[2], "wb");
    if (!in || !out) { fprintf(stderr, "cannot open files\n"); return 2; }
    ws_init(&w, (uint8_t)atoi(argv[3]), (uint32_t)strtoul(argv[4], 0, 10), (uint32_t)strtoul(argv[5], 0, 10));
    while (fread(&adc, 2, 1, in) == 1) {
        r = ws_sample(&w, adc);
        fwrite(&r, 2, 1, out);
        if (w.frame_ready) {
            int j;
            printf("%lu %u ", (unsigned long)w.frame_start, (unsigned)((w.data[0] << 8) | w.data[1]));
            for (j = 2; j < WS_FRAME_DATA_BITS / 8; j++) printf("%02x", w.data[j]);
            printf("\n");
        }
    }
    fclose(in);
    fclose(out);
    return 0;
}
