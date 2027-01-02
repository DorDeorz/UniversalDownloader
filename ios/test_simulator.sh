#!/usr/bin/env bash
# Run the built app in an iPhone simulator: the checks of ios/app/selftest.py, then screenshots.
#
#   ios/test_simulator.sh <Orbida.app> <out-dir>
#
# YouTube is only reported: it often refuses data centres.
set -euo pipefail

APP=$1
OUT=$(mkdir -p "$2" && cd "$2" && pwd)
HERE=$(cd "$(dirname "$0")" && pwd)
ID=io.github.dordeorz.orbida

served=$(mktemp -d)
python3 -m venv "$served/.venv"
"$served/.venv/bin/pip" install -q imageio-ffmpeg
ffmpeg=$("$served/.venv/bin/python" -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())")
"$ffmpeg" -v error -f lavfi -i testsrc2=size=640x360:rate=30:duration=6 -f lavfi -i sine=duration=6 \
  -c:v libx264 -pix_fmt yuv420p -c:a aac "$served/clip.mp4"
"$ffmpeg" -v error -i "$served/clip.mp4" -c:v libvpx-vp9 -b:v 500k -c:a libopus "$served/clip.webm"
python3 "$HERE/../android/range_server.py" "$served" 8000 >"$OUT/server.log" 2>&1 &
trap 'kill %1 2>/dev/null || true' EXIT

device=$(xcrun simctl list devices available -j | python3 -c "
import json, sys
phones = [d for runtime, ds in sorted(json.load(sys.stdin)['devices'].items()) if 'iOS' in runtime
          for d in ds if d['name'].startswith('iPhone') and 'SE' not in d['name']]
print(phones[-1]['udid'], phones[-1]['name'], file=sys.stderr); print(phones[-1]['udid'])")
xcrun simctl boot "$device" || true
xcrun simctl bootstatus "$device" -b >/dev/null
xcrun simctl install "$device" "$APP"

SIMCTL_CHILD_ORBIDA_SELFTEST=http://127.0.0.1:8000 \
  xcrun simctl launch --stdout="$OUT/app.log" --stderr="$OUT/app-errors.log" "$device" "$ID" -AppleLanguages '(tr)'
data=$(xcrun simctl get_app_container "$device" "$ID" data)
report="$data/Documents/selftest.json"
for _ in $(seq 180); do
  if [ -f "$report" ] && grep -q '"done": *true' "$report"; then break; fi
  sleep 2
done
xcrun simctl io "$device" screenshot "$OUT/home.png" || true
cp "$report" "$OUT/" 2>/dev/null || true
cp "$HOME"/Library/Logs/DiagnosticReports/Orbida* "$OUT/" 2>/dev/null || true
tail -c 6000 "$OUT/app.log" "$OUT/app-errors.log" || true

shot() {  # shot <name> <language> <light|dark> [VAR=value ...]
  local name=$1 language=$2 look=$3; shift 3
  xcrun simctl terminate "$device" "$ID" 2>/dev/null || true
  xcrun simctl ui "$device" appearance "$look"
  env "$@" xcrun simctl launch "$device" "$ID" -AppleLanguages "($language)" >/dev/null
  sleep 8
  xcrun simctl io "$device" screenshot "$OUT/$name.png"
}
shot home-dark tr dark SIMCTL_CHILD_ORBIDA_DAYS_LEFT=4.5
shot home-light en light SIMCTL_CHILD_ORBIDA_DAYS_LEFT=1.5
shot renewal tr dark SIMCTL_CHILD_ORBIDA_DAYS_LEFT=4.5 SIMCTL_CHILD_ORBIDA_SCREEN=renewal
shot settings tr light SIMCTL_CHILD_ORBIDA_SCREEN=settings
shot trim tr dark SIMCTL_CHILD_ORBIDA_SCREEN=trim

python3 - "$OUT/selftest.json" <<'P'
import json, sys
checks = json.load(open(sys.argv[1]))["checks"]
for name, check in checks.items():
    print("ok  " if check["ok"] else "FAIL", name, check["seconds"], check.get("result") or check["error"])
wanted = {"ffmpeg", "stop", "javascript", "video", "m4a", "mp3", "convert", "trim", "subtitles", "https"}
sys.exit(any(not checks.get(name, {}).get("ok") for name in wanted))
P
