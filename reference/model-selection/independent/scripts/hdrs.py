import csv,os,sys
D='/mnt/g/projects/research-orchestrator/reference/model-selection/independent/raw/epoch_benchmark_data'
csv.field_size_limit(10**9)
for fn in sys.argv[1:]:
    rows=list(csv.reader(open(os.path.join(D,fn+'.csv'),newline='',encoding='utf-8')))
    h=rows[0]
    ex=[r for r in rows[1:] if r and ('fable-5-2' in r[0] or 'gpt-6.2' in r[0] or 'opus-5-5' in r[0])][:1] or rows[1:2]
    print('==',fn,len(rows)-1)
    for k,v in zip(h,ex[0]):
        if k in('Country','Training compute (FLOP)','Training compute notes','Organization','Log viewer','Logs','id'): continue
        print('   ',k,'=',v[:110].replace('\n',' '))
