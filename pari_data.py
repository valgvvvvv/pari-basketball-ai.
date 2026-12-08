"""PARI's own event-card and match-centre metadata, with exact event identity.

Routes and factor semantics were verified against the public PARI 2.13.96
frontend and basketball LIVE eventViewTables catalogue (2026-11-22).
"""
import asyncio
import copy
import json
import math
import re
import time
from urllib.parse import urlencode
import pari_matchcentre
from datetime import datetime, timezone
from pathlib import Path

CATALOG = json.loads(Path(__file__).with_name('pari_total_catalog.json').read_text(encoding='utf-8'))
_METADATA = {}
_DETAILS = {}
_CENTRES = {}


async def request_json(client, host, path, params, timeout):
    """Retry only configured public PARI line servers, never an arbitrary host."""
    known = ['https://line-vk01-w.pb06e2-resources.ru', 'https://line-vk02-w.pb06e2-resources.ru']
    hosts = [host]+[other for other in known if other != host] if host in known else [host]
    failure = None
    for current in hosts[:2]:
        try:
            return decode(await client.get(current+path, params=params, timeout=timeout))
        except Exception as exc:
            failure = exc
    raise RuntimeError('PARI public request unavailable') from failure


def decode(response):
    response.raise_for_status()
    try:
        return json.loads(response.content.decode('utf-8-sig'))
    except UnicodeDecodeError:
        return json.loads(response.content.decode('cp1251'))


def same_event(event, info):
    def name(value):
        return re.sub(r'\s+', ' ', str(value or '').casefold()).strip()
    return (str(info.get('fon_code')) == str(event.get('id')) and
            str(info.get('sport_code')) == '11726632' and
            all(name(info.get(a)) and name(info.get(a)) == name(event.get(b))
                for a, b in [('fon_team1', 'team1'), ('fon_team2', 'team2')]))


def metadata_index(items):
    """Several broadcasts may describe one event; a sparse one cannot erase format."""
    grouped = {}
    for row in items:
        if isinstance(row, dict) and str(row.get('sport_code')) == '11726632':
            grouped.setdefault(str(row.get('fon_code')), []).append(row)
    result = {}
    for identity, rows in grouped.items():
        teams = {(row.get('fon_team1'), row.get('fon_team2')) for row in rows}
        if len(teams) != 1:
            continue
        formats = {str((row.get('extra') or {}).get('quarters')) for row in rows
                   if (row.get('extra') or {}).get('quarters')}
        chosen = next((row for row in rows if (row.get('extra') or {}).get('quarters')), rows[0])
        chosen = copy.deepcopy(chosen)
        chosen['broadcasts'] = copy.deepcopy(rows)
        if len(formats) > 1:
            chosen['extra'] = {**chosen.get('extra', {}), 'quarters': None}
            chosen['format_conflict'] = True
        result[identity] = chosen
    return result


def explicit_format(event, info, source_url):
    if not same_event(event, info):
        return None
    text = str((info.get('extra') or {}).get('quarters') or '')
    match = re.fullmatch(r'(2|4)[xх×](10|12|20)', text)
    if not match:
        return None
    count, minutes = map(int, match.groups())
    if (count, minutes) not in [(4, 10), (4, 12), (2, 20)]:
        return None
    return {'period_length_seconds': minutes*60, 'period_count': count,
            'competition_id': str(event.get('sportId')),
            'source': 'PARI match-centre event-specific extra.quarters; exact event ID and teams',
            'rules_version': 'source_event_metadata', 'source_url': source_url}


def descendants(events, root):
    ids = {str(root)}
    for _ in range(8):
        extra = {str(e['id']) for e in events if isinstance(e, dict) and e.get('id') is not None
                 and str(e.get('parentId')) in ids}
        if extra <= ids:
            break
        ids.update(extra)
    return ids


