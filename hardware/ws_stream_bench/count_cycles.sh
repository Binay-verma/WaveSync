#!/bin/sh
# Reproduce the offline Uno cycle counts (wavesync_uno_feasibility.md).
# Usage: sh hardware/ws_stream_bench/count_cycles.sh BUILD_DIR SAMPLES_500.u16 SAMPLES_250.u16
# SAMPLES_*.u16: little-endian uint16 ADC samples, e.g. the first 12,000 samples of the
# E1 L3 10 cm 500 bps and 250 bps signal recordings.
set -e
B="$1"; S500="$2"; S250="$3"
T=/c/Users/Binay/AppData/Local/Arduino15/packages/arduino/tools/avr-gcc/7.3.0-atmel3.6.1-arduino7/bin
H=hardware/ws_stream_bench
mkdir -p "$B"
build() {  # name, source, extra flags
  "$T/avr-gcc" -mmcu=atmega328p -Os -std=gnu99 -DF_CPU=16000000UL $3 -o "$B/$1.elf" $2 2>/dev/null
  "$T/avr-objdump" -d "$B/$1.elf" > "$B/$1.s"
  "$T/avr-objcopy" -O binary -j .text -j .data "$B/$1.elf" "$B/$1.bin"
  "$T/avr-nm" "$B/$1.elf" > "$B/$1.nm"
  "$T/avr-size" "$B/$1.elf" | tail -1
}
count() {  # name, samples, spb
  python wavesync_avr_cycles.py --dis "$B/$1.s" --bin "$B/$1.bin" --symbols "$B/$1.nm" --adc "$2" --spb "$3" \
    --out "$B/cycles_$1_$3.json"
}
for v in "10 1" "10 2" "6 1" "6 2" "5 2" "4 2"; do
  set -- $v
  build "nh$1_s$2" "$H/ws_stream_bench.c hardware/ws_stream/ws_sine.c" "-DWS_NH=$1 -DWS_SPLIT=$2"
  count "nh$1_s$2" "$S500" 8
done
count nh5_s2 "$S250" 16
count nh6_s2 "$S250" 16
for v in "1 12 5" "1 24 9" "2 12 5" "2 24 9"; do
  set -- $v
  build "ml$1_$2" "$H/ml_bench.c" "-DMODEL=$1 -DL=$2 -DK=$3"
  head -c 4000 "$S500" > "$B/ml_input.u16"
  count "ml$1_$2" "$B/ml_input.u16" 8
done
