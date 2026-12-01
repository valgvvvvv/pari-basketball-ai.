"""Restore/checkpoint only the owner's signal lifecycle; never a second poller.

Keep this file in signal-detector.yml push paths so a post-deploy checkpoint
sync can rehydrate the volatile Render process before Telegram delivery resumes.
After a Render restart, run this sync again against the new process; a sync to the
previous instance does not survive the restart.
"""
import hashlib
import gzip
import hmac
import json
import os
from pathlib import Path
import sys
import time
import urllib.request
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import signal_lifecycle


def sync(state=None, opener=None, sleep=time.sleep):
    token, owner = os.environ['SIGNAL_BOT_TOKEN'], os.environ['SIGNAL_CHAT_ID']
    site = os.environ.get('SIGNAL_SITE_URL', 'https://pari-basketball-ai.onrender.com').rstrip('/')
    if site != 'https://pari-basketball-ai.onrender.com':
        raise ValueError('Unexpected signal service')
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
    body = gzip.compress(json.dumps({'owner': owner, 'state': state or {}}, ensure_ascii=False, allow_nan=False).encode())
    last_error = 'no response'
    for attempt in range(5):
        timestamp = str(int(time.time()))
        signature = hmac.new(token.encode(), timestamp.encode()+b'.'+body, hashlib.sha256).hexdigest()
        request = urllib.request.Request(site+'/internal/signals/lifecycle', data=body,
            headers={'Content-Type': 'application/json', 'Content-Encoding': 'gzip', 'X-Signal-Timestamp': timestamp,
                     'X-Signal-Signature': signature}, method='POST')
        try:
            with opener.open(request, timeout=45) as response:
                response_body = response.read()
                result = json.loads(response_body.decode('utf-8'))
                status = getattr(response, 'status', 200)
            if status != 200:
                last_error = f'HTTP {status}: {response_body[:400].decode("utf-8", "replace")}'
            elif not isinstance(result, dict) or result.get('schema') != 1:
                last_error = f'unsupported checkpoint response: {response_body[:400].decode("utf-8", "replace")}'
            else:
                return result
        except urllib.error.HTTPError as exc:
            detail = exc.read(400).decode('utf-8', 'replace')
            last_error = f'HTTP {exc.code}: {detail}'
        except Exception as exc:
            last_error = f'{type(exc).__name__}: {str(exc)[:300]}'
        if attempt == 4:
            raise RuntimeError(f'Signal checkpoint unavailable; previous cache retained; {last_error}') from None
        sleep(10)


if __name__ == '__main__':
    folder = Path(os.environ.get('SIGNAL_DATA_DIR', '.signal-state'))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder/'lifecycle.json'
    state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    result = sync(state)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temporary.replace(path)
    rows = result.get('rows', [])
    result_counts = {}
    for row in rows:
        state = (row.get('result') or {}).get('state', 'pending')
        result_counts[state] = result_counts.get(state, 0) + 1
    print('Signal checkpoint saved:', len(rows), 'messages;',
          len(result.get('reports', {})), 'report windows')
    print('Signal result states:', json.dumps(result_counts, ensure_ascii=False, sort_keys=True),
          '; graded:', sum(v for k, v in result_counts.items() if k != 'pending'),
          '; pending:', result_counts.get('pending', 0))
    groups_by_message = {}
    for row in rows:
        groups_by_message.setdefault(row.get('message_id'), []).append(row)
    recent_results = sorted((row for row in rows if row.get('result')),
                            key=lambda row: float(row.get('sent_at') or 0), reverse=True)[:8]
    recent_summary = []
    for row in recent_results:
        signal = (row.get('payload') or {}).get('signal') or {}
        outcome = row.get('result') or {}
        group = groups_by_message.get(row.get('message_id'), [row])
        expected_hash = signal_lifecycle.edit_hash(signal_lifecycle.group_text(group))
        recent_summary.append({
            'event': (row.get('payload') or {}).get('event'),
            'target': signal.get('target'),
            'period': signal.get('period'),
            'line': signal.get('line'),
            'direction': signal.get('direction'),
            'result': outcome.get('state'),
            'total': outcome.get('total'),
            'telegram_result_edit_confirmed': all(item.get('edited_hash') == expected_hash for item in group),
        })
    print('Recent settled signals:', json.dumps(recent_summary, ensure_ascii=False, sort_keys=True))
