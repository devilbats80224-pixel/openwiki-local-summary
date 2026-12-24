"""Stock launcher integration contract, using only synthetic requests."""
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

CODE=Path(__file__).resolve().parents[1]
BIND=runpy.run_path(str(CODE/"reader_scope.py"))["bind_stock_reader"]
STOCK=b"""from pathlib import Path
import json, subprocess, sys
here=Path(__file__).resolve().parent
repo=here/'mirror'
def send(stream,obj):
    stream.write(json.dumps(obj)+'\\n')
    stream.flush()
child=subprocess.Popen([sys.executable,str(here/'native.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
try:
    for raw in sys.stdin:
        q=json.loads(raw)
        if q['method']=='tools/call':
            params=q['params']
            args=params['arguments']
            if set(args)&{'root','workspace','wiki'}:
                send(sys.stdout,{'id':q['id'],'error':{'code':-32602}})
                continue
            q['params']['arguments']={**args,'root':str(repo)}
        send(child.stdin,q)
        send(sys.stdout,json.loads(child.stdout.readline()))
finally:
    child.terminate();child.wait()
"""
NATIVE="""import json,sys
from pathlib import Path
for line in sys.stdin:
    q=json.loads(line); p=q.get('params',{}); args=p.get('arguments',{})
    response={'jsonrpc':'2.0','id':q['id']}
    if q['method']=='ping': response['result']={}
    else:
        assert args['root']==str(Path(__file__).resolve().parent/'mirror')
        if args.get('query')=='error':
            response['error']={'message':'untrusted native error with stale text'}
        elif args.get('query')=='bad-shape':
            response['result']={'structuredContent':{'unsafe':'stale text'}}
        elif p['name']=='openwiki_search':
            rows=[{'kind':'x','ref':[page],'content':text} for page,text in [
                ('openwiki/summary-aabbccddeeff0011.md','stale text'),
                ('openwiki/aabbccddeeff0011.md','raw text')]]
            response['result']={'structuredContent':{'results':rows},
                                'content':[{'type':'text','text':'stale text'}]}
        else: response['result']={'content':[{'type':'text','text':'{"raw":"raw text"}'}]}
    print(json.dumps(response),flush=True)
"""


class Binding(unittest.TestCase):
    def test_explicit_extract_route_and_stale_filter(self):
        scope=runpy.run_path(str(CODE/'reader_scope.py'))
        guard=scope['guard_call']
        raw='openwiki/aabbccddeeff0011.md'
        model='openwiki/summary-aabbccddeeff0011.md'
        extract='openwiki/source-extract-aabbccddeeff0011.md'
        rows=[{'kind':'x','ref':[raw],'content':'raw'}, {'kind':'x','ref':[model],'content':'model'}, {'kind':'x','ref':[extract],'content':'extract'}]
        def call(op,args):
            return {'results':rows} if op=='search' else {'ok':True}
        self.assertEqual(guard(call,'read',{'page':extract},lambda:{extract}),{'ok':True})
        self.assertEqual(guard(call,'read',{'page':extract},lambda:set()),{'status':'withheld_stale_summary'})
        self.assertEqual(guard(call,'search',{},lambda:{model})['results'],rows[:2])
        self.assertEqual(guard(call,'search',{},lambda:{extract})['results'],[rows[0],rows[2]])
        def unsafe(op,args):return {'results':[{'kind':'x','ref':['openwiki/source-extract-other.md'],'content':'unsafe'}]}
        with self.assertRaises(ValueError):guard(unsafe,'search',{},lambda:{extract})

    def test_pinned_stock_dispatch_preserves_raw_and_withholds_stale_and_errors(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'native.py').write_text(NATIVE)
            shutil.copy(CODE/'reader_scope.py',root/'reader_scope.py')
            (root/'publish.py').write_text(
                "from pathlib import Path\nREPO=Path(__file__).parent/'mirror'\n"
                "def current_summary_pages():raise ValueError('broken freshness receipt')\n")
            pin=hashlib.sha256(STOCK).hexdigest()
            with self.assertRaisesRegex(ValueError,'READER_HASH'):
                BIND(STOCK,'a'*64,root)
            modified=STOCK.replace(b'root\':str(repo)',b'root\': str(repo)')
            with self.assertRaisesRegex(ValueError,'STOCK_MISMATCH'):
                BIND(modified,hashlib.sha256(modified).hexdigest(),root)
            path=root/'reader.py'
            path.write_bytes(BIND(STOCK,pin,root))
            def q(id,tool,args):
                return json.dumps(dict(jsonrpc='2.0',id=id,method='tools/call',
                                       params=dict(name=tool,arguments=args)))
            requests=[json.dumps(dict(id=0,method='ping')),
                      q(1,'openwiki_search',{'query':'normal'}),
                      q(2,'openwiki_read',{'page':'openwiki/summary-aabbccddeeff0011.md'}),
                      q(3,'openwiki_read',{'page':'openwiki/aabbccddeeff0011.md'}),
                      q(4,'openwiki_search',{'query':'error'}),
                      q(5,'openwiki_search',{'query':'bad-shape'}),
                      q(6,'openwiki_search',{'root':'outside'}),
                      q(7,'openwiki_write',{})]
            p=subprocess.run([sys.executable,'-I','-B',str(path)],input='\n'.join(requests)+'\n',
                text=True,capture_output=True,check=True,timeout=12)
            data=[json.loads(line) for line in p.stdout.splitlines()]
            self.assertEqual([r['id'] for r in data],list(range(8)))
            self.assertNotIn('stale text',p.stdout)
            self.assertEqual(data[0]['result'],{})
            answer=data[1]['result']
            view=answer['structuredContent']
            self.assertEqual([row['content'] for row in view['results']],['raw text'])
            self.assertEqual(json.loads(answer['content'][0]['text']),view)
            self.assertEqual(data[2]['result']['structuredContent'],{'status':'withheld_stale_summary'})
            self.assertEqual(data[3]['result']['structuredContent'],{'raw':'raw text'})
            self.assertEqual([r['error']['code'] for r in data[4:]],[-32603,-32603,-32602,-32603])
