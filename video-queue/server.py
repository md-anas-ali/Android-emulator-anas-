"""Shared AI Playground engine: REST + MCP -> one SQLite queue -> one ADB worker."""
import asyncio, base64, fcntl, hashlib, hmac, html, ipaddress, json, logging, os, re, socket, sqlite3, subprocess, threading, time, urllib.request, uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit
import urllib.parse
import uvicorn
from mcp.server.fastmcp import FastMCP, Context, Image
import remote
from starlette.responses import JSONResponse as J, HTMLResponse, RedirectResponse
from guard import Intervention, Transient, anomaly, api_audit, compat, device as env, intervention, ratelimit, retry as safe_retry, safety, ui

DATA = Path(os.getenv("DATA_DIR", "data")); DATA.mkdir(parents=True, exist_ok=True)
KEYS = dict(p.split(":", 1)[::-1] for p in os.environ["CLIENT_KEYS"].split(","))  # key -> project
OPERATOR = os.environ["OPERATOR_KEY"]
FLOW = Path(os.getenv("FLOW_FILE", "flow.json"))
ACTIVE = "status NOT IN ('COMPLETED','FAILED','CANCELLED')"
UNSAFE = ("SUBMITTING_PROMPT", "GENERATING", "WAITING_FOR_GENERATION", "PUBLISHING_PRIVATE", "VERIFYING_PUBLICATION")
log = logging.getLogger("engine")

def q(sql, *a):
    c = sqlite3.connect(DATA / "engine.db", timeout=10); c.row_factory = sqlite3.Row
    try:
        with c: return [dict(r) for r in c.execute(sql, a)]
    finally: c.close()

q("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, project TEXT, prompt TEXT, duration INT, status TEXT, error TEXT, callback TEXT, created REAL, attempts INT DEFAULT 0, submitted INT DEFAULT 0)")
q("CREATE TABLE IF NOT EXISTS events(job TEXT, status TEXT, at REAL, note TEXT)")
q("CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY, v TEXT)")

if not any(c["name"] == "video_id" for c in q("PRAGMA table_info(jobs)")): q("ALTER TABLE jobs ADD COLUMN video_id TEXT")

if not any(c["name"] == "next_at" for c in q("PRAGMA table_info(jobs)")): q("ALTER TABLE jobs ADD COLUMN next_at REAL DEFAULT 0")
if not any(c["name"] == "label" for c in q("PRAGMA table_info(jobs)")): q("ALTER TABLE jobs ADD COLUMN label TEXT DEFAULT ''")
q("CREATE TABLE IF NOT EXISTS ui_log(job TEXT, at REAL, action TEXT, target TEXT, result TEXT, error TEXT)")
audit, limiter, human = api_audit.ApiAudit(q), ratelimit.RateLimiter(q), intervention.Handler(q)
create_lock = threading.Lock()
phone_lock, remote_at = threading.Lock(), [0.0]  # one hand on the phone at a time

def remember(k, v): q("INSERT OR REPLACE INTO state VALUES(?,?)", k, str(v))

# ---- authoritative check: YouTube Data API (OAuth scope youtube.readonly) ----
def api_ready(): return all(os.getenv(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))

def fetch(url, data=None, token=""):
    req = urllib.request.Request(url, data, {"Authorization": "Bearer " + token} if token else {})
    def send():
        with urllib.request.urlopen(req, timeout=20) as r: return json.load(r)
    return audit.call(url, send)

def flow_hash(): return hashlib.sha256(FLOW.read_bytes()).hexdigest() if FLOW.exists() else ""

