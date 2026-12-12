import copy
import unittest
from unittest.mock import patch
import signal_results
from signal_results import ssis_final_evidence


class OfficialFinalTests(unittest.TestCase):
    def test_pending_results_precede_old_reviews_without_starving_corrections(self):
        records=[{'payload':{'event':str(i)},'result':{'state':'won'}} for i in range(100)]
        records+=[{'payload':{'event':'pending'+str(i)},'result':None} for i in range(15)]
        with patch.object(signal_results,'_CURSOR',0),patch.object(signal_results,'_RECHECK_CURSOR',0):
            first=signal_results.select_result_events(records,set())
            second=signal_results.select_result_events(records,set())
        self.assertEqual(len(first),12)
        self.assertEqual(sum(i.startswith('pending') for i in first),10)
        self.assertEqual(len(set(first+second)&{'pending'+str(i) for i in range(15)}),15)

    def setUp(self):
        self.row={'payload':{'event':'42','origin':{'start_time':100,'period_count':4},'signal':{'target':'quarter','period':2}}}
        self.primary={'id':'42','team1':'A','team2':'B','period':2,'period_count':4,'period_scores':[[28,8],[17,6]],'score':[45,14]}
        self.link={'event_iid':'123','participant_ids':['a','b']}
        self.payload={'result':'OK','response':{'eventIid':'123','sport':'3','startTime':100,'participants':[
            {'id':identity,'name':{'rus':name},'stats':[{'kind':'1','value':code}]+[{'kind':'30','stage':stage,'value':str(value)} for stage,value in zip(['22','23','24','25',''],values)]}
            for identity,name,code,values in [('a','A','1',[28,23,22,17,90]),('b','B','2',[8,7,10,13,38])] ]}}

    def test_exact_link_and_complete_protocol(self):
        evidence=ssis_final_evidence(self.row,self.payload,self.primary,self.link)
        self.assertEqual(evidence['score'],[23,7])
        self.assertEqual(evidence['basis'],'primary_explicit_finished_protocol')

    def test_identity_time_final_code_and_sum_conflicts_reject(self):
        for field,value in [('eventIid','other'),('startTime',101),('sport','1')]:
            bad=copy.deepcopy(self.payload);bad['response'][field]=value
            self.assertIsNone(ssis_final_evidence(self.row,bad,self.primary,self.link))
        bad=copy.deepcopy(self.payload);bad['response']['participants'][0]['stats'][0]['value']='0'
        self.assertIsNone(ssis_final_evidence(self.row,bad,self.primary,self.link))
        bad=copy.deepcopy(self.payload);bad['response']['participants'][0]['stats'][-1]['value']='91'
        self.assertIsNone(ssis_final_evidence(self.row,bad,self.primary,self.link))
