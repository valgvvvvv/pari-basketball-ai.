import os
import asyncio
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, AsyncMock, Mock

import local_ai as ai
import signal_lifecycle as life
import server_signals as signals


class TelegramAITests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'SIGNAL_LIFECYCLE_PATH':str(Path(self.tmp.name)/'life.sqlite3')})
        self.env.start()
        self.signal={'target':'quarter','period':2,'line':40.5,'direction':'ТМ','probability':.7}
        self.card={'forecast_id':'f','event':'event','teams':'A — B','signal':self.signal,
            'experimental':True,'context':'Q2 05:00','ai_at_send':{'status':'pending'}}
        self.now=time.time()
        self.answer={'status':'shadow','period':2,'line':40.5,'outlook':'under','expected_total':39.1,
            'source_time':self.now,'generated_at':self.now+1,'remaining_seconds':300,'clock':'05:00','stale':False}

    def tearDown(self):
        self.env.stop();self.tmp.cleanup()

    def test_initial_message_contains_pending_without_waiting(self):
        with patch.object(ai,'request') as inference:
            text=signals.message_for(self.card)
            self.assertIn('🤖 ИИ: ожидает анализа',text)
            inference.assert_not_called()

    def test_finished_inference_attaches_to_original_message_and_wakes_editor(self):
        text=signals.message_for(self.card);life.register(self.card,321,text,self.now-2)
        answer={**self.answer,'line':39.5,'outlook':'under'}
        loop=Mock();loop.is_closed.return_value=False
        with patch.object(signals,'_RESULT_LOOP',loop):
            self.assertEqual(signals.publish_ai_followup('event',answer),1)
            loop.call_soon_threadsafe.assert_called_once()
        row=life.rows()[0]
        self.assertEqual(row['message_id'],321)
        self.assertEqual(row['payload']['original_text'],text)
        self.assertEqual(row['payload']['ai_followup']['line'],40.5)
        self.assertEqual(row['payload']['ai_followup']['original_line'],39.5)
        self.assertIn('ориентир сопоставлен с линией сигнала',life.group_text([row]))

    def test_followup_preserves_original_entry_and_edits_same_message(self):
        original=signals.message_for(self.card)
        life.register(self.card,123,original,self.now)
        row=life.rows()[0]
        self.assertTrue(life.save_ai_followup(row,{'period':2,'local_ai_review':self.answer}))
        saved=life.rows()[0]
        self.assertEqual(saved['message_id'],123)
        self.assertEqual(saved['payload']['signal'],self.signal)
        self.assertEqual(saved['payload']['original_text'],original)
        rendered=life.group_text([saved])
        self.assertIn('ИИ — получен позже',rendered)
        self.assertIn('совпадает с основным',rendered)
        self.assertEqual(rendered.count('🤖 ИИ'),1)
        self.assertFalse(life.save_ai_followup(saved,{'period':2,'local_ai_review':self.answer}))

    def test_no_future_result_or_other_quarter_attachment(self):
        life.register(self.card,123,signals.message_for(self.card),self.now)
        row=life.rows()[0]
        for change in ({'period':3},{'source_time':self.now+121},{'remaining_seconds':0}):
            self.assertFalse(life.save_ai_followup(row,{'period':2,'local_ai_review':{**self.answer,**change}}))
        self.assertFalse(life.save_ai_followup({**row,'result':{'state':'won'}},{'period':2,'local_ai_review':self.answer}))
        self.assertIn('не получен до исхода',ai.telegram_line(row['payload'],settled=True))

    def test_different_line_is_not_false_agreement(self):
        payload={**self.card,'ai_at_send':{**self.answer,'line':41.5}}
        text=ai.telegram_line(payload)
        self.assertIn('другая линия',text)
        self.assertNotIn('совпадает',text)
        self.assertIn('расходится',ai.telegram_line({**self.card,'ai_at_send':{**self.answer,'outlook':'over'}}))

    def test_grouped_updates_keep_ai_and_all_original_lines(self):
        life.register({**self.card,'ai_at_send':self.answer},123,'original',self.now)
        second={**self.card,'forecast_id':'f2','signal':{**self.signal,'line':41.5},'ai_at_send':self.answer}
        life.register(second,123,'update',self.now+1)
        text=life.group_text(life.rows())
        self.assertIn('ТМ 40.5',text);self.assertIn('ТМ 41.5',text)
        self.assertEqual(text.count('🤖 ИИ'),1)

    def test_delivery_loop_edits_original_message_when_followup_arrives(self):
        life.register(self.card,123,signals.message_for(self.card),self.now)
        life.save_ai_followup(life.rows()[0],{'period':2,'local_ai_review':self.answer})
        async def run():
            with patch.object(signals,'enabled',return_value=True),patch.dict(os.environ,{'SIGNAL_CHAT_ID':'123'}),\
                 patch.object(signals,'RESULT_LOCK',asyncio.Lock()),patch.object(signals,'FINAL_CHECK_LOCK',asyncio.Lock()),\
                 patch.object(signals,'STATUS',{}),patch.object(signals,'telegram',new_callable=AsyncMock) as transport,\
                 patch('signal_results.check_finals',new_callable=AsyncMock,return_value={}),\
                 patch('forecast_journal.reconcile_lifecycle',return_value={}):
                await signals.results_once()
                self.assertEqual(transport.await_count,1)
                self.assertEqual(transport.call_args.args[0],'editMessageText')
                self.assertEqual(transport.call_args.kwargs['message_id'],123)
                self.assertIn('ИИ — получен позже',transport.call_args.kwargs['text'])
        asyncio.run(run())
        self.assertTrue(life.rows()[0]['edited_hash'])

    def test_old_verification_budget_does_not_starve_new_ai_edit(self):
        records=[];groups={}
        result={'state':'won','score':[20,18],'total':38,'evidence':{'source':'PARI'}}
        for n in range(8):
            row={'id':str(n),'message_id':n+10,'sent_at':self.now,'payload':{
                'event':str(n),'teams':'A — B','signal':self.signal,'original_text':'old'},'result':result}
            row['edited_hash']=life.edit_hash(life.group_text([row]));records.append(row);groups[n+10]=[row]
        row={'id':'new','message_id':123,'sent_at':self.now,'payload':{**self.card,'original_text':signals.message_for(self.card),
            'ai_followup':self.answer},'result':None,'edited_hash':None}
        previous={**records[0],'message_id':123,'id':'previous'}
        records += [previous,row];groups[123]=[previous,row]
        async def run():
            with patch.object(signals,'enabled',return_value=True),patch.dict(os.environ,{'SIGNAL_CHAT_ID':'123'}),\
                 patch.object(signals,'RESULT_LOCK',asyncio.Lock()),patch.object(signals,'FINAL_CHECK_LOCK',asyncio.Lock()),\
                 patch.object(signals,'STATUS',{}),patch.object(signals,'_TELEGRAM_TEXT_VERIFIED',set()),\
                 patch.object(signals,'telegram',new_callable=AsyncMock) as transport,\
                 patch.object(life,'rows',return_value=records),patch.object(life,'rows_for_message',side_effect=lambda n:groups[n]),\
                 patch.object(life,'mark_edited'),patch('signal_results.check_finals',new_callable=AsyncMock,return_value={}),\
                 patch('forecast_journal.reconcile_lifecycle',return_value={}):
                await signals.results_once()
                self.assertIn(123,[call.kwargs['message_id'] for call in transport.call_args_list])
                self.assertEqual(transport.call_args_list[0].kwargs['message_id'],123)
        asyncio.run(run())

    def test_receipt_recovery_skips_existing_and_does_not_load_full_snapshots(self):
        receipt={'state':'sent','card':self.card,'original_text':'entry','telegram_message_id':123,'at_utc':'2026-12-07T20:00:00+00:00'}
        with patch.object(life,'rows',return_value=[{'id':'known'}]),patch.object(life,'register') as register,\
             patch('forecast_journal.sent_receipts',return_value=[('known',receipt),('missing',receipt),('missing',receipt)]),\
             patch('forecast_journal.export_rows') as heavy:
            self.assertEqual(signals.restore_journal_receipts(),1)
            register.assert_called_once();heavy.assert_not_called()
            self.assertEqual(register.call_args.args[0]['forecast_id'],'missing')
