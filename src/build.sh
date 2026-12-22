#!/bin/sh
# Rebuild the G.722.1 decoder used by voicekey.
# decode_main.c: GPL-2.0, from miaolink/CMCC_Voice_Remote_VibeCoding (same as jackielozet/cmcc-voice-remote-bridge)
# libg722_1:      upstream https://github.com/linuxsch/libg722_1 (Polycom G.722.1 reference)
set -e
cd "$(dirname "$0")"
[ -d libg722_1 ] || git clone --depth 1 https://github.com/linuxsch/libg722_1.git
cd libg722_1 && ./configure --disable-shared && make -j"$(nproc)" && cd ..
sed -e 's/#include <g722_1\/g722_1.h>/#include <stdint.h>\n#include <g722_1\/g722_1.h>/' \
    -e 's/unsigned char buf\[512\]/uint8_t buf[512]/' decode_main.c > decode_main.linux.c
gcc -O2 -o ../decode decode_main.linux.c -I libg722_1/src \
    libg722_1/src/.libs/libg722_1.a -lm
echo "built ../decode"
