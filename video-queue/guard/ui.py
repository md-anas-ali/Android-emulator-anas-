"""UI state validation and interaction timing: every wait is driven by observed state, never by random delays."""
import re, time
import subprocess
import xml.etree.ElementTree as ET
from . import account, session

# per-action values in flow.json override these
DEFAULTS = {"timeout": 30, "poll": 1.0, "stable": 2, "confirm_timeout": 15, "min_gap": 1.0}

def nodes(xml): return ET.fromstring(xml).iter("node")

def center(n):
    v = list(map(int, re.findall(r"-?\d+", n.get("bounds", ""))))
    if len(v) == 4 and v[2] > v[0] >= 0 and v[3] > v[1] >= 0: return (v[0] + v[2]) // 2, (v[1] + v[3]) // 2

def find(xml, pattern, usable=False):
    """First visible node matching pattern. 'a || b' tries a, then b.
    'id:' = resource-id; 'area:x1,y1,x2,y2' = clickable node whose centre is in that
    part of the screen (0-1), lowest and rightmost first (for unlabeled icons)."""
    for p in pattern.split(" || "):
        n = _find(xml, p, usable)
        if n is not None: return n

def _find(xml, pattern, usable):
    if pattern.startswith("area:"):
        x1, y1, x2, y2 = map(float, pattern[5:].split(","))
        seen = [(n, center(n)) for n in nodes(xml)]
        boxes = [list(map(int, re.findall(r"-?\d+", n.get("bounds", "")))) for n, _ in seen]
        w = max((b[2] for b in boxes if len(b) == 4), default=1)
        h = max((b[3] for b in boxes if len(b) == 4), default=1)
        hits = [(c[1], c[0], n) for n, c in seen if c and n.get("clickable") == "true"
                and x1 <= c[0] / w <= x2 and y1 <= c[1] / h <= y2
                and not (usable and n.get("enabled") == "false")]
        return max(hits, key=lambda t: t[:2])[2] if hits else None
    by_id = pattern.startswith("id:"); rx = pattern.removeprefix("id:")
    for n in nodes(xml):
        values = [n.get("resource-id")] if by_id else [n.get("text"), n.get("content-desc")]
        if any(t and re.search(rx, t, re.I) for t in values) and center(n):
            if usable and n.get("enabled") == "false": continue
            return n

def loading(xml): return any(n.get("class", "").endswith("ProgressBar") and center(n) for n in nodes(xml))

def signature(xml):
    return tuple((n.get("class"), n.get("text"), n.get("content-desc"), n.get("bounds"), n.get("enabled"),
                  n.get("checked"), n.get("selected")) for n in nodes(xml))

def describe(xml, pattern):
    """Why a wait failed and what was on screen, so a remote run can be diagnosed from the job's error."""
    if not xml: return "screen could not be read"
    spin, n = loading(xml), find(xml, pattern)
    why = "no matching element" if n is None else "element is disabled" if n.get("enabled") == "false" else "element seen but never stable or in front"
    labels = []
    for e in nodes(xml):
        t = re.sub(r"\S+@\S+", "<email>", " ".join((e.get("text") or e.get("content-desc") or "").split()))[:40]
        if t and center(e) and t not in labels: labels.append(t)
    return f"{why}{'; loading spinner on screen' if spin else ''}; on screen: {' | '.join(labels[:25]) or '(no text)'}"

class Interaction:
    def __init__(self, adb, screen, alive=lambda: None, log=lambda *a: None, dialogs=None, ignore=(),
                 package="com.google.android.youtube", sleep=time.sleep, clock=time.monotonic):
        self.adb, self.screen, self.alive, self.log = adb, screen, alive, log
        self.dialogs, self.ignore, self.package = dialogs, ignore, package
        self.sleep, self.clock, self.last_tap = sleep, clock, -1e9

    def read(self):
        """One checked screen read. Challenges and sign-out stop everything before any tap."""
        self.alive()
        try:
            xml = self.screen(); ET.fromstring(xml)
        except (subprocess.SubprocessError, ET.ParseError): return None  # animating or disconnected
        account.inspect(xml, self.ignore); session.inspect(xml)
        return xml

    def _tap(self, n):
        import random
        x, y = center(n)
        jx = x + random.randint(-2, 2)
        jy = y + random.randint(-2, 2)
        # Primary tap via adb input tap so state confirmation and unit mocks stay exact
        self.adb("shell", "input", "tap", str(x), str(y))
        # Best-effort subtle pointer settle (ignored on mock/non-real ADB)
        try:
            if getattr(self, "package", "") != "":
                self.adb("shell", "input", "motionevent", "MOVE", str(jx), str(jy))
        except Exception:
            pass
        self.last_tap = self.clock()
    def wait(self, pattern, opts, for_tap=False):
        o = {**DEFAULTS, **opts}; end = self.clock() + o["timeout"]; seen, count = None, 0
        last = None
        while self.clock() < end:
            xml = self.read()
            if xml:
                last = xml
                busy = for_tap and not o.get("ignore_loading") and loading(xml)
                n = None if busy else find(xml, pattern, usable=for_tap)
                if n is not None:
                    if not for_tap: return n, xml
                    now = n.get("bounds"); count = count + 1 if now == seen else 1; seen = now
                    owner = n.get("package")
                    if owner and owner != o.get("package", self.package): count = 0  # another app is in front
                    if count >= o["stable"]: return n, xml
                else:
                    seen, count = None, 0
                    close = find(xml, self.dialogs, usable=True) if self.dialogs and not busy else None
                    if close is not None:
                        self._tap(close); self.log("dialog", self.dialogs, "tapped", "")
            self.sleep(o["poll"])
        raise RuntimeError(f"UI element not found or not ready: {pattern} ({describe(last, pattern)})")

    def tap(self, pattern, opts, before_tap=lambda: None):
        """One tap, then confirm the UI changed. A second tap only for actions marked idempotent."""
        o = {**DEFAULTS, **opts}
        for attempt in (1, 2):
            try:
                n, xml = self.wait(pattern, o, for_tap=True)
                gap = o["min_gap"] - (self.clock() - self.last_tap)
                if gap > 0: self.sleep(gap)  # fixed debounce against double taps
                before = signature(xml)
                before_tap(); self._tap(n)
                self._confirm(before, o)
                self.log("tap", pattern, "ok", f"attempt {attempt}"); return
            except Exception as e:
                self.log("tap", pattern, "failed", str(e))
                unchanged = str(e).startswith("tap not confirmed")
                if not (attempt == 1 and unchanged and o.get("idempotent") and not o.get("submits")): raise

    def _confirm(self, before, o):
        end = self.clock() + o["confirm_timeout"]
        while self.clock() < end:
            self.sleep(o["poll"]); xml = self.read()
            if not xml: continue
            if o.get("expect"):
                if find(xml, o["expect"]) is not None: return
            elif signature(xml) != before: return
        raise RuntimeError("tap not confirmed: UI state did not change")

    def type_text(self, text, b64, opts):
        self.adb("shell", "am", "broadcast", "-a", "ADB_INPUT_B64", "--es", "msg", b64)
        if opts.get("verify", True):
            self.wait(re.escape(text), opts)  # never retype: that could append twice
        self.log("type", "(input)", "ok", f"{len(text)} chars")
