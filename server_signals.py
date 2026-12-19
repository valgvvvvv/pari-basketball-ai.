"""Owner-only Telegram delivery for the in-process priority detector."""
import asyncio
import hashlib
import json
import logging
import math
import os
import sqlite3
import time
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path
import tempfile

import httpx
import signal_lifecycle as lifecycle
import local_ai
from runtime_logging import emit_diagnostic

logging.getLogger('httpx').setLevel(logging.WARNING)
STATE_PATH = Path(os.environ.get('SIGNAL_STATE_PATH', str(Path(tempfile.gettempdir()) / 'pari_signal_state.sqlite3')))
INTERVAL_SECONDS = 5
QUARTER_SIGNAL_START_SECONDS = 270
QUARTER_SIGNAL_END_SECONDS = 440
STATUS = {'mode': 'server', 'delivery_version': '2026-12-19-push-priority-v22',
          'ai_delivery_tracking_started_at':time.time(),
          'interval_seconds': INTERVAL_SECONDS, 'checked_at_utc': None,
          'cards': [], 'error': None, 'sent': 0, 'commands_checked_at_utc': None}
LOCK = asyncio.Lock()
COMMAND_LOCK = asyncio.Lock()
PENDING = {}
RETRY_AT = {}
WAKE = asyncio.Event()
RESULT_LOCK = asyncio.Lock()
_RESULT_LOOP = None


def publish_ai_followup(identity,record):
    """Called by the inference thread: attach promptly and wake the editor safely."""
    changed=0
    db=lifecycle.connect()
    try:
        rows=db.execute("SELECT id,message_id,sent_at,payload,result,edited_hash FROM messages WHERE result IS NULL AND sent_at>=? AND json_extract(payload,'$.event')=?",
            (time.time()-180,str(identity))).fetchall()
    finally:db.close()
    for r in rows:
        row=dict(zip(('id','message_id','sent_at','payload','result','edited_hash'),r))
        row['payload']=json.loads(row['payload'])
        changed+=bool(lifecycle.save_ai_followup(row,{'period':record.get('period'),'local_ai_review':record}))
    if changed and _RESULT_LOOP is not None and not _RESULT_LOOP.is_closed():
        _RESULT_LOOP.call_soon_threadsafe(RESULT_WAKE.set)
    return changed


def waiting_for_ai(records,key):
    return any(key_for(r['payload'])==key and not r.get('result') and not r['payload'].get('ai_followup') and
        ((r['payload'].get('ai_at_send')or{}).get('status')=='pending' or
         (r['payload'].get('ai_at_send')or{}).get('stale')) for r in records)
FINAL_CHECK_LOCK = asyncio.Lock()
REPORT_LOCK = asyncio.Lock()
RESULT_WAKE = asyncio.Event()
_TELEGRAM_CLIENT = None
_TELEGRAM_LOOP = None
_TELEGRAM_RETRY_UNTIL = 0
_TELEGRAM_NETWORK_RETRY_UNTIL = 0
_TELEGRAM_NETWORK_FAILURES = 0
_TELEGRAM_PROBING = False
_TELEGRAM_TEXT_VERIFIED = set()
_EDIT_RETRY_AT = {}
_FINAL_TASK = None
_DAILY_TASK = None


def record_ai_ack(message_id, sent_at, review, acknowledged_at=None):
    """Bounded runtime delivery evidence; generation time is not delivery time."""
    if review.get('status')!='shadow' or review.get('outlook')not in ('over','under'):return
    if sent_at<STATUS.get('ai_delivery_tracking_started_at',0):return
    at=time.time() if acknowledged_at is None else acknowledged_at
    samples=STATUS.setdefault('ai_delivery_acknowledgements',{})
    key=str(message_id);sample=samples.setdefault(key,{'signal_sent_at':sent_at})
    delay=round(max(0,at-sent_at),3)
    sample.setdefault('first_answer_seconds',delay)
    if not review.get('stale'):
        sample.setdefault('first_fresh_answer_seconds',delay)
        sample.setdefault('first_fresh_acknowledged_at',at)
    sample.update(last_acknowledged_at=at,last_generated_at=review.get('generated_at'),
                  last_inference_seconds=review.get('duration_seconds'),last_stale=bool(review.get('stale')))
    while len(samples)>50:samples.pop(next(iter(samples)))


class TelegramRetryAfter(RuntimeError):
    def __init__(self, seconds):
        self.retry_after = seconds
        super().__init__('Telegram rate limit; retry scheduled')


class TelegramAPIError(RuntimeError):
    def __init__(self,code,description):
        value=str(description or '').lower()
        self.code=code
        self.kind='upstream_unavailable' if isinstance(code,int) and code>=500 else next((kind for phrase,kind in (
            ('message to edit not found','message_not_found'),('message can\'t be edited','message_not_editable'),
            ('message cannot be edited','message_not_editable'),('chat not found','chat_not_found'),
            ('bot was blocked','bot_blocked'),('message is too long','text_too_long')) if phrase in value),'unknown_rejection')
        super().__init__(f'Telegram API rejected request ({code}: {self.kind})')


class TelegramTransportError(RuntimeError):
    """Useful error category without a token-bearing URL or raw exception."""
    def __init__(self,kind,retry_after=3):
        self.kind=kind
        self.retry_after=retry_after
        super().__init__('Telegram connection failed: '+kind)


def transport_failed(kind,http_status=None):
    global _TELEGRAM_NETWORK_FAILURES,_TELEGRAM_NETWORK_RETRY_UNTIL
    _TELEGRAM_NETWORK_FAILURES+=1
    delay=min(30,3*2**min(4,_TELEGRAM_NETWORK_FAILURES-1))
    _TELEGRAM_NETWORK_RETRY_UNTIL=time.time()+delay
    STATUS['telegram_transport']={'state':'unavailable','reason':kind,
        'http_status':http_status,'consecutive_failures':_TELEGRAM_NETWORK_FAILURES,
        'retry_at':_TELEGRAM_NETWORK_RETRY_UNTIL,
        'failed_at_utc':datetime.now(timezone.utc).isoformat()}


def transport_connected():
    global _TELEGRAM_NETWORK_FAILURES,_TELEGRAM_NETWORK_RETRY_UNTIL
    _TELEGRAM_NETWORK_FAILURES=0;_TELEGRAM_NETWORK_RETRY_UNTIL=0
    STATUS['telegram_transport']={'state':'connected','last_success_at_utc':datetime.now(timezone.utc).isoformat()}


async def recover_transport():
    """One read-only probe; no send lock, no reset of receipts or pending updates."""
    global _TELEGRAM_PROBING
    if not _TELEGRAM_NETWORK_FAILURES:return True
    if _TELEGRAM_PROBING or time.time()<max(_TELEGRAM_NETWORK_RETRY_UNTIL,_TELEGRAM_RETRY_UNTIL):return False
    _TELEGRAM_PROBING=True
    try:
        await telegram('getMe')
        WAKE.set();RESULT_WAKE.set()
        return True
    except (TelegramTransportError,TelegramAPIError,TelegramRetryAfter):return False
    finally:_TELEGRAM_PROBING=False


async def close_transport():
    global _TELEGRAM_CLIENT, _TELEGRAM_LOOP
    if _TELEGRAM_CLIENT is not None:
        await _TELEGRAM_CLIENT.aclose()
    _TELEGRAM_CLIENT = _TELEGRAM_LOOP = None


