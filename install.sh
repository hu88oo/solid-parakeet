#!/usr/bin/env bash
# Install voicekey to $HOME/opt/voicekey and enable the systemd user service.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${VOICEKEY_HOME:-$HOME/opt/voicekey}"
SHERPA="${SHERPA_HOME:-$HOME/opt/sherpa-onnx}"
SV_DATA="${SV_DATA_DIR:-/mnt/e/opt/sherpa-onnx/sense-voice}"

echo "== install to $DEST"
mkdir -p "$DEST/src" "$SHERPA/bin" "$SHERPA/lib" "$SHERPA/src" "$SV_DATA"
install -m 755 "$SRC/voicekey.py" "$DEST/"
install -m 644 "$SRC/commands.py" "$SRC/keyinject.py" "$DEST/"

mkdir -p "$HOME/.local/share/voicekey" "$HOME/.config/voicekey"
install -m 644 "$SRC/kwin_active.js" "$HOME/.local/share/voicekey/"
[ -f "$HOME/.config/voicekey/config.json" ] || \
  sed "s|/home/CHANGE_ME|$HOME|g" "$SRC/config.example.json" > "$HOME/.config/voicekey/config.json"
[ -f "$HOME/.config/voicekey/keymap.json" ] || true   # created by daemon on first run

echo "== build G.722.1 decoder"
if [ ! -x "$DEST/decode" ]; then
  install -m 644 "$SRC/src/decode_main.c" "$DEST/src/"
  install -m 755 "$SRC/src/build.sh" "$DEST/src/"
  ( cd "$DEST/src" && ./build.sh )
fi

echo "== build sherpa-onnx worker"
DIST="$(ls -d "$SHERPA"/sherpa-onnx-v*-linux-x64-shared 2>/dev/null | head -1 || true)"
if [ -z "$DIST" ]; then
  echo "!! sherpa-onnx dist not found under $SHERPA (expected sherpa-onnx-v*-linux-x64-shared)"
  echo "   download sherpa-onnx-vX.Y.Z-linux-x64-shared.tar.bz2 from"
  echo "   https://github.com/k2-fsa/sherpa-onnx/releases and unpack it into $SHERPA"
else
  cp -f "$DIST"/lib/libsherpa-onnx-c-api.so "$DIST"/lib/libonnxruntime.so "$SHERPA/lib/"
  cp -rf "$DIST"/include "$SHERPA/"
  install -m 644 "$SRC/src/sv_worker.c" "$SHERPA/src/"
  gcc -O2 -o "$SHERPA/bin/sv_worker" "$SHERPA/src/sv_worker.c" \
      -I "$SHERPA/include" -L "$SHERPA/lib" -lsherpa-onnx-c-api \
      -Wl,-rpath,'$ORIGIN/../lib'
fi

echo "== fetch SenseVoice int8 model (hf-mirror)"
BASE=https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main
[ -s "$SV_DATA/model.int8.onnx" ] || curl -L --retry 5 -C - -o "$SV_DATA/model.int8.onnx" "$BASE/model.int8.onnx"
[ -s "$SV_DATA/tokens.txt" ]      || curl -L --retry 5 -C - -o "$SV_DATA/tokens.txt" "$BASE/tokens.txt"

echo "== systemd user service"
mkdir -p "$HOME/.config/systemd/user"
[ -f "$HOME/.config/systemd/user/voicekey.service" ] || \
  sed "s|@HOME@|$HOME|g" "$SRC/systemd/voicekey.service.in" > "$HOME/.config/systemd/user/voicekey.service"
systemctl --user daemon-reload
systemctl --user enable --now voicekey.service

cat <<MSG

Done. One-time system config (sudo, if not already done):

  echo 'KERNEL=="uinput", MODE="0666"' | sudo tee /etc/udev/rules.d/99-uinput.rules
  sudo modprobe uinput
  sudo udevadm control --reload-rules && sudo udevadm trigger /dev/uinput
  sudo sed -i 's/^#\\?ExportClaimedServices.*/ExportClaimedServices = read-write/' /etc/bluetooth/main.conf
  sudo systemctl restart bluetooth

If your SenseVoice files are not in $SV_DATA, edit ~/.config/voicekey/config.json.
Status: systemctl --user status voicekey
MSG
