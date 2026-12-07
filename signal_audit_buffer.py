"""Bounded current signal batch; checkpointed with Telegram, never all games."""
import base64
import gzip
import hashlib
import json
import threading
import time

_LOCK = threading.RLock()
_STATE = {'schema': 1, 'generation': 0, 'started_at': 0, 'events': {}, 'last_completed': None}
_LATEST = {}
MAX_EVENTS = 10
MAX_EVENT_BYTES = 2_000_000


def select(identity, entry=None):
    with _LOCK:
        if identity not in _STATE['events']:
            if len(_STATE['events']) >= MAX_EVENTS:
                return False
            _STATE['events'][identity] = {'selected_at': time.time(), 'snapshots': [],
                'bytes': 0, 'complete': False, 'capture_limited': False, 'last_digest': None}
        if entry:
            observe([{'id': identity, **entry}])
        return True


def observe(events):
    with _LOCK:
        for event in events:
            identity = str(event.get('id'))
            item = _STATE['events'].get(identity)
            if not item or item.get('match_final_confirmed'):
                continue
            raw = json.dumps(event, ensure_ascii=False, sort_keys=True, default=str).encode()
            digest = hashlib.sha256(raw).hexdigest()
            if digest == item['last_digest']:
                continue
            packed = base64.b64encode(gzip.compress(raw)).decode()
            encoding='full-v1'
            previous=_LATEST.get(identity)
            if previous is None and item['snapshots']:
                previous=latest_snapshot(identity)
            current=json.loads(raw)
            if previous is not None:
                delta={'set':{k:v for k,v in current.items() if k not in previous or previous[k]!=v},
                       'remove':[k for k in previous if k not in current]}
                small=base64.b64encode(gzip.compress(json.dumps(delta,ensure_ascii=False,sort_keys=True).encode())).decode()
                if len(small)<len(packed):packed,encoding=small,'top-level-delta-v1'
            if item['bytes'] + len(packed) > MAX_EVENT_BYTES:
                item['capture_limited'] = True
                continue
            item['snapshots'].append({'received_at': time.time(), 'encoding':encoding, 'data_gzip_b64': packed})
            item['bytes'] += len(packed)
            item['last_digest'] = digest
            _LATEST[identity]=current


def update_results(rows):
    with _LOCK:
        for identity, item in _STATE['events'].items():
            matching = [r for r in rows if r['payload']['event'] == identity]
            # Audit readiness concerns the immutable forecast targets. Keep
            # whole-match final confirmation separate from completed quarters.
            final_bases = {'primary_explicit_finished_protocol', 'final_protocol_corroborated_by_primary'}
            allowed = final_bases | {'primary_completed_period'}
            item['complete'] = bool(matching) and all((r.get('result') or {}).get('state') in ('won','lost','push') and (r.get('result') or {}).get('evidence',{}).get('basis') in allowed for r in matching)
            item['match_final_confirmed'] = any((r.get('result') or {}).get('evidence', {}).get('basis') in final_bases for r in matching)


def export_state():
    with _LOCK:
        return json.loads(json.dumps(_STATE))


def iter_snapshots(identity):
    with _LOCK:
        item = _STATE['events'].get(str(identity))
        snapshots = list(item.get('snapshots', [])) if item else []
    current=None
    for snapshot in snapshots:
        value=json.loads(gzip.decompress(base64.b64decode(snapshot['data_gzip_b64'])))
        if snapshot.get('encoding')=='top-level-delta-v1':
            if current is None:raise ValueError('Delta without initial snapshot')
            for key in value['remove']:current.pop(key,None)
            current.update(value['set'])
        else:current=value
        yield {'received_at':snapshot['received_at'],'event':json.loads(json.dumps(current))}


def latest_snapshot(identity):
    with _LOCK:
        if str(identity) in _LATEST:return json.loads(json.dumps(_LATEST[str(identity)]))
        last=None
        for snapshot in iter_snapshots(identity):last=snapshot['event']
        if last is not None:_LATEST[str(identity)]=last
        return last


def import_state(state):
    if not state:
        return
    if state.get('schema') != 1 or not isinstance(state.get('events'), dict) or len(state['events']) > MAX_EVENTS:
        raise ValueError('Invalid audit buffer')
    for item in state['events'].values():
        if not isinstance(item, dict) or not isinstance(item.get('snapshots'), list) or sum(len(s.get('data_gzip_b64','')) for s in item['snapshots']) > MAX_EVENT_BYTES:
            raise ValueError('Audit snapshot limit exceeded')
    with _LOCK:
        if state.get('generation', 0) > _STATE['generation']:
            _STATE.update(state)
            _LATEST.clear()
        elif state.get('generation', 0) == _STATE['generation']:
            for identity, item in state['events'].items():
                if identity not in _STATE['events'] and len(_STATE['events']) < MAX_EVENTS:
                    _STATE['events'][identity] = item


def acknowledge(generation, deployed_commit, report_digest):
    """Owner workflow invokes only after separately verifying report and live deploy."""
    with _LOCK:
        last = _STATE.get('last_completed') or {}
        if last.get('generation') == generation and last.get('commit') == deployed_commit and last.get('report_digest') == report_digest:
            return last
        if generation != _STATE['generation'] or len(_STATE['events']) != MAX_EVENTS or not all(e['complete'] for e in _STATE['events'].values()):
            raise ValueError('Audit batch not ready')
        if not deployed_commit or not isinstance(report_digest, str) or len(report_digest) != 64 or any(c not in '0123456789abcdef' for c in report_digest):
            raise ValueError('Publication and report receipts required')
        receipt = {'generation': generation, 'events': list(_STATE['events']),
                   'commit': deployed_commit, 'report_digest': report_digest, 'completed_at': time.time()}
        _STATE.update(generation=generation+1, started_at=time.time(), events={}, last_completed=receipt)
        _LATEST.clear()
        return receipt


def status():
    with _LOCK:
        return {'generation': _STATE['generation'], 'selected': len(_STATE['events']),
                'complete': sum(e['complete'] for e in _STATE['events'].values()),
                'match_finals': sum(bool(e.get('match_final_confirmed')) for e in _STATE['events'].values()),
                'limit': MAX_EVENTS, 'capture_limited': sum(e['capture_limited'] for e in _STATE['events'].values()),
                'ready': len(_STATE['events']) == MAX_EVENTS and all(e['complete'] for e in _STATE['events'].values())}
