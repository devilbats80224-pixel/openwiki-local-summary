"""Cross-process flock regression for the exact staged guarded MCP lane."""
import fcntl
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from test_reader_binding import STOCK

CODE=Path(__file__).resolve().parents[1]
SCOPE=runpy.run_path(str(CODE/'reader_scope.py'))
STOCK_LOCKED=STOCK.replace(b'import json, subprocess, sys',b'import json, subprocess, sys, fcntl, time').replace(
    b"repo=here/'mirror'\n",b"repo=here/'mirror'\n"+SCOPE['LIFETIME_LOCK'].encode())
NATIVE='''import json,sys,time
from pathlib import Path
root=Path(__file__).resolve().parent/'mirror'
for line in sys.stdin:
    q=json.loads(line); p=q.get('params',{}); args=p.get('arguments',{})
    if q['method']=='ping': result={}
    else:
        assert args['root']==str(root)
        if args.get('query')=='hold':
            (root/'started').touch()
            deadline=time.monotonic()+8
            while not (root/'release').exists() and time.monotonic()<deadline: time.sleep(.01)
        result={'structuredContent':{'results':[{'kind':'x','ref':['openwiki/aabbccddeeff0011.md'],'content':(root/'openwiki/aabbccddeeff0011.md').read_text()}]}}
    print(json.dumps({'jsonrpc':'2.0','id':q['id'],'result':result}),flush=True)
'''

class QueryLock(unittest.TestCase):
    def test_lifetime_red_query_scope_green_and_writer_active_denial(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d); repo=r/'mirror'; pages=repo/'openwiki'; pages.mkdir(parents=True)
            (pages/'quickstart.md').write_text('synthetic quickstart')
            page=pages/'aabbccddeeff0011.md'; page.write_text('old')
            (r/'native.py').write_text(NATIVE)
            shutil.copy(CODE/'reader_scope.py',r/'reader_scope.py')
            (r/'publish.py').write_text("from pathlib import Path\nREPO=Path(__file__).parent/'mirror'\ndef current_summary_pages():return set()\n")
            stock=SCOPE['bind_stock_reader'](STOCK_LOCKED,hashlib.sha256(STOCK_LOCKED).hexdigest(),r)
            pin=hashlib.sha256(stock).hexdigest(); transform=SCOPE['scope_bound_reader_lock']
            with self.assertRaisesRegex(ValueError,'READER_HASH'): transform(stock,'0'*64)
            altered=stock.replace(b'for retry in range(30)',b'for retry in range(31)')
            with self.assertRaisesRegex(ValueError,'STOCK_MISMATCH'): transform(altered,hashlib.sha256(altered).hexdigest())
            path=r/'reader.py'; lock=r/'mirror.lock'
            def start(data):
                path.write_bytes(data)
                p=subprocess.Popen([sys.executable,'-I','-B',str(path)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
                self.addCleanup(close,p)
                return p
            def close(p):
                if p.poll() is None:
                    p.stdin.close()
                    try:p.wait(timeout=5)
                    except subprocess.TimeoutExpired:p.kill();p.wait()
                if not p.stdout.closed:p.stdout.close()
            def request(p,i,query=None):
                q={'jsonrpc':'2.0','id':i,'method':'ping'} if query is None else {'jsonrpc':'2.0','id':i,'method':'tools/call','params':{'name':'openwiki_search','arguments':{'query':query}}}
                p.stdin.write(json.dumps(q)+'\n');p.stdin.flush()
            def response(p):
                import select
                self.assertTrue(select.select([p.stdout],[],[],10)[0],'reader response timeout')
                return json.loads(p.stdout.readline())
            def exclusive():
                fd=lock.open('a')
                try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except Exception:fd.close();raise
                return fd
            old=start(stock);request(old,0);self.assertEqual(response(old)['result'],{})
            with self.assertRaises(BlockingIOError):exclusive()
            close(old)
            candidate=transform(stock,pin);p=start(candidate)
            request(p,1);self.assertEqual(response(p)['result'],{})
            with exclusive():page.write_text('new')
            request(p,2,'normal');self.assertIn('new',json.dumps(response(p)))
            request(p,3,'hold');deadline=time.monotonic()+5
            while not (repo/'started').exists() and time.monotonic()<deadline:time.sleep(.01)
            self.assertTrue((repo/'started').exists())
            with self.assertRaises(BlockingIOError):exclusive()
            (repo/'release').touch();self.assertIn('new',json.dumps(response(p)))
            with exclusive():
                page.write_text('during-write')
                request(p,4,'normal');denied=response(p)
                self.assertEqual(denied['error']['code'],-32001)
                self.assertNotIn('during-write',json.dumps(denied))
                self.assertNotIn('result',denied)
                page.write_text('committed')
            request(p,5,'normal');answer=response(p)
            self.assertIn('committed',json.dumps(answer));self.assertNotIn('during-write',json.dumps(answer))
            with exclusive(): pass
            close(p)
