import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, patch

import server
import server_detector
import server_signals


def fixture():
    return {'id': 'server-fixture', 'team1': 'Home', 'team2': 'Away', 'league': 'Test',
            'score': [70, 65], 'period': 4, 'clock': '05:00', 'clock_source': 'PARI',
            'period_length_seconds': 600, 'period_count': 4, 'format_confirmed': True,
            'timer_semantics_verified': True, 'clock_integrity': {'valid': True},
            'match_elapsed_seconds': 2100, 'period_elapsed_seconds': 300,
            'period_scores': [[20, 18], [22, 20], [18, 17], [10, 10]],
            'external_live': {'period_length_seconds': 600, 'period_count': 4},
            'match_total_candidates': [{'f': '930', 'pt': 190.5, 'v': 1.9}, {'f': '931', 'pt': 190.5, 'v': 1.9}]}


class DetectorTests(unittest.TestCase):
    def test_numeric_period_preview_reaches_ai_even_without_a_betting_line(self):
        event=fixture();event['match_total_candidates']=[]
        result=server_detector.calculate({'events':[event],'checked_at_utc':datetime.now(timezone.utc).isoformat()})
        self.assertEqual(len(result['periodPreviews']),1)
        preview=result['periodPreviews'][0]
        self.assertEqual(preview['event_id'],event['id'])
        self.assertEqual(preview['decision']['target'],'quarter')
        self.assertGreater(preview['prediction']['center'],preview['prediction']['current'])

    def test_pure_calculation_does_not_require_icu_locale_formatting(self):
        from py_mini_racer import mini_racer
        data={'events':[fixture()],'checked_at_utc':datetime.now(timezone.utc).isoformat()}
        with mini_racer() as engine:
            engine.eval(server_detector.source_bundle())
            engine.eval('Number.prototype.toLocaleString=function(){throw Error("ICU unavailable")};')
            result=json.loads(engine.eval('JSON.stringify(serverPriorityCards('+json.dumps(data)+'))'))
        self.assertEqual(result['errors'],[])
        self.assertEqual(result['coverage']['eventsWithMatchForecast'],1)

    def test_embedded_v8_matches_node_for_identical_snapshot(self):
        import shutil
        import subprocess
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is unavailable')
        data = {'events': [fixture()], 'checked_at_utc': datetime.now(timezone.utc).isoformat()}
        script = server_detector.source_bundle() + '\nconsole.log(JSON.stringify(serverPriorityCards(' + json.dumps(data) + ')));'
        node_result = subprocess.run([node, '-'], input=script, encoding='utf-8', capture_output=True, check=True)
        actual = server_detector.calculate(data)
        actual.pop('model_source_sha256')
        self.assertEqual(actual, json.loads(node_result.stdout))

    def test_early_match_projection_uses_lightweight_simulation(self):
        from py_mini_racer import mini_racer
        event = dict(fixture(), period=2, clock='09:00')
        data = {'events': [event], 'checked_at_utc': datetime.now(timezone.utc).isoformat()}
        with mini_racer() as engine:
            engine.eval(server_detector.source_bundle())
            engine.eval('globalThis.__simulationCalls=[]; automaticForecast=(ev,options)=>{globalThis.__simulationCalls.push(options.simulations); return {ready:false,reason:"test"};};')
            actual = json.loads(engine.eval('JSON.stringify(serverPriorityCards('+json.dumps(data)+'))'))
            calls = json.loads(engine.eval('JSON.stringify(globalThis.__simulationCalls)'))
        self.assertEqual(actual['errors'], [])
        self.assertEqual(calls, [1000])
        self.assertTrue(all(r['decision']['target'] != 'match' for r in actual['evaluations']))
        self.assertTrue(any(r['target'] == 'match' for r in actual['diagnostics']['modelBlockers']))

    def test_real_frontend_functions_execute_without_browser(self):
        data = {'events': [fixture()], 'checked_at_utc': datetime.now(timezone.utc).isoformat()}
        result = server_detector.calculate(data)
        self.assertEqual(result['errors'], [])
        cards = result['cards']
        self.assertEqual(cards, [])
        decision = result['evaluations'][0]['decision']
        self.assertEqual(decision['target'], 'match')
        self.assertEqual(decision['direction'], 'ТМ')
        self.assertEqual(decision['line'], 190.5)
        self.assertIn('calibration', decision['reasonCodes'])
        self.assertEqual(len(result['researchCandidates']), 1)
        self.assertFalse(result['researchCandidates'][0]['signal']['priority'])
        self.assertFalse(result['researchCandidates'][0]['signal']['marketReady'])
        # A research card with unverified market context must never reach Telegram.
        result['researchCandidates'][0]['origin'] = {'period_count': 4}
        with patch.dict(os.environ, {'SIGNAL_EXPERIMENTAL_ENABLED': '1'}):
            mirrored = server_signals.experimental_cards(result)
        self.assertEqual(mirrored, [])
        self.assertFalse(result['researchCandidates'][0]['signal']['marketReady'])
        self.assertGreater(result['diagnostics']['evaluatedLines'], 0)

    def test_coverage_counts_every_received_event_and_explains_missing_forecasts(self):
        events = [fixture(), {'id': 'missing-format-and-clock', 'team1': 'A', 'team2': 'B',
                              'period': 1, 'clock': None, 'timer_semantics_verified': False}, fixture()]
        data = {'events': events, 'checked_at_utc': datetime.now(timezone.utc).isoformat()}
        coverage = server_detector.calculate(data)['coverage']
        self.assertEqual(coverage['eventsReceived'], 3)
        self.assertEqual(coverage['eventsProcessed'], 3)
        self.assertEqual(coverage['duplicateEvents'], 1)
        self.assertEqual(coverage['eventsWithMatchForecast'], 2)
        self.assertEqual(coverage['eventsWithoutMatchForecast'], 1)
        self.assertEqual(coverage['unconfirmedFormats'], 1)
        self.assertEqual(coverage['unverifiedClocks'], 1)
        self.assertEqual(coverage['calculationErrors'], 0)
        self.assertGreater(coverage['eventsWithMatchMarkets'], 0)
        self.assertGreater(coverage['matchMarketLines'], 0)
        self.assertEqual(coverage['eventsWithoutPeriodMarkets'], 3)
        self.assertEqual(coverage['eventsWithoutPeriodProbabilityLines'], 3)
        self.assertEqual(coverage['eventsWithoutVerifiedPeriodMarkets'], 3)
        self.assertEqual(coverage['verifiedPeriodMarkets'], 0)

    def test_verified_pari_period_market_supplies_probability_line_when_raw_group_is_sparse(self):
        event = dict(fixture(), period=2, clock='05:00', score=[42, 38],
                     period_scores=[[20, 18], [22, 20]], match_elapsed_seconds=900,
                     period_elapsed_seconds=300,
                     verified_total_markets=[{'target': 'quarter', 'period': 2, 'line': 42.5,
                                              'pricesVerified': True, 'overOdds': 1.9, 'underOdds': 1.9}])
        data = {'events': [event], 'checked_at_utc': datetime.now(timezone.utc).isoformat()}
        result = server_detector.calculate(data)
        coverage = result['coverage']
        self.assertEqual(coverage['eventsWithVerifiedPeriodMarkets'], 1)
        self.assertEqual(coverage['eventsWithPeriodMarkets'], 1)
        self.assertEqual(coverage['eventsWithPeriodProbabilityLines'], 1)
        self.assertGreater(coverage['periodMarketLines'], 0)

    def test_pari_child_kind_100402_maps_a_q2_market_without_a_text_label(self):
        event = dict(fixture(), period=2, clock='05:00', score=[42, 38],
                     period_scores=[[20, 18], [22, 20]], match_elapsed_seconds=900,
                     period_elapsed_seconds=300,
                     related_factor_groups=[{'kind': '100402', 'event_id': 'child-q2',
                         'factors': [{'f': '930', 'pt': '42.5', 'v': '1.9'},
                                     {'f': '931', 'pt': '42.5', 'v': '1.9'}]}])
        data = {'events': [event], 'checked_at_utc': datetime.now(timezone.utc).isoformat()}
        coverage = server_detector.calculate(data)['coverage']
        self.assertEqual(coverage['eventsWithVerifiedPeriodMarkets'], 0)
        self.assertEqual(coverage['eventsWithPeriodMarkets'], 1)
        self.assertEqual(coverage['eventsWithPeriodProbabilityLines'], 1)

    def test_stale_and_unverified_never_emit_and_q3_never_emits_match_total(self):
        for change, age in [({'timer_semantics_verified': False}, 0), ({}, 100)]:
            data = {'events': [dict(fixture(), **change)], 'checked_at_utc': (datetime.now(timezone.utc)-timedelta(seconds=age)).isoformat()}
            self.assertEqual(server_detector.calculate(data)['researchCandidates'], [])
        data = {'events': [dict(fixture(), period=3)], 'checked_at_utc': datetime.now(timezone.utc).isoformat()}
        result = server_detector.calculate(data)
        self.assertFalse(any(x['signal']['target'] == 'match' for x in result['researchCandidates']))
        self.assertTrue(all(x['signal']['target'] == 'quarter' for x in result['researchCandidates']))

    def test_sofascore_period_array_keeps_match_and_quarter_separate(self):
        item = {'name': 'Assists', 'home': '3', 'away': '4'}
        groups = server._sofascore_stat_groups({'statistics': [
            {'period': 'ALL', 'groups': [{'groupName': 'All', 'statisticsItems': [item]}]},
            {'period': '1ST', 'groups': [{'groupName': 'Q1', 'statisticsItems': [item]}]}]})
        self.assertEqual(len(groups), 2)
        self.assertNotIn('period', groups[0])
        self.assertEqual(groups[1]['period'], 1)
        self.assertEqual(groups[0]['statistics'], [item])

    def test_sofascore_legacy_object_is_still_supported(self):
        payload = {'statistics': {'groups': [{'statistics': [{'name': 'Rebounds', 'home': 5, 'away': 6}]}]}}
        self.assertEqual(len(server._sofascore_stat_groups(payload)), 1)


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'SIGNAL_SERVER_ENABLED': '1', 'SIGNAL_BOT_TOKEN': 'test-only', 'SIGNAL_CHAT_ID': '123',
                                         'SIGNAL_LIFECYCLE_PATH': str(Path(self.folder.name)/'receipts.sqlite3')})
        self.env.start()
        self.path = patch.object(server_signals, 'STATE_PATH', Path(self.folder.name)/'state.sqlite3')
        self.path.start()
        self.lock = patch.object(server_signals, 'LOCK', asyncio.Lock())
        self.lock.start()
        server_signals.RETRY_AT.clear()
        server_signals.STATUS['checkpoint_ready'] = True
        self.send = patch.object(server_signals, 'say', new_callable=AsyncMock)
        self.say = self.send.start()
        self.say.return_value = {'message_id': 42}
        server_signals.RESULT_LOCK = asyncio.Lock()
        self.audit = patch.object(server_signals, 'audit_delivery'); self.audit.start()
        self.card = {'event': 'x', 'forecast_id': 'saved-test-forecast', 'teams': 'Home — Away', 'label': '3-я четверть · ТМ 45.5',
                     'origin': {'period_count': 4, 'period_length_seconds': 600}, 'signal': {'target': 'quarter', 'period': 3, 'elapsedSeconds': 300, 'periodLengthSeconds': 600, 'line': 45.5, 'direction': 'ТМ'},
                     'expires': (time.time()+90)*1000, 'context': 'Test'}

    async def asyncTearDown(self):
        self.audit.stop(); self.send.stop(); self.lock.stop(); self.path.stop(); self.env.stop(); self.folder.cleanup()

    async def test_only_first_signal_per_game_is_sent_and_changes_are_edited(self):
        await server_signals.deliver([self.card])
        self.assertEqual(self.say.await_count, 1)
        new = dict(self.card, forecast_id='changed', signal=dict(self.card['signal'], line=191.5))
        with patch.object(server_signals, 'telegram', new_callable=AsyncMock) as edit:
            await server_signals.deliver([new])
            await server_signals.deliver([new])
        self.assertEqual(edit.await_count, 1)
        self.assertEqual(self.say.await_count, 1)
        new = dict(new, event='another-game', forecast_id='another')
        self.say.return_value = {'message_id': 43}
        await server_signals.deliver([new])
        await server_signals.deliver([new])
        self.assertEqual(self.say.await_count, 2)

    async def test_failed_send_retries_and_expired_card_is_skipped(self):
        await server_signals.deliver([])
        self.say.side_effect = RuntimeError('offline')
        await server_signals.deliver([self.card])
        server_signals.RETRY_AT.clear()
        self.say.side_effect = None
        await server_signals.deliver([self.card])
        stale = dict(self.card, signal=dict(self.card['signal'], line=192.5), expires=1)
        await server_signals.deliver([stale])
        self.assertEqual(self.say.await_count, 2)

    async def test_process_exposes_event_coverage_in_public_status(self):
        from datetime import datetime, timezone
        import server_detector
        import forecast_journal
        coverage = {'eventsReceived': 4, 'eventsProcessed': 4, 'eventsWithPeriodForecast': 3}
        result = {'cards': [], 'researchCandidates': [], 'evaluations': [],
                  'model_source_sha256': 'test-source', 'errors': [],
                  'diagnostics': {}, 'coverage': coverage}
        data = {'events': [], 'checked_at_utc': datetime.now(timezone.utc).isoformat()}
        with patch.object(server_detector, 'calculate', return_value=result), \
             patch.object(forecast_journal, 'record', return_value=[]), \
             patch.object(server_signals.lifecycle, 'observe'):
            await server_signals.process(data, {})
        self.assertEqual(server_signals.public_status()['coverage'], coverage)

    async def test_other_chat_cannot_pause(self):
        update = {'update_id': 4, 'message': {'chat': {'id': 999}, 'text': '/pause'}}
        with patch.object(server_signals, 'telegram', new=AsyncMock(return_value=[update])):
            await server_signals.commands_once()
        from contextlib import closing
        with closing(server_signals.connection()) as db:
            self.assertNotEqual(server_signals.get(db, 'paused'), '1')
        self.say.assert_not_awaited()

    async def test_private_owner_can_pause_but_groups_and_other_senders_cannot(self):
        owner={'chat':{'id':123,'type':'private'},'from':{'id':123,'is_bot':False},'text':'/pause'}
        for change in ({'chat':{'id':123,'type':'group'}},{'from':{'id':999}},
                       {'from':{'id':123,'is_bot':True}},{'from':{}}):
            self.assertFalse(server_signals.owner_message({**owner,**change}))
        self.assertTrue(server_signals.owner_message(owner))
        with patch.object(server_signals,'telegram',new=AsyncMock(return_value=[{'update_id':5,'message':owner}])):
            await server_signals.commands_once()
        self.say.assert_awaited_once()

    async def test_transport_refuses_non_owner_before_network(self):
        with patch.object(server_signals.httpx,'AsyncClient')as client:
            with self.assertRaisesRegex(ValueError,'not the owner'):
                await server_signals.telegram('sendMessage',chat_id=999,text='private')
            client.assert_not_called()
