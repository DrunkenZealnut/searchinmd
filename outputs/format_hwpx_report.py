#!/usr/bin/env python3
"""Content-preserving typography pass for an existing HWPX report.

Never regenerates research content. Input is immutable; output must be new.
Existing TOC page labels are provisional until an actual renderer verifies them.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hwpx_results_refresh import read_section, serialize_section, write_hwpx

HP = '{http://www.hancom.co.kr/hwpml/2011/paragraph}'
HH = '{http://www.hancom.co.kr/hwpml/2011/head}'
HC = '{http://www.hancom.co.kr/hwpml/2011/core}'
BODY_WIDTH = 59528 - 7087 * 2


def direct(p):
    return ''.join(''.join(t.itertext()) for r in p.findall(HP+'run')
                   for t in r.findall(HP+'t'))


def toc_title(text):
    return re.sub(r'\s*[·.․…]{2,}\s*\d+\s*쪽?\s*$', '', text).strip()


def text_sequence(root, excluded=()):
    skip = {id(n) for p in excluded for n in p.iter()}
    return [s for t in root.iter(HP+'t') if id(t) not in skip
            if (s := ''.join(t.itertext())).strip()]


def pure_blank(p):
    allowed = {HP+x for x in ('p', 'run', 't', 'linesegarray', 'lineseg')}
    return not direct(p).strip() and all(n.tag in allowed for n in p.iter())


class Formatter:
    def __init__(self, header):
        self.header = header
        self.containers = {name: header.find('.//'+HH+name) for name in
                           ('charProperties','paraProperties','tabProperties','borderFills')}
        self.maps = {name: {e.get('id'):e for e in c} for name,c in self.containers.items()}
        self.cache = {}
        self.tab_id = self.add('tabProperties', ET.Element(HH+'tabPr', autoTabLeft='0', autoTabRight='0'))
        ET.SubElement(self.maps['tabProperties'][self.tab_id], HH+'tabItem',
                      pos=str(BODY_WIDTH), type='RIGHT', leader='DOT', unit='HWPUNIT')

    def add(self, name, el):
        new_id = str(max(map(int, self.maps[name]), default=-1)+1)
        el.set('id',new_id)
        self.containers[name].append(el)
        self.containers[name].set('itemCnt',str(len(self.containers[name])))
        self.maps[name][new_id] = el
        return new_id

    def char(self, old, size, family, bold=False):
        key=('char',old,size,family,bold)
        if key in self.cache:return self.cache[key]
        el=deepcopy(self.maps['charProperties'][old])
        el.set('height',str(size))
        fonts=el.find(HH+'fontRef')
        for lang in fonts.attrib:
            # Wingdings and symbol-only runs must keep their glyph mapping.
            if fonts.get(lang) != '2': fonts.set(lang,str(family))
        if bold and el.find(HH+'bold') is None:
            # bold follows fontRef/ratio/spacing/relSz/offset and precedes underline.
            anchor=el.find(HH+'underline')
            el.insert(list(el).index(anchor) if anchor is not None else len(el), ET.Element(HH+'bold'))
        self.cache[key]=self.add('charProperties',el)
        return self.cache[key]

    def para(self, old, *, align='JUSTIFY', line=160, before=0, after=400,
             left=0, indent=0, keep=False, whole=False, toc=False):
        key=('para',old,align,line,before,after,left,indent,keep,whole,toc)
        if key in self.cache:return self.cache[key]
        el=deepcopy(self.maps['paraProperties'][old])
        el.find(HH+'align').set('horizontal',align)
        b=el.find(HH+'breakSetting')
        b.set('widowOrphan','1');b.set('keepWithNext',str(int(keep)))
        b.set('keepLines',str(int(whole)));b.set('pageBreakBefore','0')
        # Both HWPUNITCHAR switch branches must agree.
        for margin in el.iter(HH+'margin'):
            for name,value in [('left',left),('right',0),('intent',indent),('prev',before),('next',after)]:
                node=margin.find(HC+name)
                if node is not None:node.set('value',str(value));node.set('unit','HWPUNIT')
        for spacing in el.iter(HH+'lineSpacing'):
            spacing.attrib.update(type='PERCENT',value=str(line),unit='HWPUNIT')
        if toc:el.set('tabPrIDRef',self.tab_id)
        self.cache[key]=self.add('paraProperties',el)
        return self.cache[key]

    def style(self,p,size=1050,family=9,bold=False,**kwargs):
        p.set('paraPrIDRef', self.para(p.get('paraPrIDRef'),**kwargs))
        for run in p.findall(HP+'run'):
            run.set('charPrIDRef',self.char(run.get('charPrIDRef'),size,family,bold))

    def fill(self,old,header):
        key=('fill',old,header)
        if key in self.cache:return self.cache[key]
        el=deepcopy(self.maps['borderFills'][old])
        for name in ('leftBorder','rightBorder','topBorder','bottomBorder'):
            edge=el.find(HH+name)
            if edge is not None:edge.attrib.update(type='SOLID',width='0.12 mm',color='#B8B8B8')
        for b in list(el.findall(HC+'fillBrush')):el.remove(b)
        if header:
            brush=ET.SubElement(el,HC+'fillBrush')
            ET.SubElement(brush,HC+'winBrush',faceColor='#EEEEEE',hatchColor='#000000',alpha='0')
        self.cache[key]=self.add('borderFills',el)
        return self.cache[key]


def format_report(source,output):
    original_sha=hashlib.sha256(source.read_bytes()).hexdigest()
    _,root,root_tag=read_section(source)
    with zipfile.ZipFile(source) as z:
        header_raw=z.read('Contents/header.xml').decode('utf-8')
    header_tag=re.search(r'<hh:head\b[^>]*>',header_raw).group(0)
    for prefix,uri in re.findall(r'xmlns:([A-Za-z0-9]+)="([^"]+)"',header_tag):ET.register_namespace(prefix,uri)
    header=ET.fromstring(header_raw)
    f=Formatter(header)
    ps=root.findall(HP+'p')
    first=[i for i,p in enumerate(ps) if direct(p).strip()=='제1장 서론']
    if len(first)!=2:raise ValueError('Cannot identify cover/TOC/body boundaries')
    toc_start,body_start=first
    toc_ps=[p for p in ps[toc_start:body_start] if direct(p).strip()]
    before_text=text_sequence(root,toc_ps)
    before_controls={name:[ET.tostring(el) for el in root.iter(HP+name)]
                     for name in ('footNote','fieldBegin','fieldEnd')}
    original_memos=[ET.tostring(n) for n in root.iter(HP+'fieldBegin') if n.get('type')=='MEMO']
    # Match in document order; title strings themselves are not rewritten.
    matched=[];cursor=body_start
    for p in toc_ps:
        title=toc_title(direct(p))
        hit=next((i for i in range(cursor,len(ps)) if direct(ps[i]).strip()==title),None)
        if hit is None:raise ValueError('TOC title does not match body: '+title)
        matched.append((p,ps[hit],hit,title));cursor=hit+1
    title_indices={i for _,_,i,_ in matched}
    stats=Counter()
    for page in root.iter(HP+'pagePr'):
        page.attrib.update(width='59528',height='84186',landscape='WIDELY')
        page.find(HP+'margin').attrib.update(left='7087',right='7087',top='5669',bottom='5669',header='2835',footer='2835')

    # Main flow. Preserve list text, emphasis, memo controls, footnote anchors.
    for i,p in enumerate(ps):
        text=direct(p).strip()
        if pure_blank(p):
            root.remove(p);stats['empty_paragraphs_removed']+=1;continue
        if i<toc_start:
            if not text:f.style(p,size=100,align='CENTER',line=100,after=0)
            else:
                title=i in (11,12,13)
                f.style(p,size=2400 if title else 1300,family=0,bold=title,align='CENTER',line=145,
                        before=11000 if i==11 else (8000 if i==19 else 5000 if i==25 else 0),after=400)
            continue
        if i<body_start:
            p.set('pageBreak','1' if i==toc_start else '0')
            if not text:f.style(p,size=100,line=100,after=0)
            continue
        p.set('pageBreak','0')
        if re.fullmatch(r'제[123]장\s+.+',text) and i in title_indices:
            f.style(p,size=1800,family=0,bold=True,align='LEFT',before=0,after=1600,keep=True,whole=True)
            p.set('pageBreak','1');stats['main_chapters']+=1
        elif i in title_indices and re.match(r'^\d+\.\s',text):
            f.style(p,size=1300,family=0,bold=True,align='LEFT',before=1500,after=700,keep=True,whole=True)
        elif i in title_indices or i in (1123,1135,1142):
            f.style(p,size=1100,family=0,bold=True,align='LEFT',before=1000,after=500,keep=True,whole=True)
        elif re.match(r'^\[?표\s*\d+[.\s\-]',text):
            f.style(p,size=1000,family=0,bold=True,align='LEFT',before=700,after=400,keep=True,whole=True)
        elif re.match(r'^\[?그림\s*\d+[.\s\-]',text):
            f.style(p,size=950,family=0,align='CENTER',before=300,after=800,whole=True)
        elif re.match(r'^(주\s*[:：.]|자료\s*[:：.]|출처\s*[:：.])',text):
            f.style(p,size=900,align='LEFT',line=140,after=500)
        elif p.find('.//'+HP+'tbl') is not None or p.find('.//'+HP+'pic') is not None:
            f.style(p,align='CENTER',line=100,after=500)
        else:f.style(p)

    # TOC uses real tab stops, not runs of punctuation. Keep original page values
    # until separately verified with a renderer, never infer them from lineseg.
    for p,body,i,title in matched:
        # The source has two PAGE restarts inside its TOC. Remove only those
        # pagination controls to use physical page numbering from the cover.
        for ctrl in p.findall('./'+HP+'run/'+HP+'ctrl'):
            if any(n.tag!=HP+'newNum' or n.get('numType')!='PAGE' for n in ctrl):
                raise ValueError('Unexpected TOC control')
            for n in list(ctrl):ctrl.remove(n);stats['toc_page_restarts_removed']+=1
        old=direct(p)
        page=re.search(r'[·.․…]{2,}\s*(\d+)\s*쪽?\s*$',old)
        page=page.group(1) if page else ''
        for run in p.findall(HP+'run'):
            for node in list(run.findall(HP+'t')):run.remove(node)
        run=p.find(HP+'run');t=ET.SubElement(run,HP+'t');t.text=title
        tab=ET.SubElement(t,HP+'tab',width='0',leader='3',type='2');tab.tail=page
        level=0 if re.match(r'^제[123]장\s',title) else 1 if re.match(r'^\d+\.\s',title) else 2
        if re.match(r'^제\d+장\.',title):level=3
        f.style(p,size=1100 if level==0 else 950,family=0 if level<2 else 9,bold=level<2,
                align='LEFT',line=140,before=700 if level==0 else 0,after=250,
                left=level*1000+800,indent=-800,keep=level==0,whole=True,toc=True)
        stats['toc_entries']+=1

    # Move caption rows without retyping a single caption or memo.
    for p in list(root.findall(HP+'p')):
        for table in p.findall('.//'+HP+'tbl'):
            rows=table.findall(HP+'tr')
            if len(rows)==1 and table.find('.//'+HP+'pic') is not None:
                stats['figure_wrappers']+=1;continue
            first_paras=[q for tc in rows[0].findall(HP+'tc') for q in tc.findall('./'+HP+'subList/'+HP+'p')]
            if first_paras and re.match(r'^표\s*\d+',direct(first_paras[0]).strip()):
                # Every first-row cell must be a caption/blank and have no rowspan.
                if any(tc.find(HP+'cellSpan').get('rowSpan')!='1' for tc in rows[0].findall(HP+'tc')):
                    raise ValueError('Caption has row span; manual review required')
                at=list(root).index(p)
                for q in first_paras:
                    if not pure_blank(q):
                        for sl in rows[0].iter(HP+'subList'):
                            if q in list(sl):sl.remove(q);break
                        f.style(q,size=1000,family=0,bold=True,align='LEFT',before=700,after=400,keep=True,whole=True)
                        root.insert(at,q);at+=1
                height=max(int(tc.find(HP+'cellSz').get('height')) for tc in rows[0].findall(HP+'tc'))
                table.remove(rows[0]);table.set('rowCnt',str(len(rows)-1))
                sz=table.find(HP+'sz');sz.set('height',str(max(1,int(sz.get('height'))-height)))
                for addr in table.iter(HP+'cellAddr'):addr.set('rowAddr',str(int(addr.get('rowAddr'))-1))
                rows=table.findall(HP+'tr');stats['captions_moved']+=1
            table.set('repeatHeader','1');table.set('pageBreak','CELL')
            pos=table.find(HP+'pos')
            if pos is not None:pos.set('horzAlign','CENTER');pos.set('horzOffset','0');pos.set('flowWithText','1')
            for rownum,row in enumerate(rows):
                for tc in row.findall(HP+'tc'):
                    is_header=rownum==0
                    tc.set('header','1' if is_header else '0')
                    tc.set('borderFillIDRef',f.fill(tc.get('borderFillIDRef'),is_header))
                    tc.set('hasMargin','1')
                    tc.find(HP+'cellMargin').attrib.update(left='280',right='280',top='220',bottom='220')
                    for q in tc.findall('./'+HP+'subList/'+HP+'p'):
                        text=direct(q).strip()
                        number=bool(re.fullmatch(r'[\d,\.()%＋+−\-–— /]+',text))
                        f.style(q,size=900,family=0,bold=is_header,align='CENTER' if is_header else 'RIGHT' if number else 'LEFT',
                                line=135,before=0,after=120,whole=False)
            stats['data_tables']+=1

    # Image dimensions and binary resources stay unchanged; only alignment changes.
    for pic in root.iter(HP+'pic'):
        pos=pic.find(HP+'pos')
        if pos is not None:pos.set('horzAlign','CENTER');pos.set('horzOffset','0')
        stats['pictures']+=1
    for note in root.iter(HP+'footNote'):
        for p in note.iter(HP+'p'):f.style(p,size=900,line=140,align='JUSTIFY',after=200)
        stats['footnotes']+=1
    # Do not reformat reviewer memo bodies; all memo data remains verbatim.
    for p in root.iter(HP+'p'):
        for cache in list(p.findall(HP+'linesegarray')):
            p.remove(cache);stats['layout_caches_removed']+=1

    after_text=text_sequence(root,toc_ps)
    if before_text!=after_text:raise AssertionError('Content sequence changed outside TOC')
    def without_cache(raw):
        e=ET.fromstring(raw)
        for p in e.iter(HP+'p'):
            for n in list(p.findall(HP+'linesegarray')):p.remove(n)
        return ET.tostring(e)
    after_memos=[ET.tostring(n) for n in root.iter(HP+'fieldBegin') if n.get('type')=='MEMO']
    assert list(map(without_cache,original_memos))==after_memos, 'Reviewer memo changed'
    stats['memos_preserved']=len(after_memos)
    assert len(before_controls['footNote'])==stats['footnotes']
    assert len(before_controls['fieldEnd'])==len(list(root.iter(HP+'fieldEnd')))
    header_xml=ET.tostring(header,encoding='unicode')
    generated=re.match(r'<hh:head\b[^>]*>',header_xml)
    header_xml='<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'+header_tag+header_xml[generated.end():]
    ET.fromstring(header_xml)
    section_xml=serialize_section(root,root_tag)
    _,out_sha=write_hwpx(source,output,section_xml,{'Contents/header.xml':header_xml.encode()},force=False)
    assert hashlib.sha256(source.read_bytes()).hexdigest()==original_sha,'Source modified'
    with zipfile.ZipFile(source) as a,zipfile.ZipFile(output) as b:
        assert a.namelist()==b.namelist()
        assert b.testzip() is None
        for name in a.namelist():
            if name not in ('Contents/header.xml','Contents/section0.xml'):
                assert a.read(name)==b.read(name), name+' changed'
    result={'source_sha256':original_sha,'output_sha256':out_sha,'counts':dict(stats),
            'content_sequence_preserved':True,'source_unchanged':True,'other_zip_entries_unchanged':True,
            'toc_pagination':'pending actual renderer verification'}
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args()
    format_report(args.source,args.output)
