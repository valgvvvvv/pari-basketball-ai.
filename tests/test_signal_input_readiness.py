import copy
import json
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import AsyncMock,Mock,patch
import espn_college
import pari_ssis
import server
from match_identity import match_context_compatible,_competition_key


def fixture():
    return json.loads(Path(__file__).with_name('espn_college_fixture.json').read_text(encoding='utf8'))


class ReadinessTests(unittest.TestCase):
    def test_count_formatting_does_not_create_a_false_provider_conflict(self):
        now=datetime.now(timezone.utc).isoformat()
        event={'id':'same-count','external_statistics':[
            {'name':'field_goals_made','metric_key':'field_goals_made','home':28,'away':20,'source':'PARI','observed_at_utc':now},
            {'name':'field_goals_made','metric_key':'field_goals_made','home':28.0,'away':'20.0','source':'ESPN','observed_at_utc':now,'match_status':'exact_event_id_match'}]}
        server._finalize_live_statistics([event])
        self.assertFalse(event['statistics_quality']['conflicts'])
        event['external_statistics'][1]['home']=29
        server._finalize_live_statistics([event])
        self.assertTrue(event['statistics_quality']['conflicts'])

    def test_recorded_women_boxscore_preserves_team_orientation_and_attempts(self):
        d=fixture();now=datetime.now(timezone.utc).isoformat()
        rows,diag=espn_college.parse_summary(d['summary'],d['event'],d['board'],now)
        self.assertEqual(diag['state'],'score_reconciled')
        event=d['event'];event['external_statistics']=rows
        server._finalize_live_statistics([event]);q=event['statistics_quality']
        for key in ('field_goals_attempted','free_throws_attempted','offensive_rebounds','turnovers'):
            self.assertIn(key,q['calculation_metrics'])
        self.assertNotIn('team_fouls',q['calculation_metrics'],'whole-game fouls cannot invent current-period team fouls')
        fga=next(r for r in event['external_statistics'] if r['metric_key']=='field_goals_attempted')
        self.assertEqual((fga['home'],fga['away']),(28,29))
        self.assertEqual(fga['observed_at_utc'],now)

    def test_wrong_date_score_team_and_summary_id_are_rejected(self):
        d=fixture();now=datetime.now(timezone.utc).isoformat()
        for field in ('date','score','team','summary'):
            v=copy.deepcopy(d)
            if field=='date':v['event']['start_time']-=86400
            if field=='score':v['event']['score'][0]+=1
            if field=='team':v['event']['team_history']['teams'][0]['participant_id']='wrong'
            if field=='summary':v['summary']['header']['competitions'][0]['id']='wrong'
            self.assertFalse(espn_college.parse_summary(v['summary'],v['event'],v['board'],now)[0],field)

    def test_mascot_alone_is_not_a_team_identity(self):
        self.assertNotIn('cougars',espn_college.aliases({'name':'Cougars','location':'Washington State'}))

    def test_multilingual_team_aliases_and_strong_fixture_context_match(self):
        self.assertEqual(server.team_name_score('Франция', 'France'), 1.0)
        self.assertEqual(server.team_name_score('Швеция', 'Sweden'), 1.0)
        self.assertEqual(server.team_name_score('Санту Андре U23 (ж)', 'AD Santo Andre U23 Women'), 1.0)
        self.assertEqual(server.team_name_score('Лэдиес U23 (ж)', 'Ladies U23 (W)'), 1.0)
        self.assertLess(server.team_name_score('Сан-Жозе U20', 'AD Santo Andre U23 Women'), 0.75)
        from match_identity import match_context_rejection_reason
        pari={'team1':'Санту Андре U23 (ж)','team2':'Лэдиес U23 (ж)',
              'league':'Бразилия. Женщины. До 23 лет. Interclubs Championship',
              'start_time':1795730400,'period_count':4,'period_length_seconds':600}
        ext={'home':'AD Santo Andre U23 Women','away':'Ladies U23 (W)',
             'league':'Brazil Championship U23(w)','start_time':1795730400,
             'period_count':4,'period_length_seconds':600}
        self.assertIsNone(match_context_rejection_reason(
            pari,ext,server.normalize_competition_text,server.repair_team_encoding,0.81))
        ext['league']='EuroLeague Women'
        self.assertEqual(match_context_rejection_reason(
            pari,ext,server.normalize_competition_text,server.repair_team_encoding,0.81),'competition_mismatch')
        pari2={'team1':'Франция','team2':'Швеция',
               'league':'ЧМ 2027. Европа. Отборочный турнир','start_time':1795730400}
        ext2={'home':'France','away':'Sweden',
              'league':'FIBA Basketball World Cup European Qualifiers','start_time':1795730400}
        self.assertIsNone(match_context_rejection_reason(
            pari2,ext2,server.normalize_competition_text,server.repair_team_encoding,1.0))
        no_time = {**ext, 'start_time': None, 'score': [58, 27]}
        self.assertIsNone(match_context_rejection_reason(pari,no_time,team_confidence=1.0))
        self.assertEqual(match_context_rejection_reason(pari,no_time,team_confidence=0.81),'competition_mismatch')

    def test_live_enrichment_has_shared_team_encoding_repair_helper(self):
        mojibake = 'Тест'.encode('utf-8').decode('latin1')
        self.assertEqual(server.repair_team_encoding(mojibake), 'Тест')
        self.assertIs(server._enrich_with_sofascore_live.__globals__['repair_team_encoding'],
                      server.repair_team_encoding)

    def test_match_context_rejection_reason_identifies_exact_mismatch(self):
        pari={'team1':'A','team2':'B','league':'NCAA Women','start_time':1795730400,
              'period_count':4,'period_length_seconds':600}
        ext={'home':'A','away':'B','league':'NCAA Men','start_time':1795730400,
             'period_count':4,'period_length_seconds':600}
        from match_identity import match_context_rejection_reason
        self.assertEqual(match_context_rejection_reason(pari,ext),'gender_not_confirmed_or_mismatch')
        ext['league']='NCAA Women';ext['period_length_seconds']=720
        self.assertEqual(match_context_rejection_reason(pari,ext),'period_length_mismatch')
        ext['period_length_seconds']=600;ext['start_time']=pari['start_time']+2*86400
        self.assertEqual(match_context_rejection_reason(pari,ext),'start_time_outside_36h')

    def test_pari_ssis_identity_rejection_reasons_are_explicit(self):
        event={'id':'42','start_time':1795730400,'raw':{'team1Id':'10','team2Id':'20'}}
        payload={'eventId':'42','sport':'3','startTime':'1795730400',
                 'participants':[{'id':'10'},{'id':'20'}]}
        self.assertEqual(pari_ssis.participant_identity_reason(payload,event),'identity_confirmed')
        self.assertEqual(pari_ssis.participant_identity_reason({},event),'empty_or_non_ok_api_response')
        self.assertEqual(pari_ssis.participant_identity_reason({'sport':'3'},event),'response_event_id_missing')
        self.assertEqual(pari_ssis.participant_identity_reason({**payload,'startTime':'1795730401'},event),'start_time_mismatch')
        self.assertEqual(pari_ssis.participant_identity_reason({**payload,'participants':[{'id':'10'},{'id':'99'}]},event),'participant_ids_mismatch')

    def test_gender_requires_both_sources_and_ncaa_homoglyphs_are_canonical(self):
        pari={'team1':'A (ж)','team2':'B (ж)','league':'США. Женщины. NCAA','start_time':1795730400,'period_count':4,'period_length_seconds':600}
        other={'home':'A','away':'B','league':'NCAA women','start_time':1795730400,'period_count':4,'period_length_seconds':600}
        self.assertTrue(match_context_compatible(pari,other))
        self.assertFalse(match_context_compatible(pari,{**other,'league':'NCAA men'}))
        self.assertEqual(_competition_key('NСАА'),'ncaa')
        self.assertEqual(server.PARI_COMPETITION_FORMATS['15100']['period_length_seconds'],600)


class PARISSISHostFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_retries_known_hosts_and_accepts_only_ok_payload(self):
        class Response:
            def __init__(self, payload, status=200):
                self.payload, self.status_code = payload, status
            def raise_for_status(self):
                if self.status_code >= 400:
                    raise pari_ssis.httpx.HTTPStatusError('bad status', request=Mock(), response=Mock(status_code=self.status_code))
            def json(self):
                return self.payload

        class FakeClient:
            def __init__(self):
                self.urls = []
            async def get(self, url, **kwargs):
                self.urls.append(url)
                if 'line-vk01' in url:
                    raise pari_ssis.httpx.ConnectTimeout('connect timeout')
                if 'line-vk02' in url:
                    return Response({'result':'ERROR','message':'not available'})
                return Response({'result':'OK','response':{'eventId':'42'}})

        client = FakeClient()
        attempts = []
        with patch.object(pari_ssis, 'BASES', (
            'https://line-vk01-w.pb06e2-resources.ru/ssis/api/v1/',
            'https://line-vk02-w.pb06e2-resources.ru/ssis/api/v1/',
            'https://line-lb51-w.pb06e2-resources.com/ssis/api/v1/',
        )):
            payload = await pari_ssis.request_with_fallback(client, 'eventReview', {'eventId':'42'}, attempts)
        self.assertEqual(payload['result'], 'OK')
        self.assertEqual([x['state'] for x in attempts], ['http_error','api_error','ok'])
        self.assertEqual(len(client.urls), 3)


class ExternalLiveProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_sportscore_live_candidate_uses_shared_encoding_repair_helper(self):
        start = datetime.now(timezone.utc).timestamp()
        event = {
            'id': 'pari-live-1', 'team1': 'North City', 'team2': 'South City',
            'league': 'Regional Cup', 'start_time': start,
            'score': None, 'period': None, 'clock': None,
            'period_count': 4, 'period_length_seconds': 600,
            'external_statistics': [],
        }
        match = {
            'home': {'name': 'North City'}, 'away': {'name': 'South City'},
            'home_score': 48, 'away_score': 43, 'status': 'live Q2',
            'period': 2, 'clock': '05:20', 'league': 'Regional Cup',
            'start_time': start, 'period_count': 4,
        }

        class Response:
            def __init__(self, status, payload):
                self.status_code = status
                self.payload = payload
            def json(self):
                return self.payload
            def raise_for_status(self):
                if self.status_code >= 400:
                    raise server.httpx.HTTPStatusError(
                        'provider response', request=Mock(), response=Mock(status_code=self.status_code))

        class FakeClient:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def get(self, url, **kwargs):
                if 'sofascore.com' in url:
                    return Response(403, {})
                if 'sportscore.com' in url:
                    return Response(200, {'matches': [match]})
                return Response(200, {'events': []})

        with patch.object(server.httpx, 'AsyncClient', side_effect=lambda *a, **k: FakeClient()):
            result = await server._enrich_with_sofascore_live([event])

        self.assertEqual(result['sportscore_matched'], 1)
        self.assertEqual(event['external_live']['source'], 'SportScore')
        self.assertEqual(event['external_live']['score'], [48, 43])
        self.assertEqual(event['external_live']['period'], 2)
        self.assertEqual(event['external_live']['clock'], '05:20')
        self.assertNotIn('NameError', (result.get('sportscore_diagnostics') or {}).get('sportscore_errors', []))


class FastPublicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_fast_refresh_does_not_wait_for_the_slow_provider_task(self):
        d=fixture();e=d['event'];now=datetime.now(timezone.utc).isoformat()
        async def fresh(events):
            events[0]['external_statistics'],events[0]['espn_college_diagnostics']=espn_college.parse_summary(d['summary'],e,d['board'],now)
            return {'matched':1}
        with patch.object(espn_college,'enrich',side_effect=fresh),patch.object(espn_college,'FAST_TASK',None),patch.dict(espn_college.FAST_CACHE,{},clear=True):
            espn_college.apply_and_queue([e]);task=espn_college.FAST_TASK
            self.assertIsNotNone(task);await task
            busy=Mock();busy.done.return_value=False
            with patch.object(espn_college,'FAST_TASK',busy):
                espn_college.apply_and_queue([e])
                self.assertTrue(e['external_statistics'])
                self.assertEqual(e['external_statistics'][0]['observed_at_utc'],now)
                e['score'][0]+=1
                espn_college.apply_and_queue([e])
                self.assertEqual(e['espn_college_diagnostics']['state'],'score_not_current')
                server._finalize_live_statistics([e])
                self.assertFalse(e['external_statistics'],'new score cannot reuse old counters')

    async def test_independent_data_is_published_before_slow_provider_finishes(self):
        d=fixture();event=d['event']
        async def native(events):return {'matched':0}
        async def college(events):
            rows,diag=espn_college.parse_summary(d['summary'],event,d['board'],datetime.now(timezone.utc).isoformat())
            events[0]['external_statistics']=rows;events[0]['espn_college_diagnostics']=diag
            return {'matched':1}
        async def slow(events):
            cached=server._LIVE_ENRICHMENT_CACHE[event['id']]
            self.assertTrue(cached['external_statistics'])
            self.assertEqual(cached['diagnostics']['status'],'native_ready_external_pending')
            return {'status':'completed'}
        with patch.object(pari_ssis,'enrich',side_effect=native),patch.object(espn_college,'enrich',side_effect=college), \
             patch.object(server,'_enrich_with_sofascore_live',side_effect=slow),patch.dict(server._LIVE_ENRICHMENT_CACHE,{},clear=True):
            await server._refresh_live_enrichment_background([event])

