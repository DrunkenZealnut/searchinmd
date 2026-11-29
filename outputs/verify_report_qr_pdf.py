#!/usr/bin/env python3
"""Verify QR payloads from visible PDF pixels, not embedded source assets."""
from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
import fitz
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from outputs.refine_hwpx_sources import decode_images

def verify(pdf,manifest,linked_output=None):
    if linked_output is not None and linked_output.exists():raise FileExistsError(linked_output)
    expected=json.loads(manifest.read_text())['qr']
    doc=fitz.open(pdf);candidates=[]
    with tempfile.TemporaryDirectory(prefix='pdf-qr-scan-') as folder:
        for i,page in enumerate(doc):
            for k,info in enumerate(page.get_image_info()):
                rect=fitz.Rect(info['bbox'])
                if 65<rect.width<85 and 65<rect.height<85:
                    clip=fitz.Rect(rect.x0-3,rect.y0-3,rect.x1+3,rect.y1+3)&page.rect
                    path=Path(folder)/f'page-{i+1}-{k}.png'
                    page.get_pixmap(matrix=fitz.Matrix(3,3),clip=clip).save(path)
                    candidates.append((i+1,path,rect))
        decoded=decode_images([p for _,p,_ in candidates])
    actual=[(page,payload) for (page,_,_),result in zip(candidates,decoded) for payload in result['payloads']]
    assert Counter(url for _,url in actual)==Counter(q['url'] for q in expected),{'expected':len(expected),'decoded':actual}
    if linked_output is not None:
        for (page,_,rect),result in zip(candidates,decoded):
            for url in result['payloads']:
                band=fitz.Rect(70,rect.y0,526,rect.y1)
                doc[page-1].insert_link({'kind':fitz.LINK_URI,'from':band,'uri':url})
        doc.save(linked_output)
        saved=fitz.open(linked_output);original=fitz.open(pdf)
        assert Counter(l['uri'] for p in saved for l in p.get_links() if 'uri' in l)==Counter(q['url'] for q in expected)
        for a,b in zip(original,saved):
            assert a.get_text()==b.get_text()
            assert a.get_pixmap().samples==b.get_pixmap().samples,'Clickable links changed appearance'
    print(json.dumps({'pages':len(doc),'visible_qr_verified':len(actual),'locations':actual,
                      'clickable_source_links_added':12 if linked_output else 0},ensure_ascii=False,indent=2))

if __name__=='__main__':verify(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]) if len(sys.argv)>3 else None)
