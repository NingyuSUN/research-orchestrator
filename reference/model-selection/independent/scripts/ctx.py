import sys,re
# usage: ctx.py <file> <regex> [width] [max]
p=sys.argv[1]; pat=re.compile(sys.argv[2], re.I); w=int(sys.argv[3]) if len(sys.argv)>3 else 150; mx=int(sys.argv[4]) if len(sys.argv)>4 else 20
s=open(p,encoding='utf-8',errors='replace').read()
n=0
last=-10**9
for m in pat.finditer(s):
    if m.start()-last < w: continue
    last=m.start()
    a=max(0,m.start()-w); b=min(len(s),m.end()+w)
    print(f'@{m.start()}: '+s[a:b].replace('\n','\n'))
    n+=1
    if n>=mx: break
print('total matches',len(pat.findall(s)), 'len',len(s))
