"""Chronological whole-event research replay; never promotes Telegram signals."""
import json
import math
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from learning_model import solve

rows=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))['rows']
seen=set();samples=[]
for row in sorted(rows,key=lambda r:(r['sent_at'],r['id'])):
    p=row['payload'];s=p['signal'];e=p.get('entry_state') or {};r=row.get('result') or {}
    key=(p['event'],s['target'],s.get('period'))
    if key in seen:continue
    seen.add(key)
    if s['target']!='quarter' or r.get('state') not in ('won','lost') or r.get('evidence',{}).get('basis')=='primary_threshold_crossed':continue
    periods=e.get('period_scores') or [];q=s.get('period');elapsed=e.get('period_elapsed_seconds');length=e.get('period_length_seconds')
    if not isinstance(q,int) or len(periods)<q or not all(isinstance(v,list) and len(v)==2 and all(isinstance(x,(int,float)) for x in v) for v in periods[:q]):continue
    if not isinstance(elapsed,(int,float)) or not isinstance(length,(int,float)) or not 0<elapsed<length:continue
    current=sum(periods[q-1]);prior=[sum(v) for v in periods[:q-1]];left=(length-elapsed)/60
    rate=current/(elapsed/60);history=sum(prior)/(len(prior)*length/60) if prior else rate
    last=prior[-1]/(length/60) if prior else rate
    baseline=(.5+sum(prior)+current)/(len(prior)*length/60+elapsed/60)*left
    # Predict a correction to observed-rate baseline. No bookmaker line in inputs.
    x=[1,left/5,baseline/30,(rate-history)*left/20,(last-history)*left/20,(q-2)/2]
    samples.append(dict(event=p['event'],x=x,current=current,baseline=baseline,actual=r['total'],line=s['line']))
games=list(dict.fromkeys(r['event'] for r in samples));a=int(len(games)*.6);b=int(len(games)*.8)
parts=[[r for r in samples if r['event'] in set(g)] for g in (games[:a],games[a:b],games[b:])]
if any(len({r['event'] for r in part})<10 for part in parts):raise SystemExit('Insufficient whole-event partitions')
train,cal,test=parts;n=6;counts={g:sum(r['event']==g for r in train) for g in games[:a]}
matrix=[[0.0]*n for _ in range(n)];rhs=[0.0]*n
for r in train:
    weight=1/counts[r['event']];y=r['actual']-r['current']-r['baseline']
    for i in range(n):
        rhs[i]+=weight*r['x'][i]*y
        for j in range(n):matrix[i][j]+=weight*r['x'][i]*r['x'][j]
for i in range(n):matrix[i][i]+=5 if i else .01
weights=solve(matrix,rhs)
def center(r):return r['current']+max(0,r['baseline']+sum(w*x for w,x in zip(weights,r['x'])))
errors=[r['actual']-center(r) for r in cal]
def metrics(part,challenger):
    values=[]
    for r in part:
        c=center(r) if challenger else r['current']+r['baseline']
        direction=c>r['line'];actual=r['actual']>r['line']
        values.append((abs(c-r['actual']),c-r['actual'],int(direction==actual)))
    return dict(records=len(part),games=len({r['event'] for r in part}),mae=sum(v[0] for v in values)/len(values),bias=sum(v[1] for v in values)/len(values),direction_accuracy=sum(v[2] for v in values)/len(values))
report=dict(status='shadow',calibrated=False,automatic_priority_enabled=False,weights=weights,calibration_errors=errors,
    method='Fixed ridge=5, whole-event balanced residual correction; chronological 60/20/20 split',
    partition_games=[len({r['event'] for r in part}) for part in parts],
    calibration={name:metrics(cal,flag) for name,flag in [('baseline',False),('challenger',True)]},
    holdout={name:metrics(test,flag) for name,flag in [('baseline',False),('challenger',True)]},
    limitation='Selected delivered signals; not independently sampled games or validated league coverage. Holdout is consumed by this experiment.')
rejections=[]
for partition in ('calibration','holdout'):
    base=report[partition]['baseline'];candidate=report[partition]['challenger']
    if candidate['games']<50:rejections.append(partition+': fewer than 50 events; research policy minimum')
    if candidate['mae']>=base['mae']:rejections.append(partition+': no MAE improvement')
    if candidate['direction_accuracy']<=base['direction_accuracy']:rejections.append(partition+': no direction accuracy improvement')
report['promotion_review']={'eligible':False,'rejections':rejections,
    'requires':'New untouched prospective events, per-league support and probability calibration before deployment'}
Path(sys.argv[2]).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k not in ('weights','calibration_errors')},ensure_ascii=True,indent=2))
