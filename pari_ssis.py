"""Public PARI statistics widget API (website 2.13.104, verified 2026-11-26).

No browser credentials/device identifier. Numeric kinds and stages follow the
widget's published enums; unknown fields remain visible, never guessed.
"""
import asyncio
import copy
import time
from datetime import datetime, timezone

import httpx

BASE = 'https://line-vk01-w.pb06e2-resources.ru/ssis/api/v1/'
BASES = (
    BASE,
    'https://line-vk02-w.pb06e2-resources.ru/ssis/api/v1/',
    'https://line-lb51-w.pb06e2-resources.com/ssis/api/v1/',
)
KINDS = dict(zip(
    ['1','30','14','21','58','59','61','62','63','70','71','72','73','74','75','76','77','78','79','80','81','82','120','121','122','123','125','126','127','128','129'],
    ['result_code','points','fouls','blocks','assists','biggest_lead','defensive_rebounds','free_throws_made','free_throws_attempted','offensive_rebounds','rebounds','steals','team_leads','team_rebounds','team_turnovers','three_pointers_made','three_pointers_attempted','time_in_lead','timeouts','turnovers','two_pointers_made','two_pointers_attempted','field_goals_attempted','field_goals_made','free_throws_attempted','free_throws_made','personal_fouls','technical_fouls','three_pointers_attempted','three_pointers_made','rebounds']))
_REVIEWS = {}
_CURSOR = 0


def body(payload):
    return payload.get('response', {}) if isinstance(payload, dict) and payload.get('result') == 'OK' else {}


async def request_with_fallback(client, route, params, attempts=None):
    """Try known PARI line hosts; only accept a valid OK response body."""
    attempts = attempts if attempts is not None else []
    last_error = None
    for base in BASES:
        host = base.split('/')[2]
        try:
            response = await client.get(base + route, params={**params, 'sysId': 21}, timeout=2.2)
            response.raise_for_status()
            payload = response.json()
            if body(payload):
                attempts.append({'host': host, 'route': route, 'state': 'ok'})
                return payload
            state = 'api_error' if isinstance(payload, dict) and payload.get('result') == 'ERROR' else 'empty_response'
            response_body = payload.get('response') if isinstance(payload, dict) else None
            attempts.append({'host': host, 'route': route, 'state': state,
                             'api_result': payload.get('result') if isinstance(payload, dict) else None,
                             'api_message': str(payload.get('message') or payload.get('error') or '')[:120]
                             if isinstance(payload, dict) else '',
                             'payload_keys': sorted(payload.keys())[:12] if isinstance(payload, dict) else [],
                             'response_keys': sorted(response_body.keys())[:12] if isinstance(response_body, dict) else [],
                             'api_error_code': str(response_body.get('errorCode') or '')[:80] if isinstance(response_body, dict) else '',
                             'api_error_text': str(response_body.get('errorText') or '')[:120] if isinstance(response_body, dict) else '',
                             'api_error_value': str(response_body.get('errorValue') or '')[:120] if isinstance(response_body, dict) else ''})
            if (isinstance(response_body, dict) and
                    str(response_body.get('errorCode') or '') == '1' and
                    str(response_body.get('errorText') or '').casefold() == 'objectnotfound'):
                raise RuntimeError('PARI_SSIS_OBJECT_NOT_FOUND')
            last_error = RuntimeError('PARI_SSIS_' + state.upper())
        except httpx.HTTPError as exc:
            attempts.append({'host': host, 'route': route, 'state': 'http_error', 'error': type(exc).__name__})
            last_error = exc
    if last_error:
        raise last_error
    raise RuntimeError('PARI_SSIS_NO_HOSTS')


def participant_identity_reason(data, event):
    """Explain strict PARI event/participant identity rejection without relaxing it."""
    if not data:
        return 'empty_or_non_ok_api_response'
    if not data.get('eventId'):
        return 'response_event_id_missing'
    if str(data.get('eventId')) != str(event.get('id')):
        return 'event_id_mismatch'
    if str(data.get('sport')) != '3':
        return 'sport_not_basketball'
    if str(data.get('startTime')) != str(event.get('start_time')):
        return 'start_time_mismatch'
    raw = event.get('raw') or {}
    ids = [str(raw.get('team1Id') or ''), str(raw.get('team2Id') or '')]
    rows = data.get('participants') or []
    if not all(ids) or ids[0] == ids[1]:
        return 'native_participant_ids_missing_or_duplicate'
    if len(rows) != 2:
        return 'participant_count_not_two'
    index = {str(p.get('id')): p for p in rows if isinstance(p, dict)}
    if set(index) != set(ids):
        return 'participant_ids_mismatch'
    return 'identity_confirmed'