def enabled():
    return (os.environ.get('SIGNAL_SERVER_ENABLED') == '1' and
            bool(os.environ.get('SIGNAL_BOT_TOKEN')) and
            os.environ.get('SIGNAL_CHAT_ID', '').isdigit() and
            int(os.environ['SIGNAL_CHAT_ID'])>0)


def owner_message(message):
    owner=os.environ.get('SIGNAL_CHAT_ID','')
    chat=message.get('chat')or{};sender=message.get('from')or{}
    return (owner.isdigit() and int(owner)>0 and chat.get('type')=='private' and
            str(chat.get('id'))==owner and str(sender.get('id'))==owner and
            sender.get('is_bot') is not True)


def experimental_enabled():
    return os.environ.get('SIGNAL_EXPERIMENTAL_ENABLED') == '1'


def notification_mode():
    if not experimental_enabled() or os.environ.get('SIGNAL_CONFIRMED_ONLY')=='1':return 'confirmed_only'
    return 'signals_and_site_calculations' if os.environ.get('SIGNAL_SITE_CALCULATIONS_ENABLED')=='1' else 'validated_only'


def notification_policy_allows(card,for_delivery=False):
    """Quarter entries only during played 4:30–7:20, including queue age."""
    signal = card.get('signal') or {}
    target = signal.get('target')
    period = signal.get('period')
    origin = card.get('origin') or {}
    period_count = origin.get('period_count')
    elapsed = signal.get('elapsedSeconds')
    length = signal.get('periodLengthSeconds')
    origin_length = origin.get('period_length_seconds')
    if (isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or
            isinstance(length, bool) or not isinstance(length, (int, float)) or
            isinstance(origin_length, bool) or not isinstance(origin_length, (int, float)) or
            not math.isfinite(elapsed) or not math.isfinite(length) or
            not math.isfinite(origin_length) or length != origin_length or
            elapsed < 0 or elapsed >= length):
        return False
    allowed=(target == 'quarter' and period_count == 4 and length in (600, 720) and
            isinstance(period, int) and not isinstance(period, bool) and 1 <= period <= 4 and
            QUARTER_SIGNAL_START_SECONDS <= elapsed <= QUARTER_SIGNAL_END_SECONDS)
    if not allowed or not for_delivery:return allowed
    entry=card.get('entry_state')or{}
    observed=entry.get('checked_at_utc') or entry.get('feed_checked_at_utc') or (signal.get('market')or{}).get('quotedAtUtc')
    if observed and entry.get('timer_paused') is not True:
        try:age=time.time()-lifecycle.stamp(observed)
        except (ValueError,TypeError,OverflowError):return False
        # Conservative upper bound: a queue delay cannot extend the window.
        if not math.isfinite(age) or age<0 or elapsed+age>QUARTER_SIGNAL_END_SECONDS:return False
    return True


def experimental_cards(result):
    """Forward robust site watchlist signals without pretending the market is verified."""
    if not experimental_enabled():
        STATUS['selection_diagnostics'] = {'mode': 'confirmed_only', 'selected': 0}
        return []
    selected = []
    rejected = {}
    blocked = {'data', 'window', 'preliminary', 'probabilities', 'suspended', 'overtime', 'calibration', 'validation', 'context', 'regime', 'edge'}
    candidates = result.get('researchCandidates', [])
    for card in candidates:
        signal = card.get('signal', {})
        robust = signal.get('robustness') or {}
        probability = robust.get('probabilityMin')
        reasons = []
        if not notification_policy_allows(card):
            reasons.append('time_or_format_policy')
        if signal.get('watchlist') is not True:
            reasons.append('not_site_watchlist')
        if signal.get('calibrated') is not True:
            reasons.append('probabilities_not_calibrated')
        if signal.get('independentValidation') is not True:
            reasons.append('independent_validation_missing')
        # A robust Telegram signal must have a verified, current market on both sides.
        # Unverified market context is allowed only through the separately labeled
        # calculation_direction_cards() preliminary fallback.
        if signal.get('marketReady') is not True:
            reasons.append('market_not_ready')
        if robust.get('available') is not True:
            reasons.append('robustness_unavailable')
        if robust.get('directionStable') is not True:
            reasons.append('direction_unstable')
        if (isinstance(probability, bool) or not isinstance(probability, (int, float)) or
                not math.isfinite(probability) or not .65 <= probability <= 1):
            reasons.append('probability_below_0_65_or_missing')
        for code in sorted(blocked.intersection(signal.get('reasonCodes', []))):
            reasons.append('signal_' + code)
        if reasons:
            for reason in reasons:
                rejected[reason] = rejected.get(reason, 0) + 1
            continue
        selected.append({**card, 'experimental': True})
    STATUS['selection_diagnostics'] = {
        'mode': 'experimental_watchlist', 'research_candidates_seen': len(candidates),
        'selected': len(selected), 'rejected': rejected,
        'market_readiness_required': True,
    }
    return sorted(selected, key=lambda card: (-card['signal']['robustness']['probabilityMin'], str(card['event'])))


