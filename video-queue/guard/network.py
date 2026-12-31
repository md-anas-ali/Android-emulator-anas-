"""Network health: observe only. No proxy, VPN or IP changes."""
import socket

def host_online(host="www.googleapis.com", connect=socket.create_connection):
    try: connect((host, 443), timeout=5).close(); return True
    except OSError: return False

def device_online(adb):
    """Android's own verdict: a network with the VALIDATED capability."""
    return "VALIDATED" in adb("shell", "dumpsys", "connectivity")

def problems(adb):
    out = []
    if not host_online(): out.append("host cannot reach Google APIs")
    if not device_online(adb): out.append("emulator has no validated internet connection")
    return out
