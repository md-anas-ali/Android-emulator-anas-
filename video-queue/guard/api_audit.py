"""API request audit: every Google API call is logged (never tokens or query strings); quota errors stop further calls."""
import time, urllib.error
from urllib.parse import urlsplit
from . import Intervention

class ApiAudit:
    def __init__(self, q, now=time.time):
        self.q, self.now, self.blocked_until = q, now, 0.0
        q("CREATE TABLE IF NOT EXISTS api_log(at REAL, path TEXT, status INT, ms INT)")

    def call(self, url, send):
        if self.now() < self.blocked_until: raise OSError("API calls paused after a quota or rate-limit reply")
        start, status = self.now(), 0
        try:
            out = send(); status = 200; return out
        except urllib.error.HTTPError as e:
            status = e.code
            try: body = e.read().decode(errors="replace")
            except Exception: body = ""
            if status == 429 or "quotaExceeded" in body or "rateLimitExceeded" in body:
                self.blocked_until = self.now() + 3600
            elif status == 401 or "invalid_grant" in body:
                raise Intervention("api_auth", "YouTube API authorisation expired or revoked") from e
            raise
        finally:
            p = urlsplit(url)
            self.q("INSERT INTO api_log VALUES(?,?,?,?)", start, p.netloc + p.path, status, int((self.now() - start) * 1000))

def consistency(tag, item):
    """Compare what the UI flow claims with what the API reports. Returns (ok, explanation)."""
    status, snippet = item.get("status", {}), item.get("snippet", {})
    if tag not in snippet.get("title", tag): return False, "title does not carry the job tag"
    if status.get("uploadStatus") in ("failed", "rejected", "deleted"): return False, f"upload status is {status['uploadStatus']}"
    if status.get("privacyStatus") != "private": return False, f"visibility is {status.get('privacyStatus')}: fix it manually"
    return True, "verified private"
