"""Conservative cross-provider basketball fixture identity checks."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Callable, Any


def _repair(value: Any) -> str:
    text = str(value or "")
    try:
        from ftfy import fix_text
        text = fix_text(text)
    except Exception:
        pass
    return text


def _normal(value: Any) -> str:
    value = unicodedata.normalize("NFKD", _repair(value).casefold())
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    translit = str.maketrans({
        "а":"a","б":"b","в":"v","г":"g","д":"d","е":"e","ё":"e","ж":"zh","з":"z",
        "и":"i","й":"j","к":"k","л":"l","м":"m","н":"n","о":"o","п":"p","р":"r",
        "с":"s","т":"t","у":"u","ф":"f","х":"h","ц":"ts","ч":"ch","ш":"sh",
        "щ":"shch","ъ":"","ы":"y","ь":"","э":"e","ю":"yu","я":"ya"
    })
    value = value.translate(translit)
    value = re.sub(r"[^a-z0-9]+", "", value)
    return value


def _timestamp(value: Any):
    if value is None:
        return None
    try:
        number = float(value)
        if number > 100000000000:
            number /= 1000.0
        if number > 1000000000:
            return number
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def _gender(*values: Any) -> str:
    text = " ".join(str(value or "") for value in values).casefold()
    if any(x in text for x in ("women", "woman", "female", "ladies", "girls", "wbb", "wnba", "wcba", "wkbl", "женщ", "женск", "девуш")):
        return "women"
    if re.search(r"\((?:w|ж)\)", text):
        return "women"
    if any(x in text for x in ("men", "mens", "male", "мужск", "мужчин")):
        return "men"
    return "unknown"


def _age(*values: Any) -> str:
    text = " ".join(str(value or "") for value in values).casefold()
    found = re.search(r"(?:u|under)[ -]?(17|18|19|20|21|23)", text)
    if found:
        return "u" + found.group(1)
    if any(x in text for x in ("junior", "youth", "academy", "молодеж", "молодёж", "юнош")):
        return "youth"
    return "senior_or_unknown"


def _competition_key(value: Any, normalize: Callable[[Any], str] | None = None,
                     repair: Callable[[Any], str] | None = None) -> str:
    raw = (repair or _repair)(value or "")
    if re.search(r'[nн][cс][aа][aа]',raw,re.I):
        return 'ncaa'
    key = re.sub(
        r"(basketball|league|championship|tournament|division|conference|cup|women|woman|female|ladies|girls|men|mens|male|u\d{2}|under\d{2}|junior|youth|season|qualifiers|qualifier|fiba)",
        "", (normalize or _normal)(raw))
    key = re.sub(r"w$|m$", "", key)
    # Explicit competition aliases; do not use fuzzy team-name similarity as a substitute.
    if "cba" in key or "chineseassociation" in key:
        return "cba"
    if "nba" in key or "nationalassociation" in key:
        return "nba"
    if "ncaa" in key:
        return "ncaa"
    if "pba" in key or "philippineassociation" in key:
        return "pba"
    return key


def match_context_rejection_reason(pari: dict, external: dict,
                                    normalize: Callable[[Any], str] | None = None,
                                    repair: Callable[[Any], str] | None = None,
                                    team_confidence: float | None = None) -> str | None:
    """Return the exact conservative context rejection reason, or None if compatible."""
    pari = pari if isinstance(pari, dict) else {}
    external = external if isinstance(external, dict) else {}
    pari_league = pari.get("league") or pari.get("competitionName") or pari.get("sport_name")
    ext_league = external.get("league") or external.get("competition") or external.get("tournament")
    pg = _gender(pari.get("team1"), pari.get("team2"), pari_league, pari.get("sport_name"))
    eg = _gender(external.get("home"), external.get("away"), ext_league, external.get("status"))
    if (pg == "women") != (eg == "women"):
        return "gender_not_confirmed_or_mismatch"
    if pg != "unknown" and eg != "unknown" and pg != eg:
        return "gender_mismatch"
    pa = _age(pari_league, pari.get("team1"), pari.get("team2"))
    ea = _age(ext_league, external.get("home"), external.get("away"))
    if pa != ea and (pa != "senior_or_unknown" or ea != "senior_or_unknown"):
        return "age_group_mismatch"
    pari_live = pari.get("external_live") if isinstance(pari.get("external_live"), dict) else {}
    pari_length = pari.get("period_length_seconds") or pari_live.get("period_length_seconds")
    ext_length = external.get("period_length_seconds")
    try:
        if pari_length and ext_length and int(pari_length) != int(ext_length):
            return "period_length_mismatch"
    except (TypeError, ValueError, OverflowError):
        return "invalid_period_length"
    pari_count = pari.get("period_count") or pari_live.get("period_count")
    ext_count = external.get("period_count")
    try:
        if pari_count and ext_count and int(pari_count) != int(ext_count):
            return "period_count_mismatch"
    except (TypeError, ValueError, OverflowError):
        return "invalid_period_count"
    pts = _timestamp(pari.get("start_time") or pari.get("startTime"))
    ets = _timestamp(external.get("start_time") or external.get("startTimestamp"))
    same_fixture_window = pts is not None and ets is not None and abs(pts - ets) <= 36 * 3600
    if pts is not None and ets is not None and not same_fixture_window:
        return "start_time_outside_36h"
    if pari_league and ext_league:
        a = _competition_key(pari_league, normalize, repair)
        b = _competition_key(ext_league, normalize, repair)
        ta, tb = set(re.findall(r"[a-z0-9]{2,}", a)), set(re.findall(r"[a-z0-9]{2,}", b))
        overlap = len(ta & tb) / max(1, min(len(ta), len(tb)))
        similarity = SequenceMatcher(None, a, b).ratio() if a and b else 0.0
        suffix_match = len(min(a, b, key=len)) >= 3 and (a.endswith(b) or b.endswith(a))
        if overlap >= 0.5 or similarity >= 0.45 or suffix_match:
            return None
        # A high-confidence two-team match within the same fixture window may
        # legitimately carry a different provider competition label. Gender,
        # age and known period-format conflicts were rejected above.
        external_score = external.get("score")
        has_live_score = (
            isinstance(external_score, (list, tuple)) and len(external_score) >= 2
            and external_score[0] is not None and external_score[1] is not None
        ) or (external.get("home_score") is not None and external.get("away_score") is not None)
        if (isinstance(team_confidence, (int, float)) and not isinstance(team_confidence, bool)
                and has_live_score and team_confidence >= 0.98):
            # Exact two-team identity plus an actual live score can overcome
            # provider-specific competition naming, even if kickoff is omitted.
            return None
        if (same_fixture_window and isinstance(team_confidence, (int, float))
                and not isinstance(team_confidence, bool) and team_confidence >= 0.82):
            return None
        return "competition_mismatch"
    if same_fixture_window:
        return None
    return "competition_and_fixture_time_insufficient"


def match_context_compatible(pari: dict, external: dict,
                             normalize: Callable[[Any], str] | None = None,
                             repair: Callable[[Any], str] | None = None,
                             team_confidence: float | None = None) -> bool:
    """Require compatible event context in addition to a two-team name match."""
    return match_context_rejection_reason(pari, external, normalize, repair, team_confidence) is None
