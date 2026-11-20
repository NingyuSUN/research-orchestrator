import csv, sys, os, re, io
D='/mnt/g/projects/research-orchestrator/reference/model-selection/independent/raw/epoch_benchmark_data'
pat=re.compile(r'fable|mythos-5|opus-5|sonnet-5|haiku-5|gpt-6|gemini-4|gemini-3[.-]8', re.I)
csv.field_size_limit(10**9)
for fn in sorted(os.listdir(D)):
    if not fn.endswith('.csv'): continue
    p=os.path.join(D,fn)
    with open(p, newline='', encoding='utf-8') as f:
        rows=list(csv.reader(f))
    hdr=rows[0]
    hits=[(i,r) for i,r in enumerate(rows[1:],start=2) if r and pat.search(r[0])]
    if not hits: continue
    print('==',fn,'rows',len(rows)-1,'| hdr:',hdr[:4])
    for i,r in hits:
        print('  rec',i,'|',' | '.join(x[:28] for x in r[:4]))