def yt_find(tag):
    form = {"grant_type": "refresh_token", **{k: os.environ["YT_" + k.upper()] for k in ("client_id", "client_secret", "refresh_token")}}
    tok = fetch("https://oauth2.googleapis.com/token", urllib.parse.urlencode(form).encode())["access_token"]
    api = lambda path, **kw: fetch("https://www.googleapis.com/youtube/v3/" + path + "?" + urllib.parse.urlencode(kw), token=tok)
    uploads = api("channels", part="contentDetails", mine="true")["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    for it in api("playlistItems", part="snippet", playlistId=uploads, maxResults=50)["items"]:
        if tag in it["snippet"]["title"]:
            vid = it["snippet"]["resourceId"]["videoId"]
            return vid, api("videos", part="status,snippet", id=vid)["items"][0]

def verify(i, tries=20, mark_flow=""):
    set_status(i, "VERIFYING_PUBLICATION")
    found, why = None, "YouTube Data API not configured"
    if api_ready():
        for n in range(tries):
            try: found, why = yt_find("VQ-" + i[:8]), "video not found on the channel"
            except (OSError, KeyError, IndexError, ValueError) as e: why = f"API error: {e}"
            if found: break
            if n < tries - 1: time.sleep(min(15 * 2 ** n, 60))
    ok, result = False, "verification incomplete: " + why
    if found:
        q("UPDATE jobs SET video_id=? WHERE id=?", found[0], i)
        ok, result = api_audit.consistency("VQ-" + i[:8], found[1])
    remember("publish_verification", result)
    if ok:
        remember("last_successful_job", time.strftime("%F %T"))
        if mark_flow: remember("ready_flow", mark_flow)
    set_status(i, "COMPLETED" if ok else "FAILED", result)
    if found and found[1].get("status", {}).get("privacyStatus") == "public":
        human.raise_("not_private", f"video {found[0]} is public", i)

def set_status(i, status, note=""):
    # a cancelled job stays cancelled unless it is explicitly queued again
    q("UPDATE jobs SET status=?, error=? WHERE id=? AND (status IS NOT 'CANCELLED' OR ?='QUEUED')", status, note if status == "FAILED" else "", i, status)
    if q("SELECT status FROM jobs WHERE id=?", i)[0]["status"] != status: return
    q("INSERT INTO events VALUES(?,?,?,?)", i, status, time.time(), note)

def find(project, i):
    r = q("SELECT * FROM jobs WHERE id=? AND project=?", i, project)
    if not r: raise ValueError("job not found")
    return r[0]

def view(j):
    return {"job_id": j["id"], "status": j["status"], "prompt": j["prompt"], "error": j["error"],
            "video_tag": "VQ-" + j["id"][:8], "label": j.get("label") or "",
            "video_url": f"https://youtu.be/{j['video_id']}" if j.get("video_id") else None, "history": q("SELECT status,at,note FROM events WHERE job=? ORDER BY at", j["id"])}

def public_url(u):
    p = urlsplit(u)
    if p.scheme != "https" or not p.hostname: return False
    try: return all(ipaddress.ip_address(x[4][0]).is_global for x in socket.getaddrinfo(p.hostname, 443))
    except OSError: return False

def create(project, prompt, duration=None, aspect_ratio="9:16", visibility="private", callback_url="", label=""):
    prompt = str(prompt).strip()
    if not 0 < len(prompt) <= 2000: raise ValueError("prompt must be 1-2000 characters")
    if visibility != "private": raise ValueError("only private visibility is supported")
    if aspect_ratio != "9:16": raise ValueError("only 9:16 is supported")
    if callback_url and not public_url(callback_url): raise ValueError("callback_url must be public https")
    with create_lock:
        # same prompt: still running, or already sent to YouTube in the last 24 hours
        dup = q(f"SELECT * FROM jobs WHERE project=? AND prompt=? AND ({ACTIVE} OR (submitted=1 AND created>?)) ORDER BY created DESC", project, prompt, time.time() - 86400)
        if dup: return view(dup[0])
        if q("SELECT count(*) n FROM jobs WHERE project=? AND created>?", project, time.time() - 60)[0]["n"] >= 10:
            raise ValueError("rate limit: 10 jobs per minute")
        i = uuid.uuid4().hex
        q("INSERT INTO jobs(id,project,prompt,duration,status,error,callback,created,label) VALUES(?,?,?,?,'QUEUED','',?,?,?)", i, project, prompt, duration, callback_url, time.time(), str(label or "").strip()[:80])
        set_status(i, "QUEUED")
    return view(find(project, i))

def cancel(project, i):
    j = find(project, i)
    if j["status"] in ("PUBLISHING_PRIVATE", "VERIFYING_PUBLICATION"): raise ValueError("too late to cancel: publishing")
    if j["status"] not in ("COMPLETED", "FAILED"): set_status(i, "CANCELLED")
    return view(find(project, i))

def retry(project, i):
    j = find(project, i)
    if j["status"] not in ("FAILED", "CANCELLED"): raise ValueError("only failed or cancelled jobs")
    if j["submitted"]:
        if j["status"] != "FAILED" or not api_ready(): raise ValueError("prompt was already submitted; check YouTube manually to avoid a duplicate")
        try: verify(i, tries=1)  # re-check only, never republishes
        except Intervention as e:
            human.raise_(e.kind, str(e), i); set_status(i, "FAILED", str(e))
        threading.Thread(target=notify, args=(i,), daemon=True).start()
        return view(find(project, i))
    q("UPDATE jobs SET attempts=0, next_at=0 WHERE id=?", i); set_status(i, "QUEUED", "manual retry")
    return view(find(project, i))

# ---- device ----
def adb(*a, timeout=30):
    return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=timeout, check=True).stdout

