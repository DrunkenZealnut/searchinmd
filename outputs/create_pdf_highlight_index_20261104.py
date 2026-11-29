from pathlib import Path
import html
import json
from urllib.parse import quote

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/highlighted/verified_20261104'
data=json.loads((ROOT/'data/highlighted/verification_20261104/workbook_data.json').read_text())
e=html.escape
def href(path):
    return quote(Path(path).relative_to('data/highlighted/verified_20261104').as_posix())
books=''.join(f'<tr><td>{e(b["corpus"])}</td><td><a href="{href(b["pdf"])}">{e(b["book"])}</a></td><td>{b["excel"]:,}</td><td>{b["highlights"]:,}</td><td>{b["missing"]}</td><td>{b["shared"]}</td></tr>' for b in data['report']['books'])
differences=''
for r in data['rows']:
    if r['shown']:continue
    page=r['reference_page'] or r['page']
    status='기존 표시 공유 (추가 주석 없음)' if r['referenced_existing'] else '위치 미확인 (정본 쪽부터 확인)'
    differences+=f'<tr><td>{e(r["sheet"])} {r["excel_row"]}행</td><td>{e(r["keyword"])}</td><td>{e(r["matched"])}</td><td>{e(status)}</td><td><a href="{href(r["pdf"])}#page={page}">PDF {page}쪽</a></td></tr>'
text=f'''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PDF 키워드 표시 및 엑셀 대조 검수</title><style>
body{{font-family:system-ui,sans-serif;max-width:1200px;margin:40px auto;padding:0 24px;color:#20262e;line-height:1.6}}h1{{font-size:28px}}h2{{margin-top:36px;font-size:21px}}a{{color:#174e8c}}table{{width:100%;border-collapse:collapse;font-size:14px}}th{{background:#e9eef4;text-align:left}}td,th{{padding:10px 12px;border-bottom:1px solid #ddd}}td:nth-child(n+3){{font-variant-numeric:tabular-nums}}.notice{{padding:16px 20px;background:#fff4df;border-left:4px solid #c48b22}}.num{{text-align:right}}@media print{{body{{margin:0}}}}
</style><h1>PDF 키워드 표시 및 엑셀 대조 검수</h1>
<p>2026-11-04 · NCS 86권, 교과서 9권 · 기존 표시에서 41건을 보완했습니다.</p>
<p><a href="../../../outputs/pdf-highlight-verification-20261104/PDF_%ED%98%95%EA%B4%91%ED%8E%9C_%EC%97%91%EC%85%80%EB%8C%80%EC%A1%B0_%EA%B2%80%EC%88%98%ED%91%9C_20261104.xlsx">엑셀 검수표 열기</a></p>
<div class="notice"><strong>엑셀 12,724건과 개별 형광펜 주석 12,714개는 10개 차이가 있습니다.</strong><br>
차이 10건 중 5건은 이미 표시된 위치를 공유합니다. 나머지 NCS 5건은 위치 미확인입니다. 기존의 겹침 주석 273개는 별도로 집계했습니다. 고유한 키워드 표시 위치는 12,441곳입니다.</div>
<p>색상은 등급1 노랑, 등급2 주황, 등급3 초록입니다. PDF 주석 팝업에서 키워드·확장 표현·원래 쪽수·표시 쪽수를 확인할 수 있습니다. 원본 PDF는 보존했습니다.</p>
<h2>차이 10건</h2><p>‘기존 표시 공유’는 화면에 해당 글자가 표시되어 있지만 그 엑셀 행만을 위한 추가 주석을 만들지 않은 항목입니다.</p>
<table><thead><tr><th>원본 엑셀 위치</th><th>키워드</th><th>매칭 표현</th><th>검수 결과</th><th>확인</th></tr></thead><tbody>{differences}</tbody></table>
<h2>형광펜 PDF 95권</h2><p>교재명을 누르면 표시 사본이 열립니다. 개별 PDF 주석 수와 엑셀 건수를 권별로 비교했습니다.</p>
<table><thead><tr><th>구분</th><th>교재</th><th>엑셀 출현</th><th>PDF 주석</th><th>차이</th><th>겹침 추가</th></tr></thead><tbody>{books}</tbody></table>
<p>검수 기준: semantic_keyword_recount_20260917.xlsx. 수량·엑셀 행 대응은 전수 대조, 보완한 41건은 전부 화면 확인, 기존 표시는 4종 표본 확인입니다.</p></html>'''
(OUT/'index.html').write_text(text,encoding='utf-8')
(OUT/'README.md').write_text('''# 보완 형광펜 PDF (2026-11-04)

`index.html`을 열어 95권 PDF와 검수 엑셀을 확인하세요.

- 엑셀: 12,724행. 개별 PDF 형광펜: 12,714개. 차이: 10건.
- 차이 10건: 기존 표시 공유 5건, 위치 미확인 5건(NCS).
- 기존 겹침 추가 273개는 유지. 같은 키워드·쪽·좌표의 고유 표시 12,441곳.
- 이번에 41건을 보완. 보완 41건의 좌표는 모두 렌더 확인.
- 원본 PDF·기존 표시본·초기 검수는 보존. 원본 바이트 접두부 보존 95/95권.
- `supplement_log.json`은 보완 위치와 기존 표시 공유 사유를 기록함.
- 수량 검수 근거는 `../verification_20261104/`의 CSV·JSON. 초기 근거는 그 안 `baseline/`.
''',encoding='utf-8')
print('index created: 95 PDFs, 10 differences')
