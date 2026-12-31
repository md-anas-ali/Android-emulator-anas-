"""Shared fakes. No real emulator or YouTube is involved."""
import os, sqlite3, tempfile, pathlib

def env():
    d = tempfile.mkdtemp()
    os.environ.update(CLIENT_KEYS="a:ka,b:kb", OPERATOR_KEY="op", DATA_DIR=d, FLOW_FILE=d + "/f.json", MIN_JOB_GAP_SECONDS="0", MAX_SUBMITS_PER_HOUR="100", MAX_SUBMITS_PER_DAY="100")
    return pathlib.Path(d)

def node(text="", enabled="true", cls="android.widget.Button", bounds="[0,0][100,50]", pkg="com.google.android.youtube"):
    return f'<node text="{text}" content-desc="" resource-id="" class="{cls}" enabled="{enabled}" bounds="{bounds}" package="{pkg}"/>'

def xml(*nodes): return "<hierarchy>" + "".join(nodes) + "</hierarchy>"

class Phone:
    """Scripted screens: a tap moves to the next one."""
    def __init__(self, *screens): self.screens, self.at, self.taps, self.t = list(screens), 0, 0, 0.0
    def adb(self, *a, **k):
        if a[:3] == ("shell", "input", "tap"): self.taps += 1; self.at = min(self.at + 1, len(self.screens) - 1)
        return ""
    def screen(self): return self.screens[self.at]
    def sleep(self, s): self.t += s
    def clock(self): return self.t
