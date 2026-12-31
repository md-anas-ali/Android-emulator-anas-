"""Shared AI Playground engine: REST + MCP -> one SQLite queue -> one ADB worker."""
import asyncio, base64, fcntl, hashlib, hmac, html, ipaddress, json, logging, os, re, socket, sqlite3, subprocess, threading, time, urllib.request, uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit
import urllib.parse
import uvicorn
from mcp.server.fastmcp import FastMCP, Context
from starlette.responses import JSONResponse as J, HTMLResponse, RedirectResponse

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

def remember(k, v): q("INSERT OR REPLACE INTO state VALUES(?,?)", k, str(v))

# ---- authoritative check: YouTube Data API (OAuth scope youtube.readonly) ----
def api_ready(): return all(os.getenv(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))

def fetch(url, data=None, token=""):
    req = urllib.request.Request(url, data, {"Authorization": "Bearer " + token} if token else {})
    with urllib.request.urlopen(req, timeout=20) as r: return json.load(r)

def flow_hash(): return hashlib.sha256(FLOW.read_bytes()).hexdigest() if FLOW.exists() else ""

def yt_find(tag):
    form = {"grant_type": "refresh_token", **{k: os.environ["YT_" + k.upper()] for k in ("client_id", "client_secret", "refresh_token")}}
    tok = fetch("https://oauth2.googleapis.com/token", urllib.parse.urlencode(form).encode())["access_token"]
    api = lambda path, **kw: fetch("https://www.googleapis.com/youtube/v3/" + path + "?" + urllib.parse.urlencode(kw), token=tok)
    uploads = api("channels", part="contentDetails", mine="true")["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    for it in api("playlistItems", part="snippet", playlistId=uploads, maxResults=50)["items"]:
        if tag in it["snippet"]["title"]:
            vid = it["snippet"]["resourceId"]["videoId"]
            return vid, api("videos", part="status", id=vid)["items"][0]["status"]["privacyStatus"]

def verify(i, tries=20):
    set_status(i, "VERIFYING_PUBLICATION")
    found, why = None, "YouTube Data API not configured"
    if api_ready():
        for n in range(tries):
            try: found, why = yt_find("VQ-" + i[:8]), "video not found on the channel"
            except (OSError, KeyError, IndexError, ValueError) as e: why = f"API error: {e}"
            if found: break
            if n < tries - 1: time.sleep(30)
    if found: q("UPDATE jobs SET video_id=? WHERE id=?", found[0], i)
    ok = bool(found) and found[1] == "private"
    result = "verified private" if ok else f"visibility is {found[1]}: fix it manually" if found else "verification incomplete: " + why
    remember("publish_verification", result)
    if ok: remember("last_successful_job", time.strftime("%F %T")); remember("ready_flow", flow_hash())
    set_status(i, "COMPLETED" if ok else "FAILED", result)

def set_status(i, status, note=""):
    q("UPDATE jobs SET status=?, error=? WHERE id=?", status, note if status == "FAILED" else "", i)
    q("INSERT INTO events VALUES(?,?,?,?)", i, status, time.time(), note)

def find(project, i):
    r = q("SELECT * FROM jobs WHERE id=? AND project=?", i, project)
    if not r: raise ValueError("job not found")
    return r[0]

def view(j):
    return {"job_id": j["id"], "status": j["status"], "prompt": j["prompt"], "error": j["error"],
            "video_tag": "VQ-" + j["id"][:8],
            "video_url": f"https://youtu.be/{j['video_id']}" if j.get("video_id") else None, "history": q("SELECT status,at,note FROM events WHERE job=? ORDER BY at", j["id"])}

def public_url(u):
    p = urlsplit(u)
    if p.scheme != "https" or not p.hostname: return False
    try: return all(ipaddress.ip_address(x[4][0]).is_global for x in socket.getaddrinfo(p.hostname, 443))
    except OSError: return False

def create(project, prompt, duration=None, aspect_ratio="9:16", visibility="private", callback_url=""):
    prompt = str(prompt).strip()
    if not 0 < len(prompt) <= 2000: raise ValueError("prompt must be 1-2000 characters")
    if visibility != "private": raise ValueError("only private visibility is supported")
    if aspect_ratio != "9:16": raise ValueError("only 9:16 is supported")
    if callback_url and not public_url(callback_url): raise ValueError("callback_url must be public https")
    dup = q(f"SELECT * FROM jobs WHERE project=? AND prompt=? AND {ACTIVE}", project, prompt)
    if dup: return view(dup[0])
    if q("SELECT count(*) n FROM jobs WHERE project=? AND created>?", project, time.time() - 60)[0]["n"] >= 10:
        raise ValueError("rate limit: 10 jobs per minute")
    i = uuid.uuid4().hex
    q("INSERT INTO jobs(id,project,prompt,duration,status,error,callback,created) VALUES(?,?,?,?,'QUEUED','',?,?)", i, project, prompt, duration, callback_url, time.time())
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
        verify(i, tries=1)  # re-check only, never republishes
        threading.Thread(target=notify, args=(i,), daemon=True).start()
        return view(find(project, i))
    q("UPDATE jobs SET attempts=0 WHERE id=?", i); set_status(i, "QUEUED", "manual retry")
    return view(find(project, i))

# ---- device ----
def adb(*a, timeout=30):
    return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=timeout, check=True).stdout

