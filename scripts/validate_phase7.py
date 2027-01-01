import os,sys,tempfile,json
from pathlib import Path
from fastapi.testclient import TestClient
from backend.main import create_app
root=Path.cwd().parent
os.environ.update(RAAHI_PUBLIC_DEMO="0", RAAHI_PRIVATE_ACCESS="0",RAAHI_OFFLINE_DEMO="1",RAAHI_GPS_ENABLED="0",RAAHI_REGIONAL_DATA_DIR=str(root/"amazon-phase2"/"data"),RAAHI_AMAZON_RISK_DIR=str(root/"amazon-phase4"/"final"),RAAHI_AMAZON_ROUTING_DIR=str(root/"amazon-phase5"))
regions=sys.argv[1:]
with tempfile.TemporaryDirectory() as tmp:
 with TestClient(create_app(Path(tmp)/"phase7.sqlite")) as c:
  def get(path):
   r=c.get("/api/v1"+path); assert r.status_code==200,(path,r.status_code); return r.json()
  old=None
  for city in regions:
   r=c.post("/api/v1/regions/"+city+"/load"); assert r.status_code==200,(city,r.status_code)
   h=get("/health")
   assert h["region"]["id"]==city
   if old:
    assert c.get("/api/v1/customer/track/"+old).status_code==404
   sim=get("/sim/state")
   assert sim["batch_id"]==h["active_batch_id"]
   assert sim["metrics"]["total_orders"]==h["order_count"]
   get("/orders"); get("/riders/assignments"); get("/plans/compare"); get("/business/roi")
   ev=get("/risk/amazon-evidence")
   assert ev["batch_id"]==h["active_batch_id"]
   if city.startswith("bengaluru"): assert not ev.get("screening")
   else: assert ev.get("screening"),ev.get("screening_reason")
   tokens=get("/customer/tokens")["tokens"]; old=tokens[0]["token"]; get("/customer/track/"+old)
   print(json.dumps({"region":city,"orders":h["order_count"],"screened":len((ev.get("screening") or {}).get("rows",[])),"checked":"orders, routes, rider, ROI, risk, simulator, customer", "token_isolation":True}),flush=True)
