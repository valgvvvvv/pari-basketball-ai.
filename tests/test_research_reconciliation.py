from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import forecast_journal as journal


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'FORECAST_JOURNAL_PATH':str(Path(self.folder.name)/'research.sqlite3')})
        self.env.start()
        self.origin=dict(id='g',team1='Home',team2='Away',start_time=1767261600,period_count=4,period_length_seconds=600)
        self.row=dict(event_id='g',snapshot_id='s',captured_at_utc='2026-01-01T10:01:00Z',source_event_snapshot=self.origin,
            decision=dict(target='quarter',period=2,line=40.5,direction='ТМ',status='shadow',pOver=.2,pUnder=.8,pPush=0,
                market=dict(rulesConfirmed=True,ruleSource='captured rules',includesOvertime=False)),
            prediction=dict(current=25,center=36,period=2,periodCount=4,periodLengthSeconds=600))
        self.receipt=dict(id='r',payload=dict(event='g',origin=self.origin,signal=dict(target='quarter',period=2,line=40.5)),
            result=dict(state='won',target='quarter',period=2,score=[20,18],total=38,checked_at=1767268800,
                evidence=dict(score=[20,18],source='PARI protocol + second final',
                    source_url='https://scorebasketball.ru/match/test-2026-01-01/',basis='final_protocol_corroborated_by_primary')))

    def tearDown(self):
        self.env.stop();self.folder.cleanup()

    def save(self):
        return journal.record([self.row],'hash')[0]

    def test_exact_independent_period_is_labeled_and_idempotent(self):
        self.save()
        self.assertEqual(journal.reconcile_lifecycle([self.receipt])['labeled'],1)
        self.assertEqual(journal.reconcile_lifecycle([self.receipt])['labeled'],0)
        self.assertEqual(journal.metrics()['labeled_forecasts'],1)
        self.assertEqual(journal.export_rows()[0]['outcome']['settlement']['final_total'],38)
        self.assertFalse(journal.status()['automatic_priority_enabled'])

    def test_single_source_and_last_live_period_never_become_independent_labels(self):
        self.save()
        for basis in ('primary_completed_period','primary_explicit_finished_protocol'):
            r=deepcopy(self.receipt);r['result']['evidence']['basis']=basis
            self.assertEqual(journal.reconcile_lifecycle([r])['labeled'],0)
        self.assertEqual(journal.metrics()['labeled_forecasts'],0)

    def test_wrong_team_start_or_format_cannot_join_on_event_id_alone(self):
        self.save()
        for field,value in [('team1','Another team'),('start_time',1767175200),('period_count',2)]:
            r=deepcopy(self.receipt);r['payload']['origin'][field]=value
            self.assertEqual(journal.reconcile_lifecycle([r])['labeled'],0)

    def test_different_period_and_target_are_not_cross_labeled(self):
        self.save()
        r=deepcopy(self.receipt);r['payload']['signal']['period']=3;r['result']['period']=3
        self.assertEqual(journal.reconcile_lifecycle([r])['labeled'],0)
        r=deepcopy(self.receipt);r['payload']['signal']['target']='match';r['result']['target']='match'
        self.assertEqual(journal.reconcile_lifecycle([r])['labeled'],0)

    def test_conflicting_independent_finals_remain_unresolved(self):
        self.save()
        r=deepcopy(self.receipt);r['result'].update(score=[21,18],total=39);r['result']['evidence']['score']=[21,18]
        result=journal.reconcile_lifecycle([r,self.receipt])
        self.assertEqual(result['conflicts'],1);self.assertEqual(result['labeled'],0)

    def test_regulation_label_does_not_invent_overtime_settlement(self):
        self.row['decision'].update(target='match',period=4)
        self.row['decision']['market']['includesOvertime']=True
        self.save()
        self.receipt['payload']['signal'].update(target='match',period=4)
        self.receipt['result'].update(target='match',period=4)
        self.assertEqual(journal.reconcile_lifecycle([self.receipt])['labeled'],1)
        row=journal.export_rows()[0]
        self.assertIsNotNone(row['confirmed_regulation_final']);self.assertIsNone(row['outcome'])

    def test_newer_final_before_prediction_or_incoherent_total_is_rejected(self):
        self.save()
        r=deepcopy(self.receipt);r['result']['checked_at']=1767175200
        self.assertEqual(journal.reconcile_lifecycle([r])['labeled'],0)
        r=deepcopy(self.receipt);r['result']['total']=999
        self.assertEqual(journal.reconcile_lifecycle([r])['labeled'],0)

    def test_each_frozen_line_uses_its_own_captured_price(self):
        self.save()
        self.row=deepcopy(self.row);self.row['decision']['line']=37.5
        self.save()
        self.assertEqual(journal.reconcile_lifecycle([self.receipt])['labeled'],2)
        rows=journal.export_rows()
        self.assertEqual({r['outcome']['settlement']['line'] for r in rows},{37.5,40.5})
        self.assertEqual({r['outcome']['settlement']['result'] for r in rows},{'under_won','over_won'})
