import sys,re,json
p=sys.argv[1]
s=open(p,encoding='utf-8',errors='replace').read()
# find escaped entries arrays
for m in re.finditer(r'\\"entries\\":\[', s):
    i=m.end()-1; depth=0; j=i
    while j<len(s):
        c=s[j]
        if c=='[': depth+=1
        elif c==']':
            depth-=1
            if depth==0: break
        j+=1
    raw=s[i:j+1]
    try:
        arr=json.loads(json.loads('"'+raw+'"'))
    except Exception as e:
        print('ERR',e, raw[:100]); continue
    print('entries@',i,'n',len(arr))
    for e in arr[:40]:
        print('  ',{k:v for k,v in e.items() if k not in('contaminationMessage','company','deprecated','isNew','new')})
