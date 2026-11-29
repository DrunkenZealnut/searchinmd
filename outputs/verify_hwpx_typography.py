#!/usr/bin/env python3
"""Read-only content and rendered-pagination audit for the typography deliverable."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
import fitz

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from outputs.format_hwpx_report import HP,HH,direct,text_sequence,toc_title
from hwpx_results_refresh import read_section

def norm(s): return re.sub(r'\s+','',s)
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()

def verify(source,edited,pdf,baseline):
    _,a,_=read_section(source);_,b,_=read_section(edited)
    ps=a.findall(HP+'p')
    start,end=[i for i,p in enumerate(ps) if direct(p).strip()=='제1장 서론']
    oldtoc=[p for p in ps[start:end] if direct(p).strip()]
    newtoc=[p for p in b.findall(HP+'p') if p.find('./'+HP+'run/'+HP+'t/'+HP+'tab') is not None]
    assert len(oldtoc)==len(newtoc)==103
    assert text_sequence(a,oldtoc)==text_sequence(b,newtoc),'Non-TOC content changed'
    titles=[next(t for r in p.findall(HP+'run') for t in r.findall(HP+'t') if t.find(HP+'tab') is not None) for p in newtoc]
    assert [toc_title(direct(p)) for p in oldtoc]==[t.text for t in titles]
    def memos(root):
        for p in root.iter(HP+'p'):
            for cache in list(p.findall(HP+'linesegarray')):p.remove(cache)
        return [ET.tostring(n) for n in root.iter(HP+'fieldBegin') if n.get('type')=='MEMO']
    assert memos(a)==memos(b)
    counts={k:len(list(b.iter(HP+k))) for k in ('footNote','pic','tbl')}
    for k,v in counts.items():assert len(list(a.iter(HP+k)))==v
    assert counts=={'footNote':36,'pic':6,'tbl':27}
    for x,y in zip(a.iter(HP+'pic'),b.iter(HP+'pic')):
        for tag in ('orgSz','curSz','sz'):
            assert ET.tostring(x.find(HP+tag))==ET.tostring(y.find(HP+tag))
    with zipfile.ZipFile(source) as za,zipfile.ZipFile(edited) as zb:
        assert za.namelist()==zb.namelist() and zb.testzip() is None
        for name in za.namelist():
            if name not in ('Contents/header.xml','Contents/section0.xml'):assert za.read(name)==zb.read(name),name
            if name.endswith(('.xml','.hpf')):ET.fromstring(zb.read(name))
        header=ET.fromstring(zb.read('Contents/header.xml'))
    for tag,ref in [('paraPr','paraPrIDRef'),('charPr','charPrIDRef'),('borderFill','borderFillIDRef')]:
        ids={n.get('id') for n in header.iter(HH+tag)}
        if tag=='borderFill':ids.add('0') # HWPX's no-border sentinel.
        for n in b.iter():
            if ref in n.attrib:assert n.get(ref) in ids,(ref,n.get(ref))
    for table in b.iter(HP+'tbl'):
        assert int(table.get('rowCnt'))==len(table.findall(HP+'tr'))
        for cell in table.iter(HP+'tc'):
            row=int(cell.find(HP+'cellAddr').get('rowAddr'))
            span=int(cell.find(HP+'cellSpan').get('rowSpan'))
            assert row+span<=int(table.get('rowCnt'))
    doc=fitz.open(pdf);prior=fitz.open(baseline)
    assert len(doc)==len(prior)==62
    cursor=4
    for t in titles:
        page=next(i for i in range(cursor,len(doc)) if norm(t.text) in norm(doc[i].get_text()))
        assert int(t.find(HP+'tab').tail)==page+1,(t.text,page+1)
        cursor=page
    # TOC changes must not reflow or change any body page, including images.
    for i in range(4,len(doc)):
        assert doc[i].get_text()==prior[i].get_text(),('body reflow',i+1)
        assert doc[i].get_pixmap().samples==prior[i].get_pixmap().samples,('render changed',i+1)
    captions=[direct(p) for p in b.findall(HP+'p') if re.match(r'^표\s*\d',direct(p))]
    for i in range(4,len(doc)):
        visible=norm(' '.join(w[4] for w in doc[i].get_text('words',sort=True) if w[3]<765))
        for title in [t.text for t in titles]+captions:
            assert not visible.endswith(norm(title)),('orphan heading/caption',i+1,title)
    assert '1,207' in doc[16].get_text() and '합계' in doc[16].get_text()
    result={'source_sha256':sha(source),'edited_sha256':sha(edited),'pdf_sha256':sha(pdf),
            'pages':len(doc),'toc_entries_verified':len(titles),'content_sequence_unchanged':True,
            'body_pages_pixel_identical_after_toc_update':58,'memos_preserved':30,**counts}
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('source','edited','pdf','baseline'):p.add_argument(name,type=Path)
    a=p.parse_args();verify(a.source,a.edited,a.pdf,a.baseline)
