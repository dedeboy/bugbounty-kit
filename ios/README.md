# bbkit on iOS

Apple does not let GitHub releases ship installable iOS apps: an `.ipa` must be
signed with an Apple Developer certificate (TestFlight / App Store / Ad Hoc) or
sideloaded via AltStore/SideStore and re-signed. There is no way around that in
this repository, so iOS support comes in three forms:

## 1. iSH (no Mac, quickest)

Install **iSH** from the App Store, then in iSH:

```sh
apk add git
git clone https://github.com/dedeboy/bugbounty-kit.git
cd bugbounty-kit
sh scripts/ios-ish.sh
bb doctor
bb app --no-browser        # open the printed http://127.0.0.1:8787 URL in Safari
```

What works in iSH: the Python core — scope guard, web console, offline analyzer,
reporting, model/runtime downloads (file management). What does not: executing
the Go recon tools (they are Linux/Android binaries) and running llama.cpp
natively; point `BBKIT_AI_BASE_URL` at a llama.cpp/Ollama server on your LAN or
use the offline analyzer. For full recon, run bbkit on a Linux host/VPS and open
its web console from Safari on the iPhone.

## 2. Remote console from a PC / VPS

Run `bb app --host 0.0.0.0 --port 8787` on your Linux/macOS/Windows machine (or
`bb app` inside the Android app's host), then open `http://<your-ip>:8787/` in
Safari → Share → **Add to Home Screen**. That gives you an iOS home-screen icon
for the full toolkit while the heavy tools and the model run on the host.
Only enable `--host 0.0.0.0` on networks you trust (the UI has no login).

## 3. Native iOS build (requires macOS + Xcode)

`ios/main.py` is the Kivy host used by the Android app (starts the bbkit web
console and opens it in Safari). To build it with kivy-ios:

```bash
xcode-select --install
brew install autoconf automake libtool pkg-config
python3 -m pip install kivy-ios
toolchain build python3 kivy
# copy the bbkit package next to ios/main.py so it is bundled
cp -r ../bbkit ios/bbkit
toolchain create Bbkit ios
open Bbkit-ios/Bbkit.xcodeproj
```

In Xcode: Product → Archive → distribute via TestFlight (paid developer
account) or Ad Hoc/Development for AltStore sideloading. This build is not
produced by GitHub Actions because signing requires your Apple credentials.

## Why there is no `.ipa` on the release page

Unsigned `.ipa` files cannot be installed on a normal iPhone, and signed ones
require a developer certificate that cannot be committed to a public repo.