def calculation_direction_cards(result):
    """Central site calculation directions, clearly labeled as preliminary fallback."""
    # Mirror the site's selectCalculatedDirections blockers. Threshold and edge
    # are warnings shown in Telegram, not hidden selection gates for a calculation.
    blocked = {'data', 'probabilities', 'rules',
               'overtime', 'prices', 'quote', 'suspended'}
    grouped = {}
    for row in result.get('evaluations', []):
        signal = row.get('decision') or {}
        target = signal.get('target')
        if target not in ('quarter', 'half', 'match') or signal.get('calculationAvailable') is not True:
            continue
        if blocked.intersection(signal.get('reasonCodes') or []):
            continue
        probability = signal.get('probability')
        if (isinstance(probability, bool) or not isinstance(probability, (int, float)) or
                not math.isfinite(probability) or not 0 <= probability <= 1):
            continue
        event = row.get('source_event_snapshot') or {}
        event_id = str(row.get('event_id') or event.get('id') or '')
        if event_id:
            grouped.setdefault((event_id, target), []).append(row)
    selected = []
    for (event_id, target), rows in grouped.items():
        rows.sort(key=lambda row: float(row['decision'].get('line', 0)))
        row = rows[(len(rows)-1)//2]
        signal = dict(row['decision'])
        event = row.get('source_event_snapshot') or {}
        prediction = row.get('prediction') or {}
        checked_at = row.get('captured_at_utc') or event.get('feed_checked_at_utc')
        try:
            expires = datetime.fromisoformat(str(checked_at).replace('Z', '+00:00')).timestamp()*1000 + 90000
        except Exception:
            expires = time.time()*1000 + 90000
        score = prediction.get('score') or []
        context = ' · '.join(str(value) for value in (
            event.get('league') or '',
            ':'.join(str(int(x)) for x in score) if len(score) == 2 else '',
            'Q'+str(signal.get('period')) if target == 'quarter' else 'Q4',
            prediction.get('clock') or '',
        ) if value)
        selected.append({
            'event': event_id,
            'teams': str(event.get('team1') or 'Команда 1') + ' — ' + str(event.get('team2') or 'Команда 2'),
            'label': 'Расчётное направление · ' + target + ' · ' + str(signal.get('direction')) + ' ' + str(signal.get('line')),
            'context': context, 'expires': expires,
            'signal': {**signal, 'marketReady': not blocked.intersection(signal.get('reasonCodes') or [])},
            'calculation_only': True,
        })
    return sorted(selected, key=lambda card: (-card['signal']['probability'], str(card['event'])))


def notification_cards(result):
    """Keep verified signals and explicitly opted-in research observations distinct."""
    if not experimental_enabled() or os.environ.get('SIGNAL_CONFIRMED_ONLY') == '1':
        STATUS['selection_diagnostics'] = {'mode': 'confirmed_only', 'selected': 0}
        return []
    raw_candidates = list(result.get('cards', [])) + list(result.get('researchCandidates', []))
    candidates = [card for card in raw_candidates if (card.get('signal')or{}).get('statisticsReady') is True
                  and (card.get('signal')or{}).get('statisticsUsed') is True
                  and (card.get('signal')or{}).get('analysisConfirmed') is True]
    incomplete = len(raw_candidates)-len(candidates)
    confirmed = experimental_cards({'researchCandidates': candidates})
    observations=[]
    observation_enabled=os.environ.get('SIGNAL_SITE_CALCULATIONS_ENABLED')=='1'
    raw_calculations=result.get('calculationCandidates') or calculation_direction_cards(result)
    confirmed_keys={(str(c['event']),c['signal']['target'],c['signal']['period']) for c in confirmed}
    blocked_observations=0
    observation_rejections={}
    for card in raw_calculations:
        s=card.get('signal')or{}
        key=(str(card.get('event')),s.get('target'),s.get('period'))
        if key in confirmed_keys:continue
        failed=([] if observation_enabled else ['observations_disabled'])
        if s.get('target')!='quarter':failed.append('quarter_only')
        if s.get('marketReady') is not True:failed.append('market_not_ready')
        if not notification_policy_allows(card):failed.append('outside_4m30_to_7m20_or_format')
        failed+=sorted(set(s.get('reasonCodes')or[])&{'data','probabilities','rules','overtime','prices','quote','suspended'})
        if failed:
            for reason in failed:observation_rejections[reason]=observation_rejections.get(reason,0)+1
            blocked_observations+=1;continue
        observations.append({**card,'experimental':True,'calculation_only':True})
    STATUS['selection_diagnostics'] = {
        **STATUS.get('selection_diagnostics', {}),
        'mode':notification_mode(),
        'site_priority_seen': len(result.get('cards', [])),
        'research_candidates_seen': len(result.get('researchCandidates', [])),
        'calculation_candidates_seen': len(result.get('calculationCandidates', [])),
        'confirmed_selected': len(confirmed),
        'preliminary_selected':len(observations),
        'selected':len(confirmed)+len(observations),
        'incomplete_statistics_rejected':incomplete,
        'preliminary_delivery_enabled':observation_enabled,
        'calculation_observations_blocked':blocked_observations,
        'calculation_observation_rejections':observation_rejections,
        'policy': 'quarter_4m30s_to_7m20s_only',
    }
    return confirmed+observations

def message_for(card):
    ai_note=local_ai.telegram_line(card)
    if not card.get('experimental'):
        return lifecycle.clean_text('🔔 Сигнал\n' + lifecycle.match_heading(card) + '\n' + card['label'] + '\n' + card['context'] +
                ('\n'+ai_note if ai_note else '')+'\n\nДетектор сервера · оценка модели не калибрована.\nhttps://pari-basketball-ai.onrender.com/')+'\n\n'+lifecycle.signal_footer(card)
    signal = card['signal']
    target = ('Матч · основное время' if signal['target'] == 'match' else
              'Тайм ' + str(signal['period']) if signal['target'] == 'half' else 'Четверть Q' + str(signal['period']))
    label = target + ' · ' + signal['direction'] + ' ' + format(signal['line'], 'g')
    reason_notes = {
        'rules': 'Правила расчёта рынка не подтверждены.',
        'prices': 'Нет подтверждённых котировок обеих сторон.',
        'quote': 'Свежесть котировки не подтверждена.',
        'context': 'Недостаточно подтверждённой игровой статистики.',
        'regime': 'Обнаружен нестандартный игровой режим.',
        'edge': 'Положительное преимущество относительно линии не подтверждено.',
        'threshold': 'Оценка модели ниже порога 65%.',
    }
    unresolved = [reason_notes[key] for key in signal.get('reasonCodes', []) if key in reason_notes]
    market_note = ('\nРынок совместим; преимущество не проверено.' if signal.get('marketReady') else
                   '\nПредварительный сигнал для наблюдения: ' + ' '.join(unresolved or ['часть рыночных условий не подтверждена.']))
    if 'overtime' in signal.get('reasonCodes', []):
        market_note = '\nМатч с овертаймом: прогноз не учитывает ОТ. Сигнал не отправляется.'
    heading = ('🔔 Расчётное направление · предварительный ориентир\n' if card.get('calculation_only') else
               '🔄 Обновление · экспериментальный прогноз\n' if card.get('update') else
               '🔔 Сигнал · экспериментальный прогноз\n')
    probability = signal.get('probability')
    probability_note = ('Оценка модели: ' + format(probability*100, '.1f') +
                        '%. Вероятность не калибрована.' if card.get('calculation_only') and
                        isinstance(probability, (int, float)) and math.isfinite(probability) else '')
    stability_note = ('Сценарная устойчивость направления не подтверждена; это не уверенный сигнал.' if card.get('calculation_only') else
                      'Направление сохраняется в сценариях риска. Это не проверенная вероятность выигрыша.')
    components=(signal.get('ensemble')or{}).get('components')or[]
    composition='Компоненты: '+', '.join(str(x.get('label')or x.get('family')) for x in components) if components else ''
    review=card.get('delivery_review')or{}
    comparison_note='Обучаемая модель расходится с направлением.' if review.get('challenger_disagrees') else ''
    return lifecycle.clean_text((heading + lifecycle.match_heading(card) + '\n' + label +
            '\n' + stability_note + ('\n' + probability_note if probability_note else '') +
            ('\n'+composition if composition else '')+('\n'+comparison_note if comparison_note else '')+
            '\n' + card.get('context', '') +
            market_note + ('\n'+ai_note if ai_note else '') +
            '\nИзменение линии — обновление наблюдения, а не новый вход.' +
            '\n\nПредварительное направление. Вероятность и преимущество не подтверждены независимой проверкой.' +
            '\nhttps://pari-basketball-ai.onrender.com/\n⏳ Ожидает подтверждения результата.'))+'\n\n'+lifecycle.signal_footer(card)


_STATE_DB_INIT_LOCK = threading.Lock()
_STATE_DB_INITIALIZED_PATHS = set()


def connection():
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    key = str(STATE_PATH.resolve())
    if not STATE_PATH.exists():
        with _STATE_DB_INIT_LOCK:
            _STATE_DB_INITIALIZED_PATHS.discard(key)
    db = sqlite3.connect(STATE_PATH, timeout=30)
    db.execute('PRAGMA busy_timeout=30000')
    if key not in _STATE_DB_INITIALIZED_PATHS:
        try:
            with _STATE_DB_INIT_LOCK:
                if key not in _STATE_DB_INITIALIZED_PATHS:
                    db.execute('PRAGMA journal_mode=WAL')
                    db.execute('CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY, sent_at REAL)')
                    db.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY,value TEXT)')
                    db.commit()
                    _STATE_DB_INITIALIZED_PATHS.add(key)
        except Exception:
            db.close()
            raise
    return db


def get(db, key, default=''):
    row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return row[0] if row else default