def find_node(xml, pattern):
    n = ui.find(xml, pattern)
    return None if n is None else ui.center(n)

def screen():
    # remove first: a failed dump exits 0 and would otherwise leave the previous screen behind
    adb("shell", "rm", "-f", "/sdcard/ui.xml")
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    return adb("shell", "cat", "/sdcard/ui.xml")

def load_flow():
    f = json.loads(FLOW.read_text())
    if not f.get("calibrated"): raise RuntimeError("flow.json is not calibrated for your YouTube app")
    acts = [x for s in f["steps"] for x in s["actions"]]
    if not any("submits" in x for x in acts) or f["steps"][-1]["status"] != "PUBLISHING_PRIVATE":
        raise RuntimeError("flow.json is incomplete: run calibrate.py")
    return f

def ui_log(job, action, target, result, error):
    q("INSERT INTO ui_log VALUES(?,?,?,?,?,?)", job, time.time(), action, target, result, error[:300])

def interaction(j, flow, alive):
    return ui.Interaction(adb, screen, alive, lambda *a: ui_log(j["id"], *a), flow.get("dialogs"), ignore=(j["prompt"], "VQ-" + j["id"][:8]))

def start_emulator():
    if os.getenv("AVD_NAME") and "\tdevice" not in adb("devices"):
        subprocess.Popen(["emulator", "-avd", os.environ["AVD_NAME"], "-no-window"])
        adb("wait-for-device", timeout=180)
        for _ in range(90):
            if adb("shell", "getprop", "sys.boot_completed").strip() == "1": return
            time.sleep(2)

def run_job(j, flow):
    i = j["id"]
    def alive():
        if q("SELECT status FROM jobs WHERE id=?", i)[0]["status"] == "CANCELLED": raise InterruptedError
    values = {"prompt": j["prompt"], "tag": "VQ-" + i[:8], "label": (j.get("label") or "").strip(), "duration": str(j["duration"] or "")}
    def fill(s, rx=False):
        for k, v in values.items(): s = s.replace("{%s}" % k, re.escape(v) if rx else v)
        return s
    used = flow_hash()
    set_status(i, "OPENING_YOUTUBE")
    pkg = compat.PKG
    adb("shell", "am", "force-stop", pkg); adb("shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1")
    hand = interaction(j, flow, alive)
    def submit():
        alive(); q("UPDATE jobs SET submitted=1 WHERE id=?", i); limiter.record(i)  # written just before the tap
    for step in flow["steps"]:
        alive(); set_status(i, step["status"])
        for a in step["actions"]:
            alive()
            opts = dict(a)
            if "expect" in opts: opts["expect"] = fill(opts["expect"], True)
            if "tap" in a: hand.tap(fill(a["tap"], True), opts, submit if "submits" in a else lambda: None)
            elif "see" in a: hand.wait(fill(a["see"], True), opts)
            elif "type" in a:  # ADBKeyBoard app: handles any language
                text = fill(a["type"]); hand.type_text(text, base64.b64encode(text.encode()).decode(), opts)
    try:
        time.sleep(60)
        adb("shell", "am", "force-stop", pkg)
        adb("shell", "input", "keyevent", "3")  # close YouTube and return to Home after upload window
    except Exception:
        pass
    if api_ready(): verify(i, mark_flow=used)
    # no YouTube keys: the upload cannot be checked, so say so on the job
    else: set_status(i, "COMPLETED", "not verified: check in YouTube Studio that it uploaded as Private")

