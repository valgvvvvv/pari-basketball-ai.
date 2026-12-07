import asyncio
import copy
import json
from pathlib import Path
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pari_ssis
import httpx
import pari_data
import server


def fixture():
    return json.loads(Path(__file__).with_name('pari_ssis_fixture.json').read_text(encoding='utf8'))


class StatisticsTests(unittest.TestCase):
    def setUp(self):
        self.d = fixture()
        self.now = datetime.now(timezone.utc).isoformat()

    def parse(self):
        return pari_ssis.parse_statistics(self.d['statistics'],self.d['event'],self.now)

    def test_recorded_current_score_and_quarters_not_invented_attempts(self):
        r = self.parse()
        self.assertEqual(r['state'],'score_reconciled')
        self.assertEqual([x['metric_key'] for x in r['statistics']],['points'])
        self.assertEqual(len(r['periods']),3)
        self.assertEqual(r['periods'][0]['observed_at_utc'],self.now)
        self.assertTrue(all(x['target']=='period' and x['target_period']==x['period'] for x in r['periods']))

    def test_identity_and_stale_score_are_rejected(self):
        self.d['event']['raw']['team1Id'] = 123
        self.assertEqual(self.parse()['state'],'identity_not_confirmed')
        self.d = fixture(); self.d['event']['score'][0] += 2
        r = self.parse()
        self.assertFalse(r['statistics']); self.assertTrue(r['received'])

    def test_exact_kind_mapping_preserves_zero_and_period_orientation(self):
        ps = self.d['statistics']['response']['participants']
        for p in ps:
            p['stats'] += [{'kind':'63','stage':'24','value':'0'},
                           {'kind':'82','value':'21'}, {'kind':'987654','value':'7'}]
        self.d['statistics']['response']['participants'].reverse()
        r = self.parse()
        self.assertEqual(next(x for x in r['periods'] if x['metric_key']=='free_throws_attempted')['home'],'0')
        self.assertEqual(next(x for x in r['statistics'] if x['metric_key']=='two_pointers_attempted')['away'],'21')
        self.assertTrue(r['unmapped'])

    def test_halves_are_not_quarters_or_overtime_aggregate(self):
        self.assertEqual(pari_ssis.stage_period('46',2),1)
        self.assertIsNone(pari_ssis.stage_period('22',2))
        self.assertIsNone(pari_ssis.stage_period('46',4))
        self.assertIsNone(pari_ssis.stage_period('26',4))

    def test_cache_signature_separates_same_teams_at_another_start(self):
        e = self.d['event']
        self.assertNotEqual(server._live_event_signature(e),
            server._live_event_signature({**e,'start_time':e['start_time']+86400}))

    def test_history_keeps_extra_statistics_and_excludes_future(self):
        r = pari_ssis.parse_review(self.d['review'],self.d['event'],self.now)
        t = r['teams'][0]
        self.assertEqual(len(t['games']),2)
        self.assertTrue(t['games'][0]['participant_statistics'])
        self.assertEqual(t['summary']['sample_size'],2)
        self.assertTrue(all(g['start_time']<self.d['event']['start_time'] for g in t['games']))

    def test_competition_and_season_provenance_are_preserved(self):
        r=pari_ssis.parse_review(self.d['review'],self.d['event'],self.now)
        keys=pari_ssis.competition_keys(self.d['review']['response']['eventGroup'])
        self.assertEqual(r['competition_id'],keys['competition_id'])
        self.assertEqual(r['season_id'],keys['season_id'])

    def test_statistics_without_event_id_requires_verified_review_iid_link(self):
        response=self.d['statistics']['response']
        del response['eventId']
        self.assertEqual(self.parse()['state'],'identity_not_confirmed')
        self.d['event']['team_history']={'source':'PARI-SSIS','source_event_id':self.d['event']['id'],'event_iid':response['eventIid']}
        result=self.parse()
        self.assertEqual(result['state'],'score_reconciled')
        self.assertEqual(result['identity_basis'],'event_iid_from_verified_review_and_participants')
        self.d['event']['team_history']['event_iid']='other'
        self.assertEqual(self.parse()['state'],'identity_not_confirmed')

    def test_explicit_wrong_event_id_is_never_overridden_by_iid(self):
        response=self.d['statistics']['response']
        self.d['event']['team_history']={'source':'PARI-SSIS','source_event_id':self.d['event']['id'],'event_iid':response['eventIid']}
        response['eventId']='wrong'
        self.assertEqual(self.parse()['state'],'identity_not_confirmed')
        self.d['review']['response']['participants'][0]['lastEvents'][0]['startTime'] = self.d['event']['start_time']+1
        r = pari_ssis.parse_review(self.d['review'],self.d['event'],self.now)
        self.assertEqual(len(r['teams'][0]['games']),1)

    def test_cached_statistics_cannot_follow_a_new_score(self):
        event = copy.deepcopy(self.d['event'])
        event['external_statistics'] = self.parse()['statistics']
        event['period_statistics'] = self.parse()['periods']
        event['score'][0] += 1
        server._finalize_live_statistics([event])
        self.assertFalse(event['external_statistics'])
        self.assertFalse(event['period_statistics'])


class CacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_ssis_fallback_records_each_failed_host(self):
        class OfflineClient:
            async def get(self, *args, **kwargs):
                raise httpx.ConnectError("network unavailable")
        attempts = []
        with self.assertRaises(httpx.ConnectError):
            await pari_ssis.request_with_fallback(OfflineClient(), "eventReview", {"eventId": "x"}, attempts)
        self.assertEqual(len(attempts), len(pari_ssis.BASES))
        self.assertTrue(all(row["state"] == "http_error" for row in attempts))
        self.assertTrue(all(row["route"] == "eventReview" for row in attempts))
        self.assertEqual({row["host"] for row in attempts},
                         {base.split("/")[2] for base in pari_ssis.BASES})

    async def test_ssis_api_errors_include_route_and_response_shape(self):
        class ErrorResponse:
            def raise_for_status(self):
                return None
            def json(self):
                return {"result": "ERROR", "message": "no review", "response": {"errorCode": "404", "errorText": "no review", "errorValue": "event_missing"}}
        class ErrorClient:
            async def get(self, *args, **kwargs):
                return ErrorResponse()
        attempts = []
        with self.assertRaisesRegex(RuntimeError, "PARI_SSIS_API_ERROR"):
            await pari_ssis.request_with_fallback(ErrorClient(), "eventReview", {"eventId": "x"}, attempts)
        self.assertEqual(len(attempts), len(pari_ssis.BASES))
        self.assertTrue(all(row["route"] == "eventReview" for row in attempts))
        self.assertTrue(all(row["api_result"] == "ERROR" for row in attempts))
        self.assertTrue(all(row["response_keys"] == ["errorCode", "errorText", "errorValue"] for row in attempts))
        self.assertTrue(all(row["api_error_code"] == "404" for row in attempts))
        self.assertTrue(all(row["api_error_text"] == "no review" for row in attempts))
        self.assertTrue(all(row["api_error_value"] == "event_missing" for row in attempts))

    async def test_ssis_object_not_found_does_not_retry_other_hosts(self):
        class MissingResponse:
            def raise_for_status(self):
                return None
            def json(self):
                return {"result": "ERROR", "response": {
                    "errorCode": "1", "errorText": "ObjectNotFound",
                    "errorValue": "Object not found."}}
        class MissingClient:
            async def get(self, *args, **kwargs):
                return MissingResponse()
        attempts = []
        with self.assertRaisesRegex(RuntimeError, "PARI_SSIS_OBJECT_NOT_FOUND"):
            await pari_ssis.request_with_fallback(MissingClient(), "eventReview",
                                                  {"eventId": "missing"}, attempts)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["state"], "api_error")
        self.assertEqual(attempts[0]["api_error_text"], "ObjectNotFound")

    async def test_enrich_classifies_object_not_found_without_failing_batch(self):
        event = {"id": "object-not-found-test", "start_time": "2026-12-01T00:00:00Z",
                 "team1": "A", "team2": "B", "raw": {"team1Id": "1", "team2Id": "2"}}
        with patch.object(pari_ssis, "request_with_fallback",
                          new=AsyncMock(side_effect=RuntimeError("PARI_SSIS_OBJECT_NOT_FOUND"))):
            result = await pari_ssis.enrich([event])
        self.assertEqual(event["pari_ssis_diagnostics"]["state"], "not_found")
        self.assertEqual(result["states"]["not_found"], 1)
        self.assertEqual(result["errors"], [])

    async def test_match_centre_is_loaded_even_when_market_card_fails(self):
        d = json.loads(Path(__file__).with_name('pari_women_matchcentre_fixture.json').read_text(encoding='utf8'))
        payload = {'events':[d['event']], 'liveEventInfos':[d['live']]}
        calls = []
        async def request(client,host,path,params,timeout):
            calls.append(path)
            if path.endswith('/actrans'):
                return {'items':[d['metadata']]}
            if path.endswith('/event'):
                raise RuntimeError('market card unavailable')
            return d['response']
        with patch.object(pari_data,'request_json',side_effect=request), \
             patch.dict(pari_data._METADATA,{},clear=True), \
             patch.dict(pari_data._CENTRES,{},clear=True), \
             patch.dict(pari_data._DETAILS,{},clear=True):
            await pari_data.enrich_payload(None,'https://line-vk01-w.pb06e2-resources.ru',payload)
        self.assertIn('/sportscast/events',calls)
        centre = payload['pari_match_centres'][str(d['event']['id'])]
        self.assertEqual(centre['diagnostics']['state'],'score_reconciled')

    async def test_slow_market_card_cannot_block_match_centre_statistics(self):
        d = json.loads(Path(__file__).with_name('pari_women_matchcentre_fixture.json').read_text(encoding='utf8'))
        payload = {'events':[d['event']], 'liveEventInfos':[d['live']]}
        centre_loaded = asyncio.Event()

        async def request(client,host,path,params,timeout):
            if path.endswith('/actrans'):
                return {'items':[d['metadata']]}
            if path.endswith('/sportscast/events'):
                centre_loaded.set()
                return d['response']
            if path.endswith('/events/event'):
                await asyncio.sleep(10)
            raise RuntimeError('market card unavailable')

        with patch.object(pari_data,'request_json',side_effect=request), \
             patch.dict(pari_data._METADATA,{},clear=True), \
             patch.dict(pari_data._CENTRES,{},clear=True), \
             patch.dict(pari_data._DETAILS,{},clear=True):
            await pari_data.enrich_payload(None,'https://line-vk01-w.pb06e2-resources.ru',payload)
        self.assertTrue(centre_loaded.is_set())
        centre = payload['pari_match_centres'][str(d['event']['id'])]
        self.assertEqual(centre['diagnostics']['state'],'score_reconciled')
        self.assertTrue(centre['statistics'])

    async def test_background_keeps_periods_and_history_without_refreshing_timestamp(self):
        d = fixture(); event = d['event']; now = datetime.now(timezone.utc).isoformat()
        r = pari_ssis.parse_statistics(d['statistics'],event,now)
        event.update(external_statistics=r['statistics'],period_statistics=r['periods'],
            team_history=pari_ssis.parse_review(d['review'],event,now))
        with patch.object(pari_ssis,'enrich',AsyncMock(return_value={'matched':1})), \
             patch.object(server,'_enrich_with_sofascore_live',AsyncMock(return_value={'status':'ok'})), \
             patch.dict(server._LIVE_ENRICHMENT_CACHE,{},clear=True):
            await server._refresh_live_enrichment_background([event])
            cached = server._LIVE_ENRICHMENT_CACHE[event['id']]
            self.assertEqual(cached['period_statistics'][0]['observed_at_utc'],now)
            self.assertEqual(len(cached['team_history']['teams']),2)


if __name__ == '__main__':
    unittest.main()
