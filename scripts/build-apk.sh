#!/usr/bin/env bash
# Build the bbkit Android APK.
#   Local:  needs buildozer + Android SDK/NDK (easiest inside the kivy/buildozer docker image)
#   Docker: BUILDOZER_DOCKER=1 ./scripts/build-apk.sh
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> staging bbkit package into android/"
rm -rf android/bbkit android/bin android/.buildozer
cp -r bbkit android/bbkit
find android/bbkit -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
python3 scripts/make-icon.py

if [ "${BUILDOZER_DOCKER:-0}" = "1" ]; then
  if ! command -v docker >/dev/null 2>&1; then
    echo "docker not found" >&2
    exit 1
  fi
  mkdir -p "$HOME/.buildozer"
  DOCKER="docker run --rm -v $HOME/.buildozer:/home/user/.buildozer -v $PWD/android:/home/user/hostcwd kivy/buildozer:latest"
  echo "==> pass 1: bootstrapping SDK (may stop at build-tools; expected)"
  $DOCKER android debug || true
  echo "==> installing stable build-tools + platform"
  docker run --rm --entrypoint bash -v "$HOME/.buildozer:/home/user/.buildozer" kivy/buildozer:latest -lc '
    SDK=/home/user/.buildozer/android/platform/android-sdk
    M=$SDK/tools/bin/sdkmanager
    yes | $M --sdk_root=$SDK --licenses || true
    yes | $M --sdk_root=$SDK "build-tools;34.0.0" || true
    yes | $M --sdk_root=$SDK "platforms;android-28" || true
  '
  echo "==> pass 2: building APK"
  $DOCKER android debug
else
  if ! python3 -c "import buildozer" >/dev/null 2>&1; then
    echo "buildozer missing: python3 -m pip install buildozer cython==0.29.34" >&2
    echo "or run with BUILDOZER_DOCKER=1" >&2
    exit 1
  fi
  (cd android && python3 -m buildozer android debug)
fi

APK="$(ls -1t android/bin/*.apk 2>/dev/null | head -1 || true)"
if [ -z "$APK" ]; then
  echo "build failed: no APK in android/bin" >&2
  exit 1
fi
mkdir -p apk-out
cp "$APK" apk-out/bbkit-android-arm64-debug.apk
echo "==> done: apk-out/bbkit-android-arm64-debug.apk"
