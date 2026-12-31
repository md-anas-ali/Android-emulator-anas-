"""Safety and reliability modules. Nothing here disguises automation or bypasses a platform control."""

class Intervention(Exception):
    """A person must act (security challenge, sign-in, account warning). Automation pauses."""
    def __init__(self, kind, detail): super().__init__(f"{kind}: {detail}"); self.kind = kind

class Transient(RuntimeError):
    """Temporary device or network fault; safe to retry only if nothing was submitted."""
