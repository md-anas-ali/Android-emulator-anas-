import os, tempfile, json, pathlib
d=tempfile.mkdtemp(); os.environ.update(CLIENT_KEYS="a:ka,b:kb",OPERATOR_KEY="op",DATA_DIR=d,FLOW_FILE=d+"/f.json")
from starlette.testclient import TestClient
import server as s
A={"Authorization":"Bearer ka"}; V="/api/v1/videos"
f={"calibrated":False,"steps":[{"status":"SUBMITTING_PROMPT","actions":[{"tap":"x","submits":True}]},{"status":"PUBLISHING_PRIVATE","actions":[]}]}; pathlib.Path(d,"f.json").write_text(json.dumps(f))
with TestClient(s.app,base_url="http://localhost:8000") as c:
    def new(p): return c.post(V+"/generate",json={"prompt":p},headers=A).json()["job_id"]
    i=new("cat"); assert new("cat")==i
    assert c.get(f"{V}/{i}",headers={"Authorization":"Bearer kb"}).status_code==400
    s.work_once(); assert "calibrated" in s.find("a",i)["error"]
    # fake device: exercises queue logic only, not YouTube
    f["calibrated"]=True; pathlib.Path(d,"f.json").write_text(json.dumps(f))
    s.adb=lambda *a,**k:"com.google.android.youtube"; s.wait_for=lambda *a:(1,1)
    n=new("eel"); s.work_once(); assert "incomplete" in s.find("a",n)["error"]
    s.api_ready=lambda:True; s.yt_find=lambda tag:("vid","private")
    j=new("dog"); s.work_once(); assert s.find("a",j)["status"]=="COMPLETED" and s.q("SELECT 1 FROM state WHERE k='ready_flow'")
    k=new("fox"); s.set_status(k,"GENERATING"); s.recover(); assert s.find("a",k)["status"]=="FAILED"
    assert c.get("/").status_code==401 and c.get("/",auth=("x","op")).status_code==200
    r=c.post("/mcp",headers={**A,"Accept":"application/json, text/event-stream"},json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"generate_video","arguments":{"prompt":"owl"}}}); assert "QUEUED" in r.text
print("ALL OK")