def merge_detail(payload, detail, root):
    """Replace an entire event subtree atomically, never just its price/score."""
    if not isinstance(payload, dict) or not isinstance(detail, dict):
        return False
    fields = [('events', 'id'), ('eventMiscs', 'id'), ('liveEventInfos', 'eventId'),
              ('customFactors', 'e'), ('eventBlocks', 'eventId')]
    for data in [payload, detail]:
        for key, field in fields:
            rows = data.get(key, [])
            if not isinstance(rows, list) or any(not isinstance(row, dict) or row.get(field) is None for row in rows):
                return False
    if not detail.get('events'):
        return False
    original = next((e for e in payload.get('events', []) if str(e.get('id')) == str(root)), None)
    current = next((e for e in detail.get('events', []) if str(e.get('id')) == str(root)), None)
    if not original or not current or any(str(original.get(k)) != str(current.get(k))
                                         for k in ['sportId', 'team1', 'team2']):
        return False
    # A lagging detail server must not replace a newer scoreboard. Corrections
    # remain available from the base feed on its next complete snapshot.
    def root_score(data):
        info = next((r for r in data.get('liveEventInfos', []) if str(r.get('eventId')) == str(root)), {})
        try:
            row = info['scores'][0][0]
            score = tuple(int(row[k]) for k in ['c1', 'c2'])
            return score if all(v >= 0 for v in score) else None
        except (KeyError, IndexError, TypeError, ValueError, OverflowError):
            return None
    before, after = root_score(payload), root_score(detail)
    if before and (not after or any(a < b for a, b in zip(after, before))):
        return False
    new_ids = descendants(detail['events'], root)
    # Reject any foreign event injected into the detailed response.
    if any(str(e.get('id')) not in new_ids for e in detail['events']):
        return False
    old_ids = descendants(payload['events'], root)
    for key, field in [('events', 'id'), ('eventMiscs', 'id'), ('liveEventInfos', 'eventId'),
                       ('customFactors', 'e'), ('eventBlocks', 'eventId')]:
        rows = detail.get(key)
        if not isinstance(rows, list):
            return False
        if any(str(row.get(field)) not in new_ids for row in rows if isinstance(row, dict)):
            return False
    for key, field in [('events', 'id'), ('eventMiscs', 'id'), ('liveEventInfos', 'eventId'),
                       ('customFactors', 'e'), ('eventBlocks', 'eventId')]:
        payload[key] = [e for e in payload.get(key, []) if str(e.get(field)) not in old_ids] + copy.deepcopy(detail[key])
    return True


