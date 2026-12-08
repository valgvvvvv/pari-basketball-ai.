"""Independent shadow inference and immutable learning observations."""
import json
import os
import sqlite3
import tempfile
import time
import threading
from datetime import datetime, timezone
from pathlib import Path

import learning_model as model
import agent_council
from runtime_logging import emit_diagnostic

ROOT = Path(__file__).resolve().parent
ARTIFACT = None
LAST_UPDATE = None
UPDATE_ERROR = None


def release_asset_url(asset):
    """Use GitHub's API asset endpoint; browser URLs can fail on the repository's trailing dot."""
    prefix = 'https://api.github.com/repos/valgvvvvv/pari-basketball-ai./releases/assets/'
    url = asset.get('url') if isinstance(asset, dict) else None
    if not isinstance(url, str) or not url.startswith(prefix) or not url[len(prefix):].isdigit():
        raise ValueError('Unexpected model asset URL')
    return url

def fresh_release_asset_url(asset, nonce=None):
    """Bust stale cached 302 redirects to short-lived GitHub release-asset JWT URLs."""
    stamp = int(nonce if nonce is not None else time.time()*1000)
    return release_asset_url(asset) + '?cache_bust=' + str(stamp)


def artifact():
    global ARTIFACT
    if ARTIFACT is None:
        try:
            ARTIFACT = model.load(ROOT/'models'/'learning-model.json')
        except (OSError, ValueError, KeyError, TypeError):
            ARTIFACT = {'schema': model.SCHEMA, 'version': 'not_trained', 'models': {}}
    return ARTIFACT


_DB_INIT_LOCK = threading.Lock()
_DB_INITIALIZED_PATHS = set()


def database():
    location = Path(os.environ.get('LEARNING_STATE_PATH', str(Path(tempfile.gettempdir())/'pari_learning.sqlite3')))
    location.parent.mkdir(parents=True, exist_ok=True)
    key = str(location.resolve())
    if not location.exists():
        with _DB_INIT_LOCK:
            _DB_INITIALIZED_PATHS.discard(key)
    db = sqlite3.connect(location, timeout=30)
    db.execute('PRAGMA busy_timeout=30000')
    if key not in _DB_INITIALIZED_PATHS:
        try:
            with _DB_INIT_LOCK:
                if key not in _DB_INITIALIZED_PATHS:
                    db.execute('PRAGMA journal_mode=WAL')
                    db.execute('CREATE TABLE IF NOT EXISTS observations (id TEXT PRIMARY KEY, captured REAL NOT NULL, payload TEXT NOT NULL)')
                    db.execute('CREATE TABLE IF NOT EXISTS primary_evidence (event TEXT NOT NULL, period INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(event, period))')
                    db.commit()
                    _DB_INITIALIZED_PATHS.add(key)
        except Exception:
            db.close()
            raise
    return db


