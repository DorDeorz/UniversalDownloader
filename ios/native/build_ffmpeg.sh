#!/usr/bin/env bash
# Build FFmpeg and ffprobe as libraries an iPhone app can call.
#
#   ios/native/build_ffmpeg.sh <out-dir> [iphoneos|iphonesimulator ...]
#
# Writes <out-dir>/<sdk>/ffmpeg.dylib and ffprobe.dylib (arm64). iOS starts no
# other programs, so both programs become libraries whose main() is called
# orbida_main; see ios/Orbida/OrbidaCore.c for how they are run.
#
# LGPL build: no x264 (the iPhone's own H.264 encoder is used instead), LAME
# for MP3, Apple's SecureTransport for HTTPS with certificate checks on.
# Needs macOS with Xcode.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
OUT=$(mkdir -p "${1:?usage: build_ffmpeg.sh <out-dir> [sdk ...]}" && cd "$1" && pwd)
shift
SDKS=("${@:-iphoneos}")

# The versions and hashes of android/native/build_tools.sh.
pinned() { sed -n "s/^$1=//p" "$HERE/../../android/native/build_tools.sh"; }
FFMPEG_VERSION=$(pinned FFMPEG_VERSION)
LAME_VERSION=$(pinned LAME_VERSION)
MIN_IOS=16.0
JOBS=$(sysctl -n hw.ncpu)
WORK=${WORK_DIR:-$(mktemp -d)}
mkdir -p "$WORK/src"

quiet() {
  local log; log=$(mktemp)
  "$@" >"$log" 2>&1 || { tail -n 100 "$log"; echo "Failed: $*" >&2; exit 1; }
}

fetch() {  # fetch <url> <file> <sha256>
  [ -f "$WORK/src/$2" ] || curl -fsSL --retry 4 -o "$WORK/src/$2" "$1"
  echo "$3  $WORK/src/$2" | shasum -a 256 -c -
}

fetch "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz" ffmpeg.tar.xz "$(pinned FFMPEG_SHA256)"
fetch "https://deb.debian.org/debian/pool/main/l/lame/lame_$LAME_VERSION.orig.tar.gz" lame.tar.gz "$(pinned LAME_SHA256)"

for SDK in "${SDKS[@]}"; do
  case "$SDK" in
    iphoneos)        TARGET=arm64-apple-ios$MIN_IOS ;;
    iphonesimulator) TARGET=arm64-apple-ios$MIN_IOS-simulator ;;
    *) echo "Unsupported SDK $SDK" >&2; exit 1 ;;
  esac
  CC="$(xcrun --sdk "$SDK" --find clang)"
  FLAGS="-target $TARGET -isysroot $(xcrun --sdk "$SDK" --show-sdk-path)"
  B="$WORK/$SDK"
  PREFIX="$B/prefix"
  rm -rf "$B"; mkdir -p "$PREFIX" "$OUT/$SDK"

  echo "::group::LAME $LAME_VERSION ($SDK)"
  tar -xzf "$WORK/src/lame.tar.gz" -C "$B"
  cd "$B/lame-$LAME_VERSION"
  # A symbol that no longer exists in the sources breaks the link on Apple systems.
  sed -i '' '/lame_init_old/d' include/libmp3lame.sym
  quiet env CC="$CC $FLAGS" CFLAGS="-O2" ./configure --host=aarch64-apple-darwin --prefix="$PREFIX" \
    --enable-static --disable-shared --disable-frontend --disable-decoder --disable-gtktest
  quiet make -j"$JOBS"
  quiet make install
  echo "::endgroup::"

  echo "::group::FFmpeg $FFMPEG_VERSION ($SDK)"
  tar -xJf "$WORK/src/ffmpeg.tar.xz" -C "$B"
  cd "$B/ffmpeg-$FFMPEG_VERSION"
  for file in fftools/*.c libavutil/log.c; do
    printf '#include "%s"\n' "$HERE/orbida_io.h" | cat - "$file" > "$file.new" && mv "$file.new" "$file"
  done
  sed -i '' -E 's/(^|[^_a-z])exit\(/\1orbida_exit(/; s/^int main\(/int orbida_main(/' fftools/ffmpeg.c fftools/ffprobe.c
  grep -q '^int orbida_main(' fftools/ffmpeg.c && grep -q '^int orbida_main(' fftools/ffprobe.c
  cat >> libavutil/log.c <<'C'

#include <pthread.h>
FILE *orbida_out, *orbida_err;
int orbida_code;
void orbida_exit(int code) { orbida_code = code; pthread_exit(NULL); }
C
  cat >> fftools/ffmpeg.c <<'C'

void orbida_stop(void);
void orbida_stop(void) { received_sigterm = SIGTERM; received_nb_signals = 3; }
C
  # Videos are H.264 unless told otherwise, as in builds with x264. Apple's
  # encoder takes no quality on iOS, so without a bitrate it gets one for the
  # picture's size: 0.1 bit per pixel, which is 6 Mbit/s at 1080p30.
  sed -i '' 's/CONFIG_LIBX264_ENCODER ?/CONFIG_H264_VIDEOTOOLBOX_ENCODER ?/' libavformat/movenc.c
  grep -q CONFIG_H264_VIDEOTOOLBOX_ENCODER libavformat/movenc.c
  perl -0pi -e '
    s/(static av_cold int vtenc_init\(AVCodecContext \*avctx\)\n\{\n(?:    [^\n]*;\n)+)/$1
    if (!avctx->bit_rate) {
        double rate = avctx->framerate.num && avctx->framerate.den ? av_q2d(avctx->framerate) : 30;
        rate = FFMIN(FFMAX(rate, 24), 60);
        avctx->bit_rate = av_clip64(avctx->width * (int64_t)avctx->height * rate * 0.1, 1000000, 40000000);
    }
/ or die; s/("allow_sw"[^\n]*\n\s*\{ \.i64 = )0/${1}1/ or die' libavcodec/videotoolboxenc.c
  # Check HTTPS certificates unless told otherwise (FFmpeg's own default is not to).
  sed -i '' -E '/"tls_verify"/s/\.i64 = 0/.i64 = 1/' libavformat/tls.h
  grep '"tls_verify"' libavformat/tls.h | grep -q 'i64 = 1'
  quiet ./configure --prefix="$PREFIX" --target-os=darwin --arch=arm64 --enable-cross-compile \
    --cc="$CC" --extra-cflags="$FLAGS -I$PREFIX/include" --extra-ldflags="$FLAGS -L$PREFIX/lib" \
    --pkg-config=false --enable-pic --enable-static --disable-shared --disable-doc --disable-ffplay \
    --disable-debug --disable-autodetect --disable-indevs --disable-outdevs --enable-indev=lavfi \
    --enable-zlib --enable-libmp3lame --enable-videotoolbox --enable-audiotoolbox --enable-securetransport
  for tool in ffmpeg ffprobe; do
    quiet make -j"$JOBS" "${tool}_g" LDEXEFLAGS="-dynamiclib -Wl,-install_name,@rpath/$tool.framework/$tool"
    xcrun --sdk "$SDK" strip -x -o "$OUT/$SDK/$tool.dylib" "${tool}_g"
  done
  echo "::endgroup::"
  nm -gU "$OUT/$SDK/ffmpeg.dylib" | grep orbida_
  ls -l "$OUT/$SDK"
done