def find_node(xml, pattern):
    for n in ET.fromstring(xml).iter("node"):
        for t in ([n.get("resource-id")] if pattern.startswith("id:") else [n.get("text"), n.get("content-desc")]):
            if t and re.search(pattern.removeprefix("id:"), t, re.I):
                x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
                return (x1 + x2) // 2, (y1 + y2) // 2

def screen():
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    return adb("shell", "cat", "/sdcard/ui.xml")

def wait_for(pattern, timeout, alive, dialogs=None):
    end = time.time() + timeout
    while time.time() < end:
        alive()
        try:
            hit = find_node(screen(), pattern)
            if hit: return hit
            close = dialogs and find_node(screen(), dialogs)
            if close: adb("shell", "input", "tap", str(close[0]), str(close[1]))
        except (subprocess.SubprocessError, ET.ParseError): pass  # animating or briefly disconnected
        time.sleep(3)
    raise RuntimeError(f"UI element not found: {pattern}")

def load_flow():
    f = json.loads(FLOW.read_text())
    if not f.get("calibrated"): raise RuntimeError("flow.json is not calibrated for your YouTube app")
    acts = [x for s in f["steps"] for x in s["actions"]]
    if not any("submits" in x for x in acts) or f["steps"][-1]["status"] != "PUBLISHING_PRIVATE":
        raise RuntimeError("flow.json is incomplete: run calibrate.py")
    return f

def run_job(j):
    i = j["id"]; flow = load_flow()
    def alive():
        if q("SELECT status FROM jobs WHERE id=?", i)[0]["status"] == "CANCELLED": raise InterruptedError
    values = {"prompt": j["prompt"], "tag": "VQ-" + i[:8], "duration": str(j["duration"] or "")}
    def fill(s, rx=False):
        for k, v in values.items(): s = s.replace("{%s}" % k, re.escape(v) if rx else v)
        return s
    set_status(i, "STARTING_EMULATOR")
    if os.getenv("AVD_NAME") and "\tdevice" not in adb("devices"):
        subprocess.Popen(["emulator", "-avd", os.environ["AVD_NAME"], "-no-window"])
    adb("wait-for-device", timeout=180)
    pkg = "com.google.android.youtube"
    if pkg not in adb("shell", "pm", "list", "packages", pkg): raise RuntimeError("YouTube app not installed")
    set_status(i, "OPENING_YOUTUBE")
    adb("shell", "am", "force-stop", pkg); adb("shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1")
    for step in flow["steps"]:
        alive(); set_status(i, step["status"])
        for a in step["actions"]:
            alive(); t = a.get("timeout", 30)
            if "tap" in a:
                if "submits" in a: q("UPDATE jobs SET submitted=1 WHERE id=?", i)
                x, y = wait_for(fill(a["tap"], True), t, alive, flow.get("dialogs")); adb("shell", "input", "tap", str(x), str(y))
            elif "see" in a: wait_for(fill(a["see"], True), t, alive, flow.get("dialogs"))
            elif "type" in a:  # ADBKeyBoard app: handles any language
                adb("shell", "am", "broadcast", "-a", "ADB_INPUT_B64", "--es", "msg", base64.b64encode(fill(a["type"]).encode()).decode())
    verify(i)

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