def state_from_event(event, target, checked, strict=True):
    fmt = model.cohort(event)
    if fmt is None:
        raise ValueError('Нет подтверждённого формата баскетбольного матча')
    group, count, length = fmt
    if event.get('period_count') != count or event.get('period_length_seconds') != length or event.get('timer_semantics_verified') is not True:
        raise ValueError('Не подтверждены формат или смысл таймера')
    age = time.time()-(model.stamp(checked) or 0)
    if not -5 <= age <= 90 or event.get('score_conflict') or event.get('identity_conflict'):
        raise ValueError('Снимок устарел или источники расходятся')
    period, score = event.get('period'), event.get('score')
    if not isinstance(period, int) or not 1 <= period <= count or not isinstance(score, list) or len(score) != 2 or any(not model.number(v) or v < 0 for v in score):
        raise ValueError('Нет согласованного счёта или периода')
    try:
        mm, ss = str(event.get('clock')).split(':')
        if len(ss) != 2 or not 0 <= int(ss) < 60:
            raise ValueError()
        left = int(mm)*60+int(ss)
    except (ValueError, TypeError):
        raise ValueError('Нет точных часов') from None
    if not (0 < left < length if strict else 0 <= left <= length):
        raise ValueError('Перерыв или начало периода: ожидаем игровое время')
    pe = length-left
    if strict and target == 'match' and (period != count or pe < (720 if count == 2 else 120)):
        raise ValueError('Модель матча применяется в последнем периоде: четверть после 2 минут, тайм после 12 минут')
    if strict and target == 'period' and not ((480 <= pe <= 960) if count == 2 else (240 <= pe <= 480)):
        raise ValueError('Окно модели периода: 4–8 минут четверти или 8–16 минут тайма')
    periods = event.get('period_scores') or []
    complete = len(periods) >= period-1 and all(isinstance(q,list) and len(q)==2 and all(model.number(v) and v>=0 for v in q) for q in periods[:period-1])
    if not complete and (strict or target == 'period'):
        raise ValueError('Не подтверждён счёт завершённых периодов; прогноз матча доступен отдельно')
    previous = [sum(q[j] for q in periods[:period-1]) for j in (0, 1)] if complete else None
    ps = [a-b for a, b in zip(score, previous)] if previous is not None else None
    if ps is not None and (min(ps) < 0 or (len(periods) >= period and periods[period-1] != ps)):
        raise ValueError('Сумма периодов не согласована с общим счётом')
    elapsed = (period-1)*length+pe
    recent_rate = None
    candidates = []
    for r in event.get('recent_snapshots') or []:
        try:
            rm, rs = str(r['clock']).split(':')
            e = (int(r['period'])-1)*length+length-int(rm)*60-int(rs)
            pair = r['score']
            if 120 <= elapsed-e <= 150 and len(pair) == 2 and all(model.number(v) and 0 <= v <= score[i] for i, v in enumerate(pair)):
                candidates.append((e, sum(pair)))
        except (ValueError, TypeError, KeyError):
            pass
    if candidates:
        e, value = max(candidates)
        recent_rate = (sum(score)-value)/((elapsed-e)/60)
    # Match totals and period totals are separate evidence scopes. Never feed
    # cumulative match statistics into a quarter/half model.
    if target == 'period':
        stat_rows = [
            r for r in (event.get('period_statistics') or []) + (event.get('external_statistics') or [])
            if isinstance(r, dict)
            and r.get('metric_key') in model.METRICS
            and r.get('calculation_eligible') is True
            and r.get('target') == 'period'
            and r.get('target_period', r.get('period')) == period
            and (r.get('period_score_basis') is None or r.get('period_score_basis') == ps)
        ]
    else:
        stat_rows = [
            r for r in (event.get('external_statistics') or [])
            if isinstance(r, dict)
            and r.get('metric_key') in model.METRICS
            and r.get('calculation_eligible') is True
            and r.get('target') in (None, 'match')
            and (r.get('score_basis') is None or r.get('score_basis') == score)
        ]
    candidates = {}
    for r in stat_rows:
        if model.number(r.get('home')) and model.number(r.get('away')):
            candidates.setdefault(r['metric_key'], set()).add(r['home'] + r['away'])
    # Conflicting eligible sources are withheld instead of selecting an
    # arbitrary value. Other independent metrics remain usable.
    statistics = {key: next(iter(values)) for key, values in candidates.items() if len(values) == 1}
    # Team fouls are NOT inferred from personal-foul totals or generic 'fouls'.
    if (elapsed == 0 and sum(score) > 0) or (pe == 0 and ps is not None and sum(ps) > 0):
        raise ValueError('Нулевой игровой таймер не согласован с набранными очками')
    state = dict(current=sum(score) if target == 'match' else sum(ps), overall_current=sum(score), elapsed=elapsed,
                 remaining=count*length-elapsed if target == 'match' else left, period_elapsed=pe, period_current=sum(ps) if ps is not None else None,
                 difference=score[0]-score[1], duration=count*length,
                 previous_rate=sum(previous)/((period-1)*length/60) if period > 1 and previous is not None else None,
                 recent_rate=recent_rate, statistics=statistics, period_length=length)
    return group, state


