import json, tempfile, subprocess, pathlib, itertools
P=pathlib.Path
f=json.loads(P('facts.json').read_text())
a,h,g,z=f['nodes']
ok=f['calls']
with tempfile.TemporaryDirectory() as t:
    tmp=P(t)
    def run(calls,code,mem=None,**kw):
        (tmp/'f').write_text(json.dumps({**f,'calls':calls,**kw}))
        cmd=['./archguard','check' if mem is None else 'context','--contract','contract.json','--facts',tmp/'f']
        if mem is not None:
            (tmp/'m').write_text(json.dumps(mem))
            cmd+=['--memory',tmp/'m']
        p=subprocess.run(cmd+['--json'],capture_output=True,text=True)
        assert p.returncode==code,(p.stdout,p.stderr,calls)
        return json.loads(p.stdout)
    run(ok,0)
    run([[a,z]],1)
    bypass=[[a,h],[h,z]]
    for calls in (bypass,ok+bypass):
        assert run(calls,1)['issues'][0]['path']==[a,h,z]
    assert run([],1)['issues'][0]['kind']=='R2'
    run(ok,2,gaps=['dynamic'])
    run(ok+bypass,1,gaps=['dynamic'])
    run(ok,2,nodes=[a,g,z],gaps=['incomplete'])
    run([],2,nodes=[a,z])
    run([[a,'bad']],3)
    print('A-E, gaps and malformed input OK')
    m=json.loads(P('memory.json').read_text())
    for name,deps in [('loop',['loop']),('broken',['absent']),('x',['y']),('y',['x'])]:
        m.append(dict(m[0],id=name,requires=deps))
    m.extend([dict(m[0],id='guess',state='inferred'),dict(m[0],id='other',cap='other')])
    assert [r['id'] for r in run(ok,0,m)['context']['memory']]==['policy','check']
    assert run(ok,0,m,revision='r3')['context']['memory']==[]
    assert 'context' not in run(bypass,1,m)
    print('memory filters and verification gate OK')
    src=tmp/'bad.ml'
    src.write_text('let bad (x:Kernel.raw Kernel.snapshot) = Kernel.context x')
    p=subprocess.run(['ocamlc','-I','+yojson','-I','.', '-c',src],capture_output=True,text=True)
    assert p.returncode and 'Kernel.verified' in p.stderr and 'Kernel.raw' in p.stderr,p.stderr
    print('negative compilation OK')
    edges=list(itertools.permutations([a,g,z],2))
    for mask in range(64):
        calls=[e for i,e in enumerate(edges) if mask>>i&1]
        valid=(a,z) not in calls and (a,g) in calls and (g,z) in calls
        run(calls,0 if valid else 1)
    print('all 64 three-node directed graphs without self-loops OK')
