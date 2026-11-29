#!/usr/bin/env python3
"""Content-preserving source/QR layout refinement of the approved HWPX draft."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from PIL import Image,ImageOps

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from outputs.format_hwpx_report import HP,HH,HC,Formatter,direct,text_sequence
from hwpx_results_refresh import read_section,serialize_section
OPF='{http://www.idpf.org/2007/opf/}'
SWIFT=Path(__file__).with_name('local_qr.swift')

def qr_command(mode,jobs):
    p=subprocess.run(['swift',str(SWIFT),mode],input=json.dumps(jobs),text=True,capture_output=True,check=True)
    return json.loads(p.stdout)

def decode_images(paths):
    return qr_command('decode',[{'path':str(p)} for p in paths])

def refine(source,out,assets):
    if out.exists():raise FileExistsError(out)
    if source.resolve()==out.resolve():raise ValueError('Source cannot be replaced')
    source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
    _,root,root_tag=read_section(source)
    ps=root.findall(HP+'p')
    before=Counter(text_sequence(root))
    with zipfile.ZipFile(source) as z:
        raw=z.read('Contents/header.xml').decode()
        package_raw=z.read('Contents/content.hpf').decode()
    head_tag=re.search(r'<hh:head\b[^>]*>',raw).group(0)
    for prefix,uri in re.findall(r'xmlns:([A-Za-z0-9]+)="([^"]+)"',head_tag):ET.register_namespace(prefix,uri)
    header=ET.fromstring(raw);f=Formatter(header)
    package=ET.fromstring(package_raw)
    pic_template=deepcopy(next(root.iter(HP+'pic')))
    table_template=deepcopy(next(root.iter(HP+'tbl')))
    cell_template=deepcopy(next(table_template.iter(HP+'tc')))
    first=next(i for i,p in enumerate(ps) if direct(p).strip().startswith('4. 학생 대상') and p.find('./'+HP+'run/'+HP+'t/'+HP+'tab') is None)
    sec5=next(i for i in range(first,len(ps)) if direct(ps[i]).strip().startswith('5. 해외 기술'))
    sec6=next(i for i in range(sec5,len(ps)) if direct(ps[i]).strip().startswith('6. 반도체 노동자'))
    assert (first,sec5,sec6)==(343,416,685),'Unexpected source structure; review instead of guessing'
    labels={'연구 배경','주요 연구 결과','시사점'}
    # Only direct body paragraphs: never descend into notes, memos, or data cells.
    for i in range(first,len(ps)):
        p=ps[i];s=direct(p).strip();old=p.get('paraPrIDRef')
        if not s or p.find('.//'+HP+'tbl') is not None or p.find('.//'+HP+'pic') is not None:continue
        if re.match(r'^[4-7]\. ',s):
            f.style(p,size=1300,family=0,bold=True,align='LEFT',before=0,after=1100,keep=True,whole=True)
            p.set('pageBreak','1')
        elif re.match(r'^\d+\) ',s):
            f.style(p,size=1150,family=0,bold=True,align='LEFT',before=1300,after=600,keep=True,whole=True)
        elif re.match(r'^\(\d+\) ',s):
            f.style(p,size=1050,family=0,bold=True,align='LEFT',before=1000,after=450,keep=True,whole=True)
        elif re.match(r'^[가-힣]\. ',s):
            f.style(p,size=1000,family=0,bold=True,align='LEFT',before=800,after=300,keep=True,whole=True)
        elif s in labels and i<sec5:
            f.style(p,size=900,family=0,bold=True,align='LEFT',before=350,after=100,keep=True,whole=True)
        elif old=='126' or s.startswith('→'):
            f.style(p,size=1050,align='LEFT',line=145,before=0,after=120,left=1200,indent=-700,whole=True)
        elif not re.match(r'^(표|그림|제\d+장\.)',s):
            f.style(p,size=1050,line=150,after=300,whole=True)
    # Give the two populations distinct starts. Two compact research units/page
    # where possible, without reducing body type size or rewriting claims.
    for i in (351,370,379,398):ps[i].set('pageBreak','1')
    # Country blocks get clear starts; subordinate headings stay subordinate.
    for i in (543,611):ps[i].set('pageBreak','1')
    # Two headings were stranded in the first rendered PDF. Keep the exact
    # wording, but start them with their following text on the next page.
    for p in ps[first:]:
        if direct(p).strip() in ('(3) 교육 결과와 인증','제3장. 반도체산업과 산업 안전보건',
                                '나. 일본 산업기술교육학회(Japan Society of Technology Education)'):
            p.set('pageBreak','1')

    border=deepcopy(f.maps['borderFills']['1'])
    for name in ('leftBorder','rightBorder','topBorder','bottomBorder'):
        n=border.find(HH+name)
        if n is not None:n.attrib.update(type='SOLID' if name=='topBorder' else 'NONE',width='0.12 mm',color='#C8CDD2')
    for n in list(border.findall(HC+'fillBrush')):border.remove(n)
    border_id=f.add('borderFills',border)
    serial=890000000
    def next_id():
        nonlocal serial
        serial+=1;return str(serial)
    def paragraph(text='',size=900,bold=False):
        p=ET.Element(HP+'p',id=next_id(),paraPrIDRef='122',styleIDRef='0',pageBreak='0',columnBreak='0',merged='0')
        run=ET.SubElement(p,HP+'run',charPrIDRef='87');ET.SubElement(run,HP+'t').text=text
        f.style(p,size=size,family=0,bold=bold,align='LEFT',line=125,after=150,whole=True)
        return p
    def hyperlink(p,url):
        # Existing URL paragraphs may already contain a genuine hyperlink.
        if any(n.get('type')=='HYPERLINK' for n in p.iter(HP+'fieldBegin')):return
        ref=next_id();field=next_id();char=p.find(HP+'run').get('charPrIDRef')
        a=ET.Element(HP+'run',charPrIDRef=char);ctrl=ET.SubElement(a,HP+'ctrl')
        begin=ET.SubElement(ctrl,HP+'fieldBegin',id=ref,type='HYPERLINK',name='',editable='0',dirty='1',zorder='0',fieldid=field)
        params=ET.SubElement(begin,HP+'parameters',cnt='2',name='')
        ET.SubElement(params,HP+'integerParam',name='Prop').text='0'
        ET.SubElement(params,HP+'stringParam',name='Command').text=url+';1;0;0;'
        p.insert(0,a)
        endrun=ET.SubElement(p,HP+'run',charPrIDRef=char)
        ET.SubElement(ET.SubElement(endrun,HP+'ctrl'),HP+'fieldEnd',beginIDRef=ref,fieldid=field)

    records=[]
    def card(label,url,urlpara=None):
        # Polaris resolves trailing image numbers and collides with image1..6
        # when arbitrary manifest IDs also end in 01..06. Continue the source's
        # native numeric sequence; asset identity and display reference agree.
        ident='image'+str(len(records)+7)
        records.append({'id':ident,'label':label,'url':url})
        host=paragraph();host.find(HP+'run').remove(host.find('./'+HP+'run/'+HP+'t'))
        f.style(host,size=900,line=100,align='LEFT',after=650,whole=True)
        tbl=deepcopy(table_template)
        tbl.attrib.update(id=next_id(),zOrder=str(100+len(records)),rowCnt='1',colCnt='2',repeatHeader='0',pageBreak='NONE')
        for tr in list(tbl.findall(HP+'tr')):tbl.remove(tr)
        tbl.find(HP+'sz').attrib.update(width='45354',height='7900')
        tbl.find(HP+'pos').attrib.update(treatAsChar='1',flowWithText='1',horzAlign='LEFT',horzOffset='0',vertOffset='0')
        tbl.find(HP+'outMargin').attrib.update(left='0',right='0',top='200',bottom='250')
        tr=ET.SubElement(tbl,HP+'tr')
        for col,width in enumerate((36954,8400)):
            tc=deepcopy(cell_template);tc.attrib.update(header='0',hasMargin='1',borderFillIDRef=border_id)
            tc.find(HP+'cellAddr').attrib.update(colAddr=str(col),rowAddr='0')
            tc.find(HP+'cellSpan').attrib.update(colSpan='1',rowSpan='1')
            tc.find(HP+'cellSz').attrib.update(width=str(width),height='7900')
            tc.find(HP+'cellMargin').attrib.update(left='250',right='250',top='250',bottom='250')
            sub=tc.find(HP+'subList');sub.set('vertAlign','CENTER')
            for n in list(sub):sub.remove(n)
            if col==0:
                sub.append(paragraph('자료 바로가기 · '+label,bold=True))
                link=urlpara if urlpara is not None else paragraph(url,size=850)
                f.style(link,size=850,family=0,align='LEFT',line=120,after=0,whole=True)
                prop=f.maps['paraProperties'][link.get('paraPrIDRef')]
                prop.find(HH+'breakSetting').set('breakLatinWord','BREAK_WORD')
                hyperlink(link,url);sub.append(link)
            else:
                pic=deepcopy(pic_template);pid=next_id()
                pic.attrib.update(id=pid,instid=pid,zOrder=str(100+len(records)),href=url)
                size='7400' # 26.1 mm square including the quiet zone.
                for tag in ('sz','orgSz','curSz'):pic.find(HP+tag).attrib.update(width=size,height=size)
                pic.find(HP+'pos').attrib.update(treatAsChar='1',flowWithText='1',horzAlign='CENTER')
                pic.find(HP+'rotationInfo').attrib.update(centerX='3700',centerY='3700')
                for k,(x,y) in enumerate(((0,0),(7400,0),(7400,7400),(0,7400))):
                    pic.find(HP+'imgRect').find(HC+'pt'+str(k)).attrib.update(x=str(x),y=str(y))
                pic.find(HP+'imgClip').attrib.update(left='0',right=size,top='0',bottom=size)
                pic.find(HP+'imgDim').attrib.update(dimwidth=size,dimheight=size)
                pic.find(HC+'img').set('binaryItemIDRef',ident)
                imagepara=paragraph();run=imagepara.find(HP+'run')
                run.remove(run.find(HP+'t'));run.append(pic)
                f.style(imagepara,size=100,line=100,align='CENTER',after=0)
                sub.append(imagepara)
            tr.append(tc)
        host.find(HP+'run').append(tbl)
        return host

    studies=[(353,360,'ResearchGate'),(362,369,'PMC'),(371,378,'WHO'),
             (381,388,'ScienceDirect'),(390,397,'JoCLI'),(399,406,'ACS Publications'),(408,415,'ERIC')]
    for url_i,end_i,label in studies:
        link=ps[url_i];url=direct(link).strip()
        assert url.startswith('https://')
        root.remove(link)
        root.insert(list(root).index(ps[end_i])+1,card(label,url,link))
    extras=[(434,'미국 CTE 교육자료 · AFT','https://www.aft.org/education/CareerAndTechnicalEducation?utm_source'),
            (434,'교사 교육 사례 · AFT Voices','https://aftvoices.org/empowering-educators-afb69475ad06'),
            (542,'반도체 교육과정 · OSHA Training School','https://www.oshatrainingschool.com/10-hour-semiconductor-general-training?utm_source'),
            (610,'직업교육 비교 보고서 · OECD','https://doi.org/10.1787/1a86eb6c-en'),
            (659,'기관 홈페이지 · 일본 문부과학성','https://www.mext.go.jp')]
    last={}
    for anchor,label,url in extras:
        c=card(label,url);after=last.get(anchor,ps[anchor])
        root.insert(list(root).index(after)+1,c);last[anchor]=c
    assert not before-Counter(text_sequence(root)),'Original content removed'
    assets.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='raw-report-qr-') as temp:
        jobs=[{'path':str(Path(temp)/(q['id']+'.png')),'url':q['url']} for q in records]
        qr_command('generate',jobs)
        for job,q in zip(jobs,records):
            im=Image.open(job['path']).convert('RGB')
            im=ImageOps.expand(im,border=4,fill='white')
            im.resize((im.width*8,im.height*8),Image.Resampling.NEAREST).save(assets/(q['id']+'.png'))
    decoded=decode_images([assets/(q['id']+'.png') for q in records])
    assert [x['payloads'] for x in decoded]==[[q['url']] for q in records]
    for q in records:
        ET.SubElement(package.find(OPF+'manifest'),OPF+'item',id=q['id'],href='BinData/'+q['id']+'.png',**{'media-type':'image/png','isEmbeded':'1'})
    def serialize(el,oldtag):
        s=ET.tostring(el,encoding='unicode');tagend=s.index('>')+1
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'+oldtag+s[tagend:]).encode()
    changes={'Contents/section0.xml':serialize_section(root,root_tag),
             'Contents/header.xml':serialize(header,head_tag),
             'Contents/content.hpf':serialize(package,re.search(r'<opf:package\b[^>]*>',package_raw).group(0))}
    with zipfile.ZipFile(source) as zin,zipfile.ZipFile(out,'x') as zout:
        for info in zin.infolist():zout.writestr(info,changes.get(info.filename,zin.read(info.filename)))
        for q in records:zout.writestr('BinData/'+q['id']+'.png',(assets/(q['id']+'.png')).read_bytes())
    assert hashlib.sha256(source.read_bytes()).hexdigest()==source_hash
    result={'source_sha256':source_hash,'output_sha256':hashlib.sha256(out.read_bytes()).hexdigest(),
            'qr':records,'original_text_fragments_preserved':True,'toc_pagination':'pending renderer verification'}
    return result

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('source','output','assets'):p.add_argument(name,type=Path)
    a=p.parse_args();r=refine(a.source,a.output,a.assets)
    (a.assets/'manifest.json').write_text(json.dumps(r,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(r,ensure_ascii=False,indent=2))
