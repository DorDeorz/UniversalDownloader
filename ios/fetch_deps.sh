#!/usr/bin/env bash
# Get what Xcode needs besides FFmpeg: Python for iOS and the Python packages.
#
#   ios/fetch_deps.sh [iphoneos|iphonesimulator ...]
#
# Writes ios/.build/Python.xcframework and ios/.build/app_packages.<sdk>.
set -euo pipefail

cd "$(dirname "$0")"
SDKS=("${@:-iphoneos}")
PYTHON_RELEASE=3.13-b18
PYTHON_SHA256=d06acf2a9c7964a8689566353a0e707402eff822037de5e29ba0e16040f7047d

mkdir -p .build
if [ ! -d .build/Python.xcframework ]; then
  archive=.build/python.tar.gz
  curl -fsSL --retry 4 -o "$archive" \
    "https://github.com/beeware/Python-Apple-support/releases/download/$PYTHON_RELEASE/Python-${PYTHON_RELEASE%-*}-iOS-support.${PYTHON_RELEASE#*-}.tar.gz"
  echo "$PYTHON_SHA256  $archive" | shasum -a 256 -c -
  tar -xzf "$archive" -C .build Python.xcframework 2>/dev/null || tar -xzf "$archive" -C .build ./Python.xcframework
  # Left out of the app: the parts of Python only its own tests and tools use.
  find .build/Python.xcframework \( -name 'test' -o -name 'idlelib' -o -name 'tkinter' -o -name 'ensurepip' \
    -o -name 'turtledemo' -o -name 'lib2to3' -o -name 'pydoc_data' \) -type d -prune -exec rm -rf {} +
  find .build/Python.xcframework \( -name '_test*.so' -o -name '_xx*.so' -o -name 'xx*.so' -o -name '_ctypes_test*' \) -delete
fi

for SDK in "${SDKS[@]}"; do
  target=.build/app_packages.$SDK
  rm -rf "$target"
  python3 -m pip install --disable-pip-version-check --no-deps --no-compile --target "$target" \
    --only-binary :all: --implementation cp --python-version 3.13 --abi cp313 --abi abi3 --abi none \
    --platform "ios_13_0_arm64_$SDK" --platform any \
    --extra-index-url https://pypi.flet.dev -r requirements.txt
  rm -rf "$target/bin"
done