def participants(data, event, allow_linked_iid=False):
    """Only the exact PARI event, start and two native participant IDs qualify."""
    event_matches = str(data.get('eventId')) == str(event.get('id'))
    if not event_matches and allow_linked_iid and data.get('eventId') is None:
        history=event.get('team_history') or {}
        event_matches=(history.get('source')=='PARI-SSIS' and
            str(history.get('source_event_id'))==str(event.get('id')) and
            bool(history.get('event_iid')) and str(history['event_iid'])==str(data.get('eventIid')))
    if not event_matches or str(data.get('sport')) != '3':
        return None
    if str(data.get('startTime')) != str(event.get('start_time')):
        return None
    raw = event.get('raw') or {}
    ids = [str(raw.get('team1Id') or ''), str(raw.get('team2Id') or '')]
    rows = data.get('participants') or []
    if len(rows) != 2 or not all(ids) or ids[0] == ids[1]:
        return None
    index = {str(p.get('id')): p for p in rows}
    return [index[x] for x in ids] if set(index) == set(ids) else None


def stage_period(stage, count):
    stages = {'46':1, '47':2} if count == 2 else {'22':1,'23':2,'24':3,'25':4}
    # Generic extra-time totals are not individual periods.
    stages.update({str(code):count+i for i,code in enumerate([28,29,48,49,50,51], 1)})
    return stages.get(str(stage))


def stat_map(participant):
    result = {}
    for stat in participant.get('stats') or []:
        key = (str(stat.get('kind')), str(stat.get('stage') or ''))
        value = stat.get('value')
        # Contradictory duplicate codes cannot be selected arbitrarily.
        if key in result and result[key] != value:
            result[key] = None
        else:
            result.setdefault(key, value)
    return result


def parse_statistics(payload, event, observed_at):
    data = body(payload)
    sides = participants(data, event, allow_linked_iid=True)
    result = {'statistics':[], 'periods':[], 'unmapped':[], 'received':[], 'source_score':None, 'state':'identity_not_confirmed'}
    if not data:
        result['state'] = 'statistics_unavailable'
        return result
    if not sides:
        return result
    result['identity_basis']='event_id_and_participants' if data.get('eventId') is not None else 'event_iid_from_verified_review_and_participants'
    maps = [stat_map(p) for p in sides]
    score = [m.get(('30','')) for m in maps]
    try:
        result['source_score'] = [int(x) for x in score]
        coherent = result['source_score'] == list(event.get('score') or [])
    except (TypeError, ValueError):
        coherent = False
    result['state'] = 'score_reconciled' if coherent else ('score_not_current' if result['source_score'] else 'score_unavailable')
    for kind, stage in sorted(set(maps[0]) | set(maps[1])):
        values = [m.get((kind, stage)) for m in maps]
        metric = KINDS.get(kind)
        result['received'].append({'kind':kind,'stage':stage,'metric_key':metric,'home':values[0],'away':values[1]})
        if None in values:
            continue
        period = stage_period(stage, int(event.get('period_count') or 4)) if stage else None
        if metric is None or (stage and period is None):
            result['unmapped'].append({'kind':kind,'stage':stage,'home':values[0],'away':values[1]})
            continue
        period_basis = [m.get(('30',stage)) for m in maps] if stage else None
        try:
            completed = (period is not None and period < int(event.get('period') or 0)
                and [int(x) for x in period_basis] == [int(x) for x in event['period_scores'][period-1]])
        except (TypeError, ValueError, KeyError, IndexError):
            completed = False
        if (not coherent and not completed) or kind == '1':
            continue
        row = dict(name=metric, metric_key=metric, home=values[0], away=values[1],
            source='PARI-SSIS', source_event_id=str(event['id']), match_status='exact_event_id_match',
            source_url=BASE+'eventStatistic?eventIid='+str(data.get('eventIid'))+'&sysId=21',
            observed_at_utc=observed_at, score_basis=list(event['score']), kind=kind, stage=stage)
        if period is not None:
            # Explicitly label the observation as period-scoped. The learning
            # model intentionally rejects unscoped/cumulative match statistics.
            row['period'] = period
            row['target'] = 'period'
            row['target_period'] = period
            row['period_score_basis'] = period_basis
        result['periods' if period is not None else 'statistics'].append(row)
    return result


