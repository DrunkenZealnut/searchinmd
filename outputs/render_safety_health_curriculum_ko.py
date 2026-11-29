"""Render the Korean Youth@Work curriculum Markdown to a paginated PDF."""
from pathlib import Path
import hashlib, json, re, subprocess, tempfile, time
from html.parser import HTMLParser
import markdown

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / '참고자료/20260910_122359_Safety_Health_Curriculum_for_Young_Workers'
SOURCE = DIRECTORY / '20260910_122359_Safety_Health_Curriculum_for_Young_Workers.md'
TRANSLATION = DIRECTORY / '20260910_122359_Safety_Health_Curriculum_for_Young_Workers_ko.md'
CSS = '''
@page{size:A4;margin:13mm 14mm 15mm;@bottom-center{content:counter(page);font-size:8pt;color:#637083}}
*{box-sizing:border-box}body{font-family:"Apple SD Gothic Neo","AppleGothic",sans-serif;font-size:8.5pt;line-height:1.35;color:#192b3d;word-break:normal;overflow-wrap:break-word}
h1{font-size:16pt;line-height:1.25;color:#123b63;margin:10pt 0 6pt}h2{font-size:12pt;line-height:1.3;color:#123b63;margin:8pt 0 5pt}h3{font-size:10.5pt;line-height:1.3;margin:7pt 0 4pt}h4{font-size:9.5pt;line-height:1.3;margin:6pt 0 3pt}h1,h2,h3,h4{break-after:avoid}
p{margin:4pt 0;orphans:2;widows:2}ul,ol{padding-left:16pt;margin:4pt 0}li{margin:1pt 0}table{border-collapse:collapse;width:100%;font-size:7.2pt;line-height:1.25;margin:6pt 0;table-layout:fixed}th,td{border:.4pt solid #aebdcb;padding:3pt 3pt;vertical-align:top;word-break:keep-all;overflow-wrap:anywhere}th{background:#e7eef5;color:#173e63;text-align:left}tr{break-inside:avoid}a{color:#164e78;text-decoration:none}blockquote{margin:5pt 0;padding:4pt 7pt;border-left:2pt solid #b0bfcd;background:#f3f6f9;font-size:7.5pt}img{max-width:150pt;max-height:82pt;object-fit:contain}img[src*="Figure"]{max-width:280pt;max-height:120pt}p:has(>img:only-child){display:inline-block;vertical-align:middle;margin:2pt 5pt 5pt 0;break-inside:avoid}.source-page+.source-page{break-before:page}.source-label{font-size:6.8pt;color:#708090;border-bottom:.4pt solid #ccd5dd;padding-bottom:2pt;margin-bottom:6pt}.blank{min-height:12pt}
'''

def vals(text):
    return re.findall(r'<!-- page: (\d+) -->', text), re.findall(r'^(#{1,6}) ', text, re.M), re.findall(r'!\[[^\]]*\]\(([^)]+)\)', text), [x.count('|') for x in text.splitlines() if x.startswith('|')]

def main():
    source = SOURCE.read_text(encoding='utf-8'); translated = TRANSLATION.read_text(encoding='utf-8')
    sm, sh, si, st = vals(source); tm, th, ti, tt = vals(translated)
    assert sm == tm and sh == th and si == ti and st == tt, (len(sm),len(tm),len(sh),len(th),len(si),len(ti),len(st),len(tt))
    for image in ti: assert (DIRECTORY / image).is_file(), image
    parts = re.split(r'<!-- page: (\d+) -->', translated)
    sections = []
    for i in range(1, len(parts), 2):
        number, body = parts[i:i+2]
        if number == '0': body = parts[0] + '\n' + body
        html = markdown.markdown(body, extensions=['tables','sane_lists'])
        sections.append(f'<section class="source-page" data-page="{number}"><div class="source-label">Youth@Work—Talking Safety · 한국어 참고 번역 · 원본 {int(number)+1}쪽</div>{html or "<div class=blank></div>"}</section>')
    html_path = TRANSLATION.with_suffix('.html'); pdf_path = TRANSLATION.with_suffix('.pdf')
    html_path.write_text('<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>Youth@Work—Talking Safety 한국어 번역</title><style>'+CSS+'</style></head><body>'+''.join(sections)+'</body></html>', encoding='utf-8')
    with tempfile.TemporaryDirectory(prefix='youth-work-chrome-') as profile:
        staged = Path(profile)/'translation.pdf'
        cmd=['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome','--headless','--disable-gpu','--disable-extensions','--no-first-run','--no-pdf-header-footer',f'--user-data-dir={profile}',f'--print-to-pdf={staged}',html_path.as_uri()]
        proc=subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline=time.monotonic()+300
            while time.monotonic()<deadline:
                if staged.exists() and staged.read_bytes().rstrip().endswith(b'%%EOF'):
                    subprocess.run(['pdfinfo',str(staged)],check=True,stdout=subprocess.DEVNULL); break
                if proc.poll() is not None: raise RuntimeError('Chrome exited without PDF')
                time.sleep(.5)
            else: raise TimeoutError('PDF generation exceeded 300 seconds')
        finally:
            if proc.poll() is None: proc.terminate()
            try: proc.wait(timeout=5)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        staged.replace(pdf_path)
    raw = subprocess.run(['pdftotext','-raw',str(pdf_path),'-'],check=True,capture_output=True,text=True).stdout
    layout = subprocess.run(['pdftotext','-layout',str(pdf_path),'-'],check=True,capture_output=True,text=True).stdout
    pages=[p for p in layout.split('\f') if p.strip()]
    class Blocks(HTMLParser):
        def __init__(self): super().__init__(); self.stack=[]; self.blocks=[]
        def handle_starttag(self, tag, attrs):
            if tag in {'p','li','h1','h2','h3','h4','th','td'}: self.stack.append([tag,''])
        def handle_data(self, data):
            for x in self.stack: x[1]+=data
        def handle_endtag(self, tag):
            if self.stack and self.stack[-1][0]==tag: self.blocks.append(self.stack.pop()[1])
    b=Blocks(); b.feed(html_path.read_text(encoding='utf-8')); expected=[x for x in b.blocks if re.search('[가-힣]',x)]
    norm=lambda s: re.sub(r'\s+','',s)
    missing=[x for x in expected if norm(x) not in norm(raw)]
    checks={'source_sha256':hashlib.sha256(SOURCE.read_bytes()).hexdigest(),'translation_sha256':hashlib.sha256(TRANSLATION.read_bytes()).hexdigest(),'pdf_sha256':hashlib.sha256(pdf_path.read_bytes()).hexdigest(),'original_page_markers':len(sm),'preserved_headings':len(sh),'preserved_images':len(si),'preserved_table_rows_including_headers':len(st),'structure_check':'PASS','pdf_pages':len(pages),'expected_source_sections':len(sm),'verified_korean_text_blocks':len(expected),'missing_text_blocks':len(missing),'page_section_labels_found':sum(f'원본 {i+1}쪽' in p for i,p in enumerate(pages)),'notes':'원본 이미지와 Markdown 페이지 구분을 유지한 한국어 참고 번역본입니다. 이미지 내부 영문은 원본 이미지로 보존됩니다.'}
    (DIRECTORY/'20260910_122359_Safety_Health_Curriculum_for_Young_Workers_ko_checks.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(checks,ensure_ascii=False,indent=2)); print(pdf_path)

if __name__=='__main__': main()
