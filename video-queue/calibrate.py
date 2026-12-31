"""Guided recording on the real emulator: you pick elements, flow.json is built from their XML. Stop server.py first."""
import base64, fcntl, json, os, re, subprocess, sys, time
import xml.etree.ElementTree as ET
os.environ.setdefault("CLIENT_KEYS", "unused:unused"); os.environ.setdefault("OPERATOR_KEY", "unused")
from server import DATA, FLOW, adb, screen
from guard.compat import youtube_version

STAGES = ["OPENING_SHORTS", "OPENING_AI_PLAYGROUND", "SUBMITTING_PROMPT", "GENERATING", "PUBLISHING_PRIVATE"]
PROMPT, TAG = "A small cat walking in a garden", "VQ-calib001"

def elements(xml):
    seen = {}
    for n in ET.fromstring(xml).iter("node"):
        label = n.get("text") or n.get("content-desc")
        sel = f"^{re.escape(label)}$" if label else f"id:^{re.escape(n.get('resource-id'))}$" if n.get("resource-id") else None
        if sel and sel not in seen:  # first match only, same as the engine
            x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
            seen[sel] = (label or n.get("resource-id"), (x1 + x2) // 2, (y1 + y2) // 2)
    return list(seen.items())

def main():
    lock = open(DATA / "worker.lock", "a")
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: sys.exit("Stop server.py first.")
    out = DATA / "debug" / time.strftime("cal-%Y%m%d-%H%M%S"); out.mkdir(parents=True)
    pkg = "com.google.android.youtube"
    adb("shell", "am", "force-stop", pkg); adb("shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1")
    steps, dialogs, shot, slow = [], [], 0, False
    for stage in STAGES:
        actions = []; steps.append({"status": stage, "actions": actions})
        while True:
            input(f"\n[{stage}] When the screen has loaded, press Enter: ")
            try: xml = screen(); items = elements(xml)
            except (subprocess.SubprocessError, ET.ParseError):
                print("Could not read the screen (it may still be moving). Press Enter again."); continue
            shot += 1
            (out / f"{shot:02}-{stage}.xml").write_text(xml, encoding="utf-8")
            adb("shell", "screencap", "-p", "/sdcard/s.png"); adb("pull", "/sdcard/s.png", str(out / f"{shot:02}-{stage}.png"))
            for k, (_, (label, _x, _y)) in enumerate(items): print(k, label)
            cmd = input("number=tap, g N=tap Generate, w N=wait for, d N=close dialog, p=type prompt, c=type caption tag, n=next stage, q=abort: ").split()
            if not cmd: continue
            if cmd[0] == "q": sys.exit("Aborted, flow.json unchanged.")
            if cmd[0] == "n": break
            if cmd[0] in ("p", "c"):
                value = PROMPT if cmd[0] == "p" else TAG
                adb("shell", "am", "broadcast", "-a", "ADB_INPUT_B64", "--es", "msg", base64.b64encode(value.encode()).decode())
                actions.append({"type": "{prompt}" if cmd[0] == "p" else "{tag}"}); continue
            if not cmd[-1].isdigit() or int(cmd[-1]) >= len(items): continue
            sel, (_, x, y) = items[int(cmd[-1])]
            kind = "see" if cmd[0] == "w" else "tap"
            if cmd[0] == "d": dialogs.append(sel)
            else:
                a = {kind: sel, "timeout": 900 if slow else 60}; slow = False
                if cmd[0] == "g": a["submits"] = slow = True
                actions.append(a)
            if kind == "tap": adb("shell", "input", "tap", str(x), str(y))
    flow = {"calibrated": True, "youtube_version": youtube_version(adb), "steps": steps}
    if dialogs: flow["dialogs"] = "|".join(dialogs)
    FLOW.write_text(json.dumps(flow, indent=1))
    print("Saved", FLOW, "| evidence:", out, "\nNow start server.py and send one test job. Ready appears only if it verifies as private.")

if __name__ == "__main__":
    main()
