from datetime import datetime, timezone
import os
import time
import unittest
from unittest.mock import patch

import local_ai as ai


class LocalAITests(unittest.TestCase):
    def setUp(self):
        self.event={'id':'one','period':2,'period_count':4,'period_length_seconds':600,
            'period_remaining_seconds':300,'score':[30,35],'clock':'05:00','timer_semantics_verified':True}
        self.rows=[{'event_id':'one','decision':{'target':'quarter','period':2,'line':40.5,'pOver':.6,'pUnder':.4},
            'prediction':{'current':20,'center':42,'interval80':[35,49]}}]
        self.stamp=datetime.now(timezone.utc).isoformat()

    def test_exact_period_and_fresh_verified_inputs(self):
        self.assertEqual(ai.make_context(self.event,self.rows,self.stamp)['current_period_points'],20)
        for field in ('period_remaining_seconds','timer_semantics_verified','score'):
            e=dict(self.event);e.pop(field)
            self.assertIsNone(ai.make_context(e,self.rows,self.stamp))
        self.assertIsNone(ai.make_context(self.event,self.rows,'2000-01-01T00:00:00+00:00'))
        self.rows[0]['decision']['period']=1
        self.assertIsNone(ai.make_context(self.event,self.rows,self.stamp))

    def test_no_nan_or_impossible_total_or_invented_probability(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        value={'expected_total':39,'outlook':'over','summary':'Проверка','risks':[]}
        self.assertEqual(ai.validate(value,c)['outlook'],'under')
        for total in (float('nan'),True,19,10000):
            with self.assertRaises(ValueError):ai.validate({**value,'expected_total':total},c)
        with self.assertRaises(ValueError):ai.validate({**value,'probability':.99},c)
        self.assertEqual(ai.validate({**value,'expected_total':None},c)['outlook'],'unclear')

    def test_score_change_quarantines_previous_answer(self):
        with patch.object(ai,'_INPUTS',{'one':self.event}),patch.object(ai,'_RESULTS',{'one':{
            'period':2,'score':[30,34],'source_time':time.time()}}):
            self.assertTrue(ai.review('one')['stale'])

    def test_enqueue_does_not_run_inference_or_mutate_input(self):
        data={'events':[self.event],'checked_at_utc':self.stamp}
        with patch.dict(os.environ,{'PARI_LOCAL_MODE':'1'}),patch.object(ai,'_INPUTS',{}),patch.object(ai,'request') as infer:
            ai.submit(data,{'evaluations':self.rows},{'one':[{'score':[29,34]}]})
            self.assertEqual(len(ai._INPUTS),1)
            self.assertEqual(ai._INPUTS['one']['recent_snapshots'][0]['score'],[29,34])
            self.assertNotIn('recent_snapshots',self.event)
            infer.assert_not_called()

    def test_local_only_default(self):
        with patch.dict(os.environ,{'PARI_LOCAL_MODE':'0'}):self.assertFalse(ai.enabled())
        self.assertFalse(ai.status()['affects_telegram'])
        self.assertFalse(ai.status()['affects_probabilities'])

    def test_past_context_does_not_import_future_or_other_season(self):
        self.event.update(start_time=1000,team_history={'competition_id':'c','season_id':'s','teams':[{'games':[
            {'event_iid':'future','start_time':1001,'competition_id':'c','season_id':'s'},
            {'event_iid':'other','start_time':100,'competition_id':'c','season_id':'old'},
            {'event_iid':'valid','start_time':100,'competition_id':'c','season_id':'s'}]}]})
        c=ai.make_context(self.event,self.rows,self.stamp)
        self.assertEqual([g['event_iid'] for g in c['history']['teams'][0]['games']],['valid'])

    def test_existing_buffer_gets_answer_without_new_database(self):
        with patch.dict(os.environ,{'PARI_LOCAL_MODE':'1'}),patch.object(ai,'_RESULTS',{'one':{'period':2,'score':[30,35],'source_time':time.time()}}):
            data={'events':[dict(self.event)]};ai.attach(data)
            self.assertFalse(data['events'][0]['local_ai_review']['stale'])
