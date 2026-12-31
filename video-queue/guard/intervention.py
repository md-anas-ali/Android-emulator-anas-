"""Human intervention handler: pause the queue and keep the reason until an operator resumes."""
import json, logging, time

class Handler:
    def __init__(self, q): self.q = q

    def raise_(self, kind, detail, job=""):
        record = json.dumps({"kind": kind, "detail": detail, "job": job, "at": time.strftime("%F %T")})
        self.q("INSERT OR REPLACE INTO state VALUES('intervention',?)", record)
        self.q("INSERT OR REPLACE INTO state VALUES('paused','1')")
        logging.getLogger("engine").error("human action needed: %s", record)

    def resume(self):
        self.q("INSERT OR REPLACE INTO state VALUES('paused','0')")
        self.q("DELETE FROM state WHERE k='intervention'")
