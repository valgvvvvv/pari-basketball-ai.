"""Bounded outcome feedback for local prompts; no model-weight updates or match archive."""
import copy
import json
import math
import os
from pathlib import Path
import threading
import time

_LOCK=threading.RLock()
_PATH=None
_STATE={'schema':1,'pending':{},'recent':[],'aggregates':{},'reviewed_periods':0,'expired':0}


def number(v):return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)


def configure(path):
    global _PATH
    with _LOCK:
        target=Path(path)
        if target.exists():
            if target.stat().st_size>256000:raise ValueError('Experience file exceeds bounded size')
            value=json.loads(target.read_text(encoding='utf-8'))
            if value.get('schema')!=1 or not isinstance(value.get('pending'),dict) or not isinstance(value.get('recent'),list):
                raise ValueError('Invalid experience schema')
            _STATE.update(value)
            _STATE['pending']=dict(list(_STATE['pending'].items())[-80:]);_STATE['recent']=_STATE['recent'][-60:]
        _PATH=target


def _save():
    if _PATH is None:return
    _PATH.parent.mkdir(parents=True,exist_ok=True)
    packed=json.dumps(_STATE,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    if len(packed.encode())>256000:raise ValueError('Bounded experience overflow')
    temp=_PATH.with_suffix('.tmp');temp.write_text(packed,encoding='utf-8');os.replace(temp,_PATH)


def phase(c):
    elapsed=c['period_length_seconds']-c['remaining_seconds']
    return 'early' if elapsed<c['period_length_seconds']*.3 else 'late' if c['remaining_seconds']<=c['period_length_seconds']*.2 else 'middle'


def register(context,answer):
    if not number(answer.get('expected_total')) or context['remaining_seconds']<=0:return False
    key=context['event_id']+':'+str(context['period'])
    with _LOCK:
        if key in _STATE['pending'] or any(r['key']==key for r in _STATE['recent']):return False
        row={'key':key,'event_id':context['event_id'],'period':context['period'],'count':context['period_count'],
            'length':context['period_length_seconds'],'phase':phase(context),'league':str(context.get('league')or'')[:120],
            'remaining_seconds':context['remaining_seconds'],'current_period_points':context.get('current_period_points'),
            'teams':context.get('teams'),'start_time':context.get('start_time'),'captured_at':context['source_time'],
            'generated_at':answer['generated_at'],'expected':answer['expected_total'],'line':context.get('line'),
            'outlook':answer.get('outlook'),'baseline':context['base'].get('center'),
            'missing':context.get('missing',[]),'model':answer.get('model')}
        if len(_STATE['pending'])>=80:
            _STATE['pending'].pop(next(iter(_STATE['pending'])));_STATE['expired']+=1
        _STATE['pending'][key]=row;_save();return True


def _close(key,pair,confirmed_at,basis):
    row=_STATE['pending'][key]
    if not number(confirmed_at) or confirmed_at<row['generated_at']:return False
    if not isinstance(pair,list) or len(pair)!=2 or not all(number(v) and v>=0 and int(v)==v for v in pair):return False
    actual=sum(pair);error=actual-row['expected']
    won=None
    if number(row.get('line')) and actual!=row['line'] and row.get('outlook') in ('over','under'):
        won=(actual>row['line'])==(row['outlook']=='over')
    result={**row,'actual':actual,'error':round(error,3),'confirmed_at':confirmed_at,'basis':basis,'won':won}
    bucket=f"{row['count']}x{row['length']}:Q{row['period']}:{row['phase']}:{row['league']}"
    a=_STATE['aggregates'].setdefault(bucket,{'n':0,'sum_error':0.,'sum_absolute_error':0.,'baseline_n':0,'baseline_absolute_error':0.})
    a['n']+=1;a['sum_error']+=error;a['sum_absolute_error']+=abs(error)
    if number(row.get('baseline')):a['baseline_n']+=1;a['baseline_absolute_error']+=abs(actual-row['baseline'])
    while len(_STATE['aggregates'])>64:_STATE['aggregates'].pop(next(iter(_STATE['aggregates'])))
    _STATE['recent']=(_STATE['recent']+[result])[-60:];_STATE['pending'].pop(key);_STATE['reviewed_periods']+=1
    return True


def observe(events,checked_at,settled_rows=()):
    import signal_lifecycle as life
    from signal_review import verified_state
    by_id={str(e.get('id')):{**e,'feed_checked_at_utc':checked_at} for e in events}
    changed=False
    with _LOCK:
        for key,row in list(_STATE['pending'].items()):
            if time.time()-row['generated_at']>48*3600:
                _STATE['pending'].pop(key);_STATE['expired']+=1;changed=True;continue
            event=by_id.get(row['event_id'])
            if not event:continue
            origin={'team1':(row.get('teams')or[None,None])[0],'team2':(row.get('teams')or[None,None])[1]}
            target='half' if row['count']==2 else 'quarter'
            forecast={'sent_at':row['generated_at'],'payload':{'event':row['event_id'],'origin':origin,'signal':{'target':target,'period':row['period']}}}
            evidence=life.completed_period(forecast,event)
            if evidence:
                changed=_close(key,evidence['score'],life.stamp(evidence['observed_at']),evidence['basis']) or changed
        for receipt in settled_rows:
            if verified_state(receipt) not in ('won','lost','push'):continue
            result=receipt['result'];evidence=result.get('evidence')or{}
            if evidence.get('basis')=='primary_threshold_crossed':continue
            p=receipt['payload'];key=str(p['event'])+':'+str(p['signal'].get('period'))
            row=_STATE['pending'].get(key)
            if not row or p['signal'].get('target')!=('half' if row['count']==2 else 'quarter'):continue
            o=p.get('origin')or{}
            if row.get('start_time') and o.get('start_time')!=row['start_time']:continue
            if [o.get('team1'),o.get('team2')]!=row.get('teams'):continue
            observed=evidence.get('observed_at')or evidence.get('observed_at_utc')
            try:confirmed=life.stamp(observed)
            except (ValueError,TypeError):continue
            changed=_close(key,result['score'],confirmed,evidence['basis']) or changed
        if changed:_save()
    return changed


def existing_outcomes():
    """Use existing verified receipt storage only; never create another database."""
    location=os.environ.get('SIGNAL_LIFECYCLE_PATH')
    with _LOCK:ids=list({r['event_id'] for r in _STATE['pending'].values()})
    if not ids or not location or not Path(location).is_file():return []
    import signal_lifecycle as life
    db=life.connect()
    try:
        query="SELECT payload,result FROM messages WHERE result IS NOT NULL AND json_extract(payload,'$.event') IN ("+','.join('?' for _ in ids)+')'
        return [{'payload':json.loads(p),'result':json.loads(r)} for p,r in db.execute(query,ids)]
    finally:db.close()


def bootstrap_receipts():
    """Recover actual saved LLM forecasts only; do not reconstruct imaginary predictions."""
    location=os.environ.get('SIGNAL_LIFECYCLE_PATH')
    if not location or not Path(location).is_file():return 0
    import signal_lifecycle as life
    from signal_review import verified_state
    db=life.connect()
    try:
        rows=[{'payload':json.loads(p),'result':json.loads(r) if r else None} for p,r in db.execute(
            "SELECT payload,result FROM messages WHERE json_extract(payload,'$.ai_at_send') IS NOT NULL OR json_extract(payload,'$.ai_followup') IS NOT NULL ORDER BY sent_at DESC LIMIT 200")]
    finally:db.close()
    forecasts=[]
    for row in rows:
        p=row['payload'];o=p.get('origin')or{};s=p['signal']
        if s.get('target') not in ('quarter','half'):continue
        for r in (p.get('ai_at_send'),p.get('ai_followup')):
            if not r or r.get('status')!='shadow' or r.get('period')!=s.get('period') or not all(number(r.get(k)) for k in ('source_time','generated_at','remaining_seconds')):continue
            count=o.get('period_count');length=o.get('period_length_seconds')or s.get('periodLengthSeconds')
            if count not in (2,4) or not number(length) or length<=0 or not 0<r['remaining_seconds']<=length:continue
            if row.get('result'):
                if verified_state(row) not in ('won','lost','push'):continue
                ev=row['result'].get('evidence')or{}
                try:observed=life.stamp(ev.get('observed_at')or ev.get('observed_at_utc'))
                except (ValueError,TypeError):continue
                if observed<r['generated_at']:continue
            c={'event_id':str(p['event']),'period':s['period'],'period_count':count,'period_length_seconds':length,
                'remaining_seconds':r['remaining_seconds'],'league':o.get('league'),'teams':[o.get('team1'),o.get('team2')],
                'start_time':o.get('start_time'),'source_time':r['source_time'],'line':r.get('line'),'base':{'center':None},'missing':s.get('statisticsMissing',[])}
            forecasts.append((r['generated_at'],c,r))
    restored=0
    for _,c,r in sorted(forecasts,key=lambda x:x[0]):restored+=register(c,r)
    observe([],None,rows)
    return restored


def feedback(context):
    with _LOCK:
        rows=[r for r in _STATE['recent'] if r['event_id']!=context['event_id'] and r['confirmed_at']<=context['source_time'] and
            r['count']==context['period_count'] and r['length']==context['period_length_seconds'] and
            r['period']==context['period'] and r['phase']==phase(context)]
        rows.sort(key=lambda r:(r['league']==context.get('league'),r['confirmed_at']),reverse=True)
        return {'mode':'bounded_outcome_feedback_not_weight_training','cases':[{
            k:r[k] for k in ('expected','actual','error','missing','league','confirmed_at')} for r in rows[:3]],
            'note':'Observed numeric errors only; no causal explanation or automatic bias correction. Other leagues may not transfer.'}


def status():
    with _LOCK:return {'reviewed_periods':_STATE['reviewed_periods'],'pending':len(_STATE['pending']),
        'recent_cases':len(_STATE['recent']),'recent_distinct_events':len({r['event_id'] for r in _STATE['recent']}),
        'expired':_STATE['expired'],'storage':'bounded_json','weights_updated':False,
        'last_review':{k:_STATE['recent'][-1].get(k) for k in ('league','period','expected','actual','error','won','confirmed_at')} if _STATE['recent'] else None}
