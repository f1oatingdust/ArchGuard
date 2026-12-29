import subprocess,json,pathlib
def run(name,expected,raw=None):
    if raw is None:
        raw=pathlib.Path('cases/'+name+'.out.json').read_text()
    p=subprocess.run(['./archguard','agent','contract.json','facts.json','memory.json','cases/'+name+'.in.json'],input=raw,text=True,capture_output=True,timeout=5)
    assert p.returncode==expected,(p.stdout,p.stderr)
    return json.loads(p.stdout)
for name,issues in [('safe',[]),('review',['R1','invalid_memory']),('stale',['invalid_memory']),('repair',[])]:
    result=run(name,int(bool(issues)))
    assert [i['kind'] for i in result['issues']]==issues and result['agrees']==(not issues)
    print(json.dumps(result,ensure_ascii=False))
raw=pathlib.Path('cases/safe.out.json').read_text()
for k in ['cap','revision','task']:
    assert run('safe',1,json.dumps(dict(json.loads(raw),**{k:'wrong'})))['issues'][0]['value']==k
for bad in ['{',raw.replace('{','{"claim":"pass",'),raw.replace('{','{"gaps":[],'),raw.replace('Disk.write','Unknown')]:
    run('safe',3,bad)
assert run('safe',0,raw.replace('"pass"','"block"'))['agrees']==False
print('8 protocol mutations OK')
