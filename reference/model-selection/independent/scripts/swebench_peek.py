import json,re,sys
d=json.load(open(sys.argv[1],encoding='utf-8'))
pat=re.compile(r'fable|gpt-?6|gemini[- ]4|opus[- ]5|sonnet[- ]5|haiku[- ]5|3\.8',re.I)
for lb in d['leaderboards']:
    rs=lb['results']
    print('==',lb['name'],len(rs), 'keys',list(rs[0].keys())[:14])
    rs2=sorted(rs,key=lambda r:-(r.get('resolved') or 0))
    dates=sorted([r.get('date','') for r in rs])
    print('   latest dates',dates[-3:])
    for i,r in enumerate(rs2):
        if i<2 or pat.search(r.get('name','')+' '+str(r.get('tags',''))):
            print('  ',i+1,r.get('name'),r.get('resolved'),r.get('date'),str(r.get('tags'))[:200])
