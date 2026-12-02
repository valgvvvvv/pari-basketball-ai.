"""Append-only research records. Never infer finals from the last live score."""
import hashlib
import json
import math
import os
import sqlite3
import tempfile
import threading
import zlib
from datetime import datetime, timezone
from pathlib import Path

from result_validation import settle_prediction, validate_final_evidence


def path():
    configured = os.environ.get('FORECAST_JOURNAL_PATH')
    if configured:
        return Path(configured)
    # Prefer Render's mounted persistent disk when it exists; Free services
    # without a disk continue to use /tmp and are explicitly reported ephemeral.
    persistent_dir = Path('/var/data')
    base = persistent_dir if persistent_dir.is_dir() else Path(tempfile.gettempdir())
    return base / 'pari_forecasts.sqlite3'


_DB_INIT_LOCK = threading.Lock()
_DB_INITIALIZED_PATHS = set()


def connect():
    location = path()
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
                    db.execute('CREATE TABLE IF NOT EXISTS forecasts (id TEXT PRIMARY KEY, event_id TEXT NOT NULL, captured_at TEXT NOT NULL, payload TEXT NOT NULL)')
                    db.execute('CREATE TABLE IF NOT EXISTS outcomes (id TEXT PRIMARY KEY, forecast_id TEXT NOT NULL, confirmed_at TEXT NOT NULL, payload TEXT NOT NULL)')
                    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS one_outcome_per_forecast ON outcomes(forecast_id)')
                    db.execute('CREATE TABLE IF NOT EXISTS snapshots (id TEXT PRIMARY KEY, payload_z BLOB NOT NULL)')
                    db.execute('CREATE TABLE IF NOT EXISTS labels (forecast_id TEXT PRIMARY KEY, actual INTEGER NOT NULL, payload TEXT NOT NULL)')
                    db.execute('CREATE TABLE IF NOT EXISTS notifications (id TEXT PRIMARY KEY, forecast_id TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL)')
                    for table in ('forecasts', 'outcomes', 'snapshots', 'labels', 'notifications'):
                        for operation in ('UPDATE', 'DELETE'):
                            db.execute(f"CREATE TRIGGER IF NOT EXISTS no_{operation.lower()}_{table} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT, 'immutable research record'); END")
                    db.commit()
                    _DB_INITIALIZED_PATHS.add(key)
        except Exception:
            db.close()
            raise
    return db


