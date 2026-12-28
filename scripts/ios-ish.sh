#!/usr/bin/env bash
# Set up bbkit inside iSH (iOS, Alpine-like userland). No Mac required.
set -euo pipefail
if ! command -v apk >/dev/null 2>&1; then
  echo "error: run this script inside iSH on iOS (apk not found)" >&2
  exit 1
fi
apk update
apk add python3 curl ca-certificates git

REPO="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="${HOME:-/root}"
mkdir -p "$HOME_DIR/.bbkit/bin"
cat > "$HOME_DIR/.bbkit/bin/bb" <<EOF
#!/usr/bin/env sh
export PYTHONPATH="$REPO\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m bbkit "\$@"
EOF
chmod +x "$HOME_DIR/.bbkit/bin/bb"
if [ -f "$HOME_DIR/.profile" ] && ! grep -Fq '.bbkit/bin' "$HOME_DIR/.profile"; then
  printf '\nexport PATH="$HOME/.bbkit/bin:$PATH"\n' >> "$HOME_DIR/.profile"
fi

echo ""
echo "bbkit ready in iSH:"
echo "  export PATH=\"$HOME_DIR/.bbkit/bin:\$PATH\""
echo "  bb doctor"
echo "  bb app --no-browser     # then open the printed URL in Safari"
echo ""
echo "Notes for iOS/iSH:"
echo "  - Python core (offline analyzer, scope, reports, web UI) runs here."
echo "  - Go tool binaries are not available inside iSH; run recon on a Linux box/VPS or Android/desktop app."
echo "  - AI: use the offline analyzer, or set BBKIT_AI_BASE_URL to a llama.cpp/Ollama server on your LAN."