def competition_keys(group):
    keys={}
    seen=set()
    while isinstance(group,dict) and id(group) not in seen:
        seen.add(id(group))
        kind=str(group.get('kind'))
        if kind in ('2','3') and group.get('iid'):
            keys['competition_id' if kind=='2' else 'season_id']=str(group['iid'])
        group=group.get('parent')
    return keys


def parse_review(payload, event, observed_at):
    data = body(payload)
    sides = participants(data, event)
    if not sides:
        return None
    history = []
    cutoff = float(event['start_time'])
    for participant in sides:
        games, seen = [], set()
        details = {str(x.get('eventIid')):x for x in participant.get('lastEventsParticipantStats') or []}
        for game in participant.get('lastEvents') or []:
            iid = str(game.get('iid') or '')
            try:
                start = float(game.get('startTime'))
            except (TypeError, ValueError):
                continue
            rivals = game.get('participants') or []
            if not iid or iid in seen or not 0 < start < cutoff or len(rivals) != 2:
                continue
            if str(participant['id']) not in {str(p.get('id')) for p in rivals}:
                continue
            seen.add(iid)
            # Retain every supplied historical statistic, separate from LIVE.
            detail = details.get(iid, {})
            if str(detail.get('eventStartTime')) != str(game.get('startTime')):
                detail = {}
            games.append({'event_iid':iid, 'start_time':start, **competition_keys(game.get('eventGroup')),
                'league':game.get('eventGroup',{}).get('name',{}),
                'participant_statistics':copy.deepcopy(detail.get('stats') or []),
                'opponent_statistics':copy.deepcopy(detail.get('rivalStats') or []),
                'participants':[{k:p.get(k) for k in ('id','name','order','stats')} for p in rivals]})
        games.sort(key=lambda g:g['start_time'], reverse=True)
        totals = []
        period_samples = {}
        regulation_totals = []
        for game in games[:10]:
            pairs = [stat_map(p) for p in game['participants']]
            try:
                if not all(m.get(('1','')) in ('1','2','3') for m in pairs):
                    continue
                values = [int(m[('30','')]) for m in pairs]
                own = next(i for i,p in enumerate(game['participants']) if str(p['id']) == str(participant['id']))
                totals.append((values[own], values[1-own]))
                # Preserve observed historical regulation quarters separately
                # from full-game totals, which may contain overtime.
                count = event.get('period_count')
                if count not in (2, 4):
                    # Infer only from a complete observed historical protocol,
                    # never from a league name or a guessed duration.
                    if all(('30', stage) in m for m in pairs for stage in ('22','23','24','25')):
                        count = 4
                    elif all(('30', stage) in m for m in pairs for stage in ('46','47')):
                        count = 2
                stages = ['22','23','24','25'] if count == 4 else ['46','47'] if count == 2 else []
                regulation = []
                for number, stage in enumerate(stages, 1):
                    pair = [m.get(('30', stage)) for m in pairs]
                    try:
                        numeric = [float(v) for v in pair]
                        if not all(v.is_integer() and v >= 0 for v in numeric):
                            raise ValueError()
                        ordered = (int(numeric[own]), int(numeric[1-own]))
                        period_samples.setdefault(number, []).append(ordered)
                        regulation.append(ordered)
                    except (TypeError, ValueError, OverflowError):
                        continue
                if stages and len(regulation) == len(stages):
                    own_reg = sum(v[0] for v in regulation)
                    opp_reg = sum(v[1] for v in regulation)
                    if own_reg <= values[own] and opp_reg <= values[1-own]:
                        regulation_totals.append((own_reg, opp_reg))
            except (KeyError, ValueError, TypeError, StopIteration):
                continue
        summary = {'sample_size':len(totals)}
        if totals:
            summary.update(points_for=sum(x[0] for x in totals)/len(totals),
                points_against=sum(x[1] for x in totals)/len(totals))
        summary['period_profiles'] = {str(q): {'sample_size': len(v),
            'points_for': sum(x[0] for x in v)/len(v),
            'points_against': sum(x[1] for x in v)/len(v),
            'usage': 'historical_context_only; format and league transfer not validated'}
            for q,v in period_samples.items()}
        if regulation_totals:
            summary['regulation'] = {'sample_size':len(regulation_totals),
                'points_for':sum(x[0] for x in regulation_totals)/len(regulation_totals),
                'points_against':sum(x[1] for x in regulation_totals)/len(regulation_totals)}
        history.append({'participant_id':str(participant['id']), 'name':participant.get('name'), 'games':games[:10], 'summary':summary})
    return {'event_iid':str(data.get('eventIid') or ''), 'source_event_id':str(event['id']), 'source':'PARI-SSIS', **competition_keys(data.get('eventGroup')),
        'source_url':BASE+'eventReview?eventId='+str(event['id'])+'&sysId=21',
        'observed_at_utc':observed_at, 'teams':history,
        'league':data.get('eventGroup',{}).get('name',{}),
        'usage':'historical_context_only_not_calibrated'}