def packed(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


def record(evaluations, source_hash):
    """Keep every evaluated line, including shadow; never only the displayed top three."""
    db = connect()
    identities = []
    try:
        for row in evaluations:
            payload = {**row, 'model_source_sha256': source_hash, 'journal_schema': 1}
            raw = payload.pop('source_event_snapshot', {})
            raw_hash = digest(raw)
            db.execute('INSERT OR IGNORE INTO snapshots VALUES (?,?)', (raw_hash, zlib.compress(packed(raw).encode(), 6)))
            payload['source_snapshot_sha256'] = raw_hash
            identity = digest(payload)
            identities.append(identity)
            db.execute('INSERT OR IGNORE INTO forecasts VALUES (?,?,?,?)',
                       (identity, str(row['event_id']), row['captured_at_utc'], packed(payload)))
        db.commit()
        return identities
    finally:
        db.close()


def export_rows(deliveries_only=False):
    db = connect()
    try:
        rows = []
        query = 'SELECT f.id,f.payload,o.payload,l.payload FROM forecasts f LEFT JOIN outcomes o ON o.forecast_id=f.id LEFT JOIN labels l ON l.forecast_id=f.id'
        if deliveries_only:
            query += ' WHERE EXISTS (SELECT 1 FROM notifications n WHERE n.forecast_id=f.id)'
        for identity, payload, outcome, label in db.execute(query+' ORDER BY f.captured_at,f.id'):
            row = dict(id=identity, **json.loads(payload), outcome=json.loads(outcome) if outcome else None)
            row['confirmed_regulation_final'] = json.loads(label) if label else None
            raw = db.execute('SELECT payload_z FROM snapshots WHERE id=?', (row['source_snapshot_sha256'],)).fetchone()
            row['source_event_snapshot'] = json.loads(zlib.decompress(raw[0])) if raw else None
            row['notifications'] = [json.loads(r[0]) for r in db.execute('SELECT payload FROM notifications WHERE forecast_id=? ORDER BY rowid', (identity,))]
            rows.append(row)
        return rows
    finally:
        db.close()


def record_notification(forecast_id, state, delivery_reference=None, notification_text=None, notification_card=None):
    """Append delivery evidence to an exact immutable decision, never a current line."""
    if state not in ('attempt', 'sent', 'failed'):
        raise ValueError('Unknown delivery state')
    db = connect()
    try:
        if not db.execute('SELECT 1 FROM forecasts WHERE id=?', (forecast_id,)).fetchone():
            raise ValueError('Notification requires a saved forecast')
        payload = {'forecast_id': forecast_id, 'state': state,
                   'at_utc': datetime.now(timezone.utc).isoformat(),
                   'telegram_message_id': delivery_reference}
        if state == 'sent' and notification_text is not None:
            payload['original_text'] = notification_text
            payload['card'] = notification_card
        db.execute('INSERT INTO notifications VALUES (?,?,?,?)',
                   (digest(payload), forecast_id, state, packed(payload)))
        db.commit()
    finally:
        db.close()


def confirm(forecast_id, final):
    """Local/import operation only; public clients cannot submit or replace results."""
    db = connect()
    try:
        db.execute('BEGIN IMMEDIATE')
        found = db.execute('SELECT payload FROM forecasts WHERE id=?', (forecast_id,)).fetchone()
        if not found:
            raise ValueError('Unknown forecast ID')
        row = json.loads(found[0])
        decision = row['decision']
        target = {'type': 'match'} if decision['target'] == 'match' else {'type': 'period', 'number': decision['period']}
        market = decision.get('market') or {}
        invalid = validate_final_evidence({'event_id': row['event_id'], 'snapshot_id': row['snapshot_id']}, final)
        if invalid:
            return invalid
        known_rule = market.get('rulesConfirmed') is True and bool(market.get('ruleSource')) and isinstance(market.get('includesOvertime'), bool)
        if known_rule and final.get('includes_overtime') is not market['includesOvertime']:
            raise ValueError('Result market rule differs from captured prediction rule')
        if known_rule and target['type'] == 'period' and market['includesOvertime'] is not False:
            raise ValueError('Overtime-inclusive period settlement is not implemented')
        if final.get('line') != decision['line']:
            raise ValueError('Result line differs from captured prediction line')
        actual = final.get('regulation_total' if target['type'] == 'match' else 'period_total')
        if target['type'] == 'period' and (final.get('period_number') != target['number'] or final.get('includes_overtime') is not False):
            return {'status': 'unresolved', 'reason': 'Exact regulation-period result is not confirmed'}
        label_ready = isinstance(actual, (int, float)) and not isinstance(actual, bool) and math.isfinite(actual) and actual >= 0 and float(actual).is_integer()
        if label_ready:
            previous = db.execute('SELECT actual FROM labels WHERE forecast_id=?', (forecast_id,)).fetchone()
            if previous and previous[0] != actual:
                raise ValueError('Conflicting independently confirmed regulation score')
            db.execute('INSERT OR IGNORE INTO labels VALUES (?,?,?)', (forecast_id, int(actual), packed(final)))
        if not known_rule:
            db.commit()
            return {'status': 'labeled' if label_ready else 'unresolved', 'market_settlement': 'unresolved',
                    'reason': 'Prediction-time market rule missing; point accuracy is separate from betting settlement'}
        result = settle_prediction({'event_id': row['event_id'], 'snapshot_id': row['snapshot_id'],
            'target': target, 'market': {'lines': [{'line': decision['line']}]}}, final)
        if result['status'] != 'settled':
            db.commit()
            return result
        odds = (decision.get('comparison') or {}).get('odds')
        win = result['result'] == ('over_won' if decision['direction'] == 'ТБ' else 'under_won')
        push = result['result'] == 'push'
        pnl = 0 if push else (odds - 1 if win else -1) if isinstance(odds, (int, float)) and math.isfinite(odds) and odds > 1 else None
        payload = {'settlement': result, 'source_record': final, 'win': win, 'push': push,
                   'virtual_unit_pnl': pnl, 'status': decision['status']}
        identity = digest({'forecast_id': forecast_id, 'result': payload})
        if db.execute('SELECT 1 FROM outcomes WHERE forecast_id=? AND id<>?', (forecast_id, identity)).fetchone():
            raise ValueError('Conflicting confirmation: retain original and investigate separately')
        db.execute('INSERT OR IGNORE INTO outcomes VALUES (?,?,?,?)',
                   (identity, forecast_id, final.get('confirmed_at_utc') or datetime.now(timezone.utc).isoformat(), packed(payload)))
        db.commit()
        return payload
    finally:
        db.close()


def reconcile_lifecycle(records, limit=200):
    from research_reconciliation import reconcile
    return reconcile(records, limit=limit)


def metrics():
    """Proper scoring rules from independently labeled forecasts; pushes are not directional wins."""
    db = connect()
    try:
        rows = db.execute(
            'SELECT f.payload,l.actual,l.payload FROM forecasts f JOIN labels l ON l.forecast_id=f.id'
        ).fetchall()
    finally:
        db.close()
    brier, logloss, calibration = [], [], [dict(lower=i/10, upper=(i+1)/10, count=0, predicted_sum=0.0, observed_sum=0.0) for i in range(10)]
    skipped = 0
    eps = 1e-15
    for payload, actual, final_payload in rows:
        try:
            decision = json.loads(payload)['decision']
            line = float(decision['line'])
            p_over, p_under, p_push = (float(decision[k]) for k in ('pOver', 'pUnder', 'pPush'))
            probs = (p_over, p_under, p_push)
            if not all(math.isfinite(p) and 0 <= p <= 1 for p in probs) or abs(sum(probs)-1) > 0.02:
                skipped += 1
                continue
            truth = (1.0, 0.0, 0.0) if actual > line else ((0.0, 1.0, 0.0) if actual < line else (0.0, 0.0, 1.0))
            brier.append(sum((p-y)**2 for p,y in zip(probs,truth)))
            logloss.append(-math.log(max(eps, probs[truth.index(1.0)])))
            if actual != line:
                observed = 1.0 if (p_over >= p_under) == (actual > line) else 0.0
                # Condition on a non-push outcome before binning directional confidence.
                directional_mass = p_over + p_under
                if directional_mass > 0:
                    selected = max(p_over, p_under) / directional_mass
                    bucket = min(9, int(selected*10))
                    calibration[bucket]['count'] += 1
                    calibration[bucket]['predicted_sum'] += selected
                    calibration[bucket]['observed_sum'] += observed
        except (KeyError, TypeError, ValueError, OverflowError):
            skipped += 1
    bins = [{**b, 'mean_predicted': b['predicted_sum']/b['count'] if b['count'] else None,
             'observed_frequency': b['observed_sum']/b['count'] if b['count'] else None,
             'absolute_error': abs(b['predicted_sum']/b['count']-b['observed_sum']/b['count']) if b['count'] else None}
            for b in calibration]
    populated = [b for b in bins if b['count']]
    total = sum(b['count'] for b in populated)
    ece = sum(b['count']*b['absolute_error'] for b in populated)/total if total else None
    mce = max((b['absolute_error'] for b in populated), default=None)
    return {'labeled_forecasts': len(rows), 'scored_forecasts': len(brier), 'skipped_invalid_probabilities': skipped,
            'brier_score_multiclass': sum(brier)/len(brier) if brier else None,
            'log_loss_multiclass': sum(logloss)/len(logloss) if logloss else None,
            'calibration': {'basis': 'selected-side confidence; pushes excluded',
                'ece': ece, 'mce': mce, 'populated_bins': len(populated), 'bins': bins},
            'calibrator': {'method': 'none', 'status': 'not_fitted',
                'reason': 'No independently separated calibration artifact; raw probabilities are not transformed'},
            'note': 'ECE/MCE are descriptive only and are not a fitted calibrator. Metrics describe independently labeled forecasts only.'}


def status():
    db = connect()
    try:
        counts = dict(zip(('forecasts', 'games', 'confirmed', 'confirmed_games'), db.execute(
            'SELECT (SELECT count(*) FROM forecasts),(SELECT count(DISTINCT event_id) FROM forecasts),(SELECT count(DISTINCT forecast_id) FROM outcomes),(SELECT count(DISTINCT f.event_id) FROM labels l JOIN forecasts f ON f.id=l.forecast_id)').fetchone()))
        location = path().resolve()
        persistent = str(location).startswith('/var/data/') and Path('/var/data').is_dir()
        return {**counts, 'persistent': persistent, 'storage_path': str(location),
                'storage': 'Render persistent disk' if persistent else 'temporary filesystem; history can be lost on restart or redeploy',
                'calibrated': False, 'automatic_priority_enabled': False,
                'readiness': {
                    'independent_results': 'missing' if counts['confirmed_games'] == 0 else 'collected_not_yet_validated',
                    'calibrator': 'not_trained', 'independent_edge_test': 'not_completed',
                    'match_overtime_model': 'not_implemented',
                    'automatic_final_verification': 'Exact two-source lifecycle finals are reconciled to matching frozen research decisions; other games remain unresolved',
                    'sample_size_alone_enables_signals': False,
                    'next_step': 'Collect independently verified finals, train/calibrate on earlier games, and evaluate on untouched later games. Regulation and overtime targets must stay separate.'},
                'reason': 'No independently validated calibrator/edge artifact for the current model'}
    finally:
        db.close()
