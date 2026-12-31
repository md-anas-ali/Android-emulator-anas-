#!/usr/bin/env bash
# সব ডাউনলোড একবার করে draft Release-এ রাখা, পরের run সেখান থেকে নেয়
# ব্যবহার: bash cache.sh tools | save
set -eo pipefail
cd "$(dirname "$0")"
D="$HOME/dl"
APT="xvfb x11vnc novnc websockify libpulse0 openbox xterm xdotool"
# package তালিকা, Python বা runner বদলালে নতুন cache হয়
TAG="cache-${ImageOS:-linux}-$(cat cache.sh video-queue/requirements.txt | sha256sum | cut -c1-12)"

restore() {
  local names
  names=$(gh release view "$TAG" --json assets -q '.assets[].name' 2>/dev/null) || return 1
  grep -qx done <<< "$names" || return 1
  gh release download "$TAG" -D "$D" --clobber && (cd "$D" && sha256sum -c --quiet done)
}

fetch() {
  rm -rf "$D"; mkdir -p "$D/apt/partial" "$D/pip"
  sudo apt-get update
  sudo apt-get install -y --download-only -o Dir::Cache::Archives="$D/apt" $APT
  sudo chown -R "$USER" "$D/apt"
  tar -C "$D" --exclude=apt/partial --exclude=apt/lock -cf "$D/apt.tar" apt
  pip download -q -d "$D/pip" -r video-queue/requirements.txt
  tar -C "$D" -cf "$D/pip.tar" pip
  curl -fsSL -o "$D/cloudflared" https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
  curl -fsSL -o "$D/adbkeyboard.apk" https://raw.githubusercontent.com/senzhk/ADBKeyBoard/d7b27288bc8c1c8348a79ea6896bd7352c30a9fc/ADBKeyboard.apk
}

tools() {
  if restore; then
    echo "Release থেকে নেওয়া হলো: $TAG"
    echo "hit=true" >> "${GITHUB_OUTPUT:-/dev/null}"
    tar -C "$D" -xf "$D/apt.tar"; tar -C "$D" -xf "$D/pip.tar"
    if [ -f "$D/sdk-00" ]; then cat "$D"/sdk-* | sudo tar -xz -C "$ANDROID_HOME"; sudo chown -R "$USER" "$ANDROID_HOME"; rm "$D"/sdk-*; fi
  else
    fetch
  fi
  # আগে ইন্টারনেট ছাড়া; না মিললে সাধারণভাবে
  sudo apt-get install -y --no-download "$D"/apt/*.deb || { sudo apt-get update; sudo apt-get install -y $APT; }
  pip install -q --no-index --find-links "$D/pip" -r video-queue/requirements.txt || pip install -q -r video-queue/requirements.txt
  cp "$D/cloudflared" cloudflared; chmod +x cloudflared
  cp "$D/adbkeyboard.apk" /tmp/adbkeyboard.apk
}

save() {
  local p dirs="" old
  for p in platform-tools emulator platforms/android-34 system-images/android-34/google_apis_playstore; do
    [ -d "$ANDROID_HOME/$p" ] && dirs="$dirs $p"
  done
  rm -f "$D"/sdk-* "$D/done"
  tar -C "$ANDROID_HOME" -cz $dirs | split -d -b 1900M - "$D/sdk-"
  (cd "$D" && sha256sum apt.tar pip.tar cloudflared adbkeyboard.apk sdk-* > done)
  gh release delete "$TAG" -y >/dev/null 2>&1 || true
  gh release create "$TAG" --draft --title "$TAG" --notes "download cache"
  (cd "$D" && gh release upload "$TAG" apt.tar pip.tar cloudflared adbkeyboard.apk sdk-*)
  gh release upload "$TAG" "$D/done"
  # পুরোনো cache মোছা
  for old in $(gh release list --limit 100 --json tagName -q '.[].tagName | select(startswith("cache-"))'); do
    [ "$old" = "$TAG" ] || gh release delete "$old" -y
  done
}

"$1"
