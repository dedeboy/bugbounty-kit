#!/usr/bin/env bash
# One-shot bootstrap for Termux (Android). Installs the system prerequisites, then bbkit.
set -euo pipefail

if ! command -v pkg >/dev/null 2>&1; then
  echo "error: this script is for Termux (pkg not found)" >&2
  exit 1
fi

pkg update -y
pkg install -y python go git curl jq openssl-tool

exec bash "$(dirname "$0")/install.sh"