def put(db, key, value):
    db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, str(value)))
    db.commit()


def key_for(card):
    s = card['signal']
    tier = 'preliminary' if card.get('calculation_only') else 'confirmed'
    identity = ['notification-v4', tier, str(card['event']), s['target'],
                s['period'] if s['target'] in ('quarter', 'half') else 0, float(s['line']), s['direction']]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def exposure_key(card):
    s = card['signal']
    return json.dumps([str(card['event']), s['target'], s['period'] if s['target'] in ('quarter', 'half') else 0])


def audit_delivery(card, state, message_id=None):
    import forecast_journal
    forecast_journal.record_notification(card['forecast_id'], state, message_id,
        notification_text=message_for(card) if state == 'sent' else None,
        notification_card={k: card.get(k) for k in ('event', 'teams', 'signal', 'origin', 'update', 'entry_state', 'delivery_review', 'calculation_only')} if state == 'sent' else None)


async def telegram(method, **payload):
    global _TELEGRAM_CLIENT, _TELEGRAM_LOOP, _TELEGRAM_RETRY_UNTIL
    if 'chat_id' in payload and str(payload['chat_id'])!=os.environ.get('SIGNAL_CHAT_ID'):
        raise ValueError('Telegram destination is not the owner')
    if _TELEGRAM_RETRY_UNTIL > time.time():
        raise TelegramRetryAfter(_TELEGRAM_RETRY_UNTIL-time.time())
    if method!='getMe' and (_TELEGRAM_PROBING or _TELEGRAM_NETWORK_RETRY_UNTIL>time.time()):
        raise TelegramTransportError('recovery_backoff',max(1,_TELEGRAM_NETWORK_RETRY_UNTIL-time.time()))
    try:
        loop = asyncio.get_running_loop()
        if _TELEGRAM_CLIENT is None or _TELEGRAM_CLIENT.is_closed or _TELEGRAM_LOOP is not loop:
            _TELEGRAM_CLIENT = httpx.AsyncClient(timeout=httpx.Timeout(8, connect=3, pool=2))
            _TELEGRAM_LOOP = loop
        options={'timeout':httpx.Timeout(20,connect=3,pool=2)} if method=='getMe' else {}
        response = await _TELEGRAM_CLIENT.post('https://api.telegram.org/bot' + os.environ['SIGNAL_BOT_TOKEN'] + '/' + method, json=payload,**options)
        data = response.json()
        if response.status_code == 429 or data.get('error_code') == 429:
            try:
                seconds = float((data.get('parameters') or {}).get('retry_after', 3))
                if not math.isfinite(seconds) or seconds < 1:
                    seconds = 3
            except (TypeError, ValueError):
                seconds = 3
            _TELEGRAM_RETRY_UNTIL = time.time()+seconds
            raise TelegramRetryAfter(seconds)
        if not data.get('ok'):
            if method == 'editMessageText' and 'message is not modified' in str(data.get('description', '')).lower():
                transport_connected()
                return {'unchanged': True}
            error=TelegramAPIError(data.get('error_code',response.status_code),data.get('description'))
            if error.kind=='upstream_unavailable':transport_failed(error.kind,response.status_code)
            else:STATUS['telegram_transport']={'state':'rejected','reason':error.kind,'http_status':response.status_code,
                    'failed_at_utc':datetime.now(timezone.utc).isoformat()}
            raise error
        transport_connected()
        return data['result']
    except (TelegramRetryAfter,TelegramAPIError):
        raise
    except Exception as exc:
        # Never include an HTTP exception or a token-bearing request URL.
        kind=('connect_timeout' if isinstance(exc,httpx.ConnectTimeout) else
              'read_timeout' if isinstance(exc,httpx.ReadTimeout) else
              'pool_timeout' if isinstance(exc,httpx.PoolTimeout) else
              'connect_error' if isinstance(exc,httpx.ConnectError) else
              'protocol_error' if isinstance(exc,httpx.RemoteProtocolError) else 'transport_error')
        transport_failed(kind)
        raise TelegramTransportError(kind) from None


async def say(text):
    return await telegram('sendMessage', chat_id=int(os.environ['SIGNAL_CHAT_ID']), text=text,
                          link_preview_options={'is_disabled': True})


def public_status():
    import signal_audit_buffer
    checked = STATUS['checked_at_utc']
    age = (datetime.now(timezone.utc)-datetime.fromisoformat(checked)).total_seconds() if checked else None
    return {**STATUS, 'delivery_trigger': 'new_snapshot_event', 'delivery_retry_check_seconds': 1,
            'audit_batch': signal_audit_buffer.status(),
            'pending_notifications': len(PENDING),
            'telegram_retry_after_seconds': round(max(0, _TELEGRAM_RETRY_UNTIL-time.time()), 1),
            'daily_report_timezone': 'Europe/Moscow', 'daily_report_hour': 23, 'enabled': enabled(), 'notification_mode': notification_mode(), 'state_persistent': os.environ.get('PARI_LOCAL_MODE') == '1',
            'age_seconds': round(age, 1) if age is not None else None,
            'detector_fresh': age is not None and 0 <= age <= 90,
            'checkpoint_ready': STATUS.get('checkpoint_ready') is True,
            'delivery_waiting_for_checkpoint': STATUS.get('delivery_waiting_for_checkpoint', False),
            'limitation': ('Local PC must remain on and connected; state is checkpointed on disk.' if os.environ.get('PARI_LOCAL_MODE') == '1' else 'Runs while the free Render service is awake; state is lost after ephemeral disk resets.')}


