import gzip
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest


class LocalControlTests(unittest.TestCase):
    def test_ack_sends_valid_empty_checkpoint_and_report_receipt(self):
        captured=[]
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                captured.append(json.loads(gzip.decompress(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(200);self.end_headers()
                self.wfile.write(json.dumps({'schema':1,'rows':[],'audit_batch':{'generation':1,'events':{}}}).encode())
            def log_message(self,*args):pass
        server=HTTPServer(('127.0.0.1',0),Handler)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                root=Path(directory);(root/'scripts').mkdir();runtime=root/'.local-runtime';runtime.mkdir()
                source=(Path(__file__).resolve().parents[1]/'scripts'/'local_control.py').read_text(encoding='utf-8')
                script=root/'scripts'/'local_control.py'
                script.write_text(source.replace('127.0.0.1:8765',f'127.0.0.1:{server.server_port}'),encoding='utf-8')
                (runtime/'settings.json').write_text(json.dumps({'SIGNAL_CHAT_ID':'test-owner','SIGNAL_BOT_TOKEN':'test-only'}))
                report=root/'report.md';report.write_text('reviewed report')
                result=subprocess.run([sys.executable,str(script),'ack','--generation','0','--commit','verified','--report',str(report)],capture_output=True,text=True,timeout=10)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(captured[0]['state']['schema'],1)
                self.assertEqual(captured[0]['state']['rows'],[])
                self.assertEqual(captured[0]['state']['audit_ack']['generation'],0)
                self.assertEqual(len(captured[0]['state']['audit_ack']['report_digest']),64)
                self.assertTrue((runtime/'lifecycle.json.gz').is_file())
        finally:
            server.shutdown();server.server_close();worker.join(timeout=2)
