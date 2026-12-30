#!/usr/bin/env bash
set -e
# APK থাকলে ইনস্টল হবে (রিপোতে apk/ ফোল্ডার)
for f in apk/*.apk; do [ -e "$f" ] && adb install -r "$f"; done
if [ -n "$TEST_URL" ]; then
  adb shell am start -a android.intent.action.VIEW -d "'$TEST_URL'" || true
fi

# নিচে Back, Home, Recent বাটন দেখানো
adb shell cmd overlay enable-exclusive --category com.android.internal.systemui.navbar.threebutton || true

x11vnc -storepasswd "$VNC_PASSWORD" /tmp/vncpass >/dev/null 2>&1
x11vnc -display :99 -rfbauth /tmp/vncpass -localhost -forever -shared -bg >/dev/null
websockify --web /usr/share/novnc 6080 localhost:5900 >/tmp/ws.log 2>&1 &
./cloudflared tunnel --url http://localhost:6080 >/tmp/cf.log 2>&1 &

LINK=""
for i in $(seq 60); do
  LINK=$(grep -o 'https://[-a-z0-9]*\.trycloudflare\.com' /tmp/cf.log | head -1 || true)
  [ -n "$LINK" ] && break
  sleep 2
done
[ -n "$LINK" ] || { cat /tmp/cf.log; exit 1; }
FULL="$LINK/vnc.html?autoconnect=true&resize=scale"
echo "::notice title=Emulator link::$FULL"
echo "### [📱 এমুলেটর খুলুন]($FULL)" >> "$GITHUB_STEP_SUMMARY"
# কন্ট্রোল পেজের জন্য লিংকটি "live" নামের Release-এ রাখা (লিংক ও শেষ হওয়ার সময়)
drop_live() { gh release delete live --cleanup-tag -y >/dev/null 2>&1 || true; }
drop_live
trap drop_live EXIT
gh release create live --latest=false --title "Live link" --notes "$FULL $(($(date +%s) + MINUTES * 60))" \
  || echo "::warning::লিংকটি পেজে পাঠানো যায়নি, লগ থেকে কপি করুন"

sleep $((MINUTES * 60))
drop_live

# টেস্টের ফলাফল Release-এ রাখা
mkdir -p out
adb exec-out screencap -p > out/screen.png
adb logcat -d '*:E' > out/errors.log
gh release create "test-$GITHUB_RUN_ID" out/* --title "Test run $GITHUB_RUN_NUMBER" --notes "স্ক্রিনশট ও error log"
