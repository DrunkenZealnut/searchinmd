"""Add only visually identified missing hits to separate PDF copies."""
from pathlib import Path
import json
import shutil
import sys
import re

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import highlight_pdf_occurrences as h

AUDIT = ROOT/'data/highlighted/verification_20261104'
OUT = ROOT/'data/highlighted/verified_20261104'


def main():
    baseline = json.loads((AUDIT/'baseline/workbook_data.json').read_text())
    log = json.loads((ROOT/'data/highlighted/highlight_log.json').read_text())
    wanted = {(r['corpus'],r['excel_row']):r for r in baseline['rows'] if not r['shown']}
    canonical = h.load_rows(ROOT/'data/semantic_keyword_recount_20260917.xlsx')
    row_map = {}
    for corpus, sheet in h.DETAIL_SHEETS:
        row_map.update({(corpus,i):r for i,r in enumerate([r for r in canonical if r.corpus==corpus],2)})
    # (corpus, Excel row, PDF page, OCR token, occurrence on page, dpi, method)
    specs=[]
    for a,b in [(77,78),(105,106),(245,246),(300,301),(4392,4393),(4555,4556),(4715,4716)]:
        specs.extend([('NCS',a,5,'위생',0,200,'앞부속 예시 그림의 능력단위 셀'),('NCS',b,5,'위생',1,200,'앞부속 예시 그림의 학습모듈 셀')])
    for row,page,token,n in [(10172,64,'위험',0),(10174,64,'위험',2),(10175,64,'인화',0),(10176,64,'건강',0),(10177,65,'위험',0),(10186,65,'위험',1),(10187,65,'건강',0),(10188,65,'위험',2),(10189,65,'인화',1),
                              (4336,150,'위험',0),(4337,150,'폭발',0),(4338,150,'질환',0),(4341,151,'가연성',0),(4344,152,'MSDS',1),(4346,152,'화상',1),
                              (11091,71,'누출',0),(11099,71,'작업환경',0),(11100,71,'산업안전보건법',0),(11104,71,'중독',0),
                              (9364,8,'안전',2),(4853,81,'MSDS',0),(10567,33,'electric shock',0)]:
        specs.append(('NCS',row,page,token,n,200,'실제 쪽의 표·그림 문맥 대조'))
    for row,page in [(1121,40),(1404,48),(2487,20)]:
        specs.append(('NCS',row,page,'안전',0,0,'수행 내용·기기 목록으로 제목의 실제 위치 확인'))
    for row,page,token,n in [(75,112,'소음',0),(114,204,'F1re',0),(136,208,'Radiaton',0),(898,194,'x-선',0),(138,2,'안전',0),(1200,207,'위험',0),(1201,207,'화학물질',0)]:
        specs.append(('교과서',row,page,token,n,400,'400 dpi OCR 및 실제 글자 육안 대조'))
    additions, rejected, outputs = [],[],[]
    for b in log['books']:
        old=Path(b['out']);new=OUT/old.relative_to(ROOT/'data/highlighted')
        new.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(old,new)
        book_specs=[s for s in specs if wanted[(s[0],s[1])]['pdf']==old.relative_to(ROOT).as_posix()]
        with h.fitz.open(new) as doc:
            for corpus,rowno,page,token,occ,dpi,method in book_specs:
                r=row_map[(corpus,rowno)];p=doc[page-1]
                if dpi:
                    root=AUDIT/'.cache400' if dpi==400 else ROOT/'data/highlighted/.cache'
                    cache=root/'ocr'/Path(b['pdf']).stem/f'{page-1}.json'
                    stream=h.CharStream.from_ocr(json.loads(cache.read_text()),p)
                else:
                    stream=h.CharStream.from_rawdict(p)
                needle=h.norm_chars(token)
                hits=list(re.finditer(re.escape(needle),stream.text))
                if occ>=len(hits):
                    rejected.append(dict(corpus=corpus,excel_row=rowno,reason='보완 OCR 후보 부족',page=page,token=token,available=len(hits)));continue
                hit=hits[occ];quads=h.quads_for(stream,hit.start(),hit.end())
                if corpus=='교과서' and rowno==898:
                    # Vision char boxes drifted right; 5x rendered inspection identifies X-선 precisely.
                    quads=[h.fitz.Rect(60.5,376.9,77.0,387.95).quad]
                rect=quads[0].rect
                for q in quads[1:]:rect|=q.rect
                collision=False
                existing=[]
                for a in p.annots():
                    if a.type[1]!='Highlight' or not a.info['title'].startswith(r.keyword+' · '):continue
                    # Check actual quad boxes, not the annotation's padded outer rectangle.
                    verts=a.vertices or []
                    for k in range(0,len(verts),4):
                        ar=h.fitz.Quad(verts[k:k+4]).rect
                        if rect.get_area() and (rect&ar).get_area()/rect.get_area()>0.65:
                            collision=True
                            existing.append(a.xref)
                if collision:
                    rejected.append(dict(corpus=corpus,excel_row=rowno,reason='같은 키워드의 기존 표시와 겹쳐 추가하지 않음',page=page,token=token,existing_xrefs=sorted(set(existing))));continue
                a=h.add_highlight(p,quads,r,page,far=abs(page-r.page)>1,ocr=bool(dpi))
                a.set_info(content=a.info['content']+f'\n2026-11-04 보완: {method}. 엑셀 {rowno}행. OCR 인식: {token}')
                a.update()
                additions.append(dict(corpus=corpus,excel_row=rowno,pdf=new.relative_to(ROOT).as_posix(),page=page,xref=a.xref,rect=list(rect),token=token,dpi=dpi,method=method))
            if book_specs:doc.saveIncr()
        outputs.append(dict(previous=old.relative_to(ROOT).as_posix(),pdf=new.relative_to(ROOT).as_posix()))
    OUT.mkdir(exist_ok=True)
    (OUT/'supplement_log.json').write_text(json.dumps(dict(additions=additions,rejected=rejected,outputs=outputs),ensure_ascii=False,indent=2))
    print('added',len(additions),'rejected',len(rejected))
    print(json.dumps(rejected,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
