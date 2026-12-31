"""Real-device smoke test (read-only apart from opening Android Settings and one tap). Run: python test_emulator.py"""
import sys
from tests_common import env
env()
import server as s
from guard import compat, device, network, ui

import shutil
if not shutil.which("adb") or "\tdevice" not in s.adb("devices"): sys.exit("NOT RUN: no emulator connected")
print(device.report(s.adb)); print("network:", network.problems(s.adb) or "ok")
print("YouTube:", compat.youtube_version(s.adb) or "not installed")
s.adb("shell", "am", "start", "-a", "android.settings.SETTINGS")
ui.Interaction(s.adb, s.screen, package="com.android.settings").tap("^(Display|Network & internet)$", {})
print("PASSED: screen dump, stable-element tap and state-change confirmation")
