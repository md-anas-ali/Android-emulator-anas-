#!/usr/bin/env bash
set -e
# APK থাকলে ইনস্টল হবে (রিপোতে apk/ ফোল্ডার)
for f in apk/*.apk; do
  [ -e "$f" ] || continue
  # একটা APK ইনস্টল না হলেও ফোন চালু থাকবে
  adb install -r "$f" || echo "::warning::APK ইনস্টল হয়নি: $f"
done
# শুধু YouTube লাগে, তাই বাকি app ফোনের user থেকে সরানো
# (system app পুরো মোছা যায় না; ফেরত আনতে: adb shell cmd package install-existing <package>)
# Play services, Play Store, keyboard, launcher, Settings ও অন্য system অংশ থাকে
for p in com.google.android.gm com.google.android.apps.maps com.google.android.apps.photos \
  com.google.android.apps.youtube.music com.google.android.apps.docs com.google.android.calendar \
  com.google.android.contacts com.google.android.apps.messaging com.google.android.dialer \
  com.google.android.videos com.google.android.apps.wellbeing com.google.android.deskclock \
  com.android.camera2 com.google.android.GoogleCamera; do
  adb shell pm uninstall --user 0 "$p" >/dev/null 2>&1 || true
done
# ওয়েবসাইট টেস্ট করলে শুধু তখন browser লাগে
if [ -n "$TEST_URL" ]; then
  adb shell cmd package install-existing com.android.chrome >/dev/null 2>&1 || true
  adb shell pm enable com.android.chrome >/dev/null 2>&1 || true
else
  adb shell pm uninstall --user 0 com.android.chrome >/dev/null 2>&1 || true
fi
# কোন কোন app রয়ে গেল তা log-এ দেখা
adb shell pm list packages -e | grep -E 'google\.android\.apps|camera|dialer|chrome' || true
if [ -n "$TEST_URL" ]; then
  # https:// না লিখলে নিজে থেকে বসবে; ' চিহ্ন কমান্ড ভেঙে না দেয়
  case "$TEST_URL" in *://*) ;; *) TEST_URL="https://$TEST_URL" ;; esac
  TEST_URL=${TEST_URL//\'/%27}
  adb shell am start -a android.intent.action.VIEW -d "'$TEST_URL'" || true
fi

# নিচে Back, Home, Recent বাটন দেখানো
adb shell cmd overlay enable-exclusive --category com.android.internal.systemui.navbar.threebutton || true

# স্ক্রিনের সাইজ emulator-এর skin অনুযায়ী রাখা (সেভ করা ফোনে পুরোনো সাইজ থাকলে মুছে যায়)
adb shell wm size reset || true
# ৭ দিন ব্যবহার না হলেও adb অনুমতি যেন বাতিল না হয়
adb shell settings put global adb_allowed_connection_time 0 || true
# স্ক্রিন নিজে থেকে বন্ধ (কালো) হওয়া ঠেকানো
adb shell settings put system screen_off_timeout 3600000 || true
adb shell svc power stayon true || true
adb shell wm density 300 || true

# secret-এর আগে-পরে ভুল করে ফাঁকা থাকলে বাদ দেওয়া (পেজও একই কাজ করে)
read -r VNC_PASSWORD <<< "$VNC_PASSWORD"
x11vnc -storepasswd "$VNC_PASSWORD" /tmp/vncpass >/dev/null 2>&1
x11vnc -display :99 -rfbauth /tmp/vncpass -localhost -forever -shared -noxdamage -wait 10 -defer 10 -bg >/dev/null
# পেজকে প্রম্পটের উত্তর দিতে novnc-র নিজস্ব কপি ফোল্ডার
mkdir -p /tmp/web
ln -sf /usr/share/novnc/* /tmp/web/
websockify --verbose --web /tmp/web 6080 localhost:5900 >/tmp/ws.log 2>&1 &
./cloudflared tunnel --url http://localhost:6080 >/tmp/cf.log 2>&1 &

LINK=""
for i in $(seq 60); do
  LINK=$(grep -o 'https://[-a-z0-9.]*\.trycloudflare\.com' /tmp/cf.log | head -1 || true)
  # টানেল পুরো যুক্ত হওয়ার আগে লিংক খুললে "সাইট পাওয়া যায়নি" দেখায়
  [ -n "$LINK" ] && grep -q 'Registered tunnel connection' /tmp/cf.log && break
  sleep 2
done
[ -n "$LINK" ] || { cat /tmp/cf.log; exit 1; }
sleep 5
FULL="$LINK/vnc.html?autoconnect=true&resize=scale&quality=4&compression=6"
# রিপো পাবলিক, তাই লিংকটি পাসওয়ার্ড দিয়ে encrypt করা হয়; লগে খোলা লিংক লেখা হয় না
ENC=$(printf %s "$FULL" | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -salt -base64 -A -pass env:VNC_PASSWORD)
# কন্ট্রোল পেজের জন্য লিংকটি "live" নামের Release-এ রাখা (লিংক ও শেষ হওয়ার সময়)
drop_live() {
  gh release delete live --cleanup-tag -y >/dev/null 2>&1 || true
  git push -q origin --delete live-link >/dev/null 2>&1 || true
}
drop_live
trap drop_live EXIT
NOTE="$ENC $(($(date +%s) + MINUTES * 60)) $([ -n "$SAVE_PASSWORD" ] && echo save || echo nosave) ${MODE:-manual}"
gh release create live --latest=false --title "Live link" --notes "$NOTE" \
  || echo "::warning::লিংকটি Release-এ রাখা যায়নি"
# বিকল্প পথ: GitHub API-র সীমা শেষ হলে পেজ এই ফাইল থেকে লিংক পড়ে
publish_file() {
  local blob tree commit
  blob=$(printf '%s\n' "$NOTE" | git hash-object -w --stdin) &&
  tree=$(printf '100644 blob %s\tlive.txt\n' "$blob" | git mktree) &&
  commit=$(git -c user.name=live -c user.email=live@users.noreply.github.com commit-tree "$tree" -m live) &&
  git push -qf origin "$commit:refs/heads/live-link"
}
publish_file || echo "::warning::লিংকের বিকল্প ফাইলটি রাখা যায়নি"

# অটো ইঞ্জিন: ফোনের ডান পাশের টার্মিনালে চালানো হয়
if [ "$MODE" = engine ]; then
  bash engine.sh setup || echo "::warning::ইঞ্জিন চালু হয়নি"
fi

# পেজের "সেভ করে বন্ধ করুন" বাটন এই গোপন ঠিকানায় অনুরোধ পাঠায়, সেটা websockify-এর লগে আসে
STOP="GET /stop-$(printf 'stop:%s' "$VNC_PASSWORD" | sha256sum | cut -c1-32)"
END=$((SECONDS + MINUTES * 60))

# পেজের প্রম্পট ঘর থেকে আসা অনুরোধ (VNC_PASSWORD দিয়ে encrypt করা)
declare -A SEEN
take_prompts() {
  local data text id result kind
  while read -r data; do
    [ -z "${SEEN[$data]:-}" ] || continue
    SEEN[$data]=1
    text=$(printf %s "$data" | tr '_-' '/+' | openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -base64 -A -pass env:VNC_PASSWORD 2>/dev/null | tr -d '\0') || continue
    [[ $text =~ ^(GEN|KEY):([0-9a-f]{16}): ]] || continue
    kind=${BASH_REMATCH[1]}
    id=${BASH_REMATCH[2]}
    text=${text#$kind:$id:}
    # পেজের কিবোর্ড ঘর: শেষ যে জানালায় ট্যাপ করা হয়েছে সেখানে টাইপ হয়
    if [ "$kind" = KEY ]; then
      result=no
      { [ -z "$text" ] || xdotool type --delay 30 -- "$text"; } && xdotool key Return && result=ok
      echo R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7 | base64 -d > "/tmp/web/$result-$id.gif"
      continue
    fi
    # রিপো পাবলিক, তাই প্রম্পট বা তার ফলাফল Actions log-এ ছাপা হয় না
    # আগে জানানো যে প্রম্পট ফোনে পৌঁছেছে
    echo R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7 | base64 -d > "/tmp/web/got-$id.gif"
    result=no
    bash engine.sh send "$text" </dev/null 2>&1 | grep '"job_id"' >/dev/null && result=ok
    echo R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7 | base64 -d > "/tmp/web/$result-$id.gif"
  done < <(grep -o 'GET /gen-[A-Za-z0-9_=-]*' /tmp/ws.log | cut -d- -f2- || true)
}
while [ $SECONDS -lt $END ] && ! grep -q "$STOP" /tmp/ws.log; do
  [ "$MODE" != engine ] || take_prompts
  sleep 3
done
# ফোন বন্ধের আগে ইঞ্জিন থামানো
[ "$MODE" != engine ] || bash engine.sh stop || true
# সেভ ছোট করতে সব app-এর cache মোছা (sign-in ও data থাকে)
adb shell pm trim-caches 999G || true
adb shell sync || true
drop_live
