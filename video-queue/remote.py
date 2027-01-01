"""Remote control of the phone over MCP (only when REMOTE_CONTROL=1). No shell access; challenges are never tapped."""
import base64, json, re, subprocess, time
from guard import Intervention, account, compat, session, ui

KEYS = {"back": ("keyevent", "4"), "enter": ("keyevent", "66"), "home": ("keyevent", "3"),
        "swipe_up": ("swipe", "360", "1100", "360", "500", "300"), "swipe_down": ("swipe", "360", "500", "360", "1100", "300")}

def bounds(n): return list(map(int, re.findall(r"-?\d+", n.get("bounds", ""))))

def elements(xml):
    out = []
    for n in ui.nodes(xml):
        c, text = ui.center(n), n.get("text") or n.get("content-desc") or ""
        if c and (text or n.get("clickable") == "true"):
            out.append({"text": text[:200], "id": n.get("resource-id", ""), "x": c[0], "y": c[1],
                        "clickable": n.get("clickable") == "true", "enabled": n.get("enabled") != "false"})
    return out

def checked(screen):
    """Screen XML, or an error if a person has to act. Nothing is tapped on a screen that cannot be read."""
    xml = screen()
    account.inspect(xml); session.inspect(xml)
    return xml

def tap(adb, screen, x, y):
    xml = checked(screen)
    for n in ui.nodes(xml):
        b, text = bounds(n), n.get("text") or n.get("content-desc") or ""
        if len(b) == 4 and b[0] <= x <= b[2] and b[1] <= y <= b[3] and re.search(r"^(upload( short)?|publish)$", text, re.I):
            if ui.find(xml, "^Public$|^Unlisted$|Visibility.*(Public|Unlisted)") is not None: raise ValueError("refused: visibility is Public/Unlisted, not Private")
    adb("shell", "input", "tap", str(int(x)), str(int(y)))

def type_text(adb, screen, text):
    checked(screen)
    adb("shell", "am", "broadcast", "-a", "ADB_INPUT_B64", "--es", "msg", base64.b64encode(text.encode()).decode())

def key(adb, screen, name):
    if name not in KEYS: raise ValueError("key must be one of: " + ", ".join(KEYS))
    checked(screen); adb("shell", "input", *KEYS[name])

def screenshot():
    return subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, timeout=30, check=True).stdout

def save_flow(path, flow, version):
    """Validate, back up and write. youtube_version stops engine.sh from overwriting it with the repo copy."""
    steps = flow.get("steps") or []
    acts = [a for s in steps for a in s["actions"]]
    if not any("submits" in a for a in acts) or steps[-1]["status"] != "PUBLISHING_PRIVATE":
        raise ValueError("flow needs a 'submits' action and must end with PUBLISHING_PRIVATE")
    if not any("see" in a and "Private" in a["see"] for a in steps[-1]["actions"]):
        raise ValueError("the last step must check that visibility is Private")
    for a in acts:
        if sum(k in a for k in ("tap", "see", "type")) != 1: raise ValueError(f"bad action: {a}")
        for p in (a.get("tap") or a.get("see") or "").split(" || ") + [a.get("expect", "")]:
            if not p.startswith("area:"): re.compile(p.removeprefix("id:").replace("{prompt}", "x").replace("{tag}", "x"))
    flow = {**flow, "calibrated": True, "youtube_version": version}
    if path.exists(): path.with_suffix(".json.bak").write_bytes(path.read_bytes())
    path.write_text(json.dumps(flow, indent=1))
    return flow