def notify(i):
    j = q("SELECT * FROM jobs WHERE id=?", i)[0]
    if not j["callback"] or not public_url(j["callback"]): return
    body = json.dumps(view(j)).encode()
    key = next((k for k, p in KEYS.items() if p == j["project"]), "")
    req = urllib.request.Request(j["callback"], body, {"Content-Type": "application/json", "X-Signature": hmac.new(key.encode(), body, hashlib.sha256).hexdigest()})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a): return None
    for n in range(3):
        try: urllib.request.build_opener(NoRedirect).open(req, timeout=10); return
        except OSError as e: log.warning("webhook failed: %s", e); time.sleep(2 ** n)

def recover():
    for j in q(f"SELECT * FROM jobs WHERE {ACTIVE} AND status!='QUEUED'"):
        if j["submitted"] or j["status"] in UNSAFE: set_status(j["id"], "FAILED", "interrupted after submission; check YouTube manually")
        else: set_status(j["id"], "QUEUED", "recovered after restart")

def hold(reason):
    remember("waiting_for", reason); return False

def work_once():
    if time.time() - remote_at[0] < 120: return False  # someone is driving the phone remotely
    with phone_lock: return run_next()

def run_next():
    if q("SELECT 1 FROM state WHERE k='paused' AND v='1'"): return False
    r = q("SELECT * FROM jobs WHERE status='QUEUED' AND COALESCE(next_at,0)<=? ORDER BY created LIMIT 1", time.time())
    if not r: return False
    j = r[0]; i = j["id"]
    wait = limiter.wait_seconds()
    if wait > 0: return hold(f"rate limit: next submission in {int(wait)}s")
    try:
        flow = load_flow()
        try: start_emulator()
        except (OSError, subprocess.SubprocessError) as e: return hold(f"emulator did not start: {e}")
        blocked = safety.preflight(adb, flow, DATA, api_ready)
        if blocked: return hold("; ".join(blocked))  # job stays queued, no attempt used
        remember("waiting_for", "")
        q("UPDATE jobs SET attempts=attempts+1 WHERE id=?", i)
        run_job(j, flow)
    except InterruptedError: return True
    except Intervention as e:
        sent = q("SELECT submitted FROM jobs WHERE id=?", i)[0]["submitted"]
        set_status(i, "FAILED" if sent else "QUEUED", str(e))
        human.raise_(e.kind, str(e), i)
    except Exception as e:
        log.exception("job %s", i)
        row = q("SELECT submitted, attempts FROM jobs WHERE id=?", i)[0]
        delay = safe_retry.next_delay(max(row["attempts"], 1), row["submitted"], e)
        if delay is None: set_status(i, "FAILED", str(e))
        else:
            q("UPDATE jobs SET next_at=? WHERE id=?", time.time() + delay, i)
            set_status(i, "QUEUED", f"retry in {delay}s: {e}")
    reason = anomaly.check(q)
    if reason: human.raise_("anomaly", reason, i)
    if q("SELECT status FROM jobs WHERE id=?", i)[0]["status"] in ("COMPLETED", "FAILED"): threading.Thread(target=notify, args=(i,), daemon=True).start()
    return True

def worker():
    lock = open(DATA / "worker.lock", "w"); fcntl.flock(lock, fcntl.LOCK_EX)  # one worker only
    recover()
    while True:
        try:
            if not work_once(): time.sleep(3)
        except Exception: log.exception("worker"); time.sleep(5)