async def enrich_payload(client, host, payload, known_formats=None):
    """Bounded optional requests. A failed card must not make the LIVE list fail."""
    now = time.monotonic()
    source = host+'/sportscast/actrans'
    cached = _METADATA.get(host)
    diagnostics = {'source': 'PARI event card + match centre', 'metadata': 'unavailable',
                   'detail_events': 0, 'detail_errors': 0, 'format_events': 0,
                   'match_centre_errors': 0, 'match_centre_timeouts': 0}
    if not cached or now-cached['saved'] > 60:
        try:
            data = await request_json(client, host, '/sportscast/actrans', {'lang': 'multi'}, 3)
            items = data.get('items')
            if not isinstance(items, list):
                raise ValueError('No items')
            cached = {'saved': time.monotonic(), 'items': metadata_index(items)}
            _METADATA[host] = cached
        except Exception:
            # The playing format is static, unlike the score and prices. Retain
            # its exact ID/team-scoped evidence for at most 24h, with an explicit state.
            if cached and now-cached['saved'] < 86400:
                diagnostics['metadata'] = 'cached_static_format_only'
            else:
                cached = None
    infos = cached['items'] if cached else {}
    if diagnostics['metadata'] != 'cached_static_format_only':
        diagnostics['metadata'] = 'available' if cached else 'unavailable'
    roots = [e for e in payload.get('events', []) if e.get('level') == 1 and e.get('place') == 'live'
             and same_event(e, infos.get(str(e.get('id')), {}))
             and not re.search(r'esport|ebasket|кибер|cyber|h2h|\b2k\d*|ipbl',
                               str(infos[str(e['id'])].get('caption', '')), re.I)]
    # Oldest first avoids starving matches outside the first page of the feed.
    roots.sort(key=lambda e: _DETAILS.get((host, str(e['id'])), {}).get('saved', 0))
    # Event-card availability does not depend on a TV/sportscast listing.
    # Only use explicit native basketball classification for unlisted roots.
    basketball_ids = {str(r.get('eventId')) for r in payload.get('liveEventInfos', [])
                      if str(r.get('scoreFunction') or '').casefold() == 'basketball'}
    card_roots = [e for e in payload.get('events', []) if e.get('level') == 1 and e.get('place') == 'live'
                  and (e in roots or str(e.get('id')) in basketball_ids)]
    card_roots.sort(key=lambda e: _DETAILS.get((host, str(e['id'])), {}).get('saved', 0))
    received = {}
    # Independent pools: slow market cards must never occupy the Match Centre slots.
    centre_sem = asyncio.Semaphore(4)
    card_sem = asyncio.Semaphore(2)
    centres = {}

    async def match_centre(event):
        """Load score/statistics independently; reuse a short-lived exact-event snapshot."""
        identity = str(event['id'])
        cache_key = (host, identity)
        cached_centre = _CENTRES.get(cache_key)
        if cached_centre and now - cached_centre['saved'] < 10:
            centres[identity] = copy.deepcopy(cached_centre['centre'])
            return
        info = infos[identity]
        known = (known_formats or {}).get(str(event.get('sportId')), {})
        known_regular = (known.get('period_count'), known.get('period_length_seconds')) in ((4,600),(4,720),(2,1200))
        if not (explicit_format(event, info, source) or
                (known_regular and not (info.get('extra') or {}).get('quarters') and not info.get('format_conflict'))):
            return
        broadcasts = info.get('broadcasts', [info])
        for broadcast in sorted(broadcasts, key=lambda row: not bool((row.get('extra') or {}).get('quarters')))[:2]:
            if not broadcast.get('code') or not same_event(event, broadcast):
                continue
            params = {'foncode': event['id'], 'code': broadcast['code'], 'needextra': 1}
            try:
                async with centre_sem:
                    response = await request_json(client, host, '/sportscast/events', params, 2)
                live = next((row for row in payload.get('liveEventInfos', [])
                             if str(row.get('eventId')) == str(event['id'])), {})
                centre = pari_matchcentre.parse(event, live, broadcast, response,
                                               host+'/sportscast/events?'+urlencode(params))
            except Exception:
                diagnostics['match_centre_errors'] += 1
                centre = {'statistics': [], 'periods': [], 'diagnostics': {'state': 'request_failed'}}
            centres[identity] = centre
            if centre.get('diagnostics', {}).get('state') != 'request_failed':
                _CENTRES[cache_key] = {'saved': time.monotonic(), 'centre': copy.deepcopy(centre)}
            if centre['diagnostics']['state'] == 'score_reconciled':
                break

    async def card(event):
        identity = (host, str(event['id']))
        stored = _DETAILS.get(identity)
        # Market-card metadata changes less frequently than the live scoreboard.
        # Reuse it briefly; the rotating batch below covers up to 24 live fixtures.
        if not stored or time.monotonic() - stored.get('saved', 0) >= 30:
            async with card_sem:
                try:
                    detail = await request_json(client, host, '/events/event',
                                    {'eventId': event['id'], 'lang': 'ru', 'scopeMarket': '2300'}, 2)
                    stored = {'saved': time.monotonic(), 'data': detail,
                              'received': datetime.now(timezone.utc).isoformat()}
                    _DETAILS[identity] = stored
                except Exception:
                    diagnostics['detail_errors'] += 1
                    stored = {'data': {}, 'received': None}
        if merge_detail(payload, stored['data'], event['id']):
            received[str(event['id'])] = stored['received']
            diagnostics['detail_events'] += 1
        else:
            diagnostics['detail_errors'] += 1

    # Run independent enrichment paths concurrently. Each has its own semaphore
    # and deadline, so a slow market card cannot consume Match Centre capacity.
    centre_batch = asyncio.wait_for(
        asyncio.gather(*(match_centre(e) for e in roots[:24])), timeout=4)
    card_batch = asyncio.wait_for(
        asyncio.gather(*(card(e) for e in card_roots[:24])), timeout=3)
    centre_result, card_result = await asyncio.gather(
        centre_batch, card_batch, return_exceptions=True)
    if isinstance(centre_result, asyncio.TimeoutError):
        diagnostics['match_centre_timeouts'] += 1
    elif isinstance(centre_result, BaseException):
        diagnostics['match_centre_errors'] += 1
    if isinstance(card_result, asyncio.TimeoutError):
        diagnostics['detail_errors'] += 1
    elif isinstance(card_result, BaseException):
        diagnostics['detail_errors'] += 1
    formats = {}
    for event in payload.get('events', []):
        fmt = explicit_format(event, infos.get(str(event.get('id')), {}), source)
        if fmt:
            formats[str(event['id'])] = fmt
    diagnostics['format_events'] = len(formats)
    payload['pari_match_centres'] = centres
    diagnostics['match_centre_events'] = len(centres)
    diagnostics['match_centre_statistics'] = sum(bool(c.get('statistics')) for c in centres.values())
    # Evict snapshots as soon as their fixtures leave LIVE. Both caches are
    # bounded as a second guard against long-running workers accumulating memory.
    live_ids = {str(e.get('id')) for e in payload.get('events', [])
                if e.get('level') == 1 and e.get('place') == 'live'}
    for cache in (_DETAILS, _CENTRES):
        for key in list(cache):
            if key[0] == host and key[1] not in live_ids:
                cache.pop(key, None)
        if len(cache) > 128:
            oldest = sorted(cache, key=lambda key: cache[key].get('saved', 0))
            for key in oldest[:len(cache) - 128]:
                cache.pop(key, None)
    return formats, received, diagnostics


