"""Run a dispatched batch of prompts (video-1..video-10), notify Repo 1 after each, and stop the Action when done."""
import json, os, pathlib, random, time, urllib.error, urllib.request

PORT = os.getenv("PORT", "8000")
API = f"http://127.0.0.1:{PORT}"
DONE_FILE = pathlib.Path("/tmp/batch_done")
KEY_FILE = pathlib.Path(os.getenv("DATA_DIR", str(pathlib.Path.home() / ".android/avd/test.avd/engine"))) / "key"


def load_key():
    for _ in range(60):
        if KEY_FILE.exists() and KEY_FILE.read_text().strip():
            return KEY_FILE.read_text().strip()
        time.sleep(2)
    raise RuntimeError("Engine key file not found")


def engine_req(method, path, key, body=None):
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def notify_cartoon_repo(callback_repo, token, payload):
    if not callback_repo or not token:
        print("Callback skipped (missing callback_repo or CARTOON_REPO_TOKEN)", flush=True)
        return
    url = f"https://api.github.com/repos/{callback_repo}/dispatches"
    body = {"event_type": "video-uploaded", "client_payload": payload}
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "android-emulator-engine",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"Notified {callback_repo}: HTTP {r.status} -> {payload.get('message')}", flush=True)
    except urllib.error.HTTPError as e:
        print(f"Notify failed ({e.code}): {e.read().decode(errors='replace')[:300]}", flush=True)
    except Exception as e:
        print(f"Notify error: {e}", flush=True)


def wait_for_engine(key):
    for _ in range(60):
        try:
            engine_req("GET", "/api/v1/health", key)
            return True
        except Exception:
            time.sleep(3)
    return False


def main():
    raw = os.getenv("BATCH_JSON", "").strip()
    if not raw:
        return
    batch = json.loads(raw)
    prompts = batch.get("prompts") or []
    callback_repo = batch.get("callback_repo") or os.getenv("CARTOON_REPO", "")
    token = os.getenv("CARTOON_REPO_TOKEN", "").strip()
    batch_id = batch.get("batch_id") or str(int(time.time()))

    if not prompts:
        print("Empty batch; finishing immediately", flush=True)
        DONE_FILE.write_text("empty")
        return

    key = load_key()
    if not wait_for_engine(key):
        print("Engine API did not come online", flush=True)
        DONE_FILE.write_text("engine_offline")
        return

    total = len(prompts)
    print(f"Starting batch {batch_id} with {total} video(s)", flush=True)

    for idx, item in enumerate(prompts, start=1):
        name = item.get("name") or f"video-{idx}"
        prompt_text = str(item.get("prompt") or "").strip()
        if not prompt_text:
            continue
        job = engine_req("POST", "/api/v1/videos/generate", key, {
            "prompt": prompt_text,
            "label": name,
        })
        job_id = job["job_id"]
        print(f"[{idx}/{total}] Queued {name} ({job_id})", flush=True)

        # Wait until terminal state (up to 35 min per video)
        deadline = time.time() + 2100
        status = job.get("status", "QUEUED")
        while time.time() < deadline:
            time.sleep(15)
            try:
                cur = engine_req("GET", f"/api/v1/videos/{job_id}", key)
            except Exception as e:
                print(f"Poll error for {name}: {e}", flush=True)
                continue
            status = cur.get("status", status)
            if status in ("COMPLETED", "FAILED", "CANCELLED"):
                job = cur
                break

        ok = status == "COMPLETED"
        msg = (
            f"আমার {idx}ম prompt, {name} কাজ হয়েছে"
            if ok
            else f"আমার {idx}ম prompt, {name} সম্পন্ন হয়নি ({status})"
        )
        notify_cartoon_repo(callback_repo, token, {
            "batch_id": batch_id,
            "index": idx,
            "total": total,
            "name": name,
            "job_id": job_id,
            "video_tag": job.get("video_tag", ""),
            "video_url": job.get("video_url"),
            "status": status,
            "error": job.get("error", ""),
            "message": msg,
            "batch_done": idx == total,
        })
        if idx < total:
            gap = random.randint(81, 239)  # random gap within 4 minutes
            print(f"Waiting {gap}s before starting next video...", flush=True)
            time.sleep(gap)

    print(f"Batch {batch_id} finished! Signaling emulator Action to shut down.", flush=True)
    DONE_FILE.write_text("done")


if __name__ == "__main__":
    main()