def health():
    facts = {}
    try:
        device = "\tdevice" in adb("devices", timeout=5)
        if device: facts = env.report(adb)
    except (OSError, subprocess.SubprocessError): device = False
    try: load_flow(); flow = "ready"
    except Exception as e: flow = str(e)
    passed = bool(q("SELECT 1 FROM state WHERE k='ready_flow' AND v=?", flow_hash()))
    return {"engine_ready": device and flow == "ready" and api_ready() and passed, **{r["k"]: r["v"] for r in q("SELECT * FROM state WHERE k!='paused'")}, "api_verification": "configured" if api_ready() else "not configured", "engine": "online", "emulator_connected": device, "flow": flow,
            "paused": bool(q("SELECT 1 FROM state WHERE k='paused' AND v='1'")), "environment": facts,
            "queued": q("SELECT count(*) n FROM jobs WHERE status='QUEUED'")[0]["n"],
            "processing": q(f"SELECT count(*) n FROM jobs WHERE {ACTIVE} AND status!='QUEUED'")[0]["n"]}

# ---- MCP + REST ----
mcp = FastMCP("ai-playground-engine", stateless_http=True, json_response=True, host="0.0.0.0")
def project_of(headers, url_key=""):
    p = KEYS.get(headers.get("authorization", "").removeprefix("Bearer ") or url_key)
    if not p: raise PermissionError("invalid API key")
    return p
# /mcp?key=... is for clients that cannot send a header (Gemini app)
who = lambda ctx: project_of(ctx.request_context.request.headers, ctx.request_context.request.query_params.get("key", ""))
jobs_of = lambda p: [view(j) for j in q("SELECT * FROM jobs WHERE project=? ORDER BY created DESC LIMIT 100", p)]

@mcp.tool()
def generate_video(prompt: str, ctx: Context, duration: int | None = None, callback_url: str = "") -> dict:
    """Queue a video; it is published Private."""
    return create(who(ctx), prompt, duration, callback_url=callback_url)
@mcp.tool()
def get_video_status(job_id: str, ctx: Context) -> dict: return view(find(who(ctx), job_id))
@mcp.tool()
def list_video_jobs(ctx: Context) -> list: return jobs_of(who(ctx))
@mcp.tool()
def cancel_video_job(job_id: str, ctx: Context) -> dict: return cancel(who(ctx), job_id)
@mcp.tool()
def retry_video_job(job_id: str, ctx: Context) -> dict: return retry(who(ctx), job_id)
@mcp.tool()
async def get_engine_health(ctx: Context) -> dict:
    who(ctx); return await asyncio.to_thread(health)
@mcp.tool()
async def get_worker_status(ctx: Context) -> dict: return await get_engine_health(ctx)
@mcp.tool()
async def get_emulator_status(ctx: Context) -> dict: return await get_engine_health(ctx)

# ---- remote control (opt in) ----
def on_phone(ctx, fn):
    who(ctx)
    if not phone_lock.acquire(blocking=False): raise ValueError("a job is using the phone; wait or cancel it")
    try:
        remote_at[0] = time.time()
        try: return fn()
        except Intervention as e:
            human.raise_(e.kind, str(e)); raise
    finally: phone_lock.release()

if os.getenv("REMOTE_CONTROL") == "1":
    @mcp.tool()
    async def screen_read(ctx: Context):
        """List what is on the phone screen, with tap coordinates."""
        return await asyncio.to_thread(on_phone, ctx, lambda: remote.elements(screen()))
    @mcp.tool()
    async def screen_shot(ctx: Context):
        """Picture of the phone screen."""
        return Image(data=await asyncio.to_thread(on_phone, ctx, remote.screenshot), format="png")
    @mcp.tool()
    async def screen_tap(x: int, y: int, ctx: Context):
        await asyncio.to_thread(on_phone, ctx, lambda: remote.tap(adb, screen, x, y)); return "tapped"
    @mcp.tool()
    async def screen_type(text: str, ctx: Context):
        await asyncio.to_thread(on_phone, ctx, lambda: remote.type_text(adb, screen, text)); return "typed"
    @mcp.tool()
    async def screen_key(name: str, ctx: Context):
        """back, enter, home, swipe_up or swipe_down."""
        await asyncio.to_thread(on_phone, ctx, lambda: remote.key(adb, screen, name)); return "done"
    @mcp.tool()
    async def open_youtube(ctx: Context):
        def go():
            adb("shell", "am", "force-stop", compat.PKG); adb("shell", "monkey", "-p", compat.PKG, "-c", "android.intent.category.LAUNCHER", "1")
        await asyncio.to_thread(on_phone, ctx, go); return "opened"
    @mcp.tool()
    def get_flow(ctx: Context) -> dict:
        who(ctx); return json.loads(FLOW.read_text())
    @mcp.tool()
    async def set_flow(flow: dict, ctx: Context):
        """Replace flow.json; used by the next job without a restart."""
        return await asyncio.to_thread(on_phone, ctx, lambda: remote.save_flow(FLOW, flow, compat.youtube_version(adb)))

