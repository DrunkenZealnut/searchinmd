#!/usr/bin/env python3
"""Update an edited report's TOC from its locally rendered PDF, never caches."""
import argparse
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
import fitz

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from hwpx_results_refresh import read_section,serialize_section,write_hwpx
from outputs.format_hwpx_report import HP,HH,direct,text_sequence

def norm(s):return re.sub(r'\s+','',s)

def paginate(src,pdf,out,repair_layout=False):
    _,root,tag=read_section(src)
    ps=root.findall(HP+'p')
    toc=[p for p in ps if p.find('./'+HP+'run/'+HP+'t/'+HP+'tab') is not None]
    assert len(toc)==103
    before=text_sequence(root,toc)
    doc=fitz.open(pdf)
    # A main chapter heading must be at body size, not its smaller TOC copy.
    body_start=next(i for i,page in enumerate(doc) if any(
        norm(span['text'])=='제1장서론' and span['size']>=17
        for b in page.get_text('dict')['blocks'] if 'lines' in b
        for line in b['lines'] for span in line['spans']))
    cursor=body_start
    assignments=[]
    for p in toc:
        t=next(t for run in p.findall(HP+'run') for t in run.findall(HP+'t') if t.find(HP+'tab') is not None)
        title=t.text
        page=next((i for i in range(cursor,len(doc)) if norm(title) in norm(doc[i].get_text())),None)
        if page is None:raise ValueError('Heading not found: '+title)
        cursor=page
        tab=t.find(HP+'tab');tab.tail=str(page+1);tab.set('type','1')
        assignments.append((title,page+1))
    assert text_sequence(root,toc)==before
    if repair_layout:
        # Visual findings in the first local PDF: two stranded headings, one
        # caption without its table, and a table with only its header on a page.
        body=False;area_done=False;repairs=0
        for p in ps:
            if p in toc:continue
            title=direct(p).strip()
            if title=='제1장 서론':body=True
            if not body:continue
            first_area=title=='2) 반도체 분야별 키워드 분석' and not area_done
            if first_area:area_done=True
            if first_area or title.startswith('(5) 반도체 관련 주요 훈련 내용') or title.startswith('표 7.') or title.startswith('표 17.'):
                p.set('pageBreak','1');repairs+=1
        assert repairs==4,repairs
        # Keep table 7's total row with its 30 keyword rows. Its 9pt type and
        # all values are unchanged; only vertical padding is reduced.
        caption=next(i for i,p in enumerate(ps) if direct(p).startswith('표 7.'))
        table=ps[caption+1].find('.//'+HP+'tbl')
        assert table is not None and table.get('rowCnt')=='32'
        for margin in table.iter(HP+'cellMargin'):
            margin.set('top','100');margin.set('bottom','100')
        for rownum,row in enumerate(table.findall(HP+'tr')):
            for cell in row.findall(HP+'tc'):
                cell.find(HP+'cellSz').set('height','2200' if rownum==0 else '1850')
        table.find(HP+'sz').set('height',str(2200+31*1850))
        print('Applied four visually confirmed pagination repairs; rerender required')
    with zipfile.ZipFile(src) as z:raw=z.read('Contents/header.xml').decode()
    header_tag=re.search(r'<hh:head\b[^>]*>',raw).group(0)
    header=ET.fromstring(raw)
    toc_tab_refs={n.get('tabPrIDRef') for n in header.iter(HH+'paraPr')
                  if n.get('id') in {p.get('paraPrIDRef') for p in toc}}
    for tabpr in header.iter(HH+'tabPr'):
        if tabpr.get('id') in toc_tab_refs:
            tabpr.set('autoTabRight','1')
            for child in list(tabpr):tabpr.remove(child)
    xml=ET.tostring(header,encoding='unicode')
    generated=re.match(r'<hh:head\b[^>]*>',xml)
    xml='<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'+header_tag+xml[generated.end():]
    write_hwpx(src,out,serialize_section(root,tag),{'Contents/header.xml':xml.encode()},force=False)
    print('Matched',len(assignments),'TOC entries; physical pages',len(doc),'body starts',body_start+1)
    for title,page in assignments:print(f'{page:2} {title}')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path);p.add_argument('pdf',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--repair-layout',action='store_true')
    a=p.parse_args();paginate(a.source,a.pdf,a.output,a.repair_layout)
