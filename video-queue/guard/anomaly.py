"""Anomaly detection: stop when the engine behaves unlike a healthy sequential queue."""

def check(q, max_failures=3, max_taps=100):
    """Return a reason to pause, or None."""
    since = q("SELECT v FROM state WHERE k='anomaly_since'")
    after = float(since[0]["v"]) if since else 0
    last = q("SELECT status FROM events WHERE status IN ('COMPLETED','FAILED') AND at>? ORDER BY at DESC LIMIT ?", after, max_failures)
    if len(last) == max_failures and all(r["status"] == "FAILED" for r in last): return f"{max_failures} jobs failed in a row"
    r = q("SELECT job, count(*) n FROM ui_log WHERE action IN ('tap','dialog') AND at>? GROUP BY job HAVING n>? LIMIT 1", after, max_taps)
    if r: return f"job {r[0]['job'][:8]} made {r[0]['n']} taps"
