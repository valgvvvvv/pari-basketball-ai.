"""Local receipt audit; no fitting or rewriting historical decisions."""
import csv
import json
import sys
from collections import defaultdict, Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import signal_review

src, out = map(Path, sys.argv[1:3])
out.mkdir(parents=True, exist_ok=True)
rows = sorted(json.loads(src.read_text(encoding='utf-8'))['rows'], key=lambda r:(r['sent_at'],r['id']))
first = {}
records = []
groups = defaultdict(list)
for row in rows:
    p = row['payload']; s = p['signal']; e = p.get('entry_state') or {}; result = row.get('result') or {}
    key = signal_review.opportunity(row); initial = key not in first
    first.setdefault(key, row)
    current = None
    periods = e.get('period_scores') or []
    period = s.get('period')
    if s['target']=='match' and isinstance(e.get('score'),list): current=sum(e['score'])
    elif isinstance(period,int) and 0<period<=len(periods): current=sum(periods[period-1])
    state = signal_review.verified_state(row)
    total = result.get('total') if state in ('won','lost','push') else None
    margin = ((total-s['line'])*(1 if s['direction']=='ТБ' else -1)) if total is not None else None
    basis = (result.get('evidence') or {}).get('basis')
    quality = e.get('statistics_quality') or {}
    missing = (quality.get('learning_model_inputs') or {}).get('missing_inputs')
    issues = []
    if not e: issues.append('Нет снимка входа')
    if missing: issues.append('Неполная статистика: '+', '.join(missing))
    if s.get('calibrated') is not True: issues.append('Вероятность не калибрована')
    if basis=='primary_threshold_crossed': issues.append('Порог пересечён; тотал не окончательный')
    if total is not None and abs(total-s['line'])<=2: issues.append('Исход в пределах 2 очков от линии')
    if 'overtime' in s.get('reasonCodes',[]): issues.append('Несовместимость ОТ')
    for kind,value in [('direction',s['direction']),('period',period),('model',s.get('modelVersion')),('review',(p.get('delivery_review') or {}).get('reason'))]:
        if initial: groups[f'{kind}:{value}'].append(row)
    records.append(dict(time_msk=datetime.fromtimestamp(row['sent_at'],timezone(timedelta(hours=3))).isoformat(),event=p['event'],teams=p['teams'],first=initial,target=s['target'],period=period,direction=s['direction'],line=s['line'],probability=s.get('probability'),entry_total=current,elapsed=s.get('elapsedSeconds'),result=state,result_total=total,margin=margin,remaining_points=total-current if total is not None and current is not None else None,basis=basis,issues='; '.join(issues),cause='Механизм требует PBP/последующих снимков; итог сам по себе причину не доказывает'))
with (out/'all_signals.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.DictWriter(f,fieldnames=records[0]);w.writeheader();w.writerows(records)
summary={'scope':signal_review.summarize(rows),'groups':{k:signal_review.stats(v) for k,v in groups.items()},'entry_snapshots':sum(bool(r['payload'].get('entry_state')) for r in rows),'first_entry_snapshots':sum(bool(r['payload'].get('entry_state')) for r in first.values()),'result_basis':dict(Counter((r.get('result') or {}).get('evidence',{}).get('basis','pending') for r in rows))}
(out/'details.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(summary,ensure_ascii=True))
