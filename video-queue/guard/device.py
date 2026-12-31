"""Device environment monitor. Reports facts truthfully; it never changes or hides device identity."""
import re, shutil

PROPS = {"android": "ro.build.version.release", "sdk": "ro.build.version.sdk", "abi": "ro.product.cpu.abi",
         "model": "ro.product.model", "build_type": "ro.build.type", "qemu": "ro.boot.qemu", "booted": "sys.boot_completed",
         "locale": "persist.sys.locale"}

def report(adb):
    r = {k: adb("shell", "getprop", v).strip() for k, v in PROPS.items()}
    r["locale"] = r["locale"] or adb("shell", "getprop", "ro.product.locale").strip()
    r["is_emulator"] = r.pop("qemu") == "1"
    return r

def problems(adb, data_dir, min_free_gb=1.0):
    out = []
    if adb("shell", "getprop", "sys.boot_completed").strip() != "1": out.append("Android has not finished booting")
    if shutil.disk_usage(data_dir).free < min_free_gb * 1e9: out.append("host disk space low")
    m = re.search(r"(\d+)%", adb("shell", "df", "/data"))
    if m and int(m[1]) >= 95: out.append("emulator storage almost full")
    return out
