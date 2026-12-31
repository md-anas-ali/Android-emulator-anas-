# Shared AI Playground engine (1 emulator, 1 account, 1 worker)

## Setup
1. Android SDK `adb`/`emulator` on PATH; create a Play Store AVD; set `AVD_NAME`.
2. In the emulator: install/update YouTube, sign in by hand once, check AI Playground exists for this account.
3. Install ADBKeyBoard and make it the active keyboard: `adb shell ime set com.android.adbkeyboard/.AdbIME`
4. Calibrate `flow.json`: walk the app by hand, run `adb shell uiautomator dump`, replace each pattern with real text/content-desc, then set `"calibrated": true`. Shipped labels are GUESSES.
5. Run:
       pip install -r requirements.txt
       export CLIENT_KEYS="projectA:long-secret" OPERATOR_KEY="another-secret"
       python server.py
   Put it behind HTTPS. Dashboard: `/`. Run one process only.

## API (Authorization: Bearer <key>)
POST /api/v1/videos/generate {prompt, duration?, aspect_ratio "9:16", visibility "private", callback_url?}
GET /api/v1/videos, /api/v1/videos/{id}; POST .../{id}/cancel, .../{id}/retry
GET /api/v1/health, /worker/status, /emulator/status
Webhook: `X-Signature` = HMAC-SHA256(body, your API key).

## MCP
URL `/mcp`, same Bearer header. Tools: generate_video, get_video_status, list_video_jobs,
cancel_video_job, retry_video_job, get_worker_status, get_emulator_status, get_engine_health.

## Testing
`python test.py` covers auth, queue, duplicates, restart recovery, dashboard and MCP with a fake device.
NOT tested: emulator, YouTube navigation, generation, private publishing, webhook delivery.

## Not done
Dashboard project/key/webhook management (keys come from env), engine start/stop and emulator restart buttons,
YouTube session check, video URL/ID capture, dialog handling, applying duration (add a flow step using {duration}),
MP4 download. The old manual upload page and /jobs routes are replaced.
Check YouTube's Terms: automating the app may not be permitted and could put the account at risk.

## Updating YouTube
Stop server.py, start the emulator, run `python update_youtube.py`. It saves an APK backup and UI dumps in `data/`.
The APK backup does not include the signed-in session or app data. No minimum version for AI Playground is published.

## Publish verification (required for COMPLETED)
Enable YouTube Data API v3, create an OAuth client, authorize the channel with scope `youtube.readonly`, then set
YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN. Without them jobs end FAILED "verification incomplete".
While the OAuth app is in "Testing", Google expires refresh tokens after 7 days.
`update_youtube.py` now saves XML + screenshots in `data/debug/`; these may show account details.

## Test report
Passed: test.py (fake device and fake API). Not run: everything on a real emulator or real YouTube.

## Calibration (replaces the manual selector editing above)
1. `python update_youtube.py`  2. `python calibrate.py` (this makes a real video; publish it Private)
3. Start server.py and send one test job. "Engine Ready" needs: emulator connected, recorded flow, API configured,
and a job verified private with that exact flow.json. Recording again resets it.
