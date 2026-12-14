import asyncio
from copy import deepcopy
import importlib.util
import os
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("experimental_signals_test", ROOT / "server_signals.py")
signals = importlib.util.module_from_spec(spec)
spec.loader.exec_module(signals)


def card(event="1"):
    return {"event":event,"forecast_id":"saved-test-forecast-"+event,"teams":"Team A — Team B","context":"50:48 · Q3 · 04:00",
            "expires":time.time()*1000+60000,
            "origin":{"period_count":4,"period_length_seconds":600},"signal":{"target":"quarter","period":3,"elapsedSeconds":360,"periodLengthSeconds":600,"line":44.5,"direction":"ТМ",
                      "probability":.72,"rankingProbability":.68,"marketReady":True,"watchlist":True,
                      "priority":False,"statisticsReady":True,"statisticsUsed":True,"analysisConfirmed":True,"calibrated":True,"independentValidation":True,"reasonCodes":[],
                      "robustness":{"available":True,"directionStable":True,"probabilityMin":.68}}}


class ExperimentalNotifications(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.lifecycle_path=ROOT / ('test-receipts-'+uuid.uuid4().hex+'.sqlite3')
        self.env=patch.dict(os.environ,{"SIGNAL_SERVER_ENABLED":"1","SIGNAL_EXPERIMENTAL_ENABLED":"1",
                                       "SIGNAL_BOT_TOKEN":"test-token","SIGNAL_CHAT_ID":"123",
                                       'SIGNAL_LIFECYCLE_PATH':str(self.lifecycle_path)})
        self.env.start()
        self.path=ROOT / ("test-signal-"+uuid.uuid4().hex+".sqlite3")
        self.state=patch.object(signals,"STATE_PATH",self.path); self.state.start()
        self.audit=patch.object(signals,"audit_delivery"); self.audit_mock=self.audit.start()
        signals.LOCK=asyncio.Lock()
        signals.RESULT_LOCK=asyncio.Lock()
        signals.COMMAND_LOCK=asyncio.Lock()
        signals.PENDING.clear(); signals.RETRY_AT.clear(); signals.WAKE=asyncio.Event()
        signals.STATUS.update(cards=[],error=None,sent=0,checkpoint_ready=True)

    async def asyncTearDown(self):
        self.audit.stop(); self.state.stop(); self.env.stop(); self.path.unlink(missing_ok=True)
        for suffix in ('', '-wal', '-shm'):
            Path(str(self.lifecycle_path)+suffix).unlink(missing_ok=True)

    def test_virtual_delivery_policy_is_quarter_only_from_4m30s_to_7m20s(self):
        row=card()
        for elapsed in (270, 440):
            row["signal"]["elapsedSeconds"]=elapsed
            self.assertTrue(signals.notification_policy_allows(row),str(elapsed))
        for elapsed in (0, 1, 240, 269, 441, 480, 599, 600):
            row=card(); row["signal"]["elapsedSeconds"]=elapsed
            self.assertFalse(signals.notification_policy_allows(row),str(elapsed))

    def test_queue_delay_cannot_extend_quarter_window(self):
        from datetime import datetime, timezone
        row=card();row['signal']['elapsedSeconds']=439
        row['entry_state']={'checked_at_utc':datetime.fromtimestamp(time.time()-2,timezone.utc).isoformat()}
        self.assertTrue(signals.notification_policy_allows(row))
        self.assertFalse(signals.notification_policy_allows(row,for_delivery=True))

    def test_same_played_window_applies_to_twelve_minute_quarters(self):
        row=card();row['origin']['period_length_seconds']=720;row['signal']['periodLengthSeconds']=720
        for elapsed,allowed in ((269,False),(270,True),(440,True),(441,False)):
            row['signal']['elapsedSeconds']=elapsed
            self.assertEqual(signals.notification_policy_allows(row),allowed)
        row=card(); row["signal"].update(period=5)
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["origin"].update(period_count=2,period_length_seconds=1200)
        row["signal"].update(target="half",period=1,periodLengthSeconds=1200,elapsedSeconds=0)
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["origin"].update(period_count=2,period_length_seconds=1200)
        row["signal"].update(target="quarter",period=1,periodLengthSeconds=1200)
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["signal"].update(target="match",period=3,elapsedSeconds=300)
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["signal"].update(target="match",period=4,elapsedSeconds=119)
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["signal"].update(target="match",period=4,elapsedSeconds=120)
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["origin"]["period_length_seconds"]=720
        row["signal"]["periodLengthSeconds"]=600
        self.assertFalse(signals.notification_policy_allows(row))

    def test_explicit_opt_in_and_label(self):
        row=card(); result={"researchCandidates":[row]}
        with patch.dict(os.environ,{"SIGNAL_EXPERIMENTAL_ENABLED":"0"}):
            self.assertEqual(signals.experimental_cards(result),[])
        selected=signals.experimental_cards(result)
        self.assertFalse(selected[0]["signal"]["priority"])
        text=signals.message_for(selected[0])
        self.assertIn("экспериментальный прогноз",text)
        self.assertNotIn("68.0%",text)
        self.assertIn("не проверенная вероятность",text)
        self.assertNotIn("Предварительное направление.",text)

    def test_uncalibrated_or_unvalidated_probability_is_not_admitted(self):
        for field in ("calibrated", "independentValidation"):
            row=card(); row["signal"][field]=False
            self.assertEqual(signals.experimental_cards({"researchCandidates":[row]}),[],field)

    def test_unverified_market_is_not_admitted_as_robust_signal(self):
        for reason in ["rules","prices","quote","context","regime","edge"]:
            row=card(); row["signal"]["reasonCodes"].append(reason)
            row["signal"]["marketReady"]=False
            self.assertEqual(signals.experimental_cards({"researchCandidates":[row]}),[],reason)
        row=card(); row["signal"]["reasonCodes"].append("overtime")
        self.assertEqual(signals.experimental_cards({"researchCandidates":[row]}),[])
        row=card()
        self.assertEqual(len(signals.experimental_cards({"researchCandidates":[row]})),1)

    def test_unvalidated_calculation_fallback_is_not_sent(self):
        robust = card("A")
        fallback = card("B")
        fallback["signal"].update(direction="ТБ", probability=.58, calculationAvailable=True,
                                  calibrated=False, independentValidation=False, marketReady=False,
                                  reasonCodes=["context", "calibration", "validation"])
        fallback["calculation_only"] = True
        selected = signals.notification_cards({"researchCandidates":[robust],"calculationCandidates":[fallback]})
        self.assertEqual([x["event"] for x in selected], ["A"])
        self.assertEqual(signals.STATUS["selection_diagnostics"]["confirmed_selected"], 1)
        self.assertEqual(signals.STATUS["selection_diagnostics"]["preliminary_selected"], 0)
        self.assertEqual(signals.STATUS["selection_diagnostics"]["policy"],
                         "quarter_4m30s_to_7m20s_only")

    def test_unstable_or_low_probability_is_not_selected(self):
        for value in [.64,float("nan"),True,None]:
            row=card(); row["signal"]["robustness"]["probabilityMin"]=value
            self.assertEqual(signals.experimental_cards({"researchCandidates":[row]}),[])
        row=card(); row["signal"]["robustness"]["directionStable"]=False
        self.assertEqual(signals.experimental_cards({"researchCandidates":[row]}),[])

    def test_opt_in_observations_keep_market_and_time_guards(self):
        row=card('observation')
        row['signal'].update(calibrated=False,independentValidation=False,statisticsReady=False,
            statisticsUsed=False,analysisConfirmed=False,calculationAvailable=True,
            reasonCodes=['context','calibration','validation'])
        with patch.dict(os.environ,{'SIGNAL_SITE_CALCULATIONS_ENABLED':'1'}):
            selected=signals.notification_cards({'calculationCandidates':[row]})
            self.assertEqual(len(selected),1)
            self.assertTrue(selected[0]['calculation_only'])
            self.assertIn('Вероятность не калибрована',signals.message_for(selected[0]))
            for field,value in [('elapsedSeconds',239),('elapsedSeconds',481),('target','match'),('marketReady',False)]:
                bad=deepcopy(row);bad['signal'][field]=value
                self.assertEqual(signals.notification_cards({'calculationCandidates':[bad]}),[])
            for code in ('data','rules','prices','quote','suspended','overtime'):
                bad=deepcopy(row);bad['signal']['reasonCodes'].append(code)
                self.assertEqual(signals.notification_cards({'calculationCandidates':[bad]}),[])

    def test_calculation_only_candidates_are_never_forwarded(self):
        rows=[]
        for event, lines in [("A",[40.5,41.5,42.5]),("B",[45.5,46.5,47.5])]:
            for line, probability in zip(lines,[.70,.73,.68]):
                rows.append({"event_id":event,"captured_at_utc":"2026-11-30T07:00:00+00:00",
                    "source_event_snapshot":{"id":event,"team1":"Home","team2":"Away"},
                    "prediction":{"score":[50,48],"clock":"04:00"},
                    "decision":{"target":"quarter","period":3,"elapsedSeconds":360,"periodLengthSeconds":600,
                        "line":line,"direction":"ТМ","probability":probability,"calculationAvailable":True,
                        "reasonCodes":["context","calibration","validation","preliminary"]}})
        selected=signals.calculation_direction_cards({"evaluations":rows})
        self.assertEqual(len(selected),2)
        for row in selected:
            row["origin"]={"period_count":4,"period_length_seconds":600}
        fallback=signals.notification_cards({"researchCandidates":[],"calculationCandidates":selected})
        self.assertEqual(fallback, [])
        self.assertEqual(signals.STATUS["selection_diagnostics"]["preliminary_selected"], 0)

    async def test_delivery_waits_for_checkpoint_restore_after_restart(self):
        row=card()
        row["experimental"]=True
        row["forecast_id"]="forecast-checkpoint-gate"
        signals.STATUS["checkpoint_ready"]=False
        with patch.object(signals,"say",new=AsyncMock(return_value={"message_id":88})) as send:
            await signals.deliver([row])
            send.assert_not_awaited()
            self.assertTrue(signals.STATUS["delivery_waiting_for_checkpoint"])
            signals.STATUS["checkpoint_ready"]=True
            await signals.deliver([row])
            send.assert_awaited_once()
            self.assertNotIn("delivery_waiting_for_checkpoint",signals.STATUS)

    async def test_already_sent_queue_item_is_removed_without_log_spam(self):
        row=card()
        row["experimental"]=True
        key=signals.key_for(row)
        signals.PENDING[key]=row
        with patch.object(signals,"say",new=AsyncMock(return_value={"message_id":77})) as send, \
             patch.object(signals,"emit_diagnostic") as emit:
            await signals.deliver([row],current_only=True)
            self.assertEqual(send.await_count,1)
            emit.reset_mock()
            signals.PENDING[key]=row
            await signals.deliver([row],current_only=True)
            self.assertEqual(send.await_count,1)
            self.assertNotIn(key,signals.PENDING)
            self.assertFalse(any(call.args and call.args[0]=="SIGNAL_BOT_DELIVERY"
                                 for call in emit.call_args_list))

    async def test_process_keeps_calculation_on_site_without_sending_it(self):
        row={"event_id":"1","captured_at_utc":"2026-11-30T07:00:00+00:00",
             "source_event_snapshot":{"id":"1","team1":"Team A","team2":"Team B","period_count":4},
             "prediction":{"score":[50,48],"clock":"04:00"},
             "decision":{"target":"quarter","period":3,"elapsedSeconds":360,
                 "periodLengthSeconds":600,"line":44.5,"direction":"ТМ",
                 "probability":.72,"calculationAvailable":True,
                 "reasonCodes":["context","calibration","validation"]}}
        detector=types.SimpleNamespace(calculate=Mock(return_value={
            "cards":[],"researchCandidates":[],"errors":[],"evaluations":[row],
            "model_source_sha256":"test","diagnostics":{}}))
        journal=types.SimpleNamespace(record=Mock(return_value=["immutable-id"]))
        data={"checked_at_utc":"2026-11-30T07:00:00+00:00",
              "events":[{"id":"1","team1":"Team A","team2":"Team B","period_count":4}]}
        with patch.dict(sys.modules,{"server_detector":detector,"forecast_journal":journal}),patch.object(signals,"deliver",AsyncMock()) as deliver:
            await signals.process(data,{})
        queued=list(signals.PENDING.values())
        self.assertEqual(queued,[])
        journal.record.assert_called_once()
        deliver.assert_not_awaited()

    def test_available_but_unused_statistics_do_not_qualify_for_delivery(self):
        for field in ('statisticsReady','statisticsUsed'):
            row=card();row['signal'][field]=False
            self.assertEqual(signals.notification_cards({'researchCandidates':[row]}),[])
            self.assertEqual(signals.STATUS['selection_diagnostics']['incomplete_statistics_rejected'],1)

    async def test_delivery_deduplicates_but_retries_failures(self):
        await signals.deliver([])  # First-run baseline remains intact.
        row=signals.experimental_cards({"researchCandidates":[card()]})[0]
        send=AsyncMock(side_effect=[RuntimeError("temporary"),None])
        with patch.object(signals,"say",send):
            await signals.deliver([row])
            signals.RETRY_AT.clear()
            await signals.deliver([row]); await signals.deliver([row])
        self.assertEqual(send.await_count,2)
        self.assertEqual(signals.STATUS["sent"],1)

    async def test_expired_and_paused_notifications_are_not_sent(self):
        await signals.deliver([])
        row=signals.experimental_cards({"researchCandidates":[card()]})[0]
        row["expires"]=0
        with patch.object(signals,"say",AsyncMock()) as send:
            await signals.deliver([row]); send.assert_not_awaited()
            row["expires"]=time.time()*1000+60000
            db=signals.connection(); signals.put(db,"paused","1"); db.close()
            await signals.deliver([row]); send.assert_not_awaited()

    async def test_process_keeps_experimental_separate_from_priority(self):
        detector=types.SimpleNamespace(calculate=Mock(return_value={"cards":[],"researchCandidates":[card()],
                      "errors":[],"evaluations":[{"event_id":"1","decision":card()["signal"],"prediction":{"center":42}}],"model_source_sha256":"test","diagnostics":{}}))
        journal=types.SimpleNamespace(record=Mock(return_value=["immutable-id"]))
        data={"checked_at_utc":"2026-11-23T08:00:00+00:00","events":[{"id":"1","period_count":4}]}
        with patch.dict(sys.modules,{"server_detector":detector,"forecast_journal":journal}),patch.object(signals,"deliver",AsyncMock()) as deliver:
            await signals.process(data,{})
        self.assertEqual(data["priority_signals"],[])
        self.assertEqual(len(data["research_candidates"]),1)
        deliver.assert_not_awaited()
        queued=list(signals.PENDING.values())
        self.assertTrue(queued[0]["experimental"])
        self.assertEqual(queued[0]["forecast_id"],"immutable-id")
        self.assertEqual(signals.public_status()["notification_mode"],"validated_only")

    async def test_new_lines_are_labeled_updates_and_exact_duplicates_are_suppressed(self):
        await signals.deliver([])
        row=signals.experimental_cards({"researchCandidates":[card()]})[0]
        with patch.object(signals,"say",AsyncMock(return_value={"message_id":42})) as send, patch.object(signals,'telegram',AsyncMock()) as edit:
            await signals.deliver([row])
            changed=deepcopy(row);changed['signal'].update(line=40.5,direction='ТБ')
            changed['forecast_id']='changed-line'
            await signals.deliver([changed])
            next_period=deepcopy(row);next_period['signal']['period']=4
            next_period['forecast_id']='next-period'
            await signals.deliver([next_period])
        self.assertEqual(send.await_count,2)
        self.assertEqual(edit.await_count,1)
        self.assertIn('40.5',edit.await_args.kwargs['text'])
        self.assertIn('Четверть Q4',send.await_args.args[0])
        self.assertNotIn('не новый вход',edit.await_args.kwargs['text'])
        self.assertEqual(self.audit_mock.call_args.args[1:],("sent",42))

    async def test_first_snapshot_delivers_both_cards_and_records_only_successes(self):
        rows=signals.experimental_cards({"researchCandidates":[card("one"),card("two")]})
        send=AsyncMock(side_effect=[RuntimeError("offline"),{"message_id":7}])
        with patch.object(signals,"say",send):
            await signals.deliver(rows)
        self.assertEqual(send.await_count,2)
        self.assertEqual(signals.STATUS["sent"],1)
        db=signals.connection()
        try:
            self.assertIsNone(db.execute('SELECT 1 FROM sent WHERE key=?',(signals.key_for(rows[0]),)).fetchone())
            self.assertIsNotNone(db.execute('SELECT 1 FROM sent WHERE key=?',(signals.key_for(rows[1]),)).fetchone())
        finally: db.close()
        signals.RETRY_AT.clear()
        with patch.object(signals,"say",AsyncMock(return_value={"message_id":8})) as retry:
            await signals.deliver(rows)
        self.assertEqual(retry.await_count,1)
        self.assertEqual(signals.STATUS["sent"],2)

    async def test_commands_do_not_wait_for_slow_signal_delivery(self):
        entered=asyncio.Event(); release=asyncio.Event()
        async def slow_send(_):
            entered.set(); await release.wait(); return {"message_id":1}
        with patch.object(signals,"say",slow_send), patch.object(signals,"telegram",AsyncMock(return_value=[])):
            task=asyncio.create_task(signals.deliver(signals.experimental_cards({"researchCandidates":[card()]})))
            await asyncio.wait_for(entered.wait(),1)
            await asyncio.wait_for(signals.commands_once(),1)
            release.set(); await task

    async def test_delivery_worker_retries_without_waiting_for_another_feed_cycle(self):
        row=signals.experimental_cards({"researchCandidates":[card()]})[0]
        signals.PENDING[signals.key_for(row)]=row
        signals.WAKE.set()
        recovered=asyncio.Event()
        calls=0
        async def send(_):
            nonlocal calls
            calls+=1
            if calls==1: raise RuntimeError("temporary")
            recovered.set(); return {"message_id":9}
        with patch.object(signals,"say",send):
            task=asyncio.create_task(signals.delivery_loop())
            try: await asyncio.wait_for(recovered.wait(),5)
            finally:
                task.cancel()
                try: await task
                except asyncio.CancelledError: pass
        self.assertEqual(calls,2)
        self.assertEqual(signals.STATUS["sent"],1)

    async def test_missing_immutable_forecast_blocks_delivery(self):
        await signals.deliver([])
        row=card();row.pop('forecast_id')
        with patch.object(signals,"say",AsyncMock()) as send:
            await signals.deliver([row])
            send.assert_not_awaited()

    async def test_test_command_is_owner_only_and_clears_recovered_errors(self):
        updates=[{"update_id":1,"message":{"chat":{"id":999},"text":"/test"}},
                 {"update_id":2,"message":{"chat":{"id":123,"type":"private"},"from":{"id":123},"text":"/test"}}]
        signals.STATUS["command_error"]="previous failure"
        with patch.object(signals,"telegram",AsyncMock(return_value=updates)),patch.object(signals,"say",AsyncMock()) as send:
            await signals.commands_once()
        self.assertEqual(send.await_count,1)
        self.assertIn("техническая проверка",send.await_args.args[0])
        self.assertNotIn("command_error",signals.STATUS)

if __name__ == "__main__":
    unittest.main()
