"""Unit tests and error simulation for guard/."""
import io, sqlite3, subprocess, urllib.error, xml.etree.ElementTree as ET
import pytest
from tests_common import Phone, node, xml
from guard import Intervention, Transient, account, anomaly, api_audit, compat, device, intervention, network, ratelimit, retry, safety, session, ui

def db():
    c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
    def q(sql, *a):
        with c: return [dict(r) for r in c.execute(sql, a)]
    q("CREATE TABLE state(k TEXT PRIMARY KEY, v TEXT)"); q("CREATE TABLE events(job TEXT, status TEXT, at REAL, note TEXT)")
    q("CREATE TABLE ui_log(job TEXT, at REAL, action TEXT, target TEXT, result TEXT, error TEXT)")
    return q

def hand(p, **kw): return ui.Interaction(p.adb, p.screen, sleep=p.sleep, clock=p.clock, **kw)

def test_tap_confirms_state_change():
    p = Phone(xml(node("Go")), xml(node("Done"))); hand(p).tap("^Go$", {}); assert p.taps == 1

@pytest.mark.parametrize("screen", [xml(node("Go", enabled="false")), xml(node("Go", bounds="[0,0][0,0]")),
    xml(node("Go"), node(cls="android.widget.ProgressBar")), xml(node("Go", pkg="com.other"))])
def test_no_tap_when_not_ready(screen):
    p = Phone(screen)
    with pytest.raises(RuntimeError): hand(p).tap("^Go$", {"timeout": 5})
    assert p.taps == 0

def test_unconfirmed_tap_is_not_repeated_unless_idempotent():
    for opts, taps in (({}, 1), ({"idempotent": True}, 2), ({"idempotent": True, "submits": True}, 1)):
        p = Phone(xml(node("Go")))
        with pytest.raises(RuntimeError): hand(p).tap("^Go$", opts)
        assert p.taps == taps

@pytest.mark.parametrize("text", ["Verify it's you", "Complete the CAPTCHA", "Your account has been suspended", "Sign in"])
def test_challenge_stops_before_any_tap(text):
    p = Phone(xml(node("Go"), node(text)))
    with pytest.raises(Intervention): hand(p, dialogs="^Go$").tap("^Go$", {})
    assert p.taps == 0

def test_own_prompt_is_not_a_challenge():
    account.inspect(xml(node("a video about captcha")), ignore=("a video about captcha",))

def test_rate_limiter():
    t = [1000.0]; r = ratelimit.RateLimiter(db(), per_hour=2, per_day=3, min_gap=10, now=lambda: t[0])
    assert r.wait_seconds() == 0; r.record("1"); assert r.wait_seconds() == 10
    t[0] += 20; r.record("2"); t[0] += 20; assert r.wait_seconds() > 3500
    t[0] += 3600; assert r.wait_seconds() == 0; r.record("3"); t[0] += 3600; assert r.wait_seconds() > 70000

def test_retry_is_bounded_and_never_after_submit():
    e = Transient("x")
    assert [retry.next_delay(n, 0, e) for n in (1, 2, 3)] == [30, 120, None]
    assert retry.next_delay(1, 1, e) is None and retry.next_delay(1, 0, ValueError()) is None

def test_api_audit_blocks_after_quota_and_flags_auth():
    q = db(); a = api_audit.ApiAudit(q)
    def fail(code, body):
        def send(): raise urllib.error.HTTPError("u", code, "", {}, io.BytesIO(body))
        return send
    with pytest.raises(Intervention): a.call("https://x/token?k=secret", fail(400, b"invalid_grant"))
    with pytest.raises(urllib.error.HTTPError): a.call("https://x/v3/videos", fail(403, b"quotaExceeded"))
    with pytest.raises(OSError): a.call("https://x/v3/videos", lambda: {})
    assert [r["path"] for r in q("SELECT * FROM api_log")] == ["x/token", "x/v3/videos"]

def test_consistency():
    item = lambda p, u="processed": {"status": {"privacyStatus": p, "uploadStatus": u}, "snippet": {"title": "cat VQ-1"}}
    assert api_audit.consistency("VQ-1", item("private"))[0]
    assert not api_audit.consistency("VQ-1", item("public"))[0]
    assert not api_audit.consistency("VQ-1", item("private", "rejected"))[0]

def fake_adb(**override):
    values = {"devices": "emulator-5554\tdevice", "sys.boot_completed": "1", "df": "50%", "packages": compat.PKG,
              "ro.build.version.sdk": "34", "default_input_method": compat.IME, "dumpsys package": "versionName=1.0",
              "connectivity": "VALIDATED"} | override
    def adb(*a, **k):
        cmd = " ".join(a)
        return next((v for key, v in values.items() if key in cmd), "")
    return adb

def test_preflight(tmp_path, monkeypatch):
    monkeypatch.setattr(network, "host_online", lambda: True)
    monkeypatch.setattr(device.shutil, "disk_usage", lambda p: type("U", (), {"free": 9e9}))
    run = lambda adb, api=True: safety.preflight(adb, {"youtube_version": "1.0"}, tmp_path, lambda: api)
    assert run(fake_adb()) == []
    assert run(fake_adb(), api=False) == [] and run(fake_adb(devices=""))
    assert run(fake_adb(devices="a\tdevice\nb\tdevice"))
    assert "calibrate" in run(fake_adb(**{"dumpsys package": "versionName=2.0"}))[0]
    assert "internet" in run(fake_adb(connectivity=""))[0]
    def dead(*a, **k): raise subprocess.TimeoutExpired("adb", 1)
    assert "failed" in run(dead)[0]

def test_host_offline():
    def refuse(*a, **k): raise OSError
    assert not network.host_online(connect=refuse)

def test_intervention_and_anomaly():
    q = db(); h = intervention.Handler(q); h.raise_("captcha", "x")
    assert q("SELECT v FROM state WHERE k='paused'")[0]["v"] == "1"; h.resume()
    assert not q("SELECT 1 FROM state WHERE k='intervention'")
    for n in range(3): q("INSERT INTO events VALUES('j','FAILED',?, '')", n + 1)
    assert "failed" in anomaly.check(q)
    q("INSERT INTO state VALUES('anomaly_since','10')"); assert anomaly.check(q) is None

def test_failed_wait_says_what_was_on_screen():
    p = Phone(xml(node("Make a video"), node("someone@example.com"), node(cls="android.widget.ProgressBar")))
    with pytest.raises(RuntimeError) as e: hand(p).tap("^Create video$", {"timeout": 3})
    m = str(e.value)
    assert "no matching element" in m and "spinner" in m and "Make a video" in m and "example.com" not in m

def test_remote_control_refuses_unsafe_taps(tmp_path):
    import remote
    p = Phone(xml(node("Upload Short"), node("Public", bounds="[0,60][100,90]")))
    with pytest.raises(ValueError): remote.tap(p.adb, p.screen, 50, 25)
    p2 = Phone(xml(node("Go"), node("Verify it's you")))
    with pytest.raises(Intervention): remote.tap(p2.adb, p2.screen, 50, 25)
    assert p.taps == 0 and p2.taps == 0
    ok = Phone(xml(node("Upload Short"), node("Private", bounds="[0,60][100,90]")))
    remote.tap(ok.adb, ok.screen, 50, 25); assert ok.taps == 1
    with pytest.raises(ValueError): remote.save_flow(tmp_path / "f.json", {"steps": []}, "1")
