"""Join independently corroborated lifecycle finals to frozen research decisions.

A last live score or a single-source period is never an independent label.
Only exact identity, start time, format and target matches may be joined.
"""
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
import re
from urllib.parse import urlparse
import zlib


def stamp(value):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        try:
            n = datetime.fromisoformat(str(value).replace('Z','+00:00')).timestamp()
        except (ValueError,TypeError,OverflowError):
            return None
    return n if math.isfinite(n) and n > 0 else None


def normalized(value):
    return re.sub(r'\s+',' ',str(value or '')).strip().casefold().replace('ё','е')


def reconcile(records, limit=200):
    import forecast_journal as journal
    candidates = defaultdict(list)
    counts = dict(candidates=0, matched=0, labeled=0, skipped=0, conflicts=0, errors=0)
    for receipt in records:
        payload = receipt.get('payload') or {}
        signal, result = payload.get('signal') or {}, receipt.get('result') or {}
        evidence, origin = result.get('evidence') or {}, payload.get('origin') or {}
        url = urlparse(str(evidence.get('source_url') or ''))
        score = evidence.get('score')
        if (result.get('state') not in ('won','lost','push') or
                evidence.get('basis') != 'final_protocol_corroborated_by_primary' or
                not evidence.get('source') or
                url.hostname != 'scorebasketball.ru' or not url.path.startswith('/match/') or
                not isinstance(score,list) or len(score)!=2 or
                any(isinstance(v,bool) or not isinstance(v,int) or v<0 for v in score) or
                result.get('score') != score or result.get('total') != sum(score) or
                result.get('target') != signal.get('target') or result.get('period') != signal.get('period') or
                not origin.get('team1') or not origin.get('team2') or not stamp(origin.get('start_time')) or
                (origin.get('period_count'),origin.get('period_length_seconds')) not in ((4,600),(4,720),(2,1200)) or
                not stamp(result.get('checked_at'))):
            continue
        target = signal.get('target')
        if target not in ('match','quarter','half') or (target!='match' and ((target=='half') != (origin['period_count']==2))):
            continue
        period = signal.get('period') if target!='match' else 0
        if target!='match' and (not isinstance(period,int) or isinstance(period,bool) or not 1<=period<=origin['period_count']):
            continue
        candidates[(str(payload.get('event')),target,period)].append(receipt)
    counts['candidates'] = len(candidates)
    # Conflicting independently corroborated totals require manual review.
    for key,values in list(candidates.items()):
        if len({r['result']['total'] for r in values})>1:
            counts['conflicts']+=1
            del candidates[key]
    if not candidates:
        return counts
    db = journal.connect()
    try:
        query = ('SELECT f.id,f.payload,s.payload_z FROM forecasts f JOIN snapshots s ON s.id=json_extract(f.payload,\'$.source_snapshot_sha256\') '
                 'WHERE NOT EXISTS(SELECT 1 FROM labels l WHERE l.forecast_id=f.id) AND (')
        conditions,params = [],[]
        for event,target,period in list(candidates)[:200]:
            conditions.append("(f.event_id=? AND json_extract(f.payload,'$.decision.target')=?"+
                              (" AND json_extract(f.payload,'$.decision.period')=?" if target!='match' else '')+")")
            params.extend([event,target]+([period] if target!='match' else []))
        params.append(max(1,min(500,int(limit))))
        saved = list(db.execute(query+' OR '.join(conditions)+') ORDER BY f.captured_at,f.id LIMIT ?',params))
    finally:
        db.close()
    for identity,packed,raw in saved:
        row = json.loads(packed); decision=row['decision']; target=decision['target']
        key=(str(row['event_id']),target,decision['period'] if target!='match' else 0)
        receipt=min(candidates[key],key=lambda r:r['result']['checked_at'])
        result=receipt['result']; origin=receipt['payload']['origin']; source=json.loads(zlib.decompress(raw))
        prediction=row.get('prediction') or {}; actual=result['total']
        if (any(not normalized(source.get(k)) or normalized(source[k])!=normalized(origin[k]) for k in ('team1','team2')) or
                str(source.get('id'))!=str(row['event_id']) or stamp(source.get('start_time'))!=stamp(origin['start_time']) or
                prediction.get('periodCount')!=origin['period_count'] or
                prediction.get('periodLengthSeconds')!=origin['period_length_seconds'] or
                (source.get('period_count') is not None and source['period_count']!=origin['period_count']) or
                (source.get('period_length_seconds') is not None and source['period_length_seconds']!=origin['period_length_seconds']) or
                (target!='match' and prediction.get('period')!=decision['period']) or
                not stamp(row.get('captured_at_utc')) or stamp(row['captured_at_utc'])>stamp(result['checked_at']) or
                isinstance(prediction.get('current'),bool) or not isinstance(prediction.get('current'),(int,float)) or
                actual<prediction['current']):
            counts['skipped']+=1
            continue
        counts['matched']+=1
        market=decision.get('market') or {}
        includes=market.get('includesOvertime') if isinstance(market.get('includesOvertime'),bool) else False
        final=dict(event_id=row['event_id'],final_status='finished',confirmed=True,identity_verified=True,independent_confirmation=True,
                   source=result['evidence']['source']+'; '+result['evidence']['source_url'],
                   confirmed_at_utc=datetime.fromtimestamp(result['checked_at'],timezone.utc).isoformat(),
                   line=decision['line'],includes_overtime=includes,market_rule_confirmed=market.get('rulesConfirmed') is True,
                   lifecycle_forecast_id=receipt['id'])
        if target=='match':
            # Regulation evidence never invents an overtime-inclusive final.
            final['regulation_total']=actual
        else:
            final.update(includes_overtime=False,period_number=decision['period'],period_total=actual)
        try:
            journal.confirm(identity,final)
            counts['labeled']+=1
        except (ValueError,TypeError):
            counts['errors']+=1
    return counts
