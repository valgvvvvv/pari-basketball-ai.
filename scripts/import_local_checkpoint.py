"""Import migration checkpoint once; refuse to overwrite live local state."""
import gzip
import json
from pathlib import Path
import sys

source=Path(sys.argv[1]);target=Path(__file__).resolve().parents[1]/'.local-runtime'/'lifecycle.json.gz'
if target.exists():raise SystemExit('Existing local checkpoint retained')
state=json.loads(source.read_text(encoding='utf-8'))
if state.get('schema')!=1 or not isinstance(state.get('rows'),list):raise SystemExit('Unsupported checkpoint')
target.parent.mkdir(exist_ok=True)
with gzip.open(target,'wt',encoding='utf-8') as f:json.dump(state,f,ensure_ascii=False,allow_nan=False)
print('Local checkpoint imported:',len(state['rows']),'receipts;',len(state.get('audit_batch',{}).get('events',{})),'audit events')
