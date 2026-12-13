"""Single-instance local host with durable Telegram checkpoint and bounded logs."""
import atexit
import gzip
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import threading
import time
import subprocess

ROOT=Path(__file__).resolve().parents[1]
RUNTIME=ROOT/'.local-runtime'
RUNTIME.mkdir(exist_ok=True)
os.chdir(ROOT)
sys.path.insert(0,str(ROOT))
lock=(RUNTIME/'server.lock').open('a+b')
if os.name=='nt':
    import msvcrt
    lock.seek(0);lock.write(b'1');lock.flush();lock.seek(0)
    try: msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError: raise SystemExit(0)

logger=logging.getLogger('local-console');logger.setLevel(logging.INFO);logger.propagate=False
handler=RotatingFileHandler(RUNTIME/'server.log',maxBytes=2_000_000,backupCount=3,encoding='utf-8')
handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'));logger.addHandler(handler)
class LogStream:
    def write(self,text):
        text=text.strip()
        if text: logger.info(text)
    def flush(self): handler.flush()
    def isatty(self): return False
sys.stdout=sys.stderr=LogStream()

settings=RUNTIME/'settings.json'
if not settings.exists():
    logger.error('Local Telegram settings missing; startup stopped')
    raise SystemExit(2)
config=json.loads(settings.read_text(encoding='utf-8'))
for key in ('SIGNAL_BOT_TOKEN','SIGNAL_CHAT_ID'):
    if not config.get(key):raise SystemExit('Missing Telegram setting')
    os.environ[key]=str(config[key])
os.environ.update(SIGNAL_SERVER_ENABLED='1',SIGNAL_EXPERIMENTAL_ENABLED='1',
    SIGNAL_STATE_PATH=str(RUNTIME/'delivery.sqlite3'),
    SIGNAL_LIFECYCLE_PATH=str(RUNTIME/'lifecycle.sqlite3'),
    LEARNING_STATE_PATH=str(RUNTIME/'learning.sqlite3'),
    FORECAST_JOURNAL_PATH=str(RUNTIME/'forecasts.sqlite3'),
    PARI_LOCAL_MODE='1',SIGNAL_SITE_CALCULATIONS_ENABLED=str(config.get('SIGNAL_SITE_CALCULATIONS_ENABLED','0')))
os.environ['RENDER_GIT_COMMIT']=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
import signal_lifecycle
import signal_audit_buffer
import server_signals
import uvicorn

checkpoint=RUNTIME/'lifecycle.json.gz'
if not checkpoint.exists():
    logger.error('Migration checkpoint missing; no duplicate-prone first start allowed')
    raise SystemExit(3)
with gzip.open(checkpoint,'rt',encoding='utf-8') as f:state=json.load(f)
signal_lifecycle.import_state(state)
server_signals.STATUS['restored_journal_receipts']=server_signals.restore_journal_receipts()
server_signals.STATUS['saved_result_recovery']=signal_lifecycle.reconcile_saved_results()
server_signals.STATUS['checkpoint_ready']=True
server_signals.STATUS['local_mode']=True
stop=threading.Event()
def save():
    state=signal_lifecycle.export_state()
    temp=checkpoint.with_suffix('.tmp')
    with gzip.open(temp,'wt',encoding='utf-8',compresslevel=1) as f:json.dump(state,f,ensure_ascii=False,allow_nan=False)
    os.replace(temp,checkpoint)
def persist_loop():
    while not stop.wait(20):
        try:save()
        except Exception as exc:logger.error('Local checkpoint save failed: %s',type(exc).__name__)
threading.Thread(target=persist_loop,daemon=True,name='checkpoint-save').start()
def finish():
    stop.set()
    try:save()
    except Exception as exc:logger.error('Shutdown checkpoint failed: %s',type(exc).__name__)
atexit.register(finish)
logger.info('Local service starting on loopback; Telegram checkpoint restored')
uvicorn.run('server:app',host='127.0.0.1',port=8765,log_level='warning',access_log=False)
