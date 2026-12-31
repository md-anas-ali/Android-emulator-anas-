"""Update YouTube via Play Store, record the version and collect UI evidence. Stop server.py first."""
import fcntl, os, re, subprocess, sys, time
os.environ.setdefault("CLIENT_KEYS", "unused:unused"); os.environ.setdefault("OPERATOR_KEY", "unused")
from server import DATA, adb, find_node, screen, remember

PKG = "com.google.android.youtube"
OUT = DATA / "debug" / time.strftime("%Y%m%d-%H%M%S")
SCREENS = ["home", "shorts", "playground_entry", "playground", "generate", "progress", "result", "publish", "visibility", "confirmation"]

def version():
    d = adb("shell", "dumpsys", "package", PKG)
    n, c = re.search(r"versionName=(\S+)", d), re.search(r"versionCode=(\d+)", d)
    return f"{n[1]} (code {c[1]})" if n and c else "not installed"

def capture(name):
    xml = screen()
    (OUT / f"{name}.xml").write_text(xml, encoding="utf-8")
    adb("shell", "screencap", "-p", "/sdcard/s.png"); adb("pull", "/sdcard/s.png", str(OUT / f"{name}.png"))
    remember("last_xml_capture", time.strftime("%F %T"))
    return xml

def update():
    adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", f"market://details?id={PKG}", "com.android.vending")
    time.sleep(8)
    xml = capture("play_store")
    button = find_node(xml, "^(Update|Install)$")
    if not button:
        return "no update offered" if find_node(xml, "^(Open|Uninstall|Disable)$") else "unknown: check play_store.png"
    adb("shell", "input", "tap", str(button[0]), str(button[1]))
    for _ in range(90):
        time.sleep(10)
        xml = screen()
        if find_node(xml, "^Open$") and not find_node(xml, "^(Update|Cancel)$"): return "updated"
    return "timed out: finish it in the emulator"

def main():
    OUT.mkdir(parents=True)
    lock = open(DATA / "worker.lock", "w")
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: sys.exit("Stop server.py first.")
    before = version()
    status = update()
    after = version()
    remember("youtube_version", after); remember("update_status", f"{status} (was {before})")
    info = "\n".join([f"before: {before}", f"after: {after}", f"update: {status}",
                      adb("shell", "getprop", "ro.build.version.release"), adb("shell", "getprop", "ro.product.cpu.abi")])
    (OUT / "info.txt").write_text(info); print(info)
    adb("shell", "monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
    seen = []
    for name in SCREENS:
        k = input(f"Open the '{name}' screen, then Enter to capture (s=skip, q=quit): ").strip()
        if k == "q": break
        if k == "s": continue
        xml = capture(name); seen.append((name, bool(find_node(xml, "AI playground"))))
    found = [n for n, hit in seen if hit]
    remember("playground", f"text seen on: {', '.join(found)}" if found else "not detected in captured screens")
    print("Evidence:", OUT)

if __name__ == "__main__":
    main()