def factor_sides(table):
    return {factor: side for pair in CATALOG['tables'][table] for factor, side in zip(pair, ['over', 'under'])}


def markets_for(event, checked_at, blocks):
    result = []
    groups = [(str(event['id']), 'match', None, event.get('factors', []))]
    for child in event.get('related_factor_groups', []):
        kind = str(child.get('kind'))
        if kind in ['100401', '100402', '100403', '100404'] and event.get('period_count') != 2:
            groups.append((str(child['event_id']), 'quarter', int(kind[-1]), child.get('factors', [])))
        elif kind in ['100301', '100302'] and event.get('period_count') == 2:
            groups.append((str(child['event_id']), 'half', int(kind[-1]), child.get('factors', [])))
    for source_id, target, period, factors in groups:
        sides = factor_sides('18319' if target == 'match' else '2673')
        by_line = {}
        for factor in factors:
            side = sides.get(str(factor.get('f')))
            try:
                line, odds = float(factor['pt']), float(factor['v'])
            except (KeyError, ValueError, TypeError):
                continue
            if not side or not math.isfinite(line) or not math.isfinite(odds) or odds <= 1 or odds > 1000:
                continue
            if line < 0 or line*2 != round(line*2):
                continue
            by_line.setdefault(line, {}).setdefault(side, []).append((odds, str(factor['f'])))
        for line, prices in by_line.items():
            # Missing or conflicting prices are never filled with zero or another line.
            if any(len(set(prices.get(side, []))) != 1 for side in ['over', 'under']):
                continue
            over, under = prices['over'][0], prices['under'][0]
            blocked = any(row.get('state') == 'blocked' for identity in [str(event['id']), source_id]
                          for row in blocks.get(identity, []))
            result.append({'eventId': str(event['id']), 'sourceEventId': source_id, 'target': target,
                           'period': period, 'line': line, 'pricesVerified': True,
                           'overOdds': over[0], 'underOdds': under[0],
                           'overFactorId': over[1], 'underFactorId': under[1],
                           'quotedAtUtc': checked_at, 'quoteTimestampKind': 'response_received_not_provider_update',
                           'suspended': blocked, 'rulesConfirmed': target != 'half' or period == 1,
                           'ruleSource': 'https://pari.ru/rules section 8.1' if target == 'match' else
                               CATALOG['source_url']+'; '+CATALOG['half_titles' if target == 'half' else 'quarter_titles'][str(period)],
                           'includesOvertime': None if target == 'half' and period == 2 else target == 'match',
                           'factorMappingSource': CATALOG['source_url'], 'factorMappingVersion': CATALOG['version']})
    return result