def route(path, method, fn):
    async def run(req):
        try:
            p = project_of(req.headers)
            body = await req.json() if path.endswith("generate") else {}
            body.pop("project_id", None)  # identity comes from the key
            out = await asyncio.to_thread(fn, p, req.path_params.get("id"), body)
            return J(out, 202 if path.endswith("generate") else 200)
        except PermissionError as e: return J({"error": str(e)}, 401)
        except (ValueError, TypeError, AttributeError) as e: return J({"error": str(e)}, 400)
    mcp.custom_route(path, [method])(run)

V = "/api/v1/videos"
route(V + "/generate", "POST", lambda p, i, b: create(p, **b))
route(V, "GET", lambda p, i, b: jobs_of(p))
route(V + "/{id}", "GET", lambda p, i, b: view(find(p, i)))
route(V + "/{id}/cancel", "POST", lambda p, i, b: cancel(p, i))
route(V + "/{id}/retry", "POST", lambda p, i, b: retry(p, i))
for name in ("health", "worker/status", "emulator/status"): route("/api/v1/" + name, "GET", lambda p, i, b: health())

# ---- dashboard (Basic auth: any user, password OPERATOR_KEY) ----
def operator(req):
    try: pw = base64.b64decode(req.headers["authorization"][6:]).decode().split(":", 1)[1]
    except Exception: return False
    return hmac.compare_digest(pw.encode(), OPERATOR.encode())
DENY = HTMLResponse("login", 401, {"WWW-Authenticate": 'Basic realm="operator"'})
def button(path, label): return f'<form method="post" action="{path}" style="display:inline"><button>{label}</button></form>'

@mcp.custom_route("/", ["GET"])
async def page(req):
    if not operator(req): return DENY
    h = await asyncio.to_thread(health)
    rows = "".join(f'<li><b>{html.escape(j["project"])}</b> {j["status"]} <small>VQ-{j["id"][:8]} {html.escape(j["error"])}</small><br>{html.escape(j["prompt"][:200])}<br>{button("/op/cancel/"+j["id"],"Cancel")}{button("/op/retry/"+j["id"],"Retry")}</li>' for j in q("SELECT * FROM jobs ORDER BY created DESC LIMIT 50"))
    return HTMLResponse('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="15"><title>Engine</title><style>:root{color-scheme:light dark}body{font:16px system-ui;max-width:40rem;margin:auto;padding:1rem;overflow-wrap:anywhere}li{margin:1rem 0}</style>'
        f'<h1>{"Engine Ready" if h["engine_ready"] else "Engine NOT Ready"}</h1><pre style="white-space:pre-wrap">{html.escape(json.dumps(h, indent=1))}</pre>{button("/op/pause/-","Pause")}{button("/op/resume/-","Resume")}<ul>{rows}</ul>')

@mcp.custom_route("/op/{act}/{id}", ["POST"])
async def op(req):
    origin = req.headers.get("origin")
    if not operator(req) or (origin and origin.split("//")[-1] != req.headers.get("host")): return DENY
    act, i = req.path_params["act"], req.path_params["id"]
    try:
        if act == "pause": remember("paused", "1")
        elif act == "resume": human.resume(); remember("anomaly_since", time.time())
        else:
            project = q("SELECT project FROM jobs WHERE id=?", i)[0]["project"]
            {"cancel": cancel, "retry": retry}[act](project, i)
    except (ValueError, KeyError, IndexError) as e: return HTMLResponse(html.escape(str(e)), 400)
    return RedirectResponse("/", 303)

app = mcp.streamable_http_app()

if __name__ == "__main__":
    threading.Thread(target=worker, daemon=True).start()
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
