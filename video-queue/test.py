"""Integration and simulated end-to-end: real server, queue and guard code; fake device and fake API."""
import json
from tests_common import env, node, xml
d = env()
from starlette.testclient import TestClient
import server as s

A = {"Authorization": "Bearer ka"}; V = "/api/v1/videos"
flow = {"calibrated": False, "steps": [{"status": "SUBMITTING_PROMPT", "actions": [{"tap": "^Generate$", "submits": True, "min_gap": 0, "poll": 0, "timeout": 1}]},
        {"status": "PUBLISHING_PRIVATE", "actions": []}]}
save = lambda: (d / "f.json").write_text(json.dumps(flow))
save()
screens = {"now": xml(node("Generate"))}
def adb(*a, **k):
    if a[:3] == ("shell", "input", "tap"): screens["now"] = xml(node("Working"))
    return ""
item = {"status": {"privacyStatus": "private", "uploadStatus": "processed"}}

with TestClient(s.app, base_url="http://localhost:8000") as c:
    def new(p): screens["now"] = xml(node("Generate")); return c.post(V + "/generate", json={"prompt": p}, headers=A).json()["job_id"]
    state = lambda i: s.find("a", i)
    i = new("cat"); assert new("cat") == i
    assert c.get(f"{V}/{i}", headers={"Authorization": "Bearer kb"}).status_code == 400
    s.work_once(); assert "calibrated" in state(i)["error"]
    flow["calibrated"] = True; save()
    s.adb, s.screen = adb, lambda: screens["now"]

    n = new("eel"); s.api_ready = lambda: False; s.work_once()
    assert state(n)["status"] == "QUEUED" and state(n)["attempts"] == 0  # never generate what cannot be verified
    s.api_ready = lambda: True; s.safety.preflight = lambda *a: []
    s.yt_find = lambda tag: ("vid", item | {"snippet": {"title": tag}})
    s.work_once(); assert state(n)["status"] == "COMPLETED", state(n)["error"]
    assert s.q("SELECT 1 FROM state WHERE k='ready_flow'") and new("eel") == n  # no duplicate after success

    k = new("fox"); s.set_status(k, "GENERATING"); s.recover(); assert state(k)["status"] == "FAILED"
    x = new("ox"); c.post(f"{V}/{x}/cancel", headers=A); s.set_status(x, "OPENING_YOUTUBE"); assert state(x)["status"] == "CANCELLED"

    # crash before submission: bounded retry with backoff
    def broken(*a, **k): raise s.Transient("device offline")
    s.adb = broken; r = new("bee")
    for expected in ("QUEUED", "QUEUED", "FAILED"):
        s.q("UPDATE jobs SET next_at=0"); s.work_once(); assert state(r)["status"] == expected
    assert not state(r)["submitted"]

    # security challenge: pause, keep the job, tap nothing
    s.q("DELETE FROM events"); s.adb = adb
    h = new("yak"); screens["now"] = xml(node("Generate"), node("Verify it's you")); s.work_once()
    assert state(h)["status"] == "QUEUED" and not state(h)["submitted"] and s.health()["paused"] and not s.work_once()
    assert "Verify" in screens["now"]
    assert c.get("/").status_code == 401 and c.get("/", auth=("x", "op")).status_code == 200
    assert c.post("/op/resume/-", auth=("x", "op"), follow_redirects=False).status_code == 303 and not s.health()["paused"]
    H = {"Accept": "application/json, text/event-stream"}; B = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_video_jobs", "arguments": {}}}
    assert "invalid API key" in c.post("/mcp", headers=H, json=B).text
    assert "invalid API key" in c.post("/mcp?key=wrong", headers=H, json=B).text
    assert "invalid API key" not in c.post("/mcp?key=ka", headers=H, json=B).text
    r = c.post("/mcp", headers={**A, "Accept": "application/json, text/event-stream"}, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "generate_video", "arguments": {"prompt": "owl"}}}); assert "QUEUED" in r.text
print("ALL OK")