async def enrich(events):
    """Bounded rotation: native statistics first; history cached independently."""
    global _CURSOR
    eligible = [e for e in events if e.get('id') and (e.get('raw') or {}).get('team1Id') and (e.get('raw') or {}).get('team2Id')]
    skipped_missing_ids = sum(1 for e in events if not (e.get('raw') or {}).get('team1Id') or not (e.get('raw') or {}).get('team2Id'))
    if not eligible:
        return {'matched':0,'errors':[],'eligible':0,'requested':0,'skipped_missing_native_ids':skipped_missing_ids}
    offset = _CURSOR % len(eligible)
    selected = (eligible[offset:]+eligible[:offset])[:24]
    _CURSOR = (offset+len(selected)) % len(eligible)
    sem = asyncio.Semaphore(4)
    errors, matched = [], []
    async with httpx.AsyncClient(timeout=3.0, follow_redirects=False) as client:
        async def request(route, params, attempts):
            async with sem:
                return await request_with_fallback(client, route, params, attempts)
        async def one(event):
            identity = (str(event['id']),str(event.get('start_time')),
                str(event['raw'].get('team1Id')),str(event['raw'].get('team2Id')))
            attempts = []
            try:
                cached = _REVIEWS.get(identity)
                if not cached or cached[0] <= time.time():
                    payload = await request('eventReview', {'eventId':event['id']}, attempts)
                    review_data = body(payload)
                    identity_reason = participant_identity_reason(review_data, event)
                    history = parse_review(payload,event,datetime.now(timezone.utc).isoformat())
                    if not history:
                        event['pari_ssis_diagnostics'] = {
                            'state':'review_unavailable','identity_reason':identity_reason,
                            'request_attempts': attempts,
                            'identity_fields': {
                                'requested_event_id': str(event.get('id')),
                                'api_result': payload.get('result') if isinstance(payload, dict) else None,
                                'api_message': str(payload.get('message') or payload.get('error') or '')[:160] if isinstance(payload, dict) else '',
                                'payload_keys': sorted(payload.keys())[:20] if isinstance(payload, dict) else [],
                                'response_keys': sorted(review_data.keys())[:20],
                                'response_event_id': review_data.get('eventId'),
                                'response_event_iid': review_data.get('eventIid'),
                                'response_sport': review_data.get('sport'),
                                'response_start_time': review_data.get('startTime'),
                            }
                        }
                        return
                    _REVIEWS[identity] = (time.time()+600,history)
                history = copy.deepcopy(_REVIEWS[identity][1])
                event['team_history'] = history
                if not event.get('league'):
                    event['league'] = history['league'].get('rus') or history['league'].get('eng') or ''
                payload = await request('eventStatistic', {'eventIid':history['event_iid']}, attempts)
                result = parse_statistics(payload,event,datetime.now(timezone.utc).isoformat())
                event.setdefault('external_statistics',[]).extend(result.pop('statistics'))
                event.setdefault('period_statistics',[]).extend(result.pop('periods'))
                result['request_attempts'] = attempts
                event['pari_ssis_diagnostics'] = result
                matched.append(event['id'])
            except (httpx.HTTPError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                not_found = str(exc) == 'PARI_SSIS_OBJECT_NOT_FOUND'
                event['pari_ssis_diagnostics'] = {
                    'state': 'not_found' if not_found else 'source_unavailable',
                    'error': None if not_found else type(exc).__name__,
                    'request_attempts': attempts,
                }
                if not not_found:
                    errors.append(type(exc).__name__)
        await asyncio.gather(*(one(e) for e in selected))
    for key in list(_REVIEWS):
        if _REVIEWS[key][0] <= time.time():
            del _REVIEWS[key]
    states = {}
    identity_reasons = {}
    for event in selected:
        diag = event.get('pari_ssis_diagnostics') or {}
        state = str(diag.get('state') or ('matched' if event.get('team_history') else 'not_reported'))
        states[state] = states.get(state, 0) + 1
        reason = diag.get('identity_reason')
        if reason:
            identity_reasons[reason] = identity_reasons.get(reason, 0) + 1
    return {'matched':len(matched),'errors':errors[:8], 'eligible':len(eligible),
            'requested':len(selected), 'skipped_missing_native_ids':skipped_missing_ids,
            'states':states, 'identity_rejections':identity_reasons}