def model_quality_rejection(model_row, target):
    """Reject shadow cohorts whose independent holdout error or bias is too high."""
    report = model_row.get('report') or {}
    games_raw, mae_raw, bias_raw = report.get('games'), report.get('mae'), report.get('bias')
    if not all(model.number(v) for v in (games_raw, mae_raw, bias_raw)):
        return 'Нет достаточной независимой контрольной оценки модели'
    games, mae, bias = float(games_raw), float(mae_raw), float(bias_raw)
    max_mae, max_bias = (9.0, 4.0) if target == 'match' else (6.0, 3.0)
    if games < 15:
        return 'Нет достаточной независимой контрольной оценки модели'
    if mae > max_mae or abs(bias) > max_bias:
        return (f'Модель не допущена к показу: контрольная MAE {mae:.2f}, '
                f'систематическая ошибка {bias:+.2f}; пределы {max_mae:.1f}/{max_bias:.1f}')
    return None


def predict(event, target, checked):
    a = artifact()
    result = dict(status='waiting', target=target, calibrated=False, priority=False, model_version=a['version'])
    try:
        group, state = state_from_event(event, target, checked, strict=False)
        if state['remaining'] <= 0:
            observed = state['current'] if target == 'match' else state['period_current']
            if observed is None:
                raise ValueError('Завершённый период не содержит подтверждённого счёта')
            observed = round(float(observed), 1)
            result.update(status='complete', center=observed, expected_remaining=0.0,
                          interval80=[observed, observed], profile='observed', cohort=group,
                          quality_gate='not_applicable', state=state,
                          reason='Период завершён: показан наблюдаемый счёт, а не новый прогноз')
            return result
        period, count = event['period'], event['period_count']
        pe, length = state['period_elapsed'], event['period_length_seconds']
        specialist_window = ((period == count and pe >= (720 if count == 2 else 120)) if target == 'match'
                             else (480 <= pe <= 960) if count == 2 else (240 <= pe <= 480))
        profile = 'full' if all(model.number(state['statistics'].get(k)) for k in model.METRICS) and group+':'+target+':full' in a['models'] else 'core'
        m = a['models'].get(group+':'+target+':'+profile) if specialist_window and pe > 0 and state['period_current'] is not None else None
        if m is not None and any(not m['support'][k][0]-60 <= state[k] <= m['support'][k][1]+60 for k in ('elapsed','remaining')):
            m = None
        if m is None:
            format_group = {(4,600):'universal_4x10',(4,720):'universal_4x12',(2,1200):'universal_2x20'}.get((count,length),'universal')
            m = a['models'].get(format_group+':'+target+':universal') or a['models'].get('universal:'+target+':universal')
            group, profile = 'universal', 'universal'
        if m is None:
            raise ValueError('Общая модель ещё не загружена')
        quality_rejection = model_quality_rejection(m, target)
        # A rejected format-specific transfer must not mask a separately
        # validated general challenger. This remains a shadow calculation and
        # never bypasses the selected model's own quality gate.
        if quality_rejection and profile == 'universal':
            general = a['models'].get('universal:'+target+':universal')
            if general is not None and general is not m and not model_quality_rejection(general, target):
                result['format_model_rejection'] = quality_rejection
                m = general
                quality_rejection = None
                result['fallback_reason'] = 'format_model_failed_quality_general_shadow_only'
        if quality_rejection:
            result.update(status='waiting', profile=profile, cohort=group,
                          train_games=m.get('train_games'), calibration_games=m.get('calibration_games'),
                          report=m.get('report'), quality_gate='blocked',
                          model_scope='universal_transfer' if profile == 'universal' else 'specialist',
                          reason=quality_rejection)
            return result
        if (model.stamp(checked) or 0) <= (model.stamp(m['trained_through']) or float('inf')):
            raise ValueError('Модель обучена позже снимка: исторический прогноз запрещён')
        for k in ('elapsed', 'remaining') if profile != 'universal' else ():
            low, high = m['support'][k]
            if not low-60 <= state[k] <= high+60:
                raise ValueError('Игровое время вне проверенного диапазона обучения')
        p = model.center(m, state)
        bounds = model.interval(m, state)
        result.update(status='shadow', center=round(p, 1), expected_remaining=round(p-state['current'], 1),
                      interval80=[round(v, 1) for v in bounds], profile=profile, cohort=group,
                      train_games=m['train_games'], calibration_games=m['calibration_games'], report=m['report'],
                      quality_gate='passed', evidence=m['evidence'], trained_through=m['trained_through'], state=state,
                      reason='Экспериментальная модель; точность в реальном лайве и преимущество не подтверждены')
        result['baseline_center'] = (event.get('learning_baselines') or {}).get(target)
        result['residual_sample'] = model.residuals(m, state)
        result['model_scope'] = 'universal_transfer' if profile == 'universal' else 'league_specialist'
        result['source_cohorts'] = m.get('source_cohorts', [group])
        if profile == 'universal':
            result['reason'] = 'Общая обученная модель: учитывает текущую игру; точность для этой лиги и фазы отдельно не подтверждена'
        if state['remaining'] == 0:
            result.update(status='complete', center=state['current'], expected_remaining=0, interval80=[state['current'],state['current']], reason='Игровое время цели истекло; показан текущий счёт, окончательный исход ещё требует подтверждения')
        blocked = {'data', 'rules', 'overtime', 'prices', 'quote', 'suspended'}
        markets = [r for r in event.get('learning_markets') or []
                   if (r.get('target') == 'match') == (target == 'match') and model.number(r.get('line'))
                   and not blocked.intersection(r.get('reasonCodes') or [])]
        if markets and result['status'] == 'shadow':
            row = min(markets, key=lambda r: abs(r['line']-p))
            result['market_prediction'] = dict(line=row['line'], market=row['market'],
                probabilities=model.empirical(round(p, 1), state['current'], m['calibration_errors'], row['line']))
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        result['reason'] = str(exc)[:250]
    return result


