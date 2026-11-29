#!/usr/bin/env python3
"""Independent read-only comparison of the delivered HWPX and local PDF."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
import fitz
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from outputs.format_hwpx_report import HP,HH,direct,text_sequence
from hwpx_results_refresh import read_section

def norm(s):return re.sub(r'\s+','',s)
def toc(root):
    return [p for p in root.findall(HP+'p') if p.find('./'+HP+'run/'+HP+'t/'+HP+'tab') is not None]

def verify(source,edited,pdf,layout_pdf):
    _,a,_=read_section(source);_,b,_=read_section(edited)
    at,bt=toc(a),toc(b)
    assert len(at)==len(bt)==103
    assert not Counter(text_sequence(a,at))-Counter(text_sequence(b,bt)),'Original non-TOC text changed'
    # Ignore only added source bands, relocated standalone URL paragraphs, and
    # changed TOC page labels; all remaining original text must stay in order.
    def flow(root):
        copy=deepcopy(root)
        for p in list(copy.findall(HP+'p')):
            if p in toc(copy) or 890000000<=int(p.get('id','0'))<891000000 or direct(p).strip().startswith('https://'):
                copy.remove(p)
        return text_sequence(copy)
    assert flow(a)==flow(b),'Original body order changed'
    for tag in ('footNote','fieldBegin'):
        def nodes(root):return [ET.tostring(n) for n in root.iter(HP+tag) if tag=='footNote' or n.get('type')=='MEMO']
        assert nodes(a)==nodes(b),(tag,'changed')
    assert len(list(b.iter(HP+'footNote')))==36
    assert len([n for n in b.iter(HP+'fieldBegin') if n.get('type')=='MEMO'])==30
    assert len(list(b.iter(HP+'pic')))==18 and len(list(b.iter(HP+'tbl')))==39
    with zipfile.ZipFile(source) as za,zipfile.ZipFile(edited) as zb:
        assert zb.testzip() is None
        for name in za.namelist():
            if name not in ('Contents/header.xml','Contents/section0.xml','Contents/content.hpf'):
                assert za.read(name)==zb.read(name),name
        for name in zb.namelist():
            if name.endswith(('.xml','.hpf')):ET.fromstring(zb.read(name))
        header=ET.fromstring(zb.read('Contents/header.xml'))
        package=ET.fromstring(zb.read('Contents/content.hpf'))
        items={n.get('id'):n.get('href') for n in package.iter('{http://www.idpf.org/2007/opf/}item')}
        for n in b.iter():
            if n.get('binaryItemIDRef'):assert items[n.get('binaryItemIDRef')] in zb.namelist()
    for tag,ref in [('paraPr','paraPrIDRef'),('charPr','charPrIDRef'),('borderFill','borderFillIDRef')]:
        ids={n.get('id') for n in header.iter(HH+tag)}
        if tag=='borderFill':ids.add('0')
        for n in b.iter():
            if ref in n.attrib:assert n.get(ref) in ids
    doc=fitz.open(pdf);layout=fitz.open(layout_pdf)
    assert len(doc)==len(layout)==65
    titles=[];cursor=4
    printed_toc=norm(' '.join(doc[i].get_text() for i in range(1,4)))
    for p in bt:
        t=next(t for run in p.findall(HP+'run') for t in run.findall(HP+'t') if t.find(HP+'tab') is not None)
        titles.append(t.text)
        cursor=next(i for i in range(cursor,len(doc)) if norm(t.text) in norm(doc[i].get_text()))
        assert t.find(HP+'tab').tail==str(cursor+1),(t.text,cursor+1)
        assert norm(t.text)+str(cursor+1) in printed_toc,('printed TOC mismatch',t.text)
    for i in range(4,len(doc)):
        assert doc[i].get_text()==layout[i].get_text(),('reflow',i+1)
        assert doc[i].get_pixmap().samples==layout[i].get_pixmap().samples,('pixels changed',i+1)
        spans=[s for block in doc[i].get_text('dict')['blocks'] if 'lines' in block
               for line in block['lines'] for s in line['spans'] if s['size']>=9.5 and s['bbox'][3]<765]
        body=norm(' '.join(s['text'] for s in sorted(spans,key=lambda s:(s['bbox'][1],s['bbox'][0]))))
        for title in titles:assert not body.endswith(norm(title)),('orphan',i+1,title)
    links=[l for page in doc for l in page.get_links() if l.get('kind')==fitz.LINK_URI]
    assert len(links)==12
    print(json.dumps({'pages':65,'toc_verified':103,'source_links':12,'footnotes':36,'memos':30,
                      'original_body_order_preserved':True,'body_pages_pixel_identical_after_toc_update':61,
                      'sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (source,edited,pdf)}},ensure_ascii=False,indent=2))

if __name__=='__main__':verify(*[Path(x) for x in sys.argv[1:]])
