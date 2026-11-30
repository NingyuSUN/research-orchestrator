"""paper_text.py — turn a cached paper PDF into text we can grep and read, once, next to the PDF. Accuracy first.

Per PDF writes, in the PDF's folder:
  <stem>.text.md        page-by-page text; two-column pages read column by column (PyMuPDF blocks grouped by column), hyphenation repaired
  <stem>.tables.tsv     every table pdfplumber finds (page, table index, row, cells)
  <stem>.ocr.pdf        only for scanned pages: the PDF with a Tesseract text layer added by ocrmypdf (--force-ocr: scanned pages often carry a stray few-character text layer that makes --skip-text skip them; run only when the PDF has scanned pages; text-layer pages are still read from the original)
  <stem>.ocr_check.tsv  only for scanned pages: every number token where Tesseract and RapidOCR disagree (page, tesseract, rapidocr) -
                        a coordinate on such a page must be re-read on the PNG render before use
  <stem>.pages/         200 dpi PNG renders of the OCR'd pages
  <stem>.tei.xml        GROBID TEI (structured body / tables / references) when --grobid <url> is given and the service answers
  <stem>.extract.json   receipt: PDF sha256/bytes, per-page method (text | ocr), characters, tools and versions, OCR disagreement count, UTC
Scanned = fewer than MIN_CHARS extractable characters on the page. Primary OCR is Tesseract via ocrmypdf (better on English digits);
RapidOCR is the independent second reading used only to flag doubtful numbers.
Usage: paper_text.py [--grobid http://host:8070] <pdf> [<pdf> ...]   (isolated Python: python3 -P or python -I)"""
import sys,json,hashlib,datetime,csv,re,subprocess,shutil,urllib.request
from pathlib import Path
import pymupdf
MIN_CHARS=80;OCR_DPI=200;NUM=re.compile(r'(?<![\w.])[0-9][0-9,.]*[0-9](?![\w])|(?<![\w])[0-9](?![\w])')
def column_text(page):
    blocks=[b for b in page.get_text('blocks') if b[6]==0 and b[4].strip()]
    if not blocks:return ''
    W=page.rect.width;mid=W/2
    full=[b for b in blocks if b[0]<mid-W*0.1 and b[2]>mid+W*0.1]
    rest=[b for b in blocks if b not in full];left=[b for b in rest if (b[0]+b[2])/2<mid];right=[b for b in rest if b not in left]
    if len(left)<2 or len(right)<2:order=sorted(blocks,key=lambda b:(round(b[1]),b[0]))
    else:order=sorted(full,key=lambda b:b[1])+sorted(left,key=lambda b:b[1])+sorted(right,key=lambda b:b[1])
    out=[]
    for b in order:
        t=re.sub(r'[ \t]+',' ',b[4]).strip();t=re.sub(r'-\n(?=[a-z])','',t);t=t.replace('\n',' ');out.append(t)
    return '\n\n'.join(out)
def rapid_page(page,png):
    from rapidocr_onnxruntime import RapidOCR
    pix=page.get_pixmap(dpi=OCR_DPI);pix.save(png);res,_=RapidOCR()(str(png))
    if not res:return ''
    return '\n'.join(r[1] for r in sorted(res,key=lambda r:(round(r[0][0][1]/12),r[0][0][0])))
def tables(pdf,out):
    try:import pdfplumber
    except ImportError:return 0
    n=0
    with pdfplumber.open(pdf) as doc,open(out,'w',encoding='utf-8') as f:
        w=csv.writer(f,delimiter='\t',lineterminator='\n');w.writerow(['page','table','row','cells'])
        for i,p in enumerate(doc.pages,1):
            try:tl=p.extract_tables()
            except Exception:tl=[]
            for j,t in enumerate(tl,1):
                for k,row in enumerate(t,1):w.writerow([i,j,k,'\t'.join('' if c is None else re.sub(r'\s+',' ',str(c)) for c in row)]);n+=1
    return n