def observe(event, checked, predictions, councils=None):
    """Keep a frozen prediction and its shadow-council review once per clock-minute."""
    councils = councils or {}
    fmt = model.cohort(event)
    if not fmt:
        return
    _, count, length = fmt
    db = database()
    try:
        for target, p in predictions.items():
            if p['status'] != 'shadow':
                continue
            origin = {k: event.get(k) for k in ('id', 'team1', 'team2', 'start_time', 'sport_id', 'league', 'period_count', 'period_length_seconds', 'raw')}
            raw = origin.pop('raw') or {}
            origin['raw'] = {k: raw.get(k) for k in ('team1Id', 'team2Id')}
            origin['team_history'] = {'teams': [{k: t.get(k) for k in ('participant_id', 'name')} for t in (event.get('team_history') or {}).get('teams') or []]}
            # Keep immutable numeric forecasts, not hundreds of repeated residuals
            # and the same historical report on every minute of every game.
            frozen = {k:p[k] for k in ('status','target','calibrated','priority','model_version','center','expected_remaining',
                      'interval80','profile','cohort','state','baseline_center','market_prediction','model_scope') if k in p}
            if target in councils:
                frozen['agent_council'] = councils[target]
            row = dict(event_id=str(event['id']), captured_at=checked, period=event['period'], target=target,
                       origin=origin, prediction=frozen)
            key = ':'.join([str(event['id']), target, str(event['period']), str(int(p['state']['period_elapsed']//60)), p['model_version']])
            db.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?)', (key, model.stamp(checked), json.dumps(row, ensure_ascii=False)))
        periods = event.get('period_scores') or []
        for i, pair in enumerate(periods[:count], 1):
            if i >= (event.get('period') or 0):
                continue  # current/final Q4 disappearance is NOT a finished match
            if isinstance(pair, list) and len(pair) == 2 and all(model.number(v) and v >= 0 for v in pair):
                payload = json.dumps(dict(score=pair, observed_at=checked, source='PARI completed period', period=i))
                db.execute('INSERT OR IGNORE INTO primary_evidence VALUES (?,?,?)', (str(event['id']), i, payload))
        db.commit()
    finally:
        db.close()


def prepare_predictions(data, histories):
    """Numeric challengers for this exact snapshot, before the shared detector."""
    checked=data.get('checked_at_utc')
    for event in data.get('events')or[]:
        e={**event,'recent_snapshots':histories.get(str(event.get('id')),[])}
        predictions={}
        for target in ('match','period'):
            try:predictions[target]=predict(e,target,checked)
            except Exception as exc:predictions[target]={'status':'waiting','target':target,'calibrated':False,
                'priority':False,'reason':'Ошибка дополнительной модели: '+type(exc).__name__}
        event['learning']=predictions
        event['learning_snapshot_at_utc']=checked


def attach(data, histories, persist=True):
    for event in data.get('events') or []:
        try:
            e = {**event, 'recent_snapshots': histories.get(str(event.get('id')), [])}
            if event.get('learning_snapshot_at_utc')==data.get('checked_at_utc') and set(event.get('learning')or{})=={'match','period'}:
                predictions={t:dict(event['learning'][t]) for t in ('match','period')}
                for t,p in predictions.items():p['baseline_center']=(event.get('learning_baselines')or{}).get(t)
            else:predictions = {t: predict(e, t, data.get('checked_at_utc')) for t in ('match', 'period')}
            councils = {}
            for target in ('match', 'period'):
                try:
                    councils[target] = agent_council.evaluate(e, target, predictions[target])
                except Exception as exc:
                    # Optional shadow research must never break the primary LIVE feed.
                    councils[target] = {
                        'agent_count': 20, 'specialist_count': 19,
                        'decision': 'council_unavailable', 'decision_label': 'Совет временно недоступен',
                        'votes': {'support': 0, 'challenge': 0, 'abstain': 19},
                        'production_eligible': False, 'automatic_priority_enabled': False,
                        'telegram_impact': False, 'forecast_mutation': False,
                        'engine_disclosure': 'Ошибка теневого совета: ' + type(exc).__name__,
                        'history': [], 'rounds': [], 'agents': [],
                    }
            event['learning'] = predictions
            event['agent_council'] = councils
            if persist:
                observe(e, data.get('checked_at_utc'), predictions, councils)
        except (OSError, sqlite3.Error):
            # Isolate storage failure from the live feed, but never silently claim capture.
            event['learning'] = {t: dict(status='waiting', reason='Хранилище обучения недоступно', priority=False, calibrated=False) for t in ('match', 'period')}
        finally:
            event.pop('learning_markets', None)
            event.pop('learning_baselines', None)


def persist_attached(data, histories):
    """Persist already calculated shadow predictions without delaying delivery."""
    for event in data.get('events') or []:
        predictions = event.get('learning') or {}
        councils = event.get('agent_council') or {}
        if not predictions:
            continue
        e = {**event, 'recent_snapshots': histories.get(str(event.get('id')), [])}
        observe(e, data.get('checked_at_utc'), predictions, councils)


def export(after_cursor=0, limit=20000):
    db = database()
    try:
        since = time.time()-45*86400
        records = []
        limit = max(1,min(20000,int(limit)))
        for cursor, identity, payload in db.execute('SELECT rowid,id,payload FROM observations WHERE captured>=? AND rowid>? ORDER BY rowid LIMIT ?', (since,max(0,int(after_cursor)),limit)):
            row = json.loads(payload)
            row['id'] = identity
            row['capture_cursor'] = cursor
            row['primary_periods'] = {str(i): json.loads(p) for i, p in db.execute('SELECT period,payload FROM primary_evidence WHERE event=?', (row['event_id'],))}
            records.append(row)
        return records
    finally:
        db.close()


_AGENT_ACCURACY_CACHE = {"at": 0.0, "value": None}


def agent_accuracy():
    """Descriptive per-agent interval-coverage review from completed PARI periods."""
    now = time.time()
    cached = _AGENT_ACCURACY_CACHE.get("value")
    if cached is not None and now - _AGENT_ACCURACY_CACHE.get("at", 0) < 300:
        return cached
    rows = export(after_cursor=0, limit=20000)
    latest = {}
    for row in rows:
        if row.get("target") != "period":
            continue
        period = row.get("period")
        actual_row = (row.get("primary_periods") or {}).get(str(period))
        prediction = row.get("prediction") or {}
        interval = prediction.get("interval80")
        center = prediction.get("center")
        score = (actual_row or {}).get("score")
        if (not isinstance(score, list) or len(score) != 2 or
                not all(model.number(v) and v >= 0 for v in score) or
                not isinstance(interval, list) or len(interval) != 2 or
                not all(model.number(v) for v in interval) or not model.number(center)):
            continue
        event_id = str(row.get("event_id") or "")
        if not event_id:
            continue
        key = (event_id, period)
        captured = row.get("captured_at") or 0
        if key not in latest or captured >= latest[key]["captured_at"]:
            latest[key] = {
                "captured_at": captured,
                "actual": sum(score),
                "interval": interval,
                "center": center,
                "agents": (prediction.get("agent_council") or {}).get("agents") or [],
            }

    totals = {}
    for sample in latest.values():
        covered = sample["interval"][0] <= sample["actual"] <= sample["interval"][1]
        for agent in sample["agents"]:
            agent_id = agent.get("id")
            if not agent_id or agent_id == "coordinator":
                continue
            row = totals.setdefault(agent_id, {
                "id": agent_id, "name": agent.get("name") or agent_id,
                "support": 0, "support_hit": 0, "challenge": 0,
                "challenge_miss": 0, "abstain": 0,
            })
            stance = agent.get("revised_opinion")
            if stance == "support":
                row["support"] += 1
                row["support_hit"] += int(covered)
            elif stance == "challenge":
                row["challenge"] += 1
                row["challenge_miss"] += int(not covered)
            else:
                row["abstain"] += 1

    per_agent = []
    for row in sorted(totals.values(), key=lambda x: x["name"]):
        decisions = row["support"] + row["challenge"]
        correct = row["support_hit"] + row["challenge_miss"]
        per_agent.append({
            **row,
            "decisions": decisions,
            "correct_diagnostics": correct,
            "diagnostic_accuracy": correct / decisions if decisions else None,
            "support_interval_coverage": row["support_hit"] / row["support"] if row["support"] else None,
            "challenge_interval_miss_rate": row["challenge_miss"] / row["challenge"] if row["challenge"] else None,
        })
    result = {
        "status": "available" if len(latest) >= 10 else "insufficient_sample",
        "evaluated_game_periods": len(latest),
        "minimum_game_periods": 10,
        "metric": "support is validated when the final period total lands inside the frozen 80% interval; challenge is validated when it lands outside",
        "per_agent": per_agent,
        "production_eligible": False,
        "note": "Only independently captured completed PARI periods are scored; the unfinished/final period is not guessed. Descriptive diagnostic only; no model, signal or Telegram changes.",
        "evaluated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
    }
    _AGENT_ACCURACY_CACHE["at"] = now
    _AGENT_ACCURACY_CACHE["value"] = result
    return result


def status():
    a = artifact()
    return dict(schema=model.SCHEMA, version=a['version'], calibrated=False, automatic_priority_enabled=False,
                method='Регуляризованная модель оставшихся очков', trained_at=a.get('trained_at'),
                cohorts={k: {f: m[f] for f in ('profile', 'train_games', 'calibration_games', 'report', 'evidence', 'trained_through')} for k, m in a['models'].items()},
                last_update=LAST_UPDATE, update_error=UPDATE_ERROR,
                collection=a.get('collection', {}), prospective_report=a.get('prospective_report', []),
                agent_accuracy=a.get('agent_accuracy', {}),
                learning='Переобучение в GitHub Actions; проверка исходов по двум источникам. Новые версии остаются Shadow.',
                agent_council={'specialists': 19, 'coordinator': 1, 'rounds': 4,
                    'recalculation_seconds': 30, 'mode': 'shadow',
                    'engine': 'deterministic_shadow_specialists',
                    'production_eligible': False, 'telegram_impact': False,
                    'disclosure': '19 алгоритмических специалистов и координатор; отдельные LLM/API-вызовы не подключены.'},
                storage='Локальный кэш временный; продолжение обучения хранится в артефактах GitHub Actions',
                limitation='Историческая реконструкция не подтверждает доступность всех данных в лайве; калиброванная вероятность и прибыль не заявляются')


async def refresh_loop():
    """Load only aggregate model weights from this repository; no arbitrary URL."""
    global ARTIFACT, LAST_UPDATE, UPDATE_ERROR
    import asyncio
    import httpx
    while True:
        phase = 'release_metadata'
        try:
            async with httpx.AsyncClient(timeout=12, follow_redirects=True) as client:
                response = await client.get('https://api.github.com/repos/valgvvvvv/pari-basketball-ai./releases/tags/learning-models', headers={'Accept':'application/vnd.github+json','Cache-Control':'no-cache','Pragma':'no-cache'})
                if response.status_code == 404:
                    emit_diagnostic("LEARNING_MODEL_REFRESH", {
                        "model_diagnostics": {"status": "no_release", "fallback_version": artifact().get("version")}
                    })
                    await asyncio.sleep(3600)
                    continue
                response.raise_for_status()
                assets = [r for r in response.json().get('assets', []) if r.get('name', '').startswith('learning-model-') and r.get('name', '').endswith('.json') and r.get('size', 0) <= 2_000_000]
                if assets:
                    latest = max(assets, key=lambda r: r['created_at'])
                    url = fresh_release_asset_url(latest)
                    phase = 'asset_download'
                    raw = bytearray()
                    async with client.stream('GET', url, headers={'Accept':'application/octet-stream','Cache-Control':'no-cache','Pragma':'no-cache'}) as result:
                        result.raise_for_status()
                        async for chunk in result.aiter_bytes():
                            raw.extend(chunk)
                            if len(raw) > 2_000_000:
                                raise ValueError('Model asset too large')
                    candidate = json.loads(raw)
                    if candidate.get('schema') != model.SCHEMA:
                        raise ValueError('Incompatible model schema')
                    with tempfile.TemporaryDirectory() as tmp:
                        p = Path(tmp)/'model.json'; p.write_bytes(raw)
                        validated = model.load(p)
                    previous_trained_at = artifact().get('trained_at', '')
                    if validated.get('trained_at', '') >= previous_trained_at:
                        ARTIFACT = validated
                    LAST_UPDATE = datetime.now(timezone.utc).isoformat()
                    UPDATE_ERROR = None
                    model_summary = {}
                    for key, value in ARTIFACT.get('models', {}).items():
                        report = value.get('report') or {}
                        model_summary[key] = {
                            'mae': report.get('mae'),
                            'bias': report.get('bias'),
                            'coverage80': report.get('interval80_coverage'),
                            'test_games': report.get('games'),
                            'train_games': value.get('train_games'),
                            'calibration_games': value.get('calibration_games'),
                        }
                    emit_diagnostic("LEARNING_MODEL_REFRESH", {
                        "model_diagnostics": {
                            "status": "updated" if ARTIFACT.get('trained_at', '') > previous_trained_at else "current",
                            "version": ARTIFACT.get('version'),
                            "trained_at": ARTIFACT.get('trained_at'),
                            "last_update": LAST_UPDATE,
                            "model_count": len(ARTIFACT.get('models', {})),
                            "calibrated": False,
                            "automatic_priority_enabled": False,
                            "models": model_summary,
                        }
                    })
        except (httpx.HTTPError, ValueError, OSError, KeyError, TypeError) as exc:
            UPDATE_ERROR = 'Обновление модели недоступно; используется последняя проверенная версия'
            response = getattr(exc, 'response', None)
            emit_diagnostic("LEARNING_MODEL_REFRESH", {
                "model_diagnostics": {
                    "status": "error", "error": type(exc).__name__, "phase": phase,
                    "http_status": getattr(response, 'status_code', None),
                    "response_hint": str(getattr(response, 'text', '') or '')[:160],
                    "fallback_version": artifact().get('version')
                }
            })
        await asyncio.sleep(300 if UPDATE_ERROR else 3600)
