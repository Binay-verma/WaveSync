/* Cycle benchmark of ws_sample() for the instruction-level simulator (wavesync_avr_cycles.py).
 * The simulator writes each ADC sample to `bench_input` before every call of bench_sample(). */
#include <stdint.h>
#include "../ws_stream/ws_stream.h"

static ws_t rx;
volatile uint16_t bench_input;
volatile int16_t bench_output;
volatile uint8_t bench_spb = 8;

__attribute__((noinline)) int16_t bench_sample(uint16_t adc)
{
    return ws_sample(&rx, adc);
}

int main(void)
{
    ws_init(&rx, bench_spb, 3000, 107374182UL);
    for (;;) bench_output = bench_sample(bench_input);
}
