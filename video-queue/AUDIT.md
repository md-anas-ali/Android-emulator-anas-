# Bot Detection Audit ও Reliability রিপোর্ট

লক্ষ্য detection এড়ানো নয়। লক্ষ্য নিরাপদ ও নির্ভরযোগ্য চলা। কোনো কোড automation লুকায় না।

**সবচেয়ে বড় ঝুঁকি:** YouTube-এর Terms অনুমতি ছাড়া automated উপায়ে service ব্যবহার সীমিত করে। UI automation-এ অ্যাকাউন্ট
restrict হতে পারে, আর কোনো module এই ঝুঁকি দূর করে না। বৈধ বিকল্প: নিজের তৈরি ভিডিও official YouTube Data API দিয়ে upload।
AI Playground-এর কোনো ব্যবহার অনুমোদিত কি না, তা Terms দেখে মালিককে ঠিক করতে হবে।

YouTube-এর detection নিয়ম প্রকাশ্য নয়, তাই নিচের গুরুত্ব আমাদের engineering মূল্যায়ন।

| # | বিষয় ও কী পরীক্ষা হলো | আগে যা ছিল (সমস্যা) | গুরুত্ব | সমাধান (module) | Test |
|---|---|---|---|---|---|
|1| অস্বাভাবিক গতি: submit হার | শুধু API-তে ১০ job/মিনিট; YouTube-এ কোনো সীমা নেই | উচ্চ | `ratelimit.py`: ঘণ্টা, দিন ও gap সীমা | unit |
|2| পুনরাবৃত্তি: একই prompt, বারবার ব্যর্থতা | শুধু চলমান job-এ duplicate ধরা হতো, race ছিল | উচ্চ | lock, ২৪ ঘণ্টার duplicate বাধা, `anomaly.py` | unit, integration |
|3| Fixed timing | সব অপেক্ষা ৩ সেকেন্ড | মাঝারি | `ui.py`: state দেখে অপেক্ষা, প্রতি action-এ আলাদা config; random delay নেই | unit |
|4| Device fingerprint | কোনো তথ্য দেখা হতো না | তথ্যমূলক | `device.py`: শুধু সত্য রিপোর্ট; emulator পরিচয় অপরিবর্তিত | emulator (চলেনি) |
|5| Network | সংযোগ যাচাই ছিল না | মাঝারি | `network.py`: host ও emulator যাচাই; proxy নেই | unit |
|6| Touch interaction | disabled বা অদৃশ্য element-এও tap; ফল যাচাই নেই; dialog অন্ধভাবে বন্ধ | উচ্চ | `ui.py`: stable ও enabled হলে tap, পরে state যাচাই, `ui_log` | unit |
|7| Session | sign-out ধরা হতো না | উচ্চ | `session.py`: pause | unit |
|8| Server-side request | API call-এর log নেই; quota error-এও চেষ্টা চলত | মাঝারি | `api_audit.py`: log, quota হলে ১ ঘণ্টা বন্ধ | unit |
|9| Android integrity | boot শেষ কি না দেখা হতো না | মাঝারি | `device.py`, `safety.py`। Play Integrity পরীক্ষা হয়নি, bypass করা হবে না | unit |
|10| Emulator compatibility | version বদলালেও পুরোনো flow চলত | উচ্চ | `compat.py`: API level, keyboard, app version | unit |
|11| UI বনাম API | API ছাড়াও generate করে পরে FAILED; upload rejected কি না দেখা হতো না | উচ্চ | আগে API বাধ্যতামূলক, পরে title, status, privacy মিলানো | unit, integration |
|12| Account security | CAPTCHA বা warning চিনত না | গুরুতর | `account.py`, `intervention.py`: কিছু না ছুঁয়ে pause | unit, integration |

## অন্য যে bug ঠিক হলো
- `uiautomator dump` ব্যর্থ হলে আগের screen-এর XML পড়া হতে পারত (ভুল tap)।
- Element না পাওয়া গেলেও job "submitted" চিহ্নিত হতো।
- Cancel করা job আবার চালু status পেতে পারত।
- Manual retry-তে বদলে যাওয়া flow "ready" হিসেবে চিহ্নিত হতে পারত।
- Retry সাথে সাথে হতো; এখন ৩০ ও ১২০ সেকেন্ড পরে, সর্বোচ্চ ৩ বার, submit-এর পরে কখনো না (`retry.py`)।

## খোলা ঝুঁকি (এবার বদলানো হয়নি)
- `emulator.yml` / `run.sh`: ফোনের remote screen public tunnel-এ খোলে, encrypted link public release-এ থাকে। দুর্বল `VNC_PASSWORD`
  offline-এ অনুমান করা সম্ভব। সেভ করা ফোনে signed-in অ্যাকাউন্ট থাকে। লম্বা random password দিন বা private repo করুন।
- `cloudflared` latest এবং action tag দিয়ে নেওয়া হয়, pin করা নয়।
- এই workflow-এর engine mode-এ `server.py` শুধু run চলাকালীন চলে। সবসময় চালু রাখতে আলাদা স্থায়ী host লাগবে।
- Challenge ও sign-in চেনা text pattern-নির্ভর (ইংরেজি ও সামান্য বাংলা)। আসল screen দিয়ে যাচাই দরকার।
- ভিডিও বা animation চলা screen-এ `uiautomator dump` বারবার ব্যর্থ হতে পারে।
- Webhook URL যাচাই ও পাঠানোর মাঝে DNS বদলানোর ঝুঁকি আছে; operator login-এ চেষ্টা সীমা নেই।

## Test ফলাফল
| ধরন | ফল |
|---|---|
| Unit ও error simulation (`test_guard.py`) | ১৮টি PASSED |
| Integration ও simulated end-to-end (`test.py`, fake device ও fake API) | PASSED |
| Emulator test (`test_emulator.py`) | **চালানো হয়নি** |
| আসল end-to-end (YouTube generate, private publish, verify) | **চালানো হয়নি** |

সব module-এর emulator ও আসল end-to-end test বাকি। `flow.json` এখনো calibrate করা নয়, তাই এই অবস্থায় engine ভিডিও বানাবে না।
