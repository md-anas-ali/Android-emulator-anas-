"""Request rate limiter: our own conservative caps (not YouTube's published limits). Persisted across restarts."""
import os, time

class RateLimiter:
    def __init__(self, q, per_hour=None, per_day=None, min_gap=None, now=time.time):
        self.q, self.now = q, now
        self.per_hour = int(per_hour if per_hour is not None else os.getenv("MAX_SUBMITS_PER_HOUR", 3))
        self.per_day = int(per_day if per_day is not None else os.getenv("MAX_SUBMITS_PER_DAY", 6))
        self.min_gap = float(min_gap if min_gap is not None else os.getenv("MIN_JOB_GAP_SECONDS", 300))
        q("CREATE TABLE IF NOT EXISTS submissions(job TEXT, at REAL)")

    def wait_seconds(self):
        t = self.now(); waits = [0.0]
        rows = [r["at"] for r in self.q("SELECT at FROM submissions WHERE at>? ORDER BY at", t - 86400)]
        if rows: waits.append(rows[-1] + self.min_gap - t)
        for window, cap in ((3600, self.per_hour), (86400, self.per_day)):
            recent = [a for a in rows if a > t - window]
            if len(recent) >= cap: waits.append(recent[-cap] + window - t if cap > 0 else window)
        return max(waits)

    def record(self, job): self.q("INSERT INTO submissions VALUES(?,?)", job, self.now())
