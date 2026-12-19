import asyncio
import importlib.util
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
import server_signals as signals


class FastDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_network_failure_does_not_acknowledge_old_result_edits(self):
        row={'id':'r','message_id':42,'sent_at':time.time()-50,'payload':{
            'event':'event','teams':'A — B','signal':self.card['signal'],'original_text':'entry'},
            'result':{'state':'won','score':[20,18],'total':38,'evidence':{'source':'PARI'}}}
        row['edited_hash']=signals.lifecycle.edit_hash(signals.lifecycle.group_text([row]))
        with patch.object(signals,'_TELEGRAM_TEXT_VERIFIED',set())as verified,\
             patch.object(signals.lifecycle,'rows',return_value=[row]),\
             patch.object(signals.lifecycle,'rows_for_message',return_value=[row]),\
             patch.object(signals.lifecycle,'mark_edited'),\
             patch('forecast_journal.reconcile_lifecycle',return_value={}),\
             patch.object(signals,'telegram',AsyncMock(side_effect=signals.TelegramTransportError('read_timeout')))as transport:
            await signals.results_once(check_finals=False)
            self.assertEqual(len(verified),0)
            transport.side_effect=None
            await signals.results_once(check_finals=False)
            self.assertEqual(transport.await_count,2)
            self.assertEqual(len(verified),1)

    async def test_ai_editor_does_not_wait_for_background_final_protocol_requests(self):
        now=time.time();card={**self.card,'ai_at_send':{'status':'pending'}}
        signals.lifecycle.register(card,42,signals.message_for(card),now-1)
        answer={'status':'shadow','event_id':card['event'],'period':2,'line':40.5,'expected_total':39,'outlook':'under',
                'source_time':now-2,'generated_at':now,'remaining_seconds':300}
        signals.publish_ai_followup(card['event'],answer)
        entered,release=asyncio.Event(),asyncio.Event()
        async def slow():entered.set();await release.wait();return {}
        with patch('signal_results.check_finals',AsyncMock(side_effect=slow)),\
             patch.object(signals,'telegram',AsyncMock()) as transport:
            task=asyncio.create_task(signals.final_check_once())
            try:
                await asyncio.wait_for(entered.wait(),1)
                await asyncio.wait_for(signals.results_once(check_finals=False),1)
                transport.assert_awaited_once()
                self.assertIn('ИИ — получен позже',transport.call_args.kwargs['text'])
                self.assertFalse(task.done())
            finally:release.set();await task

    async def test_stale_cached_answer_does_not_cancel_pending_fresh_review(self):
        review={'status':'shadow','outlook':'under','stale':True,'period':2,'line':40.5,'expected_total':39}
        with patch.object(signals.local_ai,'for_signal',return_value=review),\
             patch.object(signals.local_ai,'clear_signal_priority') as clear:
            await signals.deliver([self.card])
            signals.say.assert_awaited_once()
            clear.assert_not_called()

    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.patches = [
            patch.dict(os.environ, {'SIGNAL_SERVER_ENABLED':'1','SIGNAL_BOT_TOKEN':'test-only',
                'SIGNAL_CHAT_ID':'123','SIGNAL_LIFECYCLE_PATH':str(Path(self.folder.name)/'receipts.sqlite3')}),
            patch.object(signals,'STATE_PATH',Path(self.folder.name)/'state.sqlite3'),
            patch.object(signals,'LOCK',asyncio.Lock()),patch.object(signals,'RESULT_LOCK',asyncio.Lock()),
            patch.object(signals,'FINAL_CHECK_LOCK',asyncio.Lock()),patch.object(signals,'PENDING',{}),
            patch.object(signals,'RETRY_AT',{}),patch.object(signals,'audit_delivery'),
            patch.object(signals,'say',AsyncMock(return_value={'message_id':42}))]
        for p in self.patches:p.start()
        signals.STATUS['checkpoint_ready']=True
        self.card={'event':'new','forecast_id':'saved','teams':'Home — Away','label':'Quarter',
            'origin':{'period_count':4,'period_length_seconds':600},'signal':{'target':'quarter','period':2,'elapsedSeconds':300,'periodLengthSeconds':600,'line':40.5,'direction':'ТМ'},
            'expires':(time.time()+90)*1000,'context':'Test'}

    async def asyncTearDown(self):
        for p in reversed(self.patches):p.stop()
        self.folder.cleanup()

    async def test_slow_final_lookup_does_not_block_new_signal(self):
        entered,release=asyncio.Event(),asyncio.Event()
        async def slow():
            entered.set()
            await release.wait()
        with patch('signal_results.check_finals',AsyncMock(side_effect=slow)):
            task=asyncio.create_task(signals.results_once())
            try:
                await asyncio.wait_for(entered.wait(),1)
                await asyncio.wait_for(signals.deliver([self.card]),1)
                signals.say.assert_awaited_once()
                self.assertFalse(task.done())
            finally:
                release.set()
                await task

    async def test_same_key_refresh_during_receipt_read_sends_latest_card(self):
        signals.PENDING[signals.key_for(self.card)]=self.card
        original=asyncio.to_thread
        async def read(func,*args,**kwargs):
            result=await original(func,*args,**kwargs)
            if func is signals.lifecycle.rows:
                signals.PENDING[signals.key_for(self.card)]={**self.card,'forecast_id':'newer'}
            return result
        with patch.object(signals,'message_for',side_effect=lambda card:card['forecast_id']), patch.object(signals.asyncio,'to_thread',side_effect=read):
            await signals.deliver([self.card],current_only=True)
        signals.say.assert_awaited_once_with('newer')
        self.assertEqual(signals.STATUS['delivery_decisions'][0]['state'],'sent')

    async def test_removed_card_is_not_sent_after_waiting_for_receipts(self):
        signals.PENDING[signals.key_for(self.card)]=self.card
        original=asyncio.to_thread
        async def read(func,*args,**kwargs):
            result=await original(func,*args,**kwargs)
            if func is signals.lifecycle.rows:
                signals.PENDING.pop(signals.key_for(self.card),None)
            return result
        with patch.object(signals.asyncio,'to_thread',side_effect=read):
            await signals.deliver([self.card],current_only=True)
        signals.say.assert_not_awaited()
        self.assertEqual(signals.STATUS['delivery_decisions'][0]['state'],'replaced')

    async def test_card_that_expires_during_receipt_read_is_not_sent(self):
        self.card['expires']=1000500
        clock={'now':1000}
        original=asyncio.to_thread
        async def read(func,*args,**kwargs):
            result=await original(func,*args,**kwargs)
            if func is signals.lifecycle.rows:clock['now']=1001
            return result
        with patch.object(signals.time,'time',side_effect=lambda:clock['now']),patch.object(signals.asyncio,'to_thread',side_effect=read):
            await signals.deliver([self.card])
        signals.say.assert_not_awaited()
        self.assertEqual(signals.STATUS['delivery_decisions'][0]['state'],'expired')

    async def test_signal_state_database_recreates_schema_after_ephemeral_file_removal(self):
        db=signals.connection()
        db.close()
        Path(signals.STATE_PATH).unlink()
        db=signals.connection()
        try:
            names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({'sent','meta'}.issubset(names))
        finally:
            db.close()

    async def test_rate_limit_uses_telegram_retry_after(self):
        with patch.object(signals,'say',AsyncMock(side_effect=signals.TelegramRetryAfter(12))):
            await signals.deliver([self.card])
        delay=signals.RETRY_AT[signals.key_for(self.card)]-time.time()
        self.assertGreater(delay,11)
        self.assertLessEqual(delay,12)

    async def test_new_quarter_sends_new_push_but_same_quarter_quote_edits(self):
        signals.say.side_effect=[{'message_id':42},{'message_id':43}]
        with patch.object(signals,'telegram',AsyncMock()) as edit,\
             patch.object(signals.local_ai,'for_signal',wraps=signals.local_ai.for_signal) as ai_review:
            await signals.deliver([self.card])
            quote={**self.card,'forecast_id':'quote','signal':{**self.card['signal'],'line':41.5}}
            await signals.deliver([quote])
            next_quarter={**self.card,'forecast_id':'next-quarter','signal':{**self.card['signal'],'period':3}}
            await signals.deliver([next_quarter])
            self.assertEqual([call.kwargs['prioritize'] for call in ai_review.call_args_list],[True,False,True])
        self.assertEqual(signals.say.await_count,2)
        edit.assert_awaited_once()
        receipts=signals.lifecycle.rows()
        self.assertEqual({r['message_id'] for r in receipts},{42,43})
        self.assertFalse(next(r for r in receipts if r['id']=='next-quarter')['payload']['update'])
        await signals.deliver([next_quarter])
        self.assertEqual(signals.say.await_count,2)

    async def test_new_push_precedes_quote_in_same_batch(self):
        signals.say.side_effect = [{'message_id':42}, {'message_id':43}]
        await signals.deliver([self.card])
        quote = {**self.card, 'forecast_id':'quote', 'signal':{**self.card['signal'], 'line':41.5}}
        new = {**self.card, 'event':'other', 'forecast_id':'second'}
        async def edit(*args, **kwargs):
            self.assertEqual(signals.say.await_count, 2)
        with patch.object(signals, 'telegram', AsyncMock(side_effect=edit)) as changed:
            await signals.deliver([quote, new])
            changed.assert_awaited_once()
            self.assertFalse(signals.STATUS['delivery_failures'])

    def test_queue_age_survives_refresh_until_withdrawal(self):
        with patch.object(signals, 'PENDING', {}), patch.object(signals.time, 'time', return_value=10) as clock:
            signals.refresh_pending([self.card])
            clock.return_value = 15
            signals.refresh_pending([{**self.card, 'forecast_id':'fresh'}])
            key = signals.key_for(self.card)
            self.assertEqual(signals.PENDING[key]['queued_at'], 10)
            self.assertEqual(signals.PENDING[key]['forecast_id'], 'fresh')
            signals.refresh_pending([])
            signals.refresh_pending([self.card])
            self.assertEqual(signals.PENDING[key]['queued_at'], 15)

    async def test_receipt_keeps_entry_snapshot_and_review(self):
        self.card['entry_state']={'score':[40,39],'clock':'05:00','learning':{'model_version':'frozen-v1'}}
        self.card['delivery_review']={'available':True,'allow':True,'policy':'test-only'}
        await signals.deliver([self.card])
        saved=signals.lifecycle.rows()[0]['payload']
        self.assertEqual(saved['entry_state'],self.card['entry_state'])
        self.assertEqual(saved['delivery_review'],self.card['delivery_review'])


class TransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for key,value in [('_TELEGRAM_NETWORK_RETRY_UNTIL',0),('_TELEGRAM_NETWORK_FAILURES',0),('_TELEGRAM_PROBING',False)]:
            p=patch.object(signals,key,value);p.start();self.addCleanup(p.stop)

    async def test_recovery_probes_once_then_wakes_current_delivery(self):
        client=Mock(is_closed=False)
        client.post=AsyncMock(side_effect=[httpx.ReadTimeout('private-url'),
            httpx.Response(200,json={'ok':True,'result':{'id':1}}),
            httpx.Response(200,json={'ok':True,'result':{'message_id':4}})])
        clock={'now':1000}
        with patch.dict(os.environ,{'SIGNAL_BOT_TOKEN':'never-print-this'}),\
             patch.object(signals,'_TELEGRAM_CLIENT',client),\
             patch.object(signals,'_TELEGRAM_LOOP',asyncio.get_running_loop()),\
             patch.object(signals,'_TELEGRAM_RETRY_UNTIL',0),patch.object(signals,'STATUS',{}),\
             patch.object(signals.time,'time',side_effect=lambda:clock['now']):
            with self.assertRaises(signals.TelegramTransportError):await signals.telegram('sendMessage',text='test')
            with self.assertRaises(signals.TelegramTransportError):await signals.telegram('editMessageText',text='test')
            self.assertFalse(await signals.recover_transport())
            self.assertEqual(client.post.await_count,1)
            clock['now']=1004
            self.assertTrue(await signals.recover_transport())
            self.assertEqual(signals.STATUS['telegram_transport']['state'],'connected')
            self.assertEqual(await signals.telegram('sendMessage',text='test'),{'message_id':4})
            self.assertEqual(client.post.await_count,3)

    def test_upstream_502_is_not_mislabeled_as_bot_configuration(self):
        self.assertEqual(signals.TelegramAPIError(502,'upstream private text').kind,'upstream_unavailable')

    async def test_timeout_records_safe_health_reason_and_preserves_retry(self):
        client=Mock(is_closed=False)
        client.post=AsyncMock(side_effect=httpx.ReadTimeout('secret-token-bearing-url'))
        with patch.dict(os.environ,{'SIGNAL_BOT_TOKEN':'never-print-this'}),\
             patch.object(signals,'_TELEGRAM_CLIENT',client),\
             patch.object(signals,'_TELEGRAM_LOOP',asyncio.get_running_loop()),\
             patch.object(signals,'_TELEGRAM_RETRY_UNTIL',0),patch.object(signals,'STATUS',{}):
            with self.assertRaises(signals.TelegramTransportError)as error:
                await signals.telegram('sendMessage',text='test')
            self.assertEqual(error.exception.kind,'read_timeout')
            self.assertNotIn('secret',str(error.exception))
            self.assertEqual(signals.STATUS['telegram_transport']['reason'],'read_timeout')

    async def test_error_reason_is_actionable_without_echoing_secret_text(self):
        error=signals.TelegramAPIError(400,'Bad Request: message to edit not found private-secret')
        self.assertEqual(error.kind,'message_not_found')
        self.assertNotIn('private-secret',str(error))

    async def test_shared_connection_and_rate_limit_no_secret_in_errors(self):
        client=Mock(is_closed=False)
        client.post=AsyncMock(side_effect=[
            httpx.Response(429,json={'ok':False,'error_code':429,'parameters':{'retry_after':7}}),
            httpx.Response(200,json={'ok':True,'result':{'message_id':4}})])
        client.aclose=AsyncMock()
        clock={'now':1000}
        with patch.dict(os.environ,{'SIGNAL_BOT_TOKEN':'never-print-this'}),patch.object(signals,'_TELEGRAM_CLIENT',None),patch.object(signals,'_TELEGRAM_LOOP',None),patch.object(signals,'_TELEGRAM_RETRY_UNTIL',0),patch.object(signals.httpx,'AsyncClient',return_value=client) as factory,patch.object(signals.time,'time',side_effect=lambda:clock['now']):
            with self.assertRaises(signals.TelegramRetryAfter) as error:
                await signals.telegram('sendMessage',text='test')
            self.assertEqual(error.exception.retry_after,7)
            self.assertNotIn('never-print-this',str(error.exception))
            with self.assertRaises(signals.TelegramRetryAfter):
                await signals.telegram('sendMessage',text='test')
            self.assertEqual(client.post.await_count,1)
            clock['now']=1008
            self.assertEqual(await signals.telegram('sendMessage',text='test'),{'message_id':4})
            factory.assert_called_once()
            await signals.close_transport()
            client.aclose.assert_awaited_once()


class MonitorTests(unittest.TestCase):
    def test_cloud_mode_never_starts_a_second_browser_or_sender(self):
        path=Path(__file__).resolve().parents[1]/'signal-bot'/'monitor.py'
        spec=importlib.util.spec_from_file_location('signal_monitor_fast_test',path)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with patch.object(module,'check_server',return_value=True):
            module.run({},server_only=True)
        with patch.object(module,'check_server',return_value=False):
            with self.assertRaisesRegex(RuntimeError,'no second Telegram poller'):
                module.run({},server_only=True)
