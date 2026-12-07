"""Deterministic shadow council: 19 specialist checks plus one coordinator.

This is deliberately not 20 hosted LLM calls. It is a transparent, CPU-only
ensemble of independent rule-based reviewers. It never mutates forecasts,
calibrated probabilities, priorities, or Telegram delivery.
"""
import hashlib
import json
import math
import time
from datetime import datetime, timezone

SPECIALISTS = (
    ("source_integrity", "Целостность источника", "source"),
    ("timer_format", "Таймер и формат", "clock"),
    ("score_timeline", "Хронология счёта", "score"),
    ("snapshot_freshness", "Свежесть снимка", "freshness"),
    ("model_holdout", "Контрольная проверка модели", "model"),
    ("training_coverage", "Объём обучения", "training"),
    ("interval_width", "Ширина диапазона", "uncertainty"),
    ("baseline_gap", "Сравнение с базовым расчётом", "baseline"),
    ("recent_tempo", "Недавний темп", "tempo"),
    ("period_pace", "Темп текущего периода", "period"),
    ("field_goal_volume", "Объём бросков с игры", "statistics"),
    ("free_throw_volume", "Объём штрафных", "statistics"),
    ("offensive_rebounds", "Подборы в нападении", "statistics"),
    ("turnovers", "Потери", "statistics"),
    ("team_fouls", "Командные фолы", "statistics"),
    ("team_history", "История команд", "history"),
    ("market_context", "Рыночный контекст", "market"),
    ("target_window", "Окно применимости", "window"),
    ("contradictions", "Поиск противоречий", "anomaly"),
)
COORDINATOR = ("coordinator", "Главный координатор", "coordination")
_HISTORY = {}
_COUNTS = {}
_MAX_HISTORY = 12


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _stamp(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _opinion(agent_id, name, category, stance, reason, evidence=None, severity="medium"):
    return {
        "id": agent_id,
        "name": name,
        "category": category,
        "initial_opinion": stance,
        "revised_opinion": stance,
        "reason": str(reason)[:240],
        "evidence": evidence or {},
        "severity": severity,
        "revision_reason": "Первичная независимая оценка сохранена.",
    }


def _metric(state, key):
    value = (state.get("statistics") or {}).get(key)
    return value if _finite(value) and value >= 0 else None


def _evaluate_specialists(event, target, prediction, now):
    state = prediction.get("state") or {}
    report = prediction.get("report") or {}
    score = event.get("score")
    periods = event.get("period_scores") or []
    quality = event.get("statistics_quality") or {}
    conflicts = list(quality.get("conflicts") or [])
    if event.get("score_conflict"):
        conflicts.append("score_conflict")
    if event.get("identity_conflict"):
        conflicts.append("identity_conflict")

    results = []
    def add(agent_id, stance, reason, evidence=None, severity="medium"):
        name, category = next((n, c) for i, n, c in SPECIALISTS if i == agent_id)
        results.append(_opinion(agent_id, name, category, stance, reason, evidence, severity))

    if conflicts:
        add("source_integrity", "challenge", "Есть конфликт идентичности или источников; исходные данные нельзя считать согласованными.",
            {"conflicts": conflicts[:6]}, "high")
    elif isinstance(score, list) and len(score) == 2 and all(_finite(x) and x >= 0 for x in score):
        add("source_integrity", "support", "Счёт матча получен, явных конфликтов идентичности и источников не передано.",
            {"score": score})
    else:
        add("source_integrity", "abstain", "Нет двух подтверждённых значений текущего счёта.")

    if event.get("timer_semantics_verified") is True and event.get("period_length_seconds") and event.get("period_count"):
        add("timer_format", "support", "Формат периода и смысл таймера подтверждены источником.",
            {"period": event.get("period"), "period_length_seconds": event.get("period_length_seconds"),
             "period_count": event.get("period_count"), "timer_snapshot_count": event.get("timer_snapshot_count")})
    elif event.get("source_timer_seconds") is not None or event.get("timer_seconds") is not None:
        add("timer_format", "challenge", "Таймер получен, но его смысл или формат периода пока не подтверждён.",
            {"timer_status": event.get("timer_interpretation_status")}, "high")
    else:
        add("timer_format", "abstain", "Источник не передал пригодный таймер.")

    period = event.get("period")
    if isinstance(period, int) and period > 1 and len(periods) >= period - 1 and not event.get("period_score_conflicts"):
        add("score_timeline", "support", "Завершённые периоды доступны для проверки общей суммы.",
            {"completed_periods": len(periods[:period - 1])})
    elif event.get("period_score_conflicts"):
        add("score_timeline", "challenge", "Сумма или ориентация счёта по периодам расходится с общим счётом.",
            {"conflicts": event.get("period_score_conflicts")[:5]}, "high")
    else:
        add("score_timeline", "abstain", "Недостаточно завершённых периодов для независимой сверки.")

    checked = _stamp(event.get("feed_checked_at_utc"))
    age = now - checked if checked is not None else None
    if age is not None and 0 <= age <= 90:
        add("snapshot_freshness", "support", "Снимок источника не старше 90 секунд.", {"age_seconds": round(age, 1)})
    elif age is not None:
        add("snapshot_freshness", "challenge", "Снимок устарел или имеет некорректную временную метку.",
            {"age_seconds": round(age, 1)}, "high")
    else:
        add("snapshot_freshness", "abstain", "Нет времени получения исходного снимка.")

    if prediction.get("status") == "shadow" and prediction.get("quality_gate") == "passed" and _finite(report.get("games")) and report["games"] >= 15 and _finite(report.get("mae")):
        add("model_holdout", "support", "У модели есть контрольная выборка целых матчей и пройден внутренний порог качества.",
            {"holdout_games": report.get("games"), "mae": report.get("mae")})
    elif prediction.get("status") == "shadow":
        add("model_holdout", "challenge", "Модель не прошла контроль качества или независимой выборки недостаточно.",
            {"quality_gate": prediction.get("quality_gate"), "holdout_games": report.get("games")}, "high")
    else:
        add("model_holdout", "abstain", "Дополнительная модель пока не выдала прогноз.")

    train_games = prediction.get("train_games")
    if _finite(train_games) and train_games >= 75:
        add("training_coverage", "support", "Объём обучающих матчей достиг минимального порога.", {"train_games": train_games})
    elif _finite(train_games):
        add("training_coverage", "challenge", "Обучающая выборка меньше установленного минимума.", {"train_games": train_games})
    else:
        add("training_coverage", "abstain", "Нет сведений о размере обучающей выборки.")

    interval = prediction.get("interval80")
    remaining = prediction.get("expected_remaining")
    if isinstance(interval, list) and len(interval) == 2 and all(_finite(x) for x in interval) and _finite(remaining):
        width = max(0.0, interval[1] - interval[0])
        limit = max(12.0, abs(remaining) * 0.60)
        add("interval_width", "support" if width <= limit else "challenge",
            "Диапазон достаточно узкий для исследовательского сравнения." if width <= limit else "Диапазон слишком широк относительно ожидаемых оставшихся очков.",
            {"interval_width": round(width, 1), "review_limit": round(limit, 1)})
    else:
        add("interval_width", "abstain", "Нет корректного диапазона неопределённости.")

    baseline = prediction.get("baseline_center")
    center = prediction.get("center")
    if _finite(baseline) and _finite(center) and _finite(remaining):
        gap = abs(center - baseline)
        limit = max(6.0, abs(remaining) * 0.20)
        add("baseline_gap", "support" if gap <= limit else "challenge",
            "Обучаемая модель не расходится резко с базовым расчётом." if gap <= limit else "Обучаемая модель заметно расходится с базовым расчётом; требуется разбор причин.",
            {"absolute_gap": round(gap, 1), "review_limit": round(limit, 1)})
    else:
        add("baseline_gap", "abstain", "Нет сопоставимого базового прогноза.")

    overall_rate = None
    if _finite(state.get("overall_current")) and _finite(state.get("elapsed")) and state["elapsed"] > 0:
        overall_rate = state["overall_current"] / (state["elapsed"] / 60)
    recent = state.get("recent_rate")
    if _finite(recent) and _finite(overall_rate) and overall_rate > 0:
        gap = abs(recent - overall_rate) / overall_rate
        add("recent_tempo", "support" if gap <= 0.35 else "challenge",
            "Недавний темп близок к среднему." if gap <= 0.35 else "Недавний темп заметно отличается от среднего; сценарий может смениться.",
            {"recent_rate": round(recent, 2), "overall_rate": round(overall_rate, 2), "relative_gap": round(gap, 3)})
    else:
        add("recent_tempo", "abstain", "Нет достаточной пары последовательных снимков для недавнего темпа.")

    period_current, period_elapsed = state.get("period_current"), state.get("period_elapsed")
    # Compare disjoint evidence. In Q1, period rate equals overall rate by
    # construction; the old self-comparison falsely supported every outlier.
    prior_rate = None
    if all(_finite(state.get(k)) for k in ('overall_current', 'elapsed', 'period_current', 'period_elapsed')):
        prior_seconds = state['elapsed'] - period_elapsed
        prior_points = state['overall_current'] - period_current
        if prior_seconds > 0 and prior_points >= 0:
            prior_rate = prior_points / (prior_seconds / 60)
    if _finite(period_current) and _finite(period_elapsed) and period_elapsed > 0 and _finite(prior_rate) and prior_rate > 0:
        period_rate = period_current / (period_elapsed / 60)
        gap = abs(period_rate - prior_rate) / prior_rate
        add("period_pace", "support" if gap <= 0.40 else "challenge",
            "Темп периода не расходится резко с темпом матча." if gap <= 0.40 else "Темп текущего периода отличается от среднего темпа матча.",
            {"period_rate": round(period_rate, 2), "completed_period_rate": round(prior_rate, 2), "relative_gap": round(gap, 3)})
    else:
        add("period_pace", "abstain", "Нет подтверждённого счёта завершённых периодов или времени периода.")

    for agent_id, metric, label in (
        ("field_goal_volume", "field_goals_attempted", "попытки с игры"),
        ("free_throw_volume", "free_throws_attempted", "попытки штрафных"),
        ("offensive_rebounds", "offensive_rebounds", "подборы в нападении"),
        ("turnovers", "turnovers", "потери"),
        ("team_fouls", "team_fouls", "командные фолы"),
    ):
        value = _metric(state, metric)
        if value is not None:
            add(agent_id, "support", "Подтверждённый показатель «" + label + "» доступен в состоянии модели.", {metric: value})
        else:
            add(agent_id, "abstain", "Показатель «" + label + "» отсутствует или не прошёл проверку; ноль не подставляется.")

    teams = (event.get("team_history") or {}).get("teams") or []
    sample_sizes = [((t.get("summary") or {}).get("sample_size")) for t in teams if isinstance(t, dict)]
    if len(sample_sizes) == 2 and all(_finite(x) and x >= 3 for x in sample_sizes):
        add("team_history", "support", "Есть историческая выборка обеих команд.", {"sample_sizes": sample_sizes})
    else:
        add("team_history", "abstain", "Истории обеих команд недостаточно для сравнения формы.")

    markets = event.get("verified_total_markets") or []
    target_market = "match" if target == "match" else None
    matching = [m for m in markets if isinstance(m, dict) and (m.get("target") == target_market if target_market else m.get("target") in ("quarter", "half", "period"))]
    if matching and _finite(center) and isinstance(interval, list) and len(interval) == 2:
        nearest = min(matching, key=lambda m: abs(float(m.get("line", center)) - center) if _finite(m.get("line")) else float("inf"))
        line = nearest.get("line")
        if _finite(line):
            inside = interval[0] <= line <= interval[1]
            add("market_context", "support" if inside else "challenge",
                "Ближайшая подтверждённая линия находится внутри диапазона модели." if inside else "Ближайшая подтверждённая линия находится за пределами диапазона модели.",
                {"line": line, "interval80": interval})
        else:
            add("market_context", "abstain", "У линии нет корректного числового значения.")
    else:
        add("market_context", "abstain", "Нет совместимой подтверждённой линии для этого типа прогноза.")

    length, count = event.get("period_length_seconds"), event.get("period_count")
    elapsed = state.get("period_elapsed")
    if _finite(length) and _finite(elapsed) and count in (2, 4):
        lower, upper = ((480, 960) if count == 2 else (240, 480))
        add("target_window", "support" if lower <= elapsed <= upper else "challenge",
            "Текущий момент находится в рабочем окне дополнительной модели." if lower <= elapsed <= upper else "Текущий момент вне рабочего окна дополнительной модели.",
            {"period_elapsed_seconds": elapsed, "window_seconds": [lower, upper]})
    else:
        add("target_window", "abstain", "Нет подтверждённого формата и прошедшего времени периода.")

    if conflicts or (event.get("clock_integrity") or {}).get("valid") is False or event.get("period_score_conflicts"):
        add("contradictions", "challenge", "Обнаружено противоречие между счётом, часами или статистикой.",
            {"conflicts": conflicts[:6], "clock_valid": (event.get("clock_integrity") or {}).get("valid")}, "high")
    else:
        add("contradictions", "support", "В переданных диагностических полях явных противоречий не обнаружено.")

    return results


def _fingerprint(event, target, prediction):
    state = prediction.get("state") or {}
    payload = {
        "event": str(event.get("id") or ""),
        "target": target,
        "snapshot_time": event.get("feed_checked_at_utc"),
        "period": event.get("period"),
        "score": event.get("score"),
        "period_scores": event.get("period_scores"),
        "clock": event.get("clock"),
        "timer_verified": event.get("timer_semantics_verified"),
        "format": [event.get("period_count"), event.get("period_length_seconds")],
        "statistics": state.get("statistics"),
        "recent_rate": state.get("recent_rate"),
        "center": prediction.get("center"),
        "interval80": prediction.get("interval80"),
        "model_version": prediction.get("model_version"),
        "markets": [{k: m.get(k) for k in ("target", "period", "line", "overOdds", "underOdds")}
                    for m in (event.get("verified_total_markets") or []) if isinstance(m, dict)],
        "team_history": [{k: (t.get("summary") or {}).get(k) for k in ("sample_size", "points_for", "points_against")}
                         for t in ((event.get("team_history") or {}).get("teams") or []) if isinstance(t, dict)],
        "conflicts": event.get("period_score_conflicts") or (event.get("statistics_quality") or {}).get("conflicts") or [],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16], payload


def _change_reason(previous, current):
    if previous is None:
        return "первичный расчёт"
    fields = []
    for key, label in (("snapshot_time", "новый снимок"), ("score", "счёт"), ("period_scores", "счёт периодов"), ("clock", "таймер"),
                       ("format", "формат"), ("statistics", "статистика"), ("recent_rate", "недавний темп"),
                       ("center", "прогноз модели"), ("interval80", "диапазон"),
                       ("markets", "линия рынка"), ("team_history", "история команд"),
                       ("conflicts", "противоречия")):
        if previous.get(key) != current.get(key):
            fields.append(label)
    return "изменились: " + ", ".join(fields) if fields else "плановый цикл: входы без изменений"


def evaluate(event, target, prediction, now=None):
    """Run four debate rounds and return a non-production advisory record."""
    now = float(now if now is not None else time.time())
    checked_at = _stamp(event.get("feed_checked_at_utc"))
    age = now - checked_at if checked_at is not None else None
    quality = event.get("statistics_quality") or {}
    conflicts = list(quality.get("conflicts") or [])
    if event.get("score_conflict"):
        conflicts.append("score_conflict")
    if event.get("identity_conflict"):
        conflicts.append("identity_conflict")
    fingerprint, current = _fingerprint(event, target, prediction)
    key = str(event.get("id") or "unknown") + ":" + target
    history = _HISTORY.setdefault(key, [])
    previous = history[-1] if history else None
    previous_fingerprint = previous.get("fingerprint") if previous else None
    previous_inputs = previous.get("inputs") if previous else None
    changed = previous_fingerprint != fingerprint

    agents = _evaluate_specialists(event, target, prediction, now) if prediction.get("status") == "shadow" else [
        _opinion(i, n, c, "abstain", "Нет базового прогноза обучаемой модели; независимое голосование не запускается.")
        for i, n, c in SPECIALISTS
    ]

    # Round 1: independent opinions are frozen before agents see one another.
    round1 = [{"agent_id": a["id"], "opinion": a["initial_opinion"], "reason": a["reason"]} for a in agents]
    challenges = [a for a in agents if a["initial_opinion"] == "challenge"]
    high_challenges = [a for a in challenges if a["severity"] == "high"]
    challenge_ids = [a["id"] for a in challenges]

    # Round 2: cross-examination. A specialist receives only other agents'
    # stated evidence; no new source data is invented.
    cross_exam = []
    for agent in agents:
        opposing = [a for a in challenges if a["id"] != agent["id"] and a["category"] != agent["category"]]
        cross_exam.append({
            "agent_id": agent["id"],
            "counterarguments": [{"agent_id": a["id"], "reason": a["reason"]} for a in opposing[:4]],
            "counterargument_count": len(opposing),
        })

    # Round 3: revise cautiously. No agent flips to the opposite side.
    for agent, review in zip(agents, cross_exam):
        initial = agent["initial_opinion"]
        if initial == "support" and (len(high_challenges) >= 2 or review["counterargument_count"] >= 5):
            agent["revised_opinion"] = "abstain"
            agent["revision_reason"] = "После перекрёстной проверки выявлено слишком много независимых ограничений."
        elif initial == "support" and review["counterargument_count"] >= 2:
            agent["revision_reason"] = "Сохраняет поддержку, но отмечает возражения других специализаций."
        elif initial == "challenge":
            agent["revision_reason"] = "Возражение сохранено: его основание подтверждается собственными входными данными агента."
        else:
            agent["revision_reason"] = "Позиция не изменена: новых проверяемых доказательств для пересмотра нет."

    votes = {name: sum(a["revised_opinion"] == name for a in agents) for name in ("support", "challenge", "abstain")}
    active = votes["support"] + votes["challenge"]
    if prediction.get("status") != "shadow":
        decision, label = "no_base_forecast", "нет базового прогноза"
    elif active < 5:
        decision, label = "insufficient_evidence", "недостаточно независимых данных"
    elif votes["support"] >= math.ceil(active * 0.70) and votes["support"] > votes["challenge"]:
        decision, label = "supports_shadow", "совет поддерживает дополнительный прогноз"
    elif votes["challenge"] >= math.ceil(active * 0.70) and votes["challenge"] > votes["support"]:
        decision, label = "challenges_shadow", "совет оспаривает дополнительный прогноз"
    else:
        decision, label = "mixed_opinions", "мнения разделились"

    round4 = {
        "agent_id": "coordinator",
        "decision": decision,
        "label": label,
        "votes": votes,
        "active_specialists": active,
        "rule": "Порог согласия 70%; минимум 5 не воздержавшихся специалистов.",
        "reason": "Решение принято по пересмотренным мнениям; прогноз и сигналы не изменяются.",
    }
    rounds = [
        {"number": 1, "name": "Независимый анализ", "summary": "19 агентов зафиксировали первичные мнения до обсуждения.", "items": round1},
        {"number": 2, "name": "Перекрёстная проверка", "summary": "Агенты увидели возражения других специализаций.", "items": cross_exam},
        {"number": 3, "name": "Пересмотр мнений", "summary": "Агенты сохранили или ослабили позицию; переворота без новых данных нет.",
         "items": [{"agent_id": a["id"], "initial": a["initial_opinion"], "revised": a["revised_opinion"],
                    "revision_reason": a["revision_reason"]} for a in agents]},
        {"number": 4, "name": "Решение координатора", "summary": label, "items": [round4]},
    ]
    stats = (prediction.get("state") or {}).get("statistics") or {}
    required_stats = ("field_goals_attempted", "free_throws_attempted", "offensive_rebounds", "turnovers", "team_fouls")
    available_stats = [key for key in required_stats if _finite(stats.get(key)) and stats.get(key) >= 0]
    score_ready = isinstance(event.get("score"), list) and len(event["score"]) == 2 and all(_finite(x) and x >= 0 for x in event["score"])
    format_ready = event.get("period_count") in (2, 4) and _finite(event.get("period_length_seconds")) and event["period_length_seconds"] > 0
    timer_ready = event.get("timer_semantics_verified") is True
    source_ready = score_ready and not conflicts
    snapshot_ready = age is not None and 0 <= age <= 90
    if not source_ready or not format_ready or not snapshot_ready or prediction.get("status") != "shadow":
        quality_status = "insufficient"
    elif not timer_ready or len(available_stats) < len(required_stats):
        quality_status = "limited"
    else:
        quality_status = "adequate_for_shadow_review"
    data_quality = {
        "status": quality_status,
        "score_valid": score_ready,
        "source_conflicts": len(conflicts),
        "format_verified": format_ready,
        "timer_verified": timer_ready,
        "snapshot_fresh": snapshot_ready,
        "snapshot_age_seconds": round(age, 1) if age is not None else None,
        "statistics_available": len(available_stats),
        "statistics_required": len(required_stats),
        "statistics_missing": [key for key in required_stats if key not in available_stats],
        "model_quality_gate": prediction.get("quality_gate"),
    }
    admission_status = {
        "status": "shadow_only",
        "production_eligible": False,
        "reason": "Для допуска нужны независимая проспективная проверка, подтверждённая калибровка и устойчивое превосходство над базовой моделью; эти условия здесь не заявляются.",
    }
    record = {
        "recalculated_at_utc": datetime.fromtimestamp(now, timezone.utc).isoformat(),
        "recalculation_reason": _change_reason(previous_inputs, current) if changed else "плановый цикл: входы без изменений",
        "fingerprint": fingerprint,
        "agent_count": 20,
        "specialist_count": 19,
        "coordinator": COORDINATOR[0],
        "agents": agents + [_opinion(COORDINATOR[0], COORDINATOR[1], COORDINATOR[2], "coordinator", label, votes)],
        "rounds": rounds,
        "decision": decision,
        "decision_label": label,
        "votes": votes,
        "data_quality": data_quality,
        "admission_status": admission_status,
        "production_eligible": False,
        "automatic_priority_enabled": False,
        "telegram_impact": False,
        "forecast_mutation": False,
        "engine": "deterministic_shadow_specialists",
        "engine_disclosure": "19 алгоритмических специалистов и координатор; отдельные LLM/API-вызовы не подключены.",
    }

    if changed:
        _COUNTS[key] = _COUNTS.get(key, 0) + 1
        history.append({"fingerprint": fingerprint, "inputs": current,
                        "at": record["recalculated_at_utc"], "decision": decision, "votes": votes,
                        "reason": record["recalculation_reason"], "score": event.get("score"),
                        "period": event.get("period"), "clock": event.get("clock")})
        del history[:-_MAX_HISTORY]
        while len(_HISTORY) > 500:
            oldest = next(iter(_HISTORY))
            _HISTORY.pop(oldest)
            _COUNTS.pop(oldest, None)
    record["recalculation_count"] = _COUNTS.get(key, 0)
    record["history"] = [
        {k: item.get(k) for k in ("at", "decision", "votes", "reason", "score", "period", "clock")}
        for item in history[-12:]
    ]
    return record
