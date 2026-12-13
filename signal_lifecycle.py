"""Telegram observation results, separate from validated betting/model outcomes.

The original decision and text never change. Only result evidence and delivery
receipts are appended. A missing live event never means that a game finished.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import signal_audit_buffer
from datetime import datetime, timedelta, timezone

MSK = timezone(timedelta(hours=3))


def stamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()


def now_ts():
    return datetime.now(timezone.utc).timestamp()


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


_DB_INIT_LOCK = threading.Lock()
_DB_INITIALIZED_PATHS = set()


def connect():
    path = Path(os.environ.get('SIGNAL_LIFECYCLE_PATH', str(Path(tempfile.gettempdir())/'pari_signal_lifecycle.sqlite3')))
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path.resolve())
    # Tests and recovery tooling may deliberately replace the ephemeral file.
    # A missing file invalidates the process-local schema cache.
    if not path.exists():
        with _DB_INIT_LOCK:
            _DB_INITIALIZED_PATHS.discard(key)
    db = sqlite3.connect(path, timeout=30)
    db.execute('PRAGMA busy_timeout=30000')
    # Schema setup and WAL activation are write operations. Do them once per
    # process/path, not on every read: the previous implementation took an
    # IMMEDIATE write lock even for rows()/status() and raced the live collector.
    if key not in _DB_INITIALIZED_PATHS:
        try:
            with _DB_INIT_LOCK:
                if key not in _DB_INITIALIZED_PATHS:
                    db.execute('PRAGMA journal_mode=WAL')
                    db.execute('CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, message_id INTEGER NOT NULL, sent_at REAL NOT NULL, payload TEXT NOT NULL, result TEXT, edited_hash TEXT)')
                    # One Telegram message may now contain several immutable forecast receipts.
                    db.execute('BEGIN IMMEDIATE')
                    schema_row = db.execute("SELECT sql FROM sqlite_master WHERE name='messages'").fetchone()
                    schema = schema_row[0] if schema_row else ''
                    if 'UNIQUE' in schema.upper():
                        db.execute('ALTER TABLE messages RENAME TO messages_legacy')
                        db.execute('CREATE TABLE messages (id TEXT PRIMARY KEY, message_id INTEGER NOT NULL, sent_at REAL NOT NULL, payload TEXT NOT NULL, result TEXT, edited_hash TEXT)')
                        db.execute('INSERT INTO messages SELECT * FROM messages_legacy')
                        db.execute('DROP TABLE messages_legacy')
                    db.commit()
                    db.execute('CREATE TABLE IF NOT EXISTS reports (cutoff REAL PRIMARY KEY, payload TEXT NOT NULL)')
                    db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
                    db.execute('CREATE TABLE IF NOT EXISTS evidence (event_id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
                    db.execute('CREATE INDEX IF NOT EXISTS messages_by_telegram_id ON messages(message_id)')
                    db.execute("CREATE INDEX IF NOT EXISTS messages_by_event_id ON messages(json_extract(payload,'$.event'))")
                    db.execute("INSERT OR IGNORE INTO settings VALUES ('started_at', ?)", (str(now_ts()),))
                    db.commit()
                    _DB_INITIALIZED_PATHS.add(key)
        except Exception:
            db.close()
            raise
    return db


def close(db):
    db.close()


def origin(event):
    keys = ('id', 'team1', 'team2', 'start_time', 'league', 'period_count', 'period_length_seconds')
    result = {key: event.get(key) for key in keys if key in event}
    result['league'] = event.get('league') or event.get('competitionName') or event.get('league_name')
    return result


def forecast_category(payload):
    """Immutable entry type; never infer confidence from a result or update."""
    value=payload.get('forecast_category')
    if value in ('preliminary','experimental','signal'):return value
    heading=(payload.get('original_text')or'').split('\n')[0].casefold()
    if 'предварительный ориентир' in heading:return 'preliminary'
    if 'экспериментальный прогноз' in heading:return 'experimental'
    if payload.get('calculation_only'):return 'preliminary'
    if payload.get('experimental'):return 'experimental'
    return 'signal'


def category_heading(category):
    return {'preliminary':'🔔 Расчётное направление · предварительный ориентир',
        'experimental':'🔔 Сигнал · экспериментальный прогноз','signal':'🔔 Сигнал'}[category]


def register(card, message_id, text, sent_at=None):
    if isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0:
        raise ValueError('A Telegram message receipt is required')
    s = card['signal']
    if (s.get('target') not in ('match', 'quarter', 'half') or s.get('direction') not in ('ТБ', 'ТМ')
            or isinstance(s.get('line'), bool) or not isinstance(s.get('line'), (int, float))
            or not math.isfinite(s['line']) or s['line'] < 0):
        raise ValueError('Invalid saved signal')
    payload = {'event': str(card['event']), 'teams': card['teams'], 'signal': s,
               'original_text': text, 'origin': card.get('origin', {}), 'update': bool(card.get('update'))}
    payload['forecast_category']=forecast_category({**card,'original_text':text})
    for key in ('entry_state','delivery_review','ai_at_send'):
        if card.get(key) is not None:
            payload[key] = card[key]
    db = connect()
    try:
        prior_event = db.execute("SELECT 1 FROM messages WHERE json_extract(payload, '$.event')=? LIMIT 1",
                                 (str(card['event']),)).fetchone()
        if not prior_event:
            signal_audit_buffer.select(str(card['event']), card.get('entry_state'))
        db.execute('INSERT OR IGNORE INTO messages VALUES (?,?,?,?,NULL,NULL)',
                   (card['forecast_id'], message_id, sent_at or now_ts(), pack(payload)))
        db.commit()
    finally:
        db.close()


def rows():
    db = connect()
    try:
        return [dict(id=i, message_id=m, sent_at=t, payload=json.loads(p),
                     result=json.loads(r) if r else None, edited_hash=h)
                for i, m, t, p, r, h in db.execute('SELECT * FROM messages ORDER BY sent_at,id')]
    finally:
        db.close()


def rows_for_message(message_id):
    db=connect()
    try:
        return [dict(id=i,message_id=m,sent_at=t,payload=json.loads(p),
                     result=json.loads(r) if r else None,edited_hash=h)
                for i,m,t,p,r,h in db.execute('SELECT * FROM messages WHERE message_id=? ORDER BY sent_at,id',(message_id,))]
    finally:db.close()


def rows_for_events(event_ids):
    keys=list(dict.fromkeys(str(x) for x in event_ids))
    if not keys:return []
    db=connect()
    try:
        query="SELECT * FROM messages WHERE json_extract(payload,'$.event') IN ("+','.join('?' for _ in keys)+') ORDER BY sent_at,id'
        return [dict(id=i,message_id=m,sent_at=t,payload=json.loads(p),result=json.loads(r) if r else None,edited_hash=h)
                for i,m,t,p,r,h in db.execute(query,keys)]
    finally:db.close()


def pending_count():
    db=connect()
    try:return db.execute('SELECT COUNT(*) FROM messages WHERE result IS NULL').fetchone()[0]
    finally:db.close()


def checked_pair(pair):
    return (isinstance(pair, list) and len(pair) == 2 and
            all(isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(v) and 0 <= v <= 400 and float(v).is_integer() for v in pair))


def completed_period(row, event, archived=False):
    """A later, coherent primary PARI snapshot confirms a previous period only."""
    p, s = row['payload'], row['payload']['signal']
    if s['target'] == 'match' or str(event.get('id')) != p['event']:
        return None
    try:
        observed = stamp(event.get('feed_checked_at_utc'))
        age=now_ts()-observed
        if age<0 or (not archived and age>90) or observed < row['sent_at']-5:
            return None
    except (ValueError, TypeError):
        return None
    o = p.get('origin', {})
    if any(o.get(k) and o[k] != event.get(k) for k in ('team1', 'team2')):
        return None
    count, current, number = event.get('period_count'), event.get('period'), s.get('period')
    periods, score = event.get('period_scores'), event.get('score')
    if (count not in (2, 4) or (s['target'] == 'half' and count != 2)
            or (s['target'] == 'quarter' and count != 4)
            or not isinstance(number, int) or not 1 <= number <= count
            or not isinstance(current, int) or current <= number
            or not checked_pair(score) or not isinstance(periods, list)
            or len(periods) < current or not all(checked_pair(q) for q in periods[:current])
            or event.get('period_score_conflicts') or event.get('score_conflict')):
        return None
    if [sum(q[j] for q in periods[:current]) for j in (0, 1)] != score:
        return None
    return {'score': periods[number-1], 'source': 'PARI completed period in a later live snapshot',
            'source_url': 'https://pari-basketball-ai.onrender.com/api/pari/live',
            'observed_at': event.get('feed_checked_at_utc'), 'basis': 'primary_completed_period'}


def reconcile_saved_results():
    """Recover only exact event/target/period evidence; never infer a final."""
    records=rows();known={};conflicts=set()
    allowed={'primary_completed_period','primary_explicit_finished_protocol','final_protocol_corroborated_by_primary'}
    for row in records:
        result=row.get('result')or{};evidence=result.get('evidence')or{};s=row['payload']['signal']
        if result.get('state')not in ('won','lost','push') or evidence.get('basis')not in allowed:continue
        expected=result_for(row,evidence)
        if not expected or any(expected[k]!=result.get(k) for k in ('state','total','score','target','period','line')):continue
        key=(row['payload']['event'],s['target'],s.get('period'))
        if key in known and known[key]['score']!=evidence['score']:conflicts.add(key)
        known[key]=evidence
    db=connect()
    try:snapshots={i:json.loads(p) for i,p in db.execute('SELECT event_id,payload FROM evidence')}
    finally:db.close()
    report={'reused_confirmed':0,'saved_completed_period':0,'unresolved':0,'conflicting_targets':len(conflicts)}
    for row in records:
        if row.get('result'):continue
        s=row['payload']['signal'];key=(row['payload']['event'],s['target'],s.get('period'))
        if key in conflicts:report['unresolved']+=1;continue
        evidence=known.get(key)
        method='reused_confirmed'
        if not evidence:
            evidence=completed_period(row,snapshots.get(row['payload']['event'],{}),archived=True)
            method='saved_completed_period'
        result=result_for(row,evidence)
        if result:save_result(row['id'],result);report[method]+=1
        else:report['unresolved']+=1
    return report


def crossed_threshold(row, event):
    """Settle a monotonic basketball total once the live score is above its line."""
    p, s = row['payload'], row['payload']['signal']
    if str(event.get('id')) != p['event']:
        return None
    try:
        observed = stamp(event.get('feed_checked_at_utc'))
        if not 0 <= now_ts()-observed <= 90 or observed < row['sent_at']-5:
            return None
    except (ValueError, TypeError):
        return None
    o = p.get('origin', {})
    if any(o.get(k) and o[k] != event.get(k) for k in ('team1', 'team2')):
        return None
    count, current = event.get('period_count'), event.get('period')
    periods, score = event.get('period_scores'), event.get('score')
    if (count not in (2, 4) or not isinstance(current, int) or not 1 <= current <= count
            or not checked_pair(score) or not isinstance(periods, list) or len(periods) < current
            or not all(checked_pair(q) for q in periods[:current])
            or event.get('period_score_conflicts') or event.get('score_conflict')
            or [sum(q[j] for q in periods[:current]) for j in (0, 1)] != score):
        return None
    if s['target'] == 'match':
        target_score = score
    else:
        number = s.get('period')
        expected = 2 if s['target'] == 'half' else 4
        if count != expected or not isinstance(number, int) or current != number:
            return None
        target_score = periods[number-1]
    actual = sum(target_score)
    # Basketball totals never decrease. Above the line, TB has won and TM has
    # lost even though the final protocol is not available yet.
    if actual <= s['line']:
        return None
    return {'score': target_score, 'source': 'PARI live score: line already crossed',
            'source_url': 'https://pari-basketball-ai.onrender.com/api/pari/live',
            'observed_at': event.get('feed_checked_at_utc'), 'basis': 'primary_threshold_crossed',
            'determined_before_final': True}


def result_for(row, evidence):
    if not evidence or not checked_pair(evidence.get('score')):
        return None
    actual = sum(evidence['score'])
    s = row['payload']['signal']
    state = 'push' if actual == s['line'] else ('won' if (actual > s['line']) == (s['direction'] == 'ТБ') else 'lost')
    return {'state': state, 'total': actual, 'score': evidence['score'],
            'target': s['target'], 'period': s.get('period'), 'line': s['line'],
            'evidence': evidence, 'checked_at': now_ts()}


def save_result(identity, result):
    db = connect()
    try:
        old = db.execute('SELECT result FROM messages WHERE id=?', (identity,)).fetchone()
        if old and old[0]:
            previous = json.loads(old[0])
            previous_basis = previous.get('evidence', {}).get('basis')
            new_basis = result.get('evidence', {}).get('basis')
            if previous.get('state') == 'disputed':
                if new_basis!='primary_explicit_finished_protocol':return
                result={**result,'resolved_dispute':previous}
            elif previous_basis == 'primary_threshold_crossed':
                if new_basis == 'primary_threshold_crossed' and previous.get('state') == result.get('state'):
                    return
                if (new_basis in ('primary_completed_period', 'final_protocol_corroborated_by_primary',
                                  'primary_explicit_finished_protocol')
                        and previous.get('state') == result.get('state')):
                    pass
                elif previous.get('total') != result.get('total'):
                    result = {'state': 'disputed', 'previous': previous, 'correction': result,
                              'checked_at': now_ts()}
            # A correction is visible rather than silently rewriting an old win.
            elif previous.get('total') != result.get('total'):
                result = {'state': 'disputed', 'previous': previous, 'correction': result,
                          'checked_at': now_ts()}
            elif previous.get('evidence', {}).get('basis') == 'primary_completed_period' and result.get('evidence', {}).get('basis') in ('final_protocol_corroborated_by_primary', 'primary_explicit_finished_protocol'):
                pass
            else:
                return
        db.execute('UPDATE messages SET result=? WHERE id=?', (pack(result), identity))
        db.commit()
    finally:
        db.close()


def observe(events):
    signal_audit_buffer.observe(events)
    by_id = {str(e.get('id')): e for e in events}
    db = connect()
    try:
        for event in events:
            score, periods = event.get('score'), event.get('period_scores')
            if (checked_pair(score) and isinstance(periods, list) and periods
                    and all(checked_pair(q) for q in periods)
                    and [sum(q[j] for q in periods) for j in (0, 1)] == score
                    and not event.get('period_score_conflicts')):
                snapshot = {**origin(event), **{k: event.get(k) for k in
                    ('score', 'period_scores', 'period', 'feed_checked_at_utc')}}
                history = event.get('team_history') or {}
                if history.get('source') == 'PARI-SSIS' and history.get('event_iid'):
                    snapshot['ssis_link'] = {'event_iid': history['event_iid'],
                        'participant_ids': [t.get('participant_id') for t in history.get('teams', [])]}
                else:
                    old=db.execute('SELECT payload FROM evidence WHERE event_id=?',(str(event['id']),)).fetchone()
                    previous=json.loads(old[0]) if old else {}
                    if all(previous.get(k)==snapshot.get(k) for k in ('team1','team2','start_time')) and previous.get('ssis_link'):
                        snapshot['ssis_link']=previous['ssis_link']
                db.execute('INSERT OR REPLACE INTO evidence VALUES (?,?)', (str(event['id']), pack(snapshot)))
        db.commit()
    finally:
        db.close()
    for row in rows_for_events(by_id):
        observed=by_id.get(row['payload']['event'])
        if observed:
            save_ai_followup(row,observed)
        # Final/completed-period receipts are immutable until a dedicated final
        # protocol check; do not reopen SQLite for every old win on every tick.
        if row.get('result') and row['result'].get('evidence', {}).get('basis') != 'primary_threshold_crossed':
            observed = by_id.get(row['payload']['event'])
            correction = completed_period(row, observed) if observed else None
            if not correction or sum(correction['score']) == row['result'].get('total'):
                continue
        event = by_id.get(row['payload']['event'])
        if event:
            result = result_for(row, completed_period(row, event) or crossed_threshold(row, event))
            if result:
                save_result(row['id'], result)


def save_ai_followup(row,event):
    """Append one explicitly later LLM answer; never rewrite entry or settled history."""
    p=row['payload'];s=p['signal'];r=event.get('local_ai_review')or{}
    original=p.get('ai_at_send')or{}
    needs_answer=original.get('status')=='pending' or (original.get('status')=='shadow' and
        (original.get('stale') or original.get('outlook')not in ('over','under')))
    if (row.get('result') or p.get('ai_followup') or not needs_answer or
            s.get('target') not in ('quarter','half') or event.get('period')!=s.get('period') or
            r.get('status')!='shadow' or r.get('period')!=s.get('period')):return False
    import local_ai
    source=r.get('source_time');generated=r.get('generated_at');remaining=r.get('remaining_seconds')
    if (not all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in (source,generated,remaining)) or
            remaining<=0 or not -local_ai.MAX_CONTEXT_AGE<=source-row['sent_at']<=120 or
            not row['sent_at']<=generated<=row['sent_at']+180 or now_ts()-source>local_ai.MAX_CONTEXT_AGE):return False
    r={**r,'age_seconds':round(max(0,now_ts()-source),1)}
    if r['age_seconds']>local_ai.FRESH_CONTEXT_AGE or source<row['sent_at']-local_ai.FRESH_CONTEXT_AGE:
        r['stale']=True
    r=local_ai.compare_to_signal(r,s)
    if r.get('outlook')not in ('over','under'):return False
    updated={**p,'ai_followup':r}
    db=connect()
    try:
        changed=db.execute('UPDATE messages SET payload=? WHERE id=? AND result IS NULL AND json_extract(payload,\'$.ai_followup\') IS NULL',
            (pack(updated),row['id'])).rowcount
        db.commit()
    finally:db.close()
    if changed:row['payload']=updated
    return bool(changed)


def with_ai_text(row,text):
    import local_ai
    line=local_ai.telegram_line(row['payload'],settled=bool(row.get('result')))
    if not line:return text
    lines=text.splitlines();positions=[i for i,v in enumerate(lines) if v.startswith('🤖 ИИ')]
    if positions:
        first=positions[0];lines=[v for i,v in enumerate(lines) if i not in positions];lines.insert(first,line)
        return '\n'.join(lines)
    return text+'\n'+line


def edited_text(row):
    result = row.get('result')
    if not result:
        return None
    state = result['state']
    marks = {'won': '✅ ЗАШЁЛ', 'lost': '❌ НЕ ЗАШЁЛ', 'push': '↔️ ВОЗВРАТ',
             'disputed': '⚠️ РЕЗУЛЬТАТ ТРЕБУЕТ ПЕРЕПРОВЕРКИ'}
    text = clean_text(row['payload']['original_text']).removesuffix('\n\n'+signal_footer(row['payload'])).removesuffix('\n⏳ Ожидает подтверждения результата.')
    suffix = '\n\n' + marks[state]
    if state != 'disputed':
        if result.get('evidence', {}).get('basis') == 'primary_threshold_crossed':
            suffix += '\nИсход определён досрочно: счёт цели ' + ':'.join(map(str, result['score'])) + f" · тотал уже {result['total']}"
        else:
            suffix += '\nИтог цели: ' + ':'.join(map(str, result['score'])) + f" · тотал {result['total']}"
        if row['payload']['signal']['target'] == 'match':
            suffix += '\nПроверено основное время, без ОТ; это исход прогноза, не расчёт ставки с ОТ.'
        suffix += '\nИсточник: ' + result['evidence']['source']
    return with_ai_text(row,text) + suffix+'\n\n'+signal_footer(row['payload'])


def clean_text(text):
    removed = {'Рынок совместим; преимущество не проверено.',
               'Изменение линии — обновление наблюдения, а не новый вход.',
               'Предварительное направление. Вероятность и преимущество не подтверждены независимой проверкой.',
               'https://pari-basketball-ai.onrender.com/'}
    lines = [line for line in text.splitlines() if line.strip() not in removed]
    while '\n\n\n' in '\n'.join(lines):
        lines = '\n'.join(lines).replace('\n\n\n', '\n\n').splitlines()
    return '\n'.join(lines).strip()


def match_heading(payload):
    """Keep the verified competition ahead of teams across message edits."""
    league = (payload.get('origin') or {}).get('league') or payload.get('league')
    league = ' '.join(str(league).split()) if league else ''
    return ('🏀 ' + league + '\n' if league else '') + payload['teams']


def signal_footer(payload):
    league = (payload.get('origin') or {}).get('league') or payload.get('league')
    league = ' '.join(str(league).split()) if league else 'лига не указана источником'
    signal = payload.get('signal') or {}
    elapsed = signal.get('deliveryElapsedSeconds', signal.get('elapsedSeconds'))
    clock = (f'{int(elapsed)//60}:{int(elapsed)%60:02d}'
             if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool)
             and math.isfinite(elapsed) and elapsed >= 0 else 'не подтверждено')
    category = forecast_category(payload)
    label = {'preliminary':'Предварительный сигнал', 'experimental':'Экспериментальный сигнал',
             'signal':'Сигнал'}[category]
    return f'{label} · {league} · Q{signal.get("period", "?")} · сыграно {clock} при отправке'


def group_text(records):
    """Render a message from immutable forecast rows, never erase old lines."""
    records = sorted(records, key=lambda row: (row['sent_at'], row['id']))
    if len(records) == 1:
        row=records[0]
        settled=edited_text(row)
        if settled:return settled
        text=clean_text(row['payload']['original_text'])
        footer='\n\n'+signal_footer(row['payload'])
        # Do not mass-edit legacy pending receipts just to change formatting.
        return (with_ai_text(row,text.removesuffix(footer))+footer if text.endswith(footer)
                else with_ai_text(row,text))
    first = records[0]['payload']
    entry_category=forecast_category(first)
    header = category_heading(entry_category)+'\n'+match_heading(first)
    marks = {'won': '✅ ЗАШЁЛ', 'lost': '❌ НЕ ЗАШЁЛ', 'push': '↔️ ВОЗВРАТ',
             'disputed': '⚠️ Перепроверка', 'pending': '⏳'}
    lines = []
    for row in records:
        s, result = row['payload']['signal'], row.get('result') or {}
        target = 'Матч · основное время' if s['target'] == 'match' else ('Тайм ' if s['target'] == 'half' else 'Четверть Q')+str(s['period'])
        at = datetime.fromtimestamp(row['sent_at'], MSK).strftime('%H:%M')
        line = f"{at} · {target} · {s['direction']} {s['line']:g} · {marks[result.get('state', 'pending')]}"
        if forecast_category(row['payload'])!=entry_category:
            line+=' · тип: '+{'preliminary':'предварительный','experimental':'экспериментальный','signal':'сигнал'}[forecast_category(row['payload'])]
        if 'total' in result:
            label = 'уже' if result.get('evidence', {}).get('basis') == 'primary_threshold_crossed' else 'итог'
            line += f" · {label} {result['total']}"
        lines.append(line)
    tail = ''
    import local_ai
    # Keep a completed answer when a later quote is still waiting for its own
    # review. Render against that answer's original line, never relabel it as
    # agreement with the latest quote or direction.
    reviewed=[r for r in records if any((r['payload'].get(k) or {}).get('outlook') in ('over','under')
                                       for k in ('ai_followup','ai_at_send'))]
    ai_row=reviewed[-1] if reviewed else records[-1]
    ai=local_ai.telegram_line(ai_row['payload'],settled=bool(ai_row.get('result')))
    if ai:tail='\n\n'+ai
    if any('overtime' in r['payload']['signal'].get('reasonCodes', []) for r in records):
        tail += '\n\nМатч рассчитан без ОТ; для рынка с ОТ не применять.'
    # Telegram limits text to 4096 characters. Full history remains in the
    # lifecycle checkpoint and daily report even when a long match is condensed.
    shown = list(lines)
    omitted = 0
    while len(header+'\n\n'+'\n'.join(shown)+tail) > 3700 and len(shown) > 2:
        shown.pop(1)
        omitted += 1
    note = f'\nЕщё {omitted} изменений сохранено в отчёте.' if omitted else ''
    return header+'\n\n'+'\n'.join(shown)+note+tail+'\n\n'+signal_footer(first)


def edit_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def mark_edited(identity, text):
    db = connect()
    try:
        db.execute('UPDATE messages SET edited_hash=? WHERE id=?', (edit_hash(text), identity))
        db.commit()
    finally:
        db.close()


def latest_cutoff(now=None):
    local = (now or datetime.now(MSK)).astimezone(MSK)
    end = local.replace(hour=23, minute=0, second=0, microsecond=0)
    return end if local >= end else end-timedelta(days=1)


def report_text(end, records=None):
    end = end.astimezone(MSK)
    start = end-timedelta(hours=24)
    selected = [r for r in (rows() if records is None else records) if start.timestamp() <= r['sent_at'] < end.timestamp()]
    counts = {k: 0 for k in ('won', 'lost', 'push', 'pending', 'disputed')}
    for row in selected:
        counts[(row.get('result') or {}).get('state', 'pending')] += 1
    denominator = counts['won']+counts['lost']
    rate = f"{100*counts['won']/denominator:.1f}%" if denominator else 'нет рассчитанных исходов'
    lines = [f"📊 Прогнозы за 24 часа: {start:%d.%m %H:%M} — {end:%d.%m %H:%M} МСК",
        f"Сообщений: {len({r['message_id'] for r in selected})} · прогнозов: {len(selected)} · матчей: {len({r['payload']['event'] for r in selected})}",
        f"Из них обновлений: {sum(bool(r['payload'].get('update')) for r in selected)}",
        f"✅ Зашли: {counts['won']} · ❌ Не зашли: {counts['lost']} · ↔️ Возвраты: {counts['push']}",
        f"⏳ Ожидают подтверждения: {counts['pending']} · ⚠️ Спорные: {counts['disputed']}",
        'Проход среди подтверждённых без возвратов: '+rate,
        'Каждая строка относится к исходной линии. Обновления одного матча зависимы; это не прибыль.']
    db = connect()
    try:
        started = float(db.execute("SELECT value FROM settings WHERE key='started_at'").fetchone()[0])
    finally:
        db.close()
    if start.timestamp() < started < end.timestamp():
        lines.append('Первый отчёт: история до включения автоучёта может быть неполной.')
    marks = {'won': '✅', 'lost': '❌', 'push': '↔️', 'pending': '⏳', 'disputed': '⚠️'}
    for row in selected:
        p, result = row['payload'], row.get('result') or {}
        s = p['signal']
        target = 'Матч без ОТ' if s['target'] == 'match' else ('Тайм ' if s['target'] == 'half' else 'Q')+str(s['period'])
        total = f" → {result['total']}" if 'total' in result else ''
        lines.append(f"{marks[result.get('state', 'pending')]} {p['teams']} · {target} {s['direction']} {s['line']:g}{total}")
    if not selected:
        lines.append('В этом окне отправленных прогнозов не было.')
    return '\n'.join(lines)


def chunks(text, limit=3700):
    parts, current = [], ''
    for line in text.splitlines():
        for offset in range(0, max(1, len(line)), limit):
            piece = line[offset:offset+limit]
            if len(current)+len(piece)+1 > limit:
                parts.append(current); current = ''
            current += ('\n' if current else '')+piece
    if current:
        parts.append(current)
    return parts


def report_state(cutoff):
    db = connect()
    try:
        result = db.execute('SELECT payload FROM reports WHERE cutoff=?', (cutoff,)).fetchone()
        if result:
            return json.loads(result[0])
        started = float(db.execute("SELECT value FROM settings WHERE key='started_at'").fetchone()[0])
        if cutoff < started:
            return None
        state = {'chunks': chunks(report_text(datetime.fromtimestamp(cutoff, MSK))), 'sent': []}
        db.execute('INSERT INTO reports VALUES (?,?)', (cutoff, pack(state)))
        db.commit()
        return state
    finally:
        db.close()


def report_receipt(cutoff, state):
    db = connect()
    try:
        db.execute('INSERT OR REPLACE INTO reports VALUES (?,?)', (cutoff, pack(state)))
        db.commit()
    finally:
        db.close()


def evidence_for(event_id):
    """Read one event snapshot without materializing the full checkpoint."""
    db = connect()
    try:
        row = db.execute('SELECT payload FROM evidence WHERE event_id=?',
                         (str(event_id),)).fetchone()
        return json.loads(row[0]) if row else None
    finally:
        db.close()


def export_state():
    db = connect()
    try:
        recent = [row for row in rows() if row['sent_at'] >= now_ts()-7*86400]
        signal_audit_buffer.update_results(recent)
        events = {row['payload']['event'] for row in recent}
        return {'schema': 1, 'rows': recent, 'audit_batch': signal_audit_buffer.export_state(),
                'reports': {str(k): json.loads(v) for k, v in db.execute('SELECT * FROM reports') if k >= now_ts()-8*86400},
                'evidence': {k: json.loads(v) for k, v in db.execute('SELECT * FROM evidence') if k in events},
                'started_at': float(db.execute("SELECT value FROM settings WHERE key='started_at'").fetchone()[0])}
    finally:
        db.close()


def import_state(state):
    if not state:
        return
    signal_audit_buffer.import_state(state.get('audit_batch'))
    rows_in = state.get('rows', [])
    if state.get('schema') != 1 or not isinstance(rows_in, list) or len(rows_in) > 10000:
        raise ValueError('Unsupported checkpoint')
    # Validate the whole payload before opening a write transaction. The old
    # per-row register() loop opened and committed 600+ SQLite connections on
    # every five-minute wake, which could exceed the checkpoint HTTP timeout.
    normalized = []
    for row in rows_in:
        if not isinstance(row, dict):
            raise ValueError('Invalid checkpoint row')
        identity = str(row.get('id') or '')
        payload = row.get('payload')
        if not identity or not isinstance(payload, dict):
            raise ValueError('Invalid checkpoint row')
        signal = payload.get('signal')
        message_id = row.get('message_id')
        if (isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0
                or not isinstance(payload.get('original_text'), str)
                or not isinstance(payload.get('event'), str)
                or not isinstance(payload.get('teams'), str)
                or not isinstance(signal, dict)
                or signal.get('target') not in ('match', 'quarter', 'half')
                or signal.get('direction') not in ('ТБ', 'ТМ')
                or isinstance(signal.get('line'), bool)
                or not isinstance(signal.get('line'), (int, float))
                or not math.isfinite(signal['line']) or signal['line'] < 0):
            raise ValueError('Invalid checkpoint decision')
        sent_at = row.get('sent_at')
        if isinstance(sent_at, bool) or not isinstance(sent_at, (int, float)) or not math.isfinite(sent_at):
            raise ValueError('Invalid checkpoint timestamp')
        normalized.append((identity, message_id, float(sent_at), payload, row))
    db = connect()
    try:
        with db:
            for identity, message_id, sent_at, payload, row in normalized:
                packed = pack(payload)
                # Immutable ID collisions must never overwrite the original text.
                old = db.execute('SELECT payload FROM messages WHERE id=?', (identity,)).fetchone()
                if old and old[0] != packed:
                    # A late AI annotation can arrive after checkpoint export.
                    # Keep the local annotation; all original receipt fields
                    # remain immutable and still cause a hard collision error.
                    existing = json.loads(old[0])
                    incoming = dict(payload)
                    existing.pop('ai_followup', None)
                    incoming.pop('ai_followup', None)
                    if forecast_category(existing)!=forecast_category(incoming):
                        raise ValueError('Conflicting original category')
                    existing.pop('forecast_category',None);incoming.pop('forecast_category',None)
                    if existing != incoming:
                        raise ValueError('Conflicting original decision')
                if not old:
                    db.execute('INSERT INTO messages VALUES (?,?,?,?,NULL,NULL)',
                               (identity, message_id, sent_at, packed))
                if row.get('result'):
                    current = db.execute('SELECT result FROM messages WHERE id=?', (identity,)).fetchone()
                    if current and not current[0]:
                        db.execute('UPDATE messages SET result=?,edited_hash=? WHERE id=?',
                                   (pack(row['result']), row.get('edited_hash'), identity))
            for cutoff, report in state.get('reports', {}).items():
                cutoff = float(cutoff)
                old = db.execute('SELECT payload FROM reports WHERE cutoff=?', (cutoff,)).fetchone()
                if not old or len(json.loads(old[0])['sent']) < len(report['sent']):
                    db.execute('INSERT OR REPLACE INTO reports VALUES (?,?)', (cutoff, pack(report)))
            for key, value in state.get('evidence', {}).items():
                db.execute('INSERT OR IGNORE INTO evidence VALUES (?,?)', (str(key), pack(value)))
            if state.get('started_at'):
                db.execute("UPDATE settings SET value=CAST(MIN(CAST(value AS REAL),?) AS TEXT) WHERE key='started_at'",
                           (float(state['started_at']),))
    finally:
        db.close()