def grobid(pdf,url,out):
    try:
        import urllib.request
        boundary='----paper79';body=b'--'+boundary.encode()+b'\r\nContent-Disposition: form-data; name="input"; filename="'+pdf.name.encode()+b'"\r\nContent-Type: application/pdf\r\n\r\n'+pdf.read_bytes()+b'\r\n--'+boundary.encode()+b'\r\nContent-Disposition: form-data; name="consolidateHeader"\r\n\r\n0\r\n--'+boundary.encode()+b'--\r\n'
        req=urllib.request.Request(url.rstrip('/')+'/api/processFulltextDocument',data=body,headers={'Content-Type':'multipart/form-data; boundary='+boundary,'Accept':'application/xml'})
        r=urllib.request.urlopen(req,timeout=600);tei=r.read();out.write_bytes(tei);return dict(http=r.status,bytes=len(tei))
    except Exception as e:return dict(error=str(e)[:160])
def run(pdf,grobid_url):
    pdf=Path(pdf);stem=pdf.parent/pdf.stem;doc=pymupdf.open(pdf);scanned=[i for i,p in enumerate(doc,1) if len(column_text(p).strip())<MIN_CHARS]
    tools=dict(pymupdf=pymupdf.VersionBind);src=doc;ocr_pdf=None;checks=[]
    if scanned:
        ocr_pdf=Path(str(stem)+'.ocr.pdf')
        if shutil.which('ocrmypdf'):
            r=subprocess.run(['ocrmypdf','--force-ocr','-l','eng','--oversample','300','--quiet',str(pdf),str(ocr_pdf)],capture_output=True,text=True)
            if r.returncode in (0,10) and ocr_pdf.exists():
                tools['ocr_primary']='ocrmypdf/tesseract '+(subprocess.run(['tesseract','--version'],capture_output=True,text=True).stdout.split('\n')[0]);src=pymupdf.open(ocr_pdf)
            else:tools['ocr_primary_error']=(r.stderr or '')[-200:]
        else:tools['ocr_primary_error']='ocrmypdf not installed'
    pages=[];md=[f'# {pdf.name}\n'];pngdir=Path(str(stem)+'.pages')
    for i,page in enumerate(src,1):
        if i in scanned:
            method='ocr';t=column_text(page) if src is not doc else ''
            pngdir.mkdir(exist_ok=True);png=pngdir/f'page{i:03d}.png'
            try:t2=rapid_page(doc[i-1],png);tools['ocr_second']='rapidocr-onnxruntime'
            except Exception as e:t2='';tools['ocr_second_error']=str(e)[:100]
            if not t.strip():t=t2;method='ocr_rapid_only'
            else:
                a=set(m.group(0) for m in NUM.finditer(t));b=set(m.group(0) for m in NUM.finditer(t2))
                for x in sorted(a-b):checks.append((i,x,''))
                for x in sorted(b-a):checks.append((i,'',x))
        else:method='text';t=column_text(doc[i-1])
        pages.append(dict(page=i,method=method,chars=len(t)));md.append(f'\n\n## page {i} ({method})\n\n{t}')
    Path(str(stem)+'.text.md').write_text(''.join(md),encoding='utf-8')
    if checks:
        with open(str(stem)+'.ocr_check.tsv','w',encoding='utf-8') as f:
            w=csv.writer(f,delimiter='\t',lineterminator='\n');w.writerow(['page','tesseract_only','rapidocr_only']);w.writerows(checks)
    nt=tables(ocr_pdf or pdf,Path(str(stem)+'.tables.tsv'))
    g=grobid(ocr_pdf or pdf,grobid_url,Path(str(stem)+'.tei.xml')) if grobid_url else None   # GROBID needs a text layer: feed the OCR'd PDF for scans
    rec=dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),pdf=pdf.name,bytes=pdf.stat().st_size,sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),n_pages=len(pages),scanned_pages=scanned,pages=pages,table_rows=nt,chars_total=sum(p['chars'] for p in pages),ocr_number_disagreements=len(checks),grobid=g,tools=tools)
    Path(str(stem)+'.extract.json').write_text(json.dumps(rec,indent=1),encoding='utf-8')
    print(json.dumps({k:v for k,v in rec.items() if k not in('pages','sha256')}))
args=sys.argv[1:];gurl=None
if args and args[0]=='--grobid':gurl=args[1];args=args[2:]
for a in args:run(a,gurl)
