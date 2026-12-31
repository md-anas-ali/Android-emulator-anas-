#!/usr/bin/env bash
# ব্যবহার: bash engine.sh setup|calibrate|start|stop|send "prompt"|status|log|resume
cd "$(dirname "$0")/video-queue" || exit 1
# ফোনের ফোল্ডারে রাখা হয়, তাই ফোনের সাথে encrypt হয়ে সেভ হয়
export DATA_DIR="${DATA_DIR:-$HOME/.android/avd/test.avd/engine}"
export FLOW_FILE="$DATA_DIR/flow.json"
mkdir -p "$DATA_DIR"
# আগে calibrate করা না থাকলে তৈরি flow বসানো হয়
grep -qs '"calibrated": *true' "$FLOW_FILE" || cp flow.json "$FLOW_FILE"
[ -s "$DATA_DIR/key" ] || python -c 'import secrets;print(secrets.token_hex(24))' > "$DATA_DIR/key"
KEY=$(cat "$DATA_DIR/key")
export CLIENT_KEYS="me:$KEY" OPERATOR_KEY="$KEY"
# দিনে ১০টা, দুটির মাঝে অন্তত ৫ মিনিট
export MAX_SUBMITS_PER_HOUR=10 MAX_SUBMITS_PER_DAY=10 MIN_JOB_GAP_SECONDS=300
PID=/tmp/engine.pid
API="http://127.0.0.1:${PORT:-8000}"

running() { [ -f $PID ] && kill -0 "$(cat $PID)" 2>/dev/null; }
calibrated() { grep -q '"calibrated": *true' "$FLOW_FILE"; }
start() {
  running && { echo "Engine already running"; return; }
  calibrated || { echo "First record the flow: bash engine.sh calibrate"; return 1; }
  # শুধু এই machine থেকে ঢোকা যাবে
  nohup python -c 'import threading,server,uvicorn,os
threading.Thread(target=server.worker,daemon=True).start()
uvicorn.run(server.app,host="127.0.0.1",port=int(os.getenv("PORT","8000")))' >>"$DATA_DIR/server.log" 2>&1 &
  echo $! > $PID
  sleep 3
  running && echo "Engine started" || { tail -20 "$DATA_DIR/server.log"; return 1; }
}
stop() { running && kill "$(cat $PID)"; rm -f $PID; }
keyboard() {
  # নির্দিষ্ট commit ও checksum, যাতে ফাইল বদলে গেলে ইনস্টল না হয়
  { [ -f /tmp/adbkeyboard.apk ] || curl -fsSL -o /tmp/adbkeyboard.apk https://raw.githubusercontent.com/senzhk/ADBKeyBoard/d7b27288bc8c1c8348a79ea6896bd7352c30a9fc/ADBKeyboard.apk; } &&
  echo "e698adea5633135a067b038f9a0cf41baa4de09888713a81593fb2b9682cdc59  /tmp/adbkeyboard.apk" | sha256sum -c --quiet &&
  adb install -r /tmp/adbkeyboard.apk || return 1
  # ইনস্টলের পরপরই Android কিবোর্ডটা চিনতে কয়েক সেকেন্ড দেরি করতে পারে, তাই বারবার চেষ্টা
  for _ in $(seq 30); do
    adb shell ime enable com.android.adbkeyboard/.AdbIME >/dev/null 2>&1 &&
      adb shell ime set com.android.adbkeyboard/.AdbIME >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}
call() { curl -sS -H "Authorization: Bearer $KEY" "$@" | python -m json.tool --no-ensure-ascii; }

case "$1" in
  setup)
    keyboard || echo "::warning::ADBKeyBoard ইনস্টল হয়নি"
    if calibrated; then start; fi
    cd .. && xterm -title Engine -fa Monospace -fs 10 -geometry 80x50+530+0 -e bash -c \
      'echo "bash engine.sh calibrate | start | send \"prompt\" | status | log | resume"; exec bash' &
    ;;
  calibrate) stop; python calibrate.py && start ;;
  start) start ;;
  stop) stop ;;
  send)
    running || start || exit 1
    [ -n "$2" ] || { echo 'Usage: bash engine.sh send "your prompt"'; exit 1; }
    python -c 'import json,sys;print(json.dumps({"prompt":sys.argv[1]}))' "$2" |
      call -H 'Content-Type: application/json' -d @- "$API/api/v1/videos/generate" ;;
  status) call "$API/api/v1/health"; call "$API/api/v1/videos" ;;
  log) tail -40 "$DATA_DIR/server.log" ;;
  resume) curl -sS -o /dev/null -u "op:$KEY" -X POST "$API/op/resume/-" && echo "Resumed" ;;
  *) echo 'bash engine.sh calibrate|start|stop|send "prompt"|status|log|resume' ;;
esac
