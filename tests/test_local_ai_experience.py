from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import local_ai_experience as memory


def empty():return {'schema':1,'pending':{},'recent':[],'aggregates':{},'reviewed_periods':0,'expired':0}


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'experience.json'
        self.state=patch.object(memory,'_STATE',empty());self.state.start()
        self.location=patch.object(memory,'_PATH',None);self.location.start();memory.configure(self.path)
        self.now=time.time()
        self.context={'event_id':'one','period':2,'period_count':4,'period_length_seconds':600,'remaining_seconds':300,
            'league':'league','teams':['A','B'],'start_time':123,'source_time':self.now-10,'line':44.5,
            'base':{'center':40},'missing':['field_goals_attempted']}
        self.answer={'expected_total':45,'generated_at':self.now-5,'outlook':'over','model':'qwen3:4b'}
        # Feed timestamps precede observation; avoid sub-microsecond rounding
        # making a synthetic snapshot appear to be from the future.
        self.checked=datetime.fromtimestamp(self.now-.01,timezone.utc).isoformat()
        self.event={'id':'one','team1':'A','team2':'B','period':3,'period_count':4,
            'period_scores':[[20,20],[21,22],[2,3]],'score':[43,45]}

    def tearDown(self):
        self.location.stop();self.state.stop();self.tmp.cleanup()

    def test_confirmed_period_creates_exact_error_feedback_once(self):
        self.assertTrue(memory.register(self.context,self.answer))
        self.assertFalse(memory.register(self.context,self.answer))
        self.assertTrue(memory.observe([self.event],self.checked))
        self.assertEqual(memory.status()['reviewed_periods'],1)
        self.assertEqual(memory._STATE['recent'][0]['actual'],43)
        self.assertEqual(memory._STATE['recent'][0]['error'],-2)
        self.assertFalse(memory.observe([self.event],self.checked))
        self.assertFalse(memory.register(self.context,self.answer))
        self.assertFalse(memory.status()['weights_updated'])

    def test_unknown_or_conflicting_result_does_not_teach(self):
        memory.register(self.context,self.answer)
        self.assertFalse(memory.observe([{**self.event,'score':[999,99]}],self.checked))
        self.assertFalse(memory.observe([{**self.event,'period':2}],self.checked))
        self.assertEqual(memory.status()['reviewed_periods'],0)

    def test_feedback_has_no_future_or_same_event_leakage(self):
        memory.register(self.context,self.answer);memory.observe([self.event],self.checked)
        later={**self.context,'event_id':'other','source_time':self.now+1}
        self.assertEqual(len(memory.feedback(later)['cases']),1)
        self.assertEqual(memory.feedback({**later,'source_time':self.now-1})['cases'],[])
        self.assertEqual(memory.feedback({**later,'period_count':2})['cases'],[])
        self.assertEqual(memory.feedback({**later,'remaining_seconds':60})['cases'],[])
        self.assertEqual(memory.feedback({**later,'event_id':'one'})['cases'],[])

    def test_restart_preserves_compact_memory(self):
        memory.register(self.context,self.answer);memory.observe([self.event],self.checked)
        with patch.object(memory,'_STATE',empty()):
            memory.configure(self.path)
            self.assertEqual(memory.status()['reviewed_periods'],1)
        self.assertLess(self.path.stat().st_size,256000)

    def test_pending_memory_is_bounded(self):
        for n in range(90):memory.register({**self.context,'event_id':str(n)},self.answer)
        self.assertEqual(memory.status()['pending'],80)
        self.assertEqual(memory.status()['expired'],10)

    def test_verified_saved_receipt_can_confirm_without_live_event(self):
        memory.register(self.context,self.answer)
        receipt={'payload':{'event':'one','origin':{'team1':'A','team2':'B','start_time':123},
            'signal':{'target':'quarter','period':2,'line':44.5,'direction':'ТМ'}},
            'result':{'state':'won','target':'quarter','period':2,'line':44.5,'score':[21,22],'total':43,
                'evidence':{'basis':'primary_completed_period','observed_at':self.checked}}}
        self.assertFalse(memory.observe([],self.checked,[{**receipt,'result':{**receipt['result'],'evidence':{
            'basis':'primary_threshold_crossed','observed_at':self.checked}}}]))
        self.assertTrue(memory.observe([],self.checked,[receipt]))

    def test_no_database_created_when_no_existing_receipts(self):
        with patch.dict('os.environ',{'SIGNAL_LIFECYCLE_PATH':str(Path(self.tmp.name)/'absent.sqlite3')}):
            memory.register(self.context,self.answer)
            self.assertEqual(memory.existing_outcomes(),[])
            self.assertFalse((Path(self.tmp.name)/'absent.sqlite3').exists())
