/* Live (pipe) build of the streaming receiver for the website's real-time comparison.
 * Same ws_stream.h as the Uno sketch and the offline host (hardware/ws_stream_host); only the
 * input and output differ: samples arrive on stdin in blocks while the Uno is recording.
 *
 * Usage: ws_live_host SPB CAL_SAMPLES DPHI      (compiled with -DWS_NH=10 or -DWS_NH=0)
 * stdin, repeated:  uint16 n (1..4096), then n uint16 ADC samples (little-endian)
 * stdout, per block: n int16 residuals (1/16 ADC counts), int32 swing tracker s (x16 counts << 16),
 *                    uint16 F, then F frames of: uint32 first preamble sample, 18 bytes
 *                    (16-bit frame number then 128 payload bits, MSB first)
 */
#include <stdio.h>
#include <stdlib.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#include "../../hardware/ws_stream/ws_stream.h"

#define MAXN 4096

int main(int argc, char **argv)
{
    static ws_t w;
    static uint16_t in[MAXN];
    static int16_t res[MAXN];
    static uint8_t frames[MAXN / 64 + 8][4 + WS_FRAME_DATA_BITS / 8];
    uint16_t n, f, i;
    if (argc != 4) { fprintf(stderr, "usage: SPB CAL DPHI\n"); return 2; }
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    ws_init(&w, (uint8_t)atoi(argv[1]), (uint32_t)strtoul(argv[2], 0, 10), (uint32_t)strtoul(argv[3], 0, 10));
    while (fread(&n, 2, 1, stdin) == 1) {
        if (n == 0 || n > MAXN || fread(in, 2, n, stdin) != n) return 3;
        f = 0;
        for (i = 0; i < n; i++) {
            res[i] = ws_sample(&w, in[i] > 1023 ? 1023 : in[i]);
            if (w.frame_ready && f < sizeof(frames) / sizeof(frames[0])) {
                uint32_t s = w.frame_start;
                frames[f][0] = (uint8_t)s; frames[f][1] = (uint8_t)(s >> 8);
                frames[f][2] = (uint8_t)(s >> 16); frames[f][3] = (uint8_t)(s >> 24);
                for (int j = 0; j < WS_FRAME_DATA_BITS / 8; j++) frames[f][4 + j] = w.data[j];
                f++;
            }
        }
        fwrite(res, 2, n, stdout);
        fwrite(&w.s, 4, 1, stdout);
        fwrite(&f, 2, 1, stdout);
        fwrite(frames, sizeof(frames[0]), f, stdout);
        fflush(stdout);
    }
    return 0;
}