async def deliver(cards, current_only=False):
    if not enabled():
        return
    # The service uses an ephemeral disk. Do not send anything after a restart
    # until GitHub Actions has restored the signed lifecycle checkpoint; otherwise
    # the process could forget an already-sent Telegram receipt and duplicate it.
    if STATUS.get('checkpoint_ready') is not True:
        STATUS['delivery_waiting_for_checkpoint'] = True
        return
    STATUS.pop('delivery_waiting_for_checkpoint', None)
    async with LOCK, RESULT_LOCK:
        db = connection()
        try:
            if get(db, 'paused') == '1':
                return
            failures = []
            decisions = []
            policy_rejections = {}
            # One immutable lifecycle snapshot is enough for the whole delivery
            # batch. Refresh it in memory after a successful registration instead
            # of reopening and rereading SQLite for every Telegram card.
            records = await asyncio.to_thread(lifecycle.rows)
            if current_only:
                # Take the latest snapshot after lock and receipt waits.
                latest = {key_for(item): item for item in cards}
                latest.update(PENDING)
                cards = list(latest.values())
            if len(cards) > 1:
                known = {exposure_key(row['payload']) for row in records}
                cards = sorted(cards, key=lambda item: exposure_key(item) in known)
            for card in cards:
                if not notification_policy_allows(card,for_delivery=True):
                    signal = card.get('signal') or {}
                    origin = card.get('origin') or {}
                    reason = ('period_count' if origin.get('period_count') != 4 else
                              'missing_or_invalid_clock' if not isinstance(signal.get('elapsedSeconds'), (int, float)) or
                                  not isinstance(signal.get('periodLengthSeconds'), (int, float)) else
                              'outside_quarter_window' if signal.get('target') == 'quarter' else
                              'outside_match_window' if signal.get('target') == 'match' else 'unsupported_target')
                    policy_rejections[reason] = policy_rejections.get(reason, 0) + 1
                    continue
                key = key_for(card)
                decision = {'event': str(card['event']), 'target': card['signal']['target'],
                            'period': card['signal']['period'], 'line': card['signal']['line'],
                            'direction': card['signal']['direction']}
                decisions.append(decision)
                if current_only:
                    current_card = PENDING.get(key)
                    if current_card is None:
                        decision['state'] = 'replaced'
                        continue
                    # The detector rebuilds card objects on every live refresh.
                    # If the identity key is unchanged, send the newest version
                    # rather than dropping it because object identity changed.
                    card = current_card
                if card['expires'] <= time.time()*1000:
                    decision['state'] = 'expired'
                    continue
                market = card['signal'].get('market') or {}
                quoted = market.get('quotedAtUtc')
                if quoted:
                    try:
                        quote_age = time.time() - lifecycle.stamp(quoted)
                    except (ValueError, TypeError):
                        quote_age = float('inf')
                    if not 0 <= quote_age <= 30 or market.get('suspended') is True:
                        decision['state'] = 'stale_or_suspended_market'
                        continue
                if db.execute('SELECT 1 FROM sent WHERE key=?', (key,)).fetchone():
                    decision['state'] = 'already_sent'
                    if not waiting_for_ai(records,key):local_ai.clear_signal_priority(card['event'])
                    if PENDING.get(key) is card:
                        PENDING.pop(key, None)
                    continue
                if RETRY_AT.get(key, 0) > time.time():
                    decision['state'] = 'retry_wait'
                    continue
                if not card.get('forecast_id'):
                    STATUS['error'] = 'notification_missing_saved_forecast'
                    decision['state'] = 'missing_saved_forecast'
                    continue
                # The source can replace a card while the database read awaits.
                # Never send a superseded or newly expired queue item.
                if current_only:
                    current_card = PENDING.get(key)
                    if current_card is None:
                        decision['state'] = 'replaced'
                        continue
                    card = current_card
                if card['expires'] <= time.time()*1000:
                    decision['state'] = 'expired'
                    continue
                # Checkpoint receipts survive a reset of the delivery dedupe DB.
                if any(key_for({**r['payload']}) == key for r in records):
                    decision['state'] = 'already_sent'
                    if not waiting_for_ai(records,key):local_ai.clear_signal_priority(card['event'])
                    if PENDING.get(key) is card:
                        PENDING.pop(key, None)
                    continue
                # A new quarter/target needs a new Telegram push. Only quote updates
                # within the same exposure edit their existing message.
                previous = [r for r in records if exposure_key(r['payload']) == exposure_key(card)]
                if not notification_policy_allows(card,for_delivery=True):
                    decision['state']='outside_quarter_window_after_queue'
                    continue
                root = min(previous, key=lambda r: r['sent_at']) if previous else None
                card = {**card, 'update': bool(previous) or get(db, 'exposure:' + exposure_key(card)) == '1'}
                card={**card,'ai_at_send':local_ai.for_signal(card,prioritize=not card['update'])}
                sent_at = time.time()
                entry = card.get('entry_state') or {}
                observed = entry.get('checked_at_utc') or entry.get('feed_checked_at_utc') or (card['signal'].get('market') or {}).get('quotedAtUtc')
                age = max(0, sent_at-lifecycle.stamp(observed)) if observed and entry.get('timer_paused') is not True else 0
                card = {**card, 'signal': {**card['signal'], 'deliveryElapsedSeconds': card['signal']['elapsedSeconds']+age}}
                rendered = None
                message_text = message_for(card)
                try:
                    audit_delivery(card, 'attempt')
                    if root:
                        candidate = {'id': card['forecast_id'], 'sent_at': sent_at,
                                     'payload': {'teams': card['teams'], 'signal': card['signal'], 'origin':card.get('origin', {}),
                                                 'original_text': message_text,'ai_at_send':card['ai_at_send']}, 'result': None}
                        shared = [r for r in records if r['message_id'] == root['message_id']]
                        rendered = lifecycle.group_text(shared+[candidate])
                        try:
                            await telegram('editMessageText', chat_id=int(os.environ['SIGNAL_CHAT_ID']),
                                           message_id=root['message_id'], text=rendered,
                                           link_preview_options={'is_disabled': True})
                        except Exception as exc:
                            if 'message is not modified' not in str(exc).lower():
                                raise
                        result = {'message_id': root['message_id'], 'date': sent_at}
                    else:
                        result = await say(message_text)
                except Exception as exc:
                    RETRY_AT[key] = time.time() + getattr(exc,'retry_after',3)
                    decision['state'] = 'failed_retrying'
                    failures.append({'event': str(card['event']), 'target': card['signal']['target'],
                                     'reason':exc.kind if isinstance(exc,(TelegramTransportError,TelegramAPIError)) else type(exc).__name__})
                    try:
                        audit_delivery(card, 'failed')
                    except Exception:
                        pass
                    continue  # A failed card must never suppress the next one.
                db.execute('INSERT OR IGNORE INTO sent VALUES (?,?)', (key, time.time()))
                put(db, 'exposure:' + exposure_key(card), '1')
                STATUS['sent'] += 1
                if card['ai_at_send'].get('outlook') in ('over','under') and not card['ai_at_send'].get('stale'):
                    local_ai.clear_signal_priority(card['event'])
                decision['state'] = 'sent'
                STATUS['last_sent_at_utc'] = datetime.now(timezone.utc).isoformat()
                STATUS['last_delivery_queue_seconds'] = round(max(0, sent_at-card.get('queued_at', sent_at)), 3)
                RETRY_AT.pop(key, None)
                try:
                    lifecycle.register(card, result.get('message_id') if isinstance(result, dict) else None, message_text,
                                       result.get('date') if isinstance(result, dict) else None)
                    record_ai_ack(result['message_id'],root['sent_at'] if root else result.get('date',sent_at),card['ai_at_send'])
                    records.append({
                        'id': card['forecast_id'],
                        'message_id': result.get('message_id') if isinstance(result, dict) else None,
                        'sent_at': result.get('date', sent_at) if isinstance(result, dict) else sent_at,
                        'payload': {'event': str(card['event']), 'teams': card['teams'],
                                    'signal': card['signal'], 'origin': card.get('origin', {}),
                                    'original_text': message_text, 'entry_state': card.get('entry_state'),
                                    'delivery_review': card.get('delivery_review'),'ai_at_send':card['ai_at_send']},
                        'result': None,
                    })
                    if root:
                        await asyncio.gather(*(asyncio.to_thread(lifecycle.mark_edited, saved['id'], rendered)
                                               for saved in records if saved['message_id'] == root['message_id']))
                except Exception:
                    STATUS['lifecycle_error'] = 'delivery_receipt_not_saved'
                try:
                    audit_delivery(card, 'sent', result.get('message_id') if isinstance(result, dict) else None)
                except Exception:
                    STATUS['audit_error'] = 'sent_receipt_not_saved'
            STATUS['delivery_failures'] = failures
            STATUS['delivery_decisions'] = decisions
            STATUS['delivery_policy_rejections'] = policy_rejections
            if any(row.get('state') not in ('already_sent', 'replaced') for row in decisions) or failures or policy_rejections:
                emit_diagnostic("SIGNAL_BOT_DELIVERY", {
                    "decisions": len(decisions), "failures": len(failures),
                    "policy_rejections": policy_rejections, "sent_total": STATUS['sent'],
                    "states": {state: sum(1 for row in decisions if row.get('state') == state)
                               for state in sorted({row.get('state', 'pending') for row in decisions})},
                    "decision_samples": decisions[:5],
                })
        finally:
            db.close()


