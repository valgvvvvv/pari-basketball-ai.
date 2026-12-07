"""Owner-only local checkpoint/ack access; no credentials on command line."""
import argparse
import gzip
import hashlib
import hmac
import json
import os
from pathlib import Path
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[1];RUNTIME=ROOT/'.local-runtime'
p=argparse.ArgumentParser();p.add_argument('action',choices=['checkpoint','ack']);p.add_argument('--generation',type=int);p.add_argument('--commit');p.add_argument('--report',type=Path);a=p.parse_args()
config=json.loads((RUNTIME/'settings.json').read_text(encoding='utf-8'))
state={}
if a.action=='ack':
    if a.generation is None or not a.commit or not a.report:raise SystemExit('Generation, verified commit and report required')
    state.update(schema=1,rows=[])
    state['audit_ack']={'generation':a.generation,'deployed_commit':a.commit,'report_digest':hashlib.sha256(a.report.read_bytes()).hexdigest()}
body=gzip.compress(json.dumps({'owner':str(config['SIGNAL_CHAT_ID']),'state':state}).encode())
stamp=str(int(time.time()));signature=hmac.new(config['SIGNAL_BOT_TOKEN'].encode(),stamp.encode()+b'.'+body,hashlib.sha256).hexdigest()
request=urllib.request.Request('http://127.0.0.1:8765/internal/signals/lifecycle',data=body,headers={'Content-Type':'application/json','Content-Encoding':'gzip','X-Signal-Timestamp':stamp,'X-Signal-Signature':signature},method='POST')
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open(request,timeout=60) as response:result=json.loads(response.read())
if result.get('schema')!=1:raise SystemExit('Invalid local checkpoint')
target=RUNTIME/'lifecycle.json.gz';temp=RUNTIME/'lifecycle.control.tmp'
with gzip.open(temp,'wt',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,allow_nan=False)
os.replace(temp,target)
batch=result.get('audit_batch')or{}
print(json.dumps({'receipts':len(result.get('rows',[])),'generation':batch.get('generation'),'selected':len(batch.get('events',{})),'action':a.action}))
