from datetime import datetime, timezone
import json
import os
import time
import unittest
from unittest.mock import patch

import local_ai as ai


class LocalAITests(unittest.TestCase):
    def test_agreement_inside_interval_is_not_confirmation_or_extra_probability(self):
        r={'period':2,'expected_total':39,'age_seconds':5,'prediction_interval80':[30,48],
           'scenario_choices':[['tempo',38],['history',40]],'stale':False}
        q=ai.direction_review(r,{'period':2,'line':40.5,'direction':'ТМ'})
        self.assertTrue(q['agrees'])
        self.assertEqual(q['status'],'unconfirmed')
        self.assertIn('line_inside_prediction_interval',q['reasons'])
        self.assertEqual(q['probability_boost'],0)
        self.assertFalse(q['independent'])

    def test_old_nonstale_flag_cannot_confirm_agreement(self):
        q=ai.direction_review({'period':2,'expected_total':39,'age_seconds':58,'stale':False,
            'prediction_interval80':[30,40]}, {'period':2,'line':40.5,'direction':'ТМ'})
        self.assertIn('snapshot_not_fresh',q['reasons'])
        text=ai.telegram_line({'signal':{'period':2,'line':40.5,'direction':'ТМ'},
            'ai_at_send':{'status':'shadow','period':2,'line':40.5,'expected_total':39,
                          'outlook':'under','age_seconds':58,'stale':False}})
        self.assertNotIn('совпадает',text)
        self.assertIn('оценка по предыдущему снимку',text)
        now=time.time();c=ai.make_context(self.event,self.rows,self.stamp)
        with patch.object(ai,'_INPUTS',{'one':c}),patch.object(ai,'_RESULTS',{'one':{
            'period':2,'expected_total':39,'score':c['score'],'source_time':now-58}}):
            self.assertTrue(ai.for_signal({'event':'one','signal':{'period':2,'line':40.5}},prioritize=False)['stale'])

    def test_retargeted_line_rechecks_scenarios_and_clock(self):
        r={'period':2,'expected_total':39,'age_seconds':5,'stale':False,
           'prediction_interval80':[30,40],'scenario_choices':[['tempo',38],['history',42]],
           'entry_clock_difference_seconds':40}
        q=ai.compare_to_signal(r,{'period':2,'line':40.5,'direction':'ТМ'})['direction_review']
        self.assertIn('scenario_disagreement',q['reasons'])
        self.assertIn('different_clock',q['reasons'])

    def test_consistent_scenarios_are_still_not_independent_or_calibrated(self):
        q=ai.direction_review({'period':2,'expected_total':39,'age_seconds':5,'stale':False,
            'prediction_interval80':[30,40],'scenario_choices':[['tempo',38],['history',39]]},
            {'period':2,'line':40.5,'direction':'ТМ'})
        self.assertEqual(q['status'],'scenario_consistent')
        self.assertFalse(q['calibrated'])
        self.assertEqual(q['probability_boost'],0)

    def test_outstanding_signal_retries_after_inference_that_did_not_reach_message(self):
        now=time.time();c=ai.make_context(self.event,self.rows,self.stamp)
        with patch.object(ai,'_INPUTS',{'one':c}),patch.object(ai,'_RESULTS',{'one':{'period':2}}),\
             patch.object(ai,'_SIGNALLED',{'one':now-10}),patch.object(ai,'_ATTEMPTS',{'one':now-4}),\
             patch.object(ai,'_RETRY_AT',{}):
            self.assertEqual([k for k,_ in ai.eligible_queue(now)],['one'])

    def test_pending_signal_with_cached_old_answer_outranks_aged_background(self):
        now=time.time();c={'period':2}
        with patch.object(ai,'_SIGNALLED',{'signal':now-2}),patch.object(ai,'_RESULTS',{'signal':{'period':2}}),\
             patch.object(ai,'_QUEUED_AT',{'signal':now-2,'background':now-300}):
            self.assertLess(ai.queue_rank(('signal',c),now),ai.queue_rank(('background',c),now))

    def test_no_market_preview_is_submitted_to_ai_with_its_numeric_forecast(self):
        with patch.dict(os.environ,{'PARI_LOCAL_MODE':'1'}),patch.object(ai,'_INPUTS',{}):
            ai.submit({'events':[self.event],'checked_at_utc':self.stamp},
                      {'evaluations':[],'periodPreviews':self.rows})
            self.assertEqual(ai._INPUTS['one']['base']['center'],42)

    def test_batch_selects_exact_scenarios_without_inventing_numeric_totals(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        c['ensemble']={'components':[{'family':'history','projection':39}]}
        with patch.object(ai.httpx,'Client') as client:
            response=client.return_value.__enter__.return_value.post.return_value
            response.json.return_value={'message':{'content':'[1,0]'},'prompt_eval_count':100,'eval_count':5}
            answers=ai.request_batch([c,c])
            self.assertEqual([a['expected_total'] for a in answers],[39,42])
            self.assertEqual(answers[0]['outlook'],'under')
            self.assertEqual(answers[1]['outlook'],'over')
            self.assertEqual(answers[0]['analysis_mode'],'verified_scenario_selection')
            for invalid in ('[102,0]','[true,0]','[0]'):
                response.json.return_value={'message':{'content':invalid}}
                with self.assertRaises(ValueError):ai.request_batch([c,c])

    def test_signal_queue_is_fifo_and_fresh_background_cannot_jump_it(self):
        now=time.time();c=ai.make_context(self.event,self.rows,self.stamp)
        with patch.object(ai,'_INPUTS',{'older':{**c,'source_time':now-70},'newer':c,'background':c}),\
             patch.object(ai,'_SIGNALLED',{'older':now-10,'newer':now-1}),patch.object(ai,'_RESULTS',{}),\
             patch.object(ai,'_ATTEMPTS',{}),patch.object(ai,'_RETRY_AT',{}):
            self.assertEqual([k for k,_ in ai.eligible_queue(now)],['older','newer','background'])

    def setUp(self):
        seen=patch.object(ai,'_SIGNAL_IDENTITIES',{})
        seen.start();self.addCleanup(seen.stop)
        self.event={'id':'one','period':2,'period_count':4,'period_length_seconds':600,
            'period_remaining_seconds':300,'score':[30,35],'clock':'05:00','timer_semantics_verified':True}
        self.rows=[{'event_id':'one','decision':{'target':'quarter','period':2,'line':40.5,'pOver':.6,'pUnder':.4},
            'prediction':{'current':20,'center':42,'interval80':[35,49]}}]
        self.stamp=datetime.fromtimestamp(time.time()-.01,timezone.utc).isoformat()

    def test_exact_period_and_fresh_verified_inputs(self):
        self.assertEqual(ai.make_context(self.event,self.rows,self.stamp)['current_period_points'],20)
        for field in ('timer_semantics_verified','score'):
            e=dict(self.event);e.pop(field)
            self.assertIsNone(ai.make_context(e,self.rows,self.stamp))
        self.assertIsNone(ai.make_context(self.event,self.rows,'2000-01-01T00:00:00+00:00'))
        self.rows[0]['decision']['period']=1
        self.assertIsNone(ai.make_context(self.event,self.rows,self.stamp))

    def test_server_statistics_eligibility_reaches_ai_without_unknown_or_rejected_rows(self):
        self.event['external_statistics']=[{'metric_key':'turnovers','home':0,'away':2,'calculation_eligible':True},
            {'metric_key':'fouls','home':4,'away':5,'calculation_eligible':False,'eligible_for_calculation':True},
            {'metric_key':'assists','home':3,'away':4}]
        c=ai.make_context(self.event,self.rows,self.stamp)
        self.assertEqual(len(c['statistics']),1)
        self.assertEqual(c['statistics'][0]['home'],0)
        self.assertEqual(c['statistics'][0]['metric_key'],'turnovers')

    def test_verified_clock_can_fill_missing_normalized_seconds(self):
        self.event.pop('period_remaining_seconds')
        self.assertEqual(ai.make_context(self.event,self.rows,self.stamp)['remaining_seconds'],300)

    def test_delayed_snapshot_is_usable_but_expired_or_future_is_not(self):
        delayed=datetime.fromtimestamp(time.time()-120,timezone.utc).isoformat()
        self.assertIsNotNone(ai.make_context(self.event,self.rows,delayed))
        for seconds in (-181,10):
            stamp=datetime.fromtimestamp(time.time()+seconds,timezone.utc).isoformat()
            self.assertIsNone(ai.make_context(self.event,self.rows,stamp))

    def test_delayed_cached_direction_is_labelled_and_not_confirmation(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        record={'status':'shadow','period':2,'score':self.event['score'],'source_time':time.time()-120,
            'line':40.5,'outlook':'under','expected_total':39}
        with patch.object(ai,'_INPUTS',{'one':c}),patch.object(ai,'_RESULTS',{'one':record}):
            result=ai.for_signal({'event':'one','signal':{'period':2}})
        self.assertEqual(result['outlook'],'under')
        self.assertTrue(result['stale'])
        self.assertGreaterEqual(result['age_seconds'],120)
        with patch.object(ai,'_RESULTS',{'one':{**record,'period':1}}):
            self.assertEqual(ai.for_signal({'event':'one','signal':{'period':2}})['status'],'pending')

    def test_no_market_does_not_block_score_time_forecast(self):
        self.event['period_scores']=[[20,18],[10,17]]
        c=ai.make_context(self.event,[],self.stamp)
        self.assertEqual(c['current_period_points'],27)
        self.assertIsNone(c['line'])
        self.event['period_scores'][1]=[10,18]
        reason={};self.assertIsNone(ai.make_context(self.event,[],self.stamp,reason))
        self.assertEqual(reason['reason'],'period_score_conflict')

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

    def test_current_score_is_not_a_final_period_projection(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        answer=ai.validate({'expected_total':20,'outlook':'under','summary':'Review','risks':[]},c)
        self.assertIsNone(answer['expected_total'])
        self.assertEqual(answer['outlook'],'unclear')
        self.assertIn(ai.RISK_LABELS['insufficient_context'],answer['risks'])

    def test_completed_periods_supply_explicit_scoring_context_without_a_market(self):
        e={**self.event,'period':3,'period_remaining_seconds':600,'clock':'10:00','score':[25,24],
            'period_scores':[[11,15],[14,9],[0,0]]}
        c=ai.make_context(e,[],self.stamp)
        self.assertEqual(c['completed_period_reference'],{'periods':2,'mean_total':24.5})
        answer=ai.validate({'expected_total':25,'outlook':'unclear','summary':'Review','risks':['missing_shots']},c)
        self.assertEqual(answer['expected_total'],25)

    def test_early_hot_and_cold_starts_require_an_independent_anchor(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        c.update(remaining_seconds=540,current_period_points=0,base={},learned={},historical_variant={})
        value={'expected_total':38,'outlook':'under','summary':'Review','risks':[]}
        self.assertIsNone(ai.validate(value,c)['expected_total'])
        c['current_period_points']=20
        self.assertIsNone(ai.validate(value,c)['expected_total'])
        c['base']={'center':42}
        self.assertEqual(ai.validate(value,c)['expected_total'],38)

    def test_stale_ai_does_not_confirm_main_signal(self):
        text=ai.telegram_line({'signal':{'period':2,'line':40.5,'direction':'ТМ'},
            'ai_at_send':{'status':'shadow','period':2,'line':40.5,'outlook':'under','expected_total':39,'stale':True}})
        self.assertNotIn('совпадает',text)
        self.assertIn('оценка по предыдущему снимку',text)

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

    def test_selected_match_does_not_starve_unseen_matches(self):
        c={'period_length_seconds':600,'remaining_seconds':300}
        now=time.time()
        with patch.object(ai,'_SELECTED',('selected',now)),patch.object(ai,'_ATTEMPTS',{'selected':now-40}),patch.object(ai,'_SIGNALLED',{}):
            self.assertLess(ai.queue_rank(('other',c),now),ai.queue_rank(('selected',c),now))

    def test_statistic_timestamp_alone_does_not_trigger_another_inference(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        c['statistics']=[{'metric_key':'turnovers','home':2,'away':1,'observed_at_utc':'one'}]
        before=ai.signature(c);c['statistics'][0]['observed_at_utc']='two'
        self.assertEqual(before,ai.signature(c))

    def test_request_includes_confirmed_feedback_without_changing_probability(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        c['history']['teams']=[{'name':'A','participant_id':'a','games':[{'start_time':100,
            'participants':[{'id':'a','points':{'1':20}},{'id':'b','points':{'1':18}}]}]}]
        feedback={'cases':[{'expected':45,'actual':43,'error':-2}],'mode':'bounded_outcome_feedback_not_weight_training'}
        with patch.object(ai.experience,'feedback',return_value=feedback),patch.object(ai.httpx,'Client') as client:
            response=client.return_value.__enter__.return_value.post.return_value
            response.json.return_value={'message':{'content':json.dumps({'expected_total':39,'risks':[]})},'done_reason':'stop','eval_count':20,'eval_duration':2000000000}
            result=ai.request(c)
            payload=client.return_value.__enter__.return_value.post.call_args.kwargs['json']
            self.assertEqual(json.loads(payload['messages'][1]['content'])['outcome_feedback'],feedback)
            sent=json.loads(payload['messages'][1]['content'])
            self.assertEqual(sent['history_period_scores'][0]['participant_id'],'a')
            self.assertEqual(sent['history_period_scores'][0]['games'][0][1][0][0],'a')
            self.assertIn('source_age_seconds',sent)
            self.assertEqual(result['experience_cases_used'],1)
            self.assertNotIn('probability',result)
            self.assertEqual(set(payload['format']['properties']),{'expected_total','risks'})
            self.assertEqual(result['outlook'],'under')
            self.assertEqual(ai._STATUS['response_mode'],'numeric_compact_v2')

    def test_long_waiting_first_answer_precedes_repeated_refresh(self):
        now=time.time();c={'period':2,'period_length_seconds':600,'remaining_seconds':300}
        with patch.object(ai,'_SELECTED',('',0)),patch.object(ai,'_SIGNALLED',{}),\
             patch.object(ai,'_RESULTS',{'refresh':{'period':2}}),\
             patch.object(ai,'_QUEUED_AT',{'new':now-200,'refresh':now-30}),\
             patch.object(ai,'_ATTEMPTS',{'refresh':now-1000}):
            self.assertLess(ai.queue_rank(('new',c),now),ai.queue_rank(('refresh',c),now))

    def test_running_match_is_first_in_displayed_queue(self):
        now=time.time();c=ai.make_context(self.event,self.rows,self.stamp)
        with patch.object(ai,'_INPUTS',{'one':c,'other':dict(c)}),patch.object(ai,'_ATTEMPTS',{}),\
             patch.object(ai,'_FINGERPRINTS',{}),patch.object(ai,'_RETRY_AT',{}),\
             patch.object(ai,'_STATUS',{'state':'analyzing','event_id':'one','request_started_at':now-10}),\
             patch.object(ai,'_DURATIONS',[30]):
            self.assertEqual(ai.queue_info('one')['position'],1)
            self.assertEqual(ai.queue_info('one')['estimated_wait_seconds'],0)
            self.assertEqual(ai.queue_info('other')['position'],2)
            self.assertAlmostEqual(ai.queue_info('other')['estimated_wait_seconds'],20,delta=1)

    def test_request_keeps_model_numbers_but_excludes_ui_explanations_and_votes(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        c.update(learned={'status':'shadow','center':41.3,'reason':'long UI explanation'},
            ensemble={'policy':'implementation detail','components':[{'family':'tempo','projection':42,'weight':1,'label':'UI label'}]},
            agents={'votes':{'support':20}})
        with patch.object(ai.httpx,'Client') as client,patch.object(ai.experience,'feedback',return_value={}):
            client.return_value.__enter__.return_value.post.return_value.json.return_value={
                'message':{'content':json.dumps({'expected_total':39,'risks':[]})}}
            ai.request(c)
            sent=json.loads(client.return_value.__enter__.return_value.post.call_args.kwargs['json']['messages'][1]['content'])
            self.assertEqual(sent['learned']['center'],41.3)
            self.assertEqual(sent['ensemble']['components'],[{'family':'tempo','projection':42,'weight':1}])
            for key in ('agents','source_time','event_id'):
                self.assertNotIn(key,sent)
            self.assertNotIn('reason',sent['learned'])

    def test_tabular_history_preserves_every_participant_period_and_unknown(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        c['history']['teams']=[{'name':'A','participant_id':'a','games':[{'start_time':100,
            'participants':[{'id':'a','points':{'22':'0','23':'18','match':'72'}},
                            {'id':'b','points':{'22':'12','match':'61'}}]}]}]
        with patch.object(ai.httpx,'Client') as client,patch.object(ai.experience,'feedback',return_value={}):
            client.return_value.__enter__.return_value.post.return_value.json.return_value={
                'message':{'content':json.dumps({'expected_total':39,'risks':[]})}}
            ai.request(c)
            sent=json.loads(client.return_value.__enter__.return_value.post.call_args.kwargs['json']['messages'][1]['content'])
            history=sent['history_period_scores'][0]
            self.assertEqual(history['game_columns'],['start_time','participants'])
            self.assertEqual(history['participant_columns'],['id','points_by_stage'])
            self.assertEqual(history['stages'],['22','23','match'])
            self.assertEqual(history['games'],[[100,[['a',['0','18','72']],['b',['12',None,'61']]]]])

    def test_numeric_schema_requires_a_number_when_core_context_is_ready(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        with patch.object(ai.httpx,'Client') as client:
            response=client.return_value.__enter__.return_value.post.return_value
            response.json.return_value={'message':{'content':json.dumps({'expected_total':None,'risks':[]})}}
            with self.assertRaisesRegex(ValueError,'numeric_answer_missing'):ai.request(c)
            sent=client.return_value.__enter__.return_value.post.call_args.kwargs['json']
            self.assertEqual(sent['format']['properties']['expected_total'],{'type':'number'})
        self.assertIn('null',ai.SCHEMA['properties']['expected_total']['type'])

    def test_period_change_clears_previous_answer_and_cooldown(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        with patch.dict(os.environ,{'PARI_LOCAL_MODE':'1'}),patch.object(ai,'_INPUTS',{'one':{**c,'period':1}}),\
             patch.object(ai,'_RESULTS',{'one':{'period':1}}),patch.object(ai,'_ATTEMPTS',{'one':time.time()}),\
             patch.object(ai,'_FINGERPRINTS',{'one':'old'}):
            ai.submit({'events':[self.event],'checked_at_utc':self.stamp},{'evaluations':self.rows})
            self.assertNotIn('one',ai._RESULTS)
            self.assertNotIn('one',ai._ATTEMPTS)
            data={'events':[dict(self.event)]};ai.attach(data)
            self.assertNotIn('local_ai_review',data['events'][0])

    def test_sent_signal_has_priority_and_keeps_its_exact_line(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        with patch.object(ai,'_INPUTS',{'one':c,'other':dict(c)}),patch.object(ai,'_SIGNALLED',{}),\
             patch.object(ai,'_SIGNAL_TARGETS',{}),patch.object(ai,'_ATTEMPTS',{'other':time.time()-1000}):
            ai.prioritize_signal({'event':'one','signal':{'period':2,'line':44.5}})
            self.assertEqual(ai._INPUTS['one']['line'],44.5)
            self.assertLess(ai.queue_rank(('one',c),time.time()),ai.queue_rank(('other',c),time.time()))

    def test_quote_update_never_renews_signal_priority_or_replaces_entry_line(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        with patch.object(ai,'_INPUTS',{'one':c}),patch.object(ai,'_SIGNALLED',{}),\
             patch.object(ai,'_SIGNAL_TARGETS',{}):
            card={'event':'one','signal':{'target':'quarter','period':2,'line':44.5}}
            self.assertTrue(ai.prioritize_signal(card))
            priority=ai._SIGNALLED['one']
            ai.clear_signal_priority('one')
            self.assertFalse(ai.prioritize_signal({**card,'signal':{**card['signal'],'line':45.5,'direction':'under'}}))
            self.assertNotIn('one',ai._SIGNALLED)
            self.assertEqual(c['line'],44.5)
            self.assertTrue(ai.prioritize_signal({**card,'signal':{**card['signal'],'period':3}}))
            self.assertGreaterEqual(ai._SIGNALLED['one'],priority)

    def test_regular_refresh_waits_two_minutes_but_new_signal_can_advance(self):
        now=time.time();c=ai.make_context(self.event,self.rows,self.stamp)
        with patch.object(ai,'_INPUTS',{'one':c}),patch.object(ai,'_RESULTS',{'one':{'period':2}}),\
             patch.object(ai,'_ATTEMPTS',{'one':now-20}),patch.object(ai,'_SIGNALLED',{}),\
             patch.object(ai,'_RETRY_AT',{}):
            self.assertEqual(ai.eligible_queue(now),[])
            ai._ATTEMPTS['one']=now-121
            self.assertEqual([k for k,_ in ai.eligible_queue(now)],['one'])
            ai._ATTEMPTS['one']=now-20;ai._SIGNALLED['one']=now
            self.assertEqual([k for k,_ in ai.eligible_queue(now)],['one'])

    def test_old_message_update_only_reads_cache(self):
        with patch.object(ai,'prioritize_signal') as prioritize:
            ai.for_signal({'event':'one','signal':{'period':2}},prioritize=False)
            prioritize.assert_not_called()

    def test_compact_statistics_preserve_confirmed_zero_and_timeline_offsets(self):
        c=ai.make_context(self.event,self.rows,self.stamp)
        c['statistics']=[{'metric_key':'turnovers','home':0,'away':1,'period':2}]
        c['recent_snapshots']=[{'period':2,'clock':'05:05','score':[30,35],
            'captured_at':datetime.fromtimestamp(c['source_time']-5,timezone.utc).isoformat()}]
        with patch.object(ai.httpx,'Client') as client,patch.object(ai.experience,'feedback',return_value={'cases':[]}):
            client.return_value.__enter__.return_value.post.return_value.json.return_value={
                'message':{'content':json.dumps({'expected_total':39,'risks':[]})}}
            ai.request(c)
            sent=json.loads(client.return_value.__enter__.return_value.post.call_args.kwargs['json']['messages'][1]['content'])
            self.assertEqual(sent['statistics']['metrics'],['turnovers'])
            self.assertEqual(sent['statistics']['rows'][0],[0,0,1,2])
            self.assertEqual(sent['recent_snapshots']['rows'][0][-1],-5)
