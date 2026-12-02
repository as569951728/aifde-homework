import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from server import Handler
from store import Store
from data import catalog


class LifecycleTests(unittest.TestCase):
    def test_shutdown_requires_local_header_and_refuses_active_work(self):
        with tempfile.TemporaryDirectory() as temp:
            server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
            server.store=Store(Path(temp)/'runs.sqlite')
            server.lab=SimpleNamespace(status=lambda:{'busy':False})
            server.jobs_lock=threading.Lock()
            server.stopping=False
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            def post(headers):
                conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
                try:
                    conn.request('POST','/api/shutdown','{}',headers)
                    res=conn.getresponse();return res.status,json.loads(res.read())
                finally:conn.close()
            try:
                self.assertEqual(post({})[0],403)
                case=catalog()[0]
                run=server.store.create_run(case['id'],case['prompt'],'active-run')
                headers={'X-FDE-Client':'acceptance-console','Content-Type':'application/json'}
                self.assertEqual(post(headers)[0],409)
                self.assertTrue(thread.is_alive())
                self.assertEqual(server.store.get(run['id'])['state'],'queued')
                server.store.fail(run['id'],'test task ended')
                self.assertEqual(post(headers)[0],202)
                thread.join(3)
                self.assertFalse(thread.is_alive())
                self.assertEqual(server.store.get(run['id'])['error'],'test task ended')
            finally:
                server.shutdown();server.server_close();thread.join(3)


if __name__=='__main__':unittest.main()
