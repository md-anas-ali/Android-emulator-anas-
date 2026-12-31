"""Execution safety controller: preflight before a job may touch the app."""
import subprocess
from . import compat, device, network

def preflight(adb, flow, data_dir, api_ready):
    """List of blocking problems. Empty means safe to start."""
    if not api_ready(): return ["YouTube Data API not configured: publication could not be verified"]
    try:
        if "\tdevice" not in adb("devices"): return ["emulator not connected"]
        if adb("devices").count("\tdevice") > 1: return ["more than one device connected: only one emulator is allowed"]
        return device.problems(adb, data_dir) + compat.problems(adb, flow) + network.problems(adb)
    except (OSError, subprocess.SubprocessError) as e: return [f"device check failed: {e}"]
