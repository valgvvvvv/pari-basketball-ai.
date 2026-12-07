import copy
import unittest
from signal_results import ssis_final_evidence


class OfficialFinalTests(unittest.TestCase):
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
