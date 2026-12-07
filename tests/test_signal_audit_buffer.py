import unittest
from unittest.mock import patch
import signal_audit_buffer as b


class AuditBufferTests(unittest.TestCase):
    def setUp(self):
        self.p = patch.object(b, '_STATE', {'schema':1,'generation':0,'started_at':0,'events':{},'last_completed':None})
        self.p.start()
        self.addCleanup(self.p.stop)
        self.cache=patch.object(b,'_LATEST',{})
        self.cache.start();self.addCleanup(self.cache.stop)

    def test_limit_and_checkpoint(self):
        for i in range(10): self.assertTrue(b.select(str(i), {'score':[1,2]}))
        self.assertFalse(b.select('11'))
        state=b.export_state()
        self.assertEqual(len(state['events']),10)
        self.assertTrue(state['events']['0']['snapshots'])
        with self.assertRaises(ValueError): b.acknowledge(0,'commit','a'*64)

    def test_clear_requires_finished_batch_and_is_idempotent(self):
        for i in range(10): b.select(str(i))
        for item in b._STATE['events'].values(): item['complete']=True
        receipt=b.acknowledge(0,'commit','a'*64)
        self.assertEqual(b.status()['selected'],0)
        self.assertEqual(b.acknowledge(0,'commit','a'*64),receipt)
        self.assertEqual(b.status()['generation'],1)

    def test_old_checkpoint_cannot_restore_cleared_batch(self):
        b.select('a');old=b.export_state()
        b._STATE.update(generation=1,events={})
        b.import_state(old)
        self.assertEqual(b.status()['selected'],0)

    def test_size_cap_is_visible(self):
        b.select('a')
        with patch.object(b,'MAX_EVENT_BYTES',1): b.observe([{'id':'a','score':[1,2]}])
        self.assertEqual(b.status()['capture_limited'],1)

    def test_restart_restores_snapshots(self):
        b.select('a', {'score':[10,12], 'clock':'05:00'})
        checkpoint=b.export_state()
        b._STATE.update(events={})
        b.import_state(checkpoint)
        self.assertEqual(b.status()['selected'],1)
        self.assertEqual(b.export_state()['events']['a']['snapshots'],checkpoint['events']['a']['snapshots'])

    def test_completed_quarter_targets_ready_without_whole_game_final(self):
        b.select('a')
        b.update_results([{'payload':{'event':'a'},'result':{'state':'won','evidence':{'basis':'primary_completed_period'}}}])
        self.assertEqual(b.status()['complete'],1)
        self.assertEqual(b.status()['match_finals'],0)
        b.update_results([{'payload':{'event':'a'},'result':None}])
        self.assertEqual(b.status()['complete'],0)

    def test_delta_preserves_every_field_and_survives_restart(self):
        import random
        stable=''.join(random.Random(7).choices('abcdef0123456789',k=8000))
        b.select('a',{'score':[1,2],'stable_context':stable,'old_field':True})
        b.observe([{'id':'a','score':[2,2],'stable_context':stable,'new_field':{'attempts':[4,5]}}])
        state=b.export_state()
        self.assertEqual(state['events']['a']['snapshots'][-1]['encoding'],'top-level-delta-v1')
        b._LATEST.clear()
        snapshots=list(b.iter_snapshots('a'))
        self.assertEqual(snapshots[0]['event']['old_field'],True)
        self.assertNotIn('old_field',snapshots[1]['event'])
        self.assertEqual(snapshots[1]['event']['new_field'],{'attempts':[4,5]})
        self.assertEqual(b.latest_snapshot('a')['score'],[2,2])
