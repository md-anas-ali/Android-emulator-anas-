"""Safe retry: bounded, backed off, and never after a prompt was submitted."""
import subprocess
from . import Transient

DELAYS = (30, 120)  # seconds; so at most 3 attempts

def next_delay(attempts, submitted, error):
    """attempts = runs already made. None means do not retry."""
    if submitted or not isinstance(error, (subprocess.SubprocessError, Transient)): return None
    return DELAYS[attempts - 1] if 0 < attempts <= len(DELAYS) else None
