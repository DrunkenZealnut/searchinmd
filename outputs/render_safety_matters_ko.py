"""Render the Korean translation, preserving the original page sections.

Requires Python-Markdown and Google Chrome; no remote assets are loaded.
"""
from pathlib import Path
from html.parser import HTMLParser
import hashlib
import json
import re
import subprocess
import tempfile
import time
import markdown

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT/'참고자료/20260910_113550_safety_matters'
SOURCE = DIRECTORY/'20260910_113550_safety_matters.md'
TRANSLATION = DIRECTORY/'20260910_113550_safety_matters_ko.md'
CSS = '''
@page {size:A4; margin:17mm 18mm 18mm; @bottom-center {content:counter(page);font-size:9pt;color:#637083}}
*{box-sizing:border-box}
body{font-family:"Apple SD Gothic Neo","AppleGothic",sans-serif;font-size:10pt;line-height:1.5;color:#192b3d;word-break:normal;overflow-wrap:break-word}
h1{font-size:19pt;line-height:1.35;color:#123b63;margin:14pt 0 10pt}
h2{font-size:14pt;line-height:1.4;color:#123b63;margin:12pt 0 7pt}
h3{font-size:12pt;line-height:1.4;margin:10pt 0 6pt}
h4{font-size:11pt;line-height:1.4;margin:9pt 0 5pt}
h1,h2,h3,h4{break-after:avoid}
p{margin:7pt 0;orphans:3;widows:3}
ul,ol{padding-left:19pt;margin:7pt 0}li{margin:3pt 0}
table{border-collapse:collapse;width:100%;font-size:9.3pt;line-height:1.45;margin:12pt 0;table-layout:fixed}
th,td{border:0.6pt solid #aebdcb;padding:7pt 6pt;vertical-align:top;word-break:keep-all;overflow-wrap:anywhere}
th{background:#e7eef5;color:#173e63;text-align:left}
tr{break-inside:avoid}thead{display:table-header-group}
a{color:#164e78;text-decoration:none}
blockquote{margin:7pt 0;padding:6pt 10pt;border-left:3pt solid #b0bfcd;background:#f3f6f9;font-size:8.8pt;line-height:1.5;color:#4a5865}
blockquote p{margin:0}
p:has(>img:only-child){display:inline-block;vertical-align:middle;margin:4pt 8pt 8pt 0;break-inside:avoid}
img{max-width:170pt;max-height:105pt;object-fit:contain}
img[src*="Figure"]{max-width:300pt;max-height:125pt}
.source-page+.source-page{break-before:page}
.source-label{font-size:8pt;color:#708090;border-bottom:0.5pt solid #ccd5dd;padding-bottom:3pt;margin-bottom:9pt}
.blank{min-height:20pt}
.source-page[data-page="0"] img{max-height:100pt}
.source-page[data-page="19"] img{max-height:85pt}
.source-page[data-page="19"] td,.source-page[data-page="19"] th{padding:5pt 6pt}
'''