async def process(data, history, publish=True):
    import server_detector
    from copy import deepcopy
    snapshot = deepcopy(data)
    for event in snapshot.get('events', []):
        event['recent_snapshots'] = history.get(str(event.get('id')), [])
        event['feed_checked_at_utc'] = snapshot.get('checked_at_utc')
    # Grade previously sent forecasts before calculating or queueing anything
    # from this new snapshot. A coherent later period is enough; do not wait for
    # an arbitrary wall-clock delay once PARI has already moved to the next period.
    process_started = time.perf_counter()
    before = await asyncio.to_thread(lifecycle.pending_count)
    await asyncio.to_thread(lifecycle.observe, snapshot.get('events', []))
    after = await asyncio.to_thread(lifecycle.pending_count)
    STATUS['previous_results_checked'] = before
    STATUS['previous_results_settled'] = max(0,before-after)
    STATUS['previous_results_checked_at_utc'] = datetime.now(timezone.utc).isoformat()
    RESULT_WAKE.set()
    lifecycle_finished = time.perf_counter()
    import learning_service
    await asyncio.to_thread(learning_service.prepare_predictions,snapshot,history)
    prepared={str(e.get('id')):e for e in snapshot.get('events',[])}
    for event in data.get('events',[]):
        e=prepared.get(str(event.get('id')),{});
        for key in ('learning','learning_snapshot_at_utc'):
            if key in e:event[key]=deepcopy(e[key])
    result = await asyncio.to_thread(server_detector.calculate, snapshot)
    detector_finished = time.perf_counter()
    import forecast_journal
    identities = await asyncio.to_thread(forecast_journal.record, result['evaluations'], result['model_source_sha256'])
    journal_finished = time.perf_counter()
    cards = result['cards']
    saved = {}
    for row, identity in zip(result['evaluations'], identities):
        decision = row['decision']
        saved[(str(row['event_id']), decision['target'], decision['period'], decision['line'])] = identity
    calculation_candidates = calculation_direction_cards(result)
    result['calculationCandidates'] = calculation_candidates
    for card in cards + result.get('researchCandidates', []) + calculation_candidates:
        s = card['signal']
        card['forecast_id'] = saved.get((str(card['event']), s['target'], s['period'], s['line']))
        event = next((e for e in snapshot.get('events', []) if str(e.get('id')) == str(card['event'])), {})
        origin = lifecycle.origin(event)
        # The detector has already accepted quarter/match cards only for a
        # four-period format; the feed often omits period_count on the raw row.
        # Preserve that verified inference so the delivery guard does not
        # silently discard every otherwise eligible signal.
        if 'period_count' not in origin:
            origin['period_count'] = 2 if s.get('target') == 'half' else 4
        if 'period_length_seconds' not in origin and isinstance(s.get('periodLengthSeconds'), (int, float)):
            origin['period_length_seconds'] = s['periodLengthSeconds']
        card['origin'] = origin
    data['priority_signals'] = cards
    data['research_candidates'] = result.get('researchCandidates', [])
    data['signal_diagnostics'] = result.get('diagnostics', {})
    for event in data.get('events', []):
        event['learning_baselines'] = {
            ('match' if row['decision']['target'] == 'match' else 'period'): row['prediction'].get('center')
            for row in result['evaluations'] if str(row['event_id']) == str(event.get('id'))}
        event['learning_markets'] = [row['decision'] for row in result['evaluations']
                                     if str(row['event_id']) == str(event.get('id'))]
    STATUS.update(checked_at_utc=data.get('checked_at_utc'), cards=cards,
                  error='partial_model_errors' if result['errors'] else None,
                  calculation_errors=result['errors'],
                  research_candidates=result.get('researchCandidates', []),
                  diagnostics=result.get('diagnostics', {}),
                  coverage=result.get('coverage', {}))
    STATUS['processing_breakdown_seconds'] = {
        'lifecycle': round(lifecycle_finished-process_started, 3),
        'detector': round(detector_finished-lifecycle_finished, 3),
        'journal': round(journal_finished-detector_finished, 3),
        'total': round(time.perf_counter()-process_started, 3),
    }
    if publish:
        queue_notifications(data, result)
    return result


def clear_notification_queue(reason):
    PENDING.clear()
    RETRY_AT.clear()
    STATUS['notification_candidates']=0
    STATUS['queue_error']=reason
    WAKE.set()


def queue_notifications(data, result=None):
    """Queue only policy-compliant signals that pass the delivery review."""
    import signal_review
    from copy import deepcopy
    cards = data.get('priority_signals') or []
    result = result or {'researchCandidates':data.get('research_candidates') or [],
                        'calculationCandidates':[], 'diagnostics':data.get('signal_diagnostics') or {}}
    candidates = notification_cards({**result, 'cards': cards})
    events = {str(event['id']):event for event in data.get('events') or []}
    notifications, decisions = [], []
    for card in candidates:
        event = events.get(str(card['event']), {})
        review = signal_review.review(card, event)
        if card.get('calculation_only') and review.get('allow') is False and review.get('reason')=='challenger_disagrees':
            review={**review,'allow':True,'challenger_disagrees':True,'reason':'research_observation_with_challenger_disagreement'}
        decisions.append({'event':str(card['event']), 'target':card['signal']['target'],
                          'period':card['signal']['period'], 'line':card['signal']['line'], **review})
        if review.get('allow') is not True:
            continue
        prediction = (event.get('learning') or {}).get('match' if card['signal']['target']=='match' else 'period') or {}
        entry = {k:deepcopy(event.get(k)) for k in ('score','clock','period','period_scores','period_count','period_length_seconds',
                    'period_elapsed_seconds','period_remaining_seconds','match_elapsed_seconds','clock_source','score_source',
                    'feed_checked_at_utc','statistics_quality','statistics_source','external_statistics','period_statistics',
                    'timer_semantics_verified','timer_interpretation_status','timer_paused','timer_state')}
        entry['checked_at_utc'] = data.get('checked_at_utc')
        history=event.get('team_history')or{}
        if history.get('source')=='PARI-SSIS' and history.get('event_iid'):
            entry['ssis_link']={'event_iid':history['event_iid'],
                'participant_ids':[t.get('participant_id') for t in history.get('teams',[])]}
        # Freeze the exact numerical decision alongside source facts. Later
        # audits must never reconstruct the entry forecast from a newer model.
        entry['forecast_decision'] = deepcopy(card['signal'])
        entry['audit_schema'] = 2
        entry['captured_before_delivery_at_utc'] = datetime.now(timezone.utc).isoformat()
        entry['learning'] = {k:deepcopy(prediction.get(k)) for k in ('status','model_version','center','baseline_center','interval80','profile','cohort','state')}
        notifications.append({**card, 'entry_state':entry, 'delivery_review':review})
    STATUS['delivery_review_policy'] = signal_review.POLICY
    STATUS.pop('queue_error',None)
    STATUS['delivery_review_decisions'] = decisions
    STATUS['challenger_disagreements'] = sum(r['available'] and (not r['allow'] or r.get('challenger_disagrees',False)) for r in decisions)
    STATUS['notification_candidates'] = len(notifications)
    emit_diagnostic("SIGNAL_BOT_QUEUE", {
        "events": len(data.get('events', [])), "priority_cards": len(cards),
        "research_candidates": len(result.get('researchCandidates', [])),
        "selected": len(notifications), "queued": len(notifications),
        "selection": STATUS.get("selection_diagnostics", {}),
        "detector_diagnostics": result.get("diagnostics", {}),
        "coverage": result.get("coverage", {}),
        "selected_samples": [
            {
                "event": str(card.get("event")),
                "target": (card.get("signal") or {}).get("target"),
                "period": (card.get("signal") or {}).get("period"),
                "elapsed_seconds": (card.get("signal") or {}).get("elapsedSeconds"),
                "period_length_seconds": (card.get("signal") or {}).get("periodLengthSeconds"),
                "line": (card.get("signal") or {}).get("line"),
                "direction": (card.get("signal") or {}).get("direction"),
            }
            for card in notifications[:5]
        ],
        "detector_errors": len(result.get("errors", [])),
    })
    # Refresh the queue atomically. Disappeared/replaced lines are not retried
    # from an old snapshot, and Telegram latency cannot delay the next fetch.
    refresh_pending(notifications)
    # Priority belongs to a genuinely new Telegram message, determined by
    # durable exposure receipts in deliver(), not every refreshed quote here.
    for key in list(RETRY_AT):
        if key not in PENDING:
            RETRY_AT.pop(key, None)
    WAKE.set()


