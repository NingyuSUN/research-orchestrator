import sys,re,html
# usage: html2text.py <file> -> prints visible text with raw char offsets every chunk
s=open(sys.argv[1],encoding='utf-8',errors='replace').read()
s2=re.sub(r'(?is)<(script|style)\b.*?</\1>', lambda m:' '*len(m.group(0)), s)
out=[]
for m in re.finditer(r'>([^<>]+)<', s2):
    t=html.unescape(m.group(1)).strip()
    if t: out.append(f'@{m.start(1)}\t{t}')
print('\n'.join(out))