def main():
    source = SOURCE.read_text()
    translated = TRANSLATION.read_text()
    source_hash = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    markers = lambda s: re.findall(r'<!-- page: (\d+) -->',s)
    headings = lambda s: re.findall(r'^(#{1,6}) ',s,re.M)
    images = lambda s: re.findall(r'!\[[^\]]*\]\(([^)]+)\)',s)
    tables = lambda s: [line.count('|') for line in s.splitlines() if line.startswith('|')]
    for name, fn in [('page_markers',markers),('heading_levels',headings),('image_order',images),('table_dimensions',tables)]:
        assert fn(source)==fn(translated),name
    for image in images(translated): assert (DIRECTORY/image).is_file(),image
    parts = re.split(r'<!-- page: (\d+) -->',translated)
    sections=[]
    for i in range(1,len(parts),2):
        number,body=parts[i:i+2]
        if number=='0':body=parts[0]+'\n'+body
        content=markdown.markdown(body,extensions=['tables','sane_lists'])
        if not content.strip():content='<div class="blank"></div>'
        sections.append(f'<section class="source-page" data-page="{number}"><div class="source-label">Safety Matters · 한국어 참고 번역 · 원본 {int(number)+1}쪽</div>{content}</section>')
    html = TRANSLATION.with_suffix('.html')
    pdf = TRANSLATION.with_suffix('.pdf')
    html.write_text('<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>Safety Matters — 청소년 노동자를 위한 안전보건교육</title><style>'+CSS+'</style></head><body>'+''.join(sections)+'</body></html>')
    with tempfile.TemporaryDirectory(prefix='safety-matters-chrome-') as profile:
        staged = Path(profile)/'translation.pdf'
        command=['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome','--headless','--disable-gpu','--disable-extensions','--no-first-run','--no-pdf-header-footer',f'--user-data-dir={profile}',f'--print-to-pdf={staged}',html.as_uri()]
        with tempfile.TemporaryFile() as log:
            process=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=log)
            try:
                deadline=time.monotonic()+45
                while time.monotonic()<deadline:
                    if staged.exists() and staged.read_bytes().rstrip().endswith(b'%%EOF'):
                        subprocess.run(['pdfinfo',str(staged)],check=True,stdout=subprocess.DEVNULL)
                        break
                    if process.poll() is not None:raise RuntimeError('Chrome exited without a complete PDF')
                    time.sleep(.2)
                else:raise TimeoutError('PDF generation did not finish within 45 seconds')
            finally:
                # Only the isolated renderer launched above is stopped.
                if process.poll() is None:process.terminate()
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill();process.wait(timeout=5)
        staged.replace(pdf)
    assert pdf.exists() and pdf.stat().st_size>10000
    assert source_hash==hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    class TextBlocks(HTMLParser):
        def __init__(self):super().__init__();self.stack=[];self.blocks=[]
        def handle_starttag(self,tag,attrs):
            if tag in ['p','li','h1','h2','h3','h4','th','td']:self.stack.append([tag,''])
        def handle_data(self,value):
            for entry in self.stack:entry[1]+=value
        def handle_endtag(self,tag):
            if self.stack and self.stack[-1][0]==tag:self.blocks.append(self.stack.pop()[1])
    blocks=TextBlocks();blocks.feed(html.read_text())
    expected=[s for s in blocks.blocks if re.search('[가-힣]',s)]
    normalize=lambda s:re.sub(r'\s+','',s)
    raw=subprocess.run(['pdftotext','-raw',str(pdf),'-'],check=True,capture_output=True,text=True).stdout
    missing=[s for s in expected if normalize(s) not in normalize(raw)]
    assert not missing,missing
    layout=subprocess.run(['pdftotext','-layout',str(pdf),'-'],check=True,capture_output=True,text=True).stdout
    pages=[p for p in layout.split('\f') if p.strip()]
    assert len(pages)==24
    for i,page in enumerate(pages,1):assert f'원본 {i}쪽' in page
    checks={'source_sha256':source_hash,'translation_sha256':hashlib.sha256(TRANSLATION.read_bytes()).hexdigest(),'pdf_sha256':hashlib.sha256(pdf.read_bytes()).hexdigest(),'original_page_markers':len(markers(source)),'preserved_headings':len(headings(source)),'preserved_images':len(images(source)),'preserved_table_rows_including_headers':len(tables(source)),'structure_check':'PASS','notes':'Original illustrations retained; Korean image-text explanations added. Historical US content translated, not localized.'}
    checks.update(pdf_pages=len(pages),verified_korean_text_blocks=len(expected),missing_text_blocks=len(missing),page_mapping_check='24/24 PASS')
    (DIRECTORY/'20260910_113550_safety_matters_ko_checks.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2))
    print(json.dumps(checks,ensure_ascii=False,indent=2))
    print(pdf)


if __name__=='__main__':main()
