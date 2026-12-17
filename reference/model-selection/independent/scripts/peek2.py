import re,json,os,sys
from pathlib import Path

R = str(Path(__file__).resolve().parent.parent / "raw") + os.sep
def rsc(p):
    s=open(R+p,encoding='utf-8',errors='replace').read()
    return s
def grab_array(s,key):
    out=[]
    for m in re.finditer(r'\\"'+key+r'\\":\[', s):
        i=m.end()-1; depth=0; j=i; instr=False
        while j<len(s):
            c=s[j]
            if c=='[': depth+=1
            elif c==']':
                depth-=1
                if depth==0: break
            j+=1
        raw=s[i:j+1]
        try: out.append((i,json.loads(json.loads('"'+raw+'"'))))
        except Exception as e: out.append((i,'ERR '+str(e)))
    return out
s=rsc('aa_leaderboards_models.html')
for off,arr in grab_array(s,'initialModels'):
    print('AA initialModels@',off, len(arr) if isinstance(arr,list) else arr)
    if isinstance(arr,list):
        for e in arr:
            if e['name'].startswith('Claude Fable 5.2') or e['name'].startswith('GPT-6.2 Astra') or 'Neon' in e['name']:
                print(json.dumps(e)[:1500])
s=rsc('tbench_leaderboard_2.html')
ids=re.findall(r'leaderboard_id\\":\\"([0-9a-f-]+)',s)
from collections import Counter
print(Counter(ids))
for k in ['entries','results','rows','data','initialData','leaderboard']:
    g=grab_array(s,k)
    print(k,[(o,len(a) if isinstance(a,list) else a[:60]) for o,a in g][:6])
i=s.find('leaderboard_id')
print(s[i-900:i+200])
