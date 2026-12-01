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
                      "priority":False,"calibrated":False,"reasonCodes":["calibration","validation"],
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

    def test_virtual_delivery_policy_covers_all_verified_periods(self):
        row=card()
        for elapsed in (0, 1, 239, 240, 480, 599):
            row["signal"]["elapsedSeconds"]=elapsed
            self.assertTrue(signals.notification_policy_allows(row),str(elapsed))
        row=card(); row["signal"]["elapsedSeconds"]=600
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["signal"].update(period=5)
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["origin"].update(period_count=2,period_length_seconds=1200)
        row["signal"].update(target="half",period=1,periodLengthSeconds=1200,elapsedSeconds=0)
        self.assertTrue(signals.notification_policy_allows(row))
        row["signal"].update(period=2,elapsedSeconds=1199)
        self.assertTrue(signals.notification_policy_allows(row))
        row["signal"]["elapsedSeconds"]=1200
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["origin"].update(period_count=2,period_length_seconds=1200)
        row["signal"].update(target="quarter",period=1,periodLengthSeconds=1200)
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["signal"].update(target="match",period=3,elapsedSeconds=300)
        self.assertTrue(signals.notification_policy_allows(row))
        row=card(); row["signal"].update(target="match",period=4,elapsedSeconds=119)
        self.assertFalse(signals.notification_policy_allows(row))
        row=card(); row["signal"].update(target="match",period=4,elapsedSeconds=120)
        self.assertTrue(signals.notification_policy_allows(row))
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

    def test_unverified_market_is_not_admitted_as_robust_signal(self):
        for reason in ["rules","prices","quote","context","regime","edge"]:
            row=card(); row["signal"]["reasonCodes"].append(reason)
            row["signal"]["marketReady"]=False
            self.assertEqual(signals.experimental_cards({"researchCandidates":[row]}),[],reason)
        row=card(); row["signal"]["reasonCodes"].append("overtime")
        self.assertEqual(signals.experimental_cards({"researchCandidates":[row]}),[])
        row=card()
        self.assertEqual(len(signals.experimental_cards({"researchCandidates":[row]})),1)

    def test_robust_watchlist_and_preliminary_fallback_cover_different_events(self):
        robust = card("A")
        fallback = {
            "event": "B", "teams": "Home — Away", "context": "Q1 · 09:20",
            "origin": {"period_count": 4, "period_length_seconds": 600},
            "signal": {"target": "quarter", "period": 1, "elapsedSeconds": 40,
                       "periodLengthSeconds": 600, "line": 40.5, "direction": "ТБ",
                       "probability": .58, "calculationAvailable": True,
                       "reasonCodes": ["preliminary", "context", "calibration", "validation"],
                       "marketReady": False},
            "calculation_only": True,
        }
        selected = signals.notification_cards({
            "researchCandidates": [robust],
            "calculationCandidates": [fallback],
        })
        self.assertEqual({row["event"] for row in selected}, {"A", "B"})
        by_event = {row["event"]: row for row in selected}
        self.assertFalse(by_event["A"].get("calculation_only", False))
        self.assertTrue(by_event["B"]["calculation_only"])
        self.assertFalse(by_event["B"]["signal"].get("priority", False))
        self.assertFalse(by_event["B"]["signal"].get("calibrated", False))
        self.assertIn("не калибрована", signals.message_for(by_event["B"]))
        self.assertIn("не уверенный сигнал", signals.message_for(by_event["B"]))

    def test_unstable_or_low_probability_is_not_selected(self):
        for value in [.64,float("nan"),True,None]:
            row=card(); row["signal"]["robustness"]["probabilityMin"]=value
            self.assertEqual(signals.experimental_cards({"researchCandidates":[row]}),[])
        row=card(); row["signal"]["robustness"]["directionStable"]=False
        self.assertEqual(signals.experimental_cards({"researchCandidates":[row]}),[])

    def test_calculation_fallback_selects_one_central_direction_per_event(self):
        rows=[]
        for event, lines in [("A",[40.5,41.5,42.5]),("B",[45.5,46.5,47.5])]:
            for line, probability in zip(lines,[.70,.73,.68]):
                rows.append({
                    "event_id":event,"captured_at_utc":"2026-11-30T07:00:00+00:00",
                    "source_event_snapshot":{"id":event,"team1":"Home","team2":"Away","period_count":4},
                    "prediction":{"score":[50,48],"clock":"04:00"},
                    "decision":{"target":"quarter","period":3,"elapsedSeconds":360,
                        "periodLengthSeconds":600,"line":line,"direction":"ТМ",
                        "probability":probability,"calculationAvailable":True,
                        "reasonCodes":["context","calibration","validation","preliminary"]}})
        selected=signals.calculation_direction_cards({"evaluations":rows})
        self.assertEqual(len(selected),2)
        self.assertEqual({(x["event"],x["signal"]["line"]) for x in selected},{("A",41.5),("B",46.5)})
        for row in selected:
            row["origin"]={"period_count":4,"period_length_seconds":600}
        fallback=signals.notification_cards({"researchCandidates":[],"calculationCandidates":selected})
        self.assertEqual(len(fallback),2)
        self.assertTrue(all(x["calculation_only"] for x in fallback))
        self.assertIn("не калибрована",signals.message_for(fallback[0]))
        self.assertIn("не уверенный сигнал",signals.message_for(fallback[0]))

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

    async def test_process_queues_calculation_fallback_with_saved_forecast(self):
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
        self.assertEqual(data["research_candidates"],[])
        queued=list(signals.PENDING.values())
        self.assertEqual(len(queued),1)
        self.assertTrue(queued[0]["calculation_only"])
        self.assertEqual(queued[0]["forecast_id"],"immutable-id")
        self.assertTrue(signals.notification_policy_allows(queued[0]))
        deliver.assert_not_awaited()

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
        self.assertEqual(signals.public_status()["notification_mode"],"experimental")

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
        self.assertEqual(send.await_count,1)
        self.assertEqual(edit.await_count,2)
        self.assertIn('40.5',edit.await_args.kwargs['text'])
        self.assertIn('Четверть Q4',edit.await_args.kwargs['text'])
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
                 {"update_id":2,"message":{"chat":{"id":123},"text":"/test"}}]
        signals.STATUS["command_error"]="previous failure"
        with patch.object(signals,"telegram",AsyncMock(return_value=updates)),patch.object(signals,"say",AsyncMock()) as send:
            await signals.commands_once()
        self.assertEqual(send.await_count,1)
        self.assertIn("техническая проверка",send.await_args.args[0])
        self.assertNotIn("command_error",signals.STATUS)

if __name__ == "__main__":
    unittest.main()
