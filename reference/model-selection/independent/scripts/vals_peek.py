import sys,re,html
s=open(sys.argv[1],encoding='utf-8',errors='replace').read()
m=re.search(r'<div id="benchmark-accessibility-table".*?</table>', s, re.S)
if not m: print('NO TABLE'); sys.exit()
t=m.group(0)
hdr=[html.unescape(re.sub('<[^>]+>','',x)).strip() for x in re.findall(r'<th scope="col">(.*?)</th>',t,re.S)]
print(hdr)
for r in re.finditer(r'<tr>(.*?)</tr>', t, re.S):
    cells=[html.unescape(re.sub('<[^>]+>','',x)).strip() for x in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', r.group(1), re.S)]
    href=re.search(r'href="/models/([^"]+)"', r.group(1))
    if cells and cells[0].isdigit(): print(m.start()+r.start(), cells, href.group(1) if href else '')