def refresh_pending(notifications):
    now = time.time()
    fresh = {}
    for card in notifications:
        key = key_for(card)
        fresh[key] = {**card, 'queued_at': PENDING.get(key, {}).get('queued_at', now)}
    PENDING.clear()
    PENDING.update(fresh)


async def delivery_loop():
    while True:
        delay = max(.05, min(1, min(RETRY_AT.values(), default=time.time()+1) - time.time() + .01))
        try:
            await asyncio.wait_for(WAKE.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
        WAKE.clear()
        try:
            if not await recover_transport():continue
            now = time.time()
            if PENDING and _TELEGRAM_RETRY_UNTIL <= now and any(
                    RETRY_AT.get(key, 0) <= now for key in PENDING):
                await deliver(list(PENDING.values()), current_only=True)
        except Exception as exc:
            STATUS['delivery_error'] = type(exc).__name__
        else:
            STATUS.pop('delivery_error', None)



def restore_journal_receipts():
    import forecast_journal
    restored = 0
    known={row['id'] for row in lifecycle.rows()}
    for identity,receipt in forecast_journal.sent_receipts():
        if identity in known:continue
        card = receipt.get('card')
        if receipt.get('state') == 'sent' and receipt.get('original_text') and card:
            lifecycle.register({**card, 'forecast_id': identity}, receipt['telegram_message_id'],
                               receipt['original_text'], lifecycle.stamp(receipt['at_utc']))
            known.add(identity);restored += 1
    return restored


async def results_once(check_finals=True):
    if not enabled():
        return
    import signal_results
    async with RESULT_LOCK:
        if STATUS.get('lifecycle_error') == 'delivery_receipt_not_saved':
            await asyncio.to_thread(restore_journal_receipts)
            STATUS.pop('lifecycle_error', None)
    # Slow external final-result lookups must not hold the Telegram edit/send
    # lock. Only rendering and editing shared match messages are serialized.
    records = await asyncio.to_thread(lifecycle.rows)
    try:
        import forecast_journal
        STATUS['research_reconciliation'] = await asyncio.to_thread(forecast_journal.reconcile_lifecycle, records)
    except Exception as exc:
        STATUS['research_reconciliation'] = {'error':type(exc).__name__}
    edit_failed = False
    # A checkpoint can say an edit succeeded even when a later ephemeral
    # restart restored an older Telegram-visible state. Re-verify a bounded
    # number of settled messages per pass. New result hashes still edit at once.
    forced_verification_budget = 8
    grouped={}
    for row in records:grouped.setdefault(row['message_id'],[]).append(row)
    def edit_priority(message_id):
        group=grouped[message_id]
        expected=lifecycle.edit_hash(lifecycle.group_text(group))
        changed=any(row.get('edited_hash')!=expected for row in group)
        return 0 if changed and any(row['payload'].get('ai_followup') for row in group) else 1 if changed else 2
    # New AI/result content precedes best-effort verification of old acknowledged edits.
    for message_id in sorted(grouped,key=edit_priority):
        # Skip acknowledged history before taking the shared send lock.
        # Changed groups are still re-read under lock before every edit.
        snapshot = grouped[message_id]
        digest = lifecycle.edit_hash(lifecycle.group_text(snapshot))
        verified_key = (os.environ.get('SIGNAL_LIFECYCLE_PATH', ''), message_id, digest)
        if all(r.get('edited_hash') == digest for r in snapshot) and (
                not any(r.get('result') for r in snapshot)
                or verified_key in _TELEGRAM_TEXT_VERIFIED or forced_verification_budget <= 0):
            continue
        async with RESULT_LOCK:
            # A delivery may have appended a new line while finals were loading.
            # Re-read under the edit lock so a result update cannot erase it.
            group = await asyncio.to_thread(lifecycle.rows_for_message, message_id)
            if not group:
                continue
            text = lifecycle.group_text(group)
            if (len(group) == 1 and not group[0].get('result')
                    and text == group[0]['payload']['original_text']):
                continue
            expected_hash = lifecycle.edit_hash(text)
            verification_key = (os.environ.get('SIGNAL_LIFECYCLE_PATH', ''),
                                message_id, expected_hash)
            if _EDIT_RETRY_AT.get(verification_key,0)>time.time():continue
            hash_matches = all(row.get('edited_hash') == expected_hash for row in group)
            needs_verification = (any(row.get('result') for row in group)
                                  and verification_key not in _TELEGRAM_TEXT_VERIFIED)
            if hash_matches and not needs_verification:
                continue
            if needs_verification and hash_matches and forced_verification_budget <= 0:
                continue
            if needs_verification and hash_matches:
                forced_verification_budget -= 1
            try:
                await telegram('editMessageText', chat_id=int(os.environ['SIGNAL_CHAT_ID']),
                               message_id=message_id, text=text,
                               link_preview_options={'is_disabled': True})
            except Exception as exc:
                if isinstance(exc,TelegramRetryAfter):
                    edit_failed=True
                    STATUS['result_edit_error']='Telegram rate limit; retry scheduled'
                    break
                # Telegram returns 400 when the current message already has
                # exactly this text. Treat that idempotent no-op as success so
                # stale local hashes after checkpoint restore do not retry forever.
                if 'message is not modified' not in str(exc).lower() and 'message not modified' not in str(exc).lower():
                    edit_failed = True
                    kind=getattr(exc,'kind',type(exc).__name__)
                    STATUS['result_edit_error'] = 'Telegram edit failed: '+kind
                    failures=STATUS.setdefault('result_edit_failures',{})
                    failures[str(message_id)]={'kind':kind,'code':getattr(exc,'code',None)}
                    if len(failures)>50:failures.pop(next(iter(failures)))
                    if kind in ('message_not_found','message_not_editable'):
                        _EDIT_RETRY_AT[verification_key]=time.time()+3600
                    if isinstance(exc,TelegramTransportError) or kind=='upstream_unavailable':
                        # Do not mark an unacknowledged network edit verified.
                        # Leave it pending and release the editor to recovery.
                        break
                    # A restored checkpoint may contain an old/deleted Telegram
                    # message that can no longer be edited.  It must not consume
                    # the bounded verification budget on every pass and starve
                    # newer settled messages.  Only suppress this best-effort
                    # re-verification when the persisted hash already says that
                    # the edit was acknowledged before the restart.  A genuinely
                    # new result (hash mismatch) continues retrying until success.
                    if needs_verification and hash_matches:
                        _TELEGRAM_TEXT_VERIFIED.add(verification_key)
                    continue
            _EDIT_RETRY_AT.pop(verification_key,None)
            STATUS.get('result_edit_failures',{}).pop(str(message_id),None)
            for row in group:
                await asyncio.to_thread(lifecycle.mark_edited, row['id'], text)
            reviewed=[r for r in group if any((r['payload'].get(k)or{}).get('outlook')in ('over','under')
                                            for k in ('ai_followup','ai_at_send'))]
            if reviewed:
                payload=reviewed[-1]['payload']
                record_ai_ack(message_id,min(r['sent_at'] for r in group),payload.get('ai_followup')or payload.get('ai_at_send')or{})
            _TELEGRAM_TEXT_VERIFIED.add(verification_key)
    if not edit_failed:
        STATUS.pop('result_edit_error', None)
    counts = {}
    for row in await asyncio.to_thread(lifecycle.rows):
        key = (row.get('result') or {}).get('state', 'pending')
        counts[key] = counts.get(key, 0)+1
    STATUS['result_counts'] = counts
    STATUS['results_checked_at_utc'] = datetime.now(timezone.utc).isoformat()
    if check_finals:await final_check_once()


async def final_check_once():
    import signal_results
    # One existing final-check pipeline; the Telegram editor never waits on its
    # network requests. Completed protocols wake the editor through RESULT_WAKE.
    async with FINAL_CHECK_LOCK:
        diagnostics = await signal_results.check_finals()
        STATUS['final_check_diagnostics'] = diagnostics if isinstance(diagnostics, dict) else {}
    if any(STATUS['final_check_diagnostics'].get(k, 0) for k in ('primary_settled', 'secondary_settled')):
        RESULT_WAKE.set()


async def background_operation(operation, error_key):
    try:
        await operation()
        STATUS.pop(error_key,None)
    except Exception as exc:STATUS[error_key]=type(exc).__name__


async def daily_report_once(now=None):
    if not enabled() or STATUS.get('checkpoint_ready') is not True:
        return False
    # Automatic reports belong to one predictable Moscow-time window. Manual
    # /report previews remain available at any time and do not consume it.
    if now is None:
        local_now = datetime.now(lifecycle.MSK)
        if local_now.hour != 23 or local_now.minute >= 30:
            return False
    cutoff = lifecycle.latest_cutoff(now).timestamp()
    async with REPORT_LOCK:
        state = await asyncio.to_thread(lifecycle.report_state, cutoff)
        if not state or len(state['sent']) == len(state['chunks']):
            return False
        for index in range(len(state['sent']), len(state['chunks'])):
            suffix = f"\n(часть {index+1}/{len(state['chunks'])})" if len(state['chunks']) > 1 else ''
            result = await say(state['chunks'][index]+suffix)
            if not isinstance(result, dict) or not isinstance(result.get('message_id'), int):
                raise RuntimeError('Daily report receipt missing')
            state['sent'].append(result['message_id'])
            await asyncio.to_thread(lifecycle.report_receipt, cutoff, state)
        STATUS['last_daily_report_at_utc'] = datetime.now(timezone.utc).isoformat()
        STATUS['daily_report_timezone'] = 'Europe/Moscow'
        STATUS['daily_report_hour'] = 23
        return True


async def daily_report_loop():
    global _RESULT_LOOP,_FINAL_TASK,_DAILY_TASK
    _RESULT_LOOP=asyncio.get_running_loop()
    # Separate from live collection. The existing GitHub job restores this
    # checkpoint and wakes the free service, including a dedicated 20:00 UTC run.
    try:
        await asyncio.to_thread(restore_journal_receipts)
    except Exception:
        STATUS['lifecycle_error'] = 'journal_restore_failed'
    while True:
        try:
            await results_once(check_finals=False)
            if _FINAL_TASK is None or _FINAL_TASK.done():
                _FINAL_TASK=asyncio.create_task(background_operation(final_check_once,'final_check_error'))
            if _DAILY_TASK is None or _DAILY_TASK.done():
                _DAILY_TASK=asyncio.create_task(background_operation(daily_report_once,'daily_report_error'))
            STATUS.pop('daily_report_error', None)
        except Exception as exc:
            STATUS['daily_report_error'] = type(exc).__name__
        try:
            await asyncio.wait_for(RESULT_WAKE.wait(), timeout=20)
        except asyncio.TimeoutError:
            pass
        RESULT_WAKE.clear()


async def commands_once():
    if not enabled():
        return
    async with COMMAND_LOCK:
        db = connection()
        try:
            updates = await telegram('getUpdates', offset=int(get(db, 'offset', '0')), timeout=0, allowed_updates=['message'])
            for update in updates:
                msg = update.get('message', {})
                if owner_message(msg):
                    command = msg.get('text', '').strip().split('@')[0]
                    if command in ('/start', '/resume'):
                        put(db, 'paused', '0')
                        await say('Сигнал включён. Сервер проверяет детектор примерно каждые 10 секунд, пока Render активен. Изменения линии приходят как обновления.')
                    elif command == '/pause':
                        put(db, 'paused', '1')
                        await say('Уведомления приостановлены. /resume — включить. При сбросе временного диска Render настройка может сброситься.')
                    elif command == '/test':
                        await say('Проверка доставки: Telegram работает. Режим: ' +
                                  ('экспериментальный прогноз.' if experimental_enabled() else 'только подтверждённые сигналы.') +
                                  '\nЭто техническая проверка, а не прогноз матча.')
                    elif command == '/report':
                        for part in lifecycle.chunks(lifecycle.report_text(datetime.now(lifecycle.MSK))):
                            await say(part)
                    elif command == '/status':
                        checked = STATUS['checked_at_utc']
                        checked = (datetime.fromisoformat(checked).astimezone(timezone(timedelta(hours=3))).strftime('%d.%m %H:%M:%S МСК')
                                   if checked else 'ожидание первого расчёта')
                        await say(('Пауза. ' if get(db, 'paused') == '1' else 'Включён. ') +
                                  'Работаю на сервере сайта. Интервал около 10 секунд.\nПоследний расчёт: ' + checked +
                                  '\nКарточек: ' + str(len(STATUS['cards'])) +
                                  ('\nУведомления: экспериментальный прогноз. Предварительных направлений: ' +
                                   str(STATUS.get('notification_candidates', 0)) if experimental_enabled() else '') +
                                  ('\nПодтверждённые сигналы отключены: модель ещё не прошла независимую проверку.'
                                   if STATUS.get('diagnostics', {}).get('automaticPriorityEnabled') is False else '') +
                                  ('\nОшибка: ' + STATUS['error'] if STATUS['error'] else ''))
                put(db, 'offset', update['update_id'] + 1)
            STATUS['commands_checked_at_utc'] = datetime.now(timezone.utc).isoformat()
            STATUS.pop('command_error', None)
        finally:
            db.close()


async def commands_loop():
    while True:
        try:
            await commands_once()
        except Exception as exc:
            STATUS['command_error'] = type(exc).__name__
        await asyncio.sleep(3)

