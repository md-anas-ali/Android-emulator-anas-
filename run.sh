#!/usr/bin/env bash
set -e
# APK থাকলে ইনস্টল হবে (রিপোতে apk/ ফোল্ডার)
for f in apk/*.apk; do [ -e "$f" ] && adb install -r "$f"; done
if [ -n "$TEST_URL" ]; then
  adb shell am start -a android.intent.action.VIEW -d "'$TEST_URL'" || true
fi

# নিচে Back, Home, Recent বাটন দেখানো
adb shell cmd overlay enable-exclusive --category com.android.internal.systemui.navbar.threebutton || true

# লেগ কমাতে ফোনের রেজোলিউশন কমানো (সফটওয়্যারে কম পিক্সেল আঁকতে হয়)
adb shell wm size reset || true
# স্ক্রিন নিজে থেকে বন্ধ (কালো) হওয়া ঠেকানো
adb shell settings put system screen_off_timeout 3600000 || true
adb shell svc power stayon true || true
adb shell wm density 300 || true

x11vnc -storepasswd "$VNC_PASSWORD" /tmp/vncpass >/dev/null 2>&1
x11vnc -display :99 -rfbauth /tmp/vncpass -localhost -forever -shared -noxdamage -wait 10 -defer 10 -bg >/dev/null
websockify --verbose --web /usr/share/novnc 6080 localhost:5900 >/tmp/ws.log 2>&1 &
./cloudflared tunnel --url http://localhost:6080 >/tmp/cf.log 2>&1 &

LINK=""
for i in $(seq 60); do
  LINK=$(grep -o 'https://[-a-z0-9]*\.trycloudflare\.com' /tmp/cf.log | head -1 || true)
  [ -n "$LINK" ] && break
  sleep 2
done
[ -n "$LINK" ] || { cat /tmp/cf.log; exit 1; }
FULL="$LINK/vnc.html?autoconnect=true&resize=scale&quality=4&compression=6"
# রিপো পাবলিক, তাই লিংকটি পাসওয়ার্ড দিয়ে encrypt করা হয়; লগে খোলা লিংক লেখা হয় না
ENC=$(printf %s "$FULL" | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -salt -base64 -A -pass env:VNC_PASSWORD)
# কন্ট্রোল পেজের জন্য লিংকটি "live" নামের Release-এ রাখা (লিংক ও শেষ হওয়ার সময়)
drop_live() { gh release delete live --cleanup-tag -y >/dev/null 2>&1 || true; }
drop_live
trap drop_live EXIT
gh release create live --latest=false --title "Live link" --notes "$ENC $(($(date +%s) + MINUTES * 60)) $([ -n "$SAVE_PASSWORD" ] && echo save || echo nosave)" \
  || echo "::warning::লিংকটি পেজে পাঠানো যায়নি, আবার run দিন"

# পেজের "সেভ করে বন্ধ করুন" বাটন এই গোপন ঠিকানায় অনুরোধ পাঠায়, সেটা websockify-এর লগে আসে
STOP="GET /stop-$(printf 'stop:%s' "$VNC_PASSWORD" | sha256sum | cut -c1-32)"
END=$((SECONDS + MINUTES * 60))
while [ $SECONDS -lt $END ] && ! grep -q "$STOP" /tmp/ws.log; do sleep 3; done
adb shell sync || true
drop_live