def work_once():
    if q("SELECT 1 FROM state WHERE k='paused' AND v='1'"): return False
    r = q("SELECT * FROM jobs WHERE status='QUEUED' ORDER BY created LIMIT 1")
    if not r: return False
    j = r[0]; i = j["id"]
    q("UPDATE jobs SET attempts=attempts+1 WHERE id=?", i)
    try: run_job(j)
    except InterruptedError: return True
    except Exception as e:
        log.exception("job %s", i)
        sent = q("SELECT submitted FROM jobs WHERE id=?", i)[0]["submitted"]
        if not sent and j["attempts"] < 1 and isinstance(e, subprocess.SubprocessError): set_status(i, "QUEUED", "retrying: " + str(e))
        else: set_status(i, "FAILED", str(e))
    if q("SELECT status FROM jobs WHERE id=?", i)[0]["status"] != "QUEUED": threading.Thread(target=notify, args=(i,), daemon=True).start()
    return True

def worker():
    lock = open(DATA / "worker.lock", "w"); fcntl.flock(lock, fcntl.LOCK_EX)  # one worker only
    recover()
    while True:
        try:
            if not work_once(): time.sleep(3)
        except Exception: log.exception("worker"); time.sleep(5)

def health():
    try: device = "\tdevice" in adb("devices", timeout=5)
    except (OSError, subprocess.SubprocessError): device = False
    try: load_flow(); flow = "ready"
    except Exception as e: flow = str(e)
    passed = bool(q("SELECT 1 FROM state WHERE k='ready_flow' AND v=?", flow_hash()))
    return {"engine_ready": device and flow == "ready" and api_ready() and passed, **{r["k"]: r["v"] for r in q("SELECT * FROM state WHERE k!='paused'")}, "api_verification": "configured" if api_ready() else "not configured", "engine": "online", "emulator_connected": device, "flow": flow,
            "paused": bool(q("SELECT 1 FROM state WHERE k='paused' AND v='1'")),
            "queued": q("SELECT count(*) n FROM jobs WHERE status='QUEUED'")[0]["n"],
            "processing": q(f"SELECT count(*) n FROM jobs WHERE {ACTIVE} AND status!='QUEUED'")[0]["n"]}

# ---- MCP + REST ----
mcp = FastMCP("ai-playground-engine", stateless_http=True, json_response=True, host="0.0.0.0")
def project_of(headers):
    p = KEYS.get(headers.get("authorization", "").removeprefix("Bearer "))
    if not p: raise PermissionError("invalid API key")
    return p
who = lambda ctx: project_of(ctx.request_context.request.headers)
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
        if act in ("pause", "resume"): q("INSERT OR REPLACE INTO state VALUES('paused',?)", "1" if act == "pause" else "0")
        else:
            project = q("SELECT project FROM jobs WHERE id=?", i)[0]["project"]
            {"cancel": cancel, "retry": retry}[act](project, i)
    except (ValueError, KeyError, IndexError) as e: return HTMLResponse(html.escape(str(e)), 400)
    return RedirectResponse("/", 303)

app = mcp.streamable_http_app()

if __name__ == "__main__":
    threading.Thread(target=worker, daemon=True).start()
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
