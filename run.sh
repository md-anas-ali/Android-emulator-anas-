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
# hardware keyboard চালু থাকলেও ফোনের on-screen keyboard দেখা যাবে
adb shell settings put secure show_ime_with_hard_keyboard 1 || true
# আগের engine run-এর ADBKeyBoard সেভ হয়ে থাকে; manual মোডে সাধারণ keyboard ফেরানো
ADB_IME=com.android.adbkeyboard/.AdbIME
current_ime() { adb shell settings get secure default_input_method </dev/null | tr -d '\r'; }
if [ "$MODE" != engine ] && [ "$(current_ime)" = "$ADB_IME" ]; then
  adb shell ime reset >/dev/null || true
fi

# secret-এর আগে-পরে ভুল করে ফাঁকা থাকলে বাদ দেওয়া (পেজও একই কাজ করে)
read -r VNC_PASSWORD <<< "$VNC_PASSWORD"
x11vnc -storepasswd "$VNC_PASSWORD" /tmp/vncpass >/dev/null 2>&1
x11vnc -display :99 -rfbauth /tmp/vncpass -localhost -forever -shared -noxdamage -wait 10 -defer 10 -bg >/dev/null
# পেজকে প্রম্পটের উত্তর দিতে novnc-র নিজস্ব কপি ফোল্ডার
mkdir -p /tmp/web
ln -sf /usr/share/novnc/* /tmp/web/
websockify --verbose --web /tmp/web 6080 localhost:5900 >/tmp/ws.log 2>&1 &
# অটো ইঞ্জিন: ফোনের ডান পাশের টার্মিনালে চালানো হয়
# লিংক দেওয়ার আগেই চালু করা, যাতে পেজের শেষ সময় আসল সময়ের সাথে মেলে
# Claude থেকে সংযোগ (ঐচ্ছিক): ENGINE_KEY, NGROK_AUTHTOKEN, NGROK_DOMAIN তিনটি secret লাগে
CLAUDE_LINK=
if [ "$MODE" = engine ] && [ -n "$ENGINE_KEY$NGROK_AUTHTOKEN$NGROK_DOMAIN" ]; then
  # ঠিকানাটি ইন্টারনেটে খোলা থাকে, তাই লম্বা key ছাড়া চালু হবে না
  if [[ $ENGINE_KEY =~ ^[A-Za-z0-9_-]{32,}$ ]] && [ -n "$NGROK_AUTHTOKEN" ] && [ -n "$NGROK_DOMAIN" ]; then
    CLAUDE_LINK=yes
    # engine.sh এই ফাইল থেকে key পড়ে
    KEY_DIR="${DATA_DIR:-$HOME/.android/avd/test.avd/engine}"
    mkdir -p "$KEY_DIR"
    printf '%s\n' "$ENGINE_KEY" > "$KEY_DIR/key"
  else
    echo "::warning::Claude সংযোগ বন্ধ: তিনটি secret লাগবে, ENGINE_KEY অন্তত ৩২ অক্ষর (A-Z a-z 0-9 _ -)"
  fi
fi
if [ "$MODE" = engine ]; then
  bash engine.sh setup || echo "::warning::ইঞ্জিন চালু হয়নি"
fi

# ইঞ্জিনের MCP সার্ভারকে স্থায়ী ঠিকানায় খোলা
start_claude_link() {
  local host=${NGROK_DOMAIN#https://}
  host=${host%%/*}
  curl -fsSL https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.tgz | tar -xz -C /tmp || return 1
  # NGROK_AUTHTOKEN ngrok নিজেই environment থেকে পড়ে
  /tmp/ngrok http --url="https://$host" 8000 --log=stdout >/tmp/ngrok.log 2>&1 &
  NG=$!
  # বাইরের ঠিকানা দিয়ে ইঞ্জিন সত্যিই উত্তর দিচ্ছে কি না
  for _ in $(seq 30); do
    curl -fs -o /dev/null --max-time 10 -H "Authorization: Bearer $ENGINE_KEY" "https://$host/api/v1/health" && return 0
    kill -0 "$NG" 2>/dev/null || break
    sleep 2
  done
  grep -o 'ERR_NGROK_[0-9]*' /tmp/ngrok.log | sort -u
  return 1
}
if [ -n "$CLAUDE_LINK" ]; then
  if start_claude_link; then echo "Claude সংযোগ চালু"; else echo "::warning::Claude সংযোগ চালু হয়নি"; fi
fi

# quick tunnel মাঝে মাঝে চালু হয় না, তাই তিনবার পর্যন্ত চেষ্টা
open_tunnel() {
  local try
  for try in 1 2 3; do
    ./cloudflared tunnel --url http://localhost:6080 >/tmp/cf.log 2>&1 &
    CF=$!
    for _ in $(seq 60); do
      # api.trycloudflare.com থাকে ভুলের message-এ, সেটা ফোনের লিংক নয়
      LINK=$(grep -o 'https://[-a-z0-9.]*\.trycloudflare\.com' /tmp/cf.log | grep -v '//api\.' | head -1 || true)
      # টানেল পুরো যুক্ত হওয়ার আগে লিংক খুললে "সাইট পাওয়া যায়নি" দেখায়
      if [ -n "$LINK" ] && grep -q 'Registered tunnel connection' /tmp/cf.log; then sleep 5; return 0; fi
      kill -0 "$CF" 2>/dev/null || break
      sleep 2
    done
    # লিংক আছে ও টানেল চলছে, শুধু log-এর লেখা আলাদা
    if [ -n "$LINK" ] && kill -0 "$CF" 2>/dev/null; then return 0; fi
    kill "$CF" 2>/dev/null || true
    echo "::warning::টানেল চালু হয়নি (চেষ্টা $try)"
    sleep 10
  done
  cat /tmp/cf.log
  return 1
}

# কন্ট্রোল পেজের জন্য লিংকটি "live" নামের Release-এ রাখা (লিংক ও শেষ হওয়ার সময়)
drop_live() {
  gh release delete live --cleanup-tag -y >/dev/null 2>&1 || true
  git push -q origin --delete live-link >/dev/null 2>&1 || true
}
# বিকল্প পথ: GitHub API-র সীমা শেষ হলে পেজ এই ফাইল থেকে লিংক পড়ে
publish_file() {
  local blob tree commit
  blob=$(printf '%s\n' "$NOTE" | git hash-object -w --stdin) &&
  tree=$(printf '100644 blob %s\tlive.txt\n' "$blob" | git mktree) &&
  commit=$(git -c user.name=live -c user.email=live@users.noreply.github.com commit-tree "$tree" -m live) &&
  git push -qf origin "$commit:refs/heads/live-link"
}
publish_link() {
  local full enc
  full="$LINK/vnc.html?autoconnect=true&resize=scale&quality=4&compression=6"
  # রিপো পাবলিক, তাই লিংকটি পাসওয়ার্ড দিয়ে encrypt করা হয়; লগে খোলা লিংক লেখা হয় না
  enc=$(printf %s "$full" | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -salt -base64 -A -pass env:VNC_PASSWORD)
  NOTE="$enc $END_AT $([ -n "$SAVE_PASSWORD" ] && echo save || echo nosave) ${MODE:-manual}"
  drop_live
  gh release create live --latest=false --title "Live link" --notes "$NOTE" ||
    { sleep 5; gh release create live --latest=false --title "Live link" --notes "$NOTE"; } ||
    echo "::warning::লিংকটি Release-এ রাখা যায়নি"
  publish_file || echo "::warning::লিংকের বিকল্প ফাইলটি রাখা যায়নি"
}

open_tunnel || exit 1
END_AT=$(($(date +%s) + MINUTES * 60))
trap drop_live EXIT
publish_link

# পেজের "সেভ করে বন্ধ করুন" বাটন এই গোপন ঠিকানায় অনুরোধ পাঠায়, সেটা websockify-এর লগে আসে
STOP="GET /stop-$(printf 'stop:%s' "$VNC_PASSWORD" | sha256sum | cut -c1-32)"

# পেজের কিবোর্ড ঘর: শেষ যেখানে ট্যাপ করা হয়েছে সেখানে লিখে Enter
type_key() {
  local text=$1 quote="'" escaped="'\\''"
  # টার্মিনাল বেছে নেওয়া থাকলে সেখানে
  if [ "$(xdotool getactivewindow getwindowname 2>/dev/null)" = Engine ]; then
    { [ -z "$text" ] || xdotool type --delay 30 -- "$text"; } && xdotool key Return
    return
  fi
  # নাহলে সরাসরি ফোনে
  if [ -n "$text" ]; then
    if [ "$(current_ime)" = "$ADB_IME" ]; then
      # ADBKeyBoard: যেকোনো ভাষা
      adb shell am broadcast -a ADB_INPUT_B64 --es msg "$(printf %s "$text" | base64 -w0)" </dev/null >/dev/null || return 1
    else
      # Android-এর input text শুধু ইংরেজি অক্ষর পারে
      if printf %s "$text" | LC_ALL=C grep -q '[^ -~]'; then return 1; fi
      adb shell input text "'${text//$quote/$escaped}'" </dev/null || return 1
    fi
  fi
  adb shell input keyevent 66 </dev/null
}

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
    if [ "$kind" = KEY ]; then
      result=no
      type_key "$text" && result=ok
      echo R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7 | base64 -d > "/tmp/web/$result-$id.gif"
      continue
    fi
    # রিপো পাবলিক, তাই প্রম্পট বা তার ফলাফল Actions log-এ ছাপা হয় না
    # আগে জানানো যে প্রম্পট ফোনে পৌঁছেছে
    echo R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7 | base64 -d > "/tmp/web/got-$id.gif"
    result=no
    # manual মোডে ইঞ্জিন নেই, তাই সেখানে "ok" বলা যাবে না
    if [ "$MODE" = engine ] && bash engine.sh send "$text" </dev/null 2>&1 | grep '"job_id"' >/dev/null; then result=ok; fi
    echo R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7 | base64 -d > "/tmp/web/$result-$id.gif"
  done < <(grep -o 'GET /gen-[A-Za-z0-9_=-]*' /tmp/ws.log | cut -d- -f2- || true)
}
if [ "$MODE" = engine ] && [ -n "${BATCH_JSON:-}" ]; then
  rm -f /tmp/batch_done
  echo "Starting dispatched batch runner..."
  python video-queue/batch_runner.py >>/tmp/batch.log 2>&1 &
fi
while [ "$(date +%s)" -lt "$END_AT" ] && ! grep -q "$STOP" /tmp/ws.log && [ ! -f /tmp/batch_done ]; do
  # টানেল মাঝপথে বন্ধ হলে নতুন লিংক
  if ! kill -0 "$CF" 2>/dev/null; then
    echo "::warning::টানেল বন্ধ হয়ে গিয়েছিল, নতুন লিংক বানানো হচ্ছে"
    if open_tunnel; then publish_link; fi
  fi
  take_prompts
  sleep 3
done
# ফোন বন্ধের আগে বাইরের সংযোগ ও ইঞ্জিন থামানো
[ -z "${NG:-}" ] || kill "$NG" 2>/dev/null || true
[ "$MODE" != engine ] || bash engine.sh stop || true
# সেভ ছোট করতে সব app-এর cache মোছা (sign-in ও data থাকে)
adb shell pm trim-caches 999G || true
adb shell sync || true
drop_live
