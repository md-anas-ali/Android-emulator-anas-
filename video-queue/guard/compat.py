"""Android compatibility: the recorded flow is only trusted on the setup it was recorded on."""
import re

PKG, IME = "com.google.android.youtube", "com.android.adbkeyboard/.AdbIME"

def youtube_version(adb):
    m = re.search(r"versionName=(\S+)", adb("shell", "dumpsys", "package", PKG))
    return m[1] if m else ""

def problems(adb, flow):
    if PKG not in adb("shell", "pm", "list", "packages", PKG): return ["YouTube app not installed"]
    out = []
    sdk = adb("shell", "getprop", "ro.build.version.sdk").strip()
    if not sdk.isdigit() or int(sdk) < 29: out.append(f"Android API {sdk or '?'} is below 29")
    if adb("shell", "settings", "get", "secure", "default_input_method").strip() != IME: out.append("ADBKeyBoard is not the active keyboard")
    want, have = flow.get("youtube_version"), youtube_version(adb)
    if want and want != have: out.append(f"YouTube changed ({want} -> {have}): run calibrate.py again")
    return out
