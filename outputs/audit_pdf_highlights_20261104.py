"""Read-only PDF/xlsx reconciliation; writes only a new audit directory."""
from pathlib import Path
from collections import Counter, defaultdict, deque
import csv
import datetime
import hashlib
import json
import re
import sys
import unicodedata

import fitz
import openpyxl

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data/highlighted/verification_20261104'
XLSX = ROOT / 'data/semantic_keyword_recount_20260917.xlsx'


def nfc(s):
    return unicodedata.normalize('NFC', str(s))


def key(d):
    return tuple(nfc(d[k]) for k in ('corpus', 'relpath', 'keyword', 'expression', 'matched', 'tier', 'line', 'page', 'grade'))


def unaudited_books(log, rows):
    """Workbook books this audit never opens: OCR-skipped (failed_books) or absent from the log.

    Their rows stay shown=0 and also sit in unresolved.csv, so the inventory comparison
    alone would pass; the plan asks for every PDF to be checked.
    """
    failed = {(b['corpus'], nfc(b['relpath'])) for b in log.get('failed_books') or []}
    problems = [f'OCR 실패로 건너뛴 권: {c} {p}' for c, p in sorted(failed)]
    audited = {(b['corpus'], nfc(b['relpath'])) for b in log['books']}
    expected = {(r['corpus'], nfc(r['relpath'])) for r in rows}
    problems += [f'감사하지 않은 권: {c} {p}' for c, p in sorted(expected - audited - failed)]
    return problems


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    log = json.loads((ROOT / 'data/highlighted/highlight_log.json').read_text())
    supplemented = '--supplemented' in sys.argv
    supplement = None
    if supplemented:
        supplement = json.loads((ROOT/'data/highlighted/verified_20261104/supplement_log.json').read_text())
        overrides = {x['previous']:x['pdf'] for x in supplement['outputs']}
        for b in log['books']:
            b['out'] = str(ROOT/overrides[Path(b['out']).relative_to(ROOT).as_posix()])
    sha = hashlib.sha256(XLSX.read_bytes()).hexdigest()
    assert sha == log['xlsx_sha256'], 'Workbook changed since highlighting'
    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    rows, queues = [], defaultdict(deque)
    for corpus, sheet in [('NCS', 'NCS_매칭상세'), ('교과서', '교과서_매칭상세')]:
        for rowno, v in enumerate(wb[sheet].iter_rows(min_row=2, values_only=True), 2):
            d = dict(zip(('relpath','keyword','expression','matched','tier','line','page','reason','context','grade','grade_label'), v))
            d = {k: v for k, v in d.items() if k not in ('reason', 'context')}
            d.update(corpus=corpus, sheet=sheet, excel_row=rowno, shown=0, shared=0, ocr=0, actual_page=None, xref=None, rect='', pdf='', color_ok=None, referenced_existing=0, reference_xref=None, reference_page=None, review_reason='')
            queues[key(d)].append(d)
            rows.append(d)
    wb.close()
    books, unexpected, samples, failures = [], [], {}, []
    observed = Counter()
    expected_colors = {int(g): [int(h[i:i+2], 16)/255 for i in (1,3,5)] for g,h in log['colors'].items()}
    for b in log['books']:
        source, target = Path(b['pdf']), Path(b['out'])
        rel = target.relative_to(ROOT).as_posix()
        group = [r for r in rows if r['corpus'] == b['corpus'] and nfc(r['relpath']) == nfc(b['relpath'])]
        for r in group:
            r['pdf'] = rel
        with source.open('rb') as a, target.open('rb') as z:
            original_preserved = True
            while chunk := a.read(1024*1024):
                if chunk != z.read(len(chunk)):
                    original_preserved = False
                    break
        geometries = Counter()
        new, shared, ocr, moved, bad_color = 0, 0, 0, 0, 0
        with fitz.open(source) as src, fitz.open(target) as pdf:
            assert len(src) == len(pdf), rel
            old = {a.xref for p in src for a in p.annots() if a.type[1] == 'Highlight'}
            for page in pdf:
                for a in page.annots():
                    if a.type[1] != 'Highlight' or a.xref in old:
                        continue
                    new += 1
                    info, content = a.info, a.info['content']
                    title = re.fullmatch(r'(.*?) · 등급(\d+) (.*)', info['title'])
                    desc = re.search(r'^등록 표현: (.*?) / 실제 매칭: (.*?) / 계층: (.*?)\n정본 쪽 (\d+), 마크다운 (\d+)줄', content)
                    if not title or not desc:
                        unexpected.append([rel, page.number+1, a.xref, '팝업 형식 불일치'])
                        continue
                    d = dict(corpus=b['corpus'], relpath=b['relpath'], keyword=title[1], grade=int(title[2]), expression=desc[1], matched=desc[2], tier=desc[3], page=int(desc[4]), line=int(desc[5]))
                    observed[(b['corpus'], title[1], desc[3])] += 1
                    if not queues[key(d)]:
                        unexpected.append([rel, page.number+1, a.xref, '대응 엑셀 행 없음'])
                        continue
                    r = queues[key(d)].popleft()
                    color_ok = all(abs(x-y)<0.0001 for x,y in zip(a.colors['stroke'], expected_colors[r['grade']])) and len(a.colors['stroke']) == 3
                    vertices = tuple(round(c, 2) for pair in a.vertices for c in pair)
                    geometries[(title[1], page.number+1, vertices)] += 1
                    is_shared, is_ocr = int('같은 자리 중복 표시' in content), int('OCR 로 다시 읽어 찾음' in content)
                    r.update(shown=1, shared=is_shared, ocr=is_ocr, actual_page=page.number+1, xref=a.xref, rect=', '.join(f'{x:.2f}' for x in a.rect), color_ok=color_ok)
                    shared += is_shared
                    ocr += is_ocr
                    moved += page.number+1 != r['page']
                    bad_color += not color_ok
                    category = '교과서' if b['corpus']=='교과서' else '겹침' if is_shared else 'NCS_OCR' if is_ocr else 'NCS_텍스트'
                    if category not in samples:
                        samples[category] = dict(pdf=rel, page=page.number+1, xref=a.xref, rect=list(a.rect))
            missing = len(group)-sum(r['shown'] for r in group)
            if new + missing != len(group) or bad_color or not original_preserved:
                failures.append(rel)
        books.append(dict(corpus=b['corpus'], book=nfc(source.stem), excel=len(group), highlights=new, missing=missing, shared=shared, unique_keyword_positions=len(geometries), coincident_extra=new-len(geometries), ocr=ocr, moved=moved, color_errors=bad_color, pages=b['pdf_pages'], original_prefix_preserved=original_preserved, pdf=rel, pdf_sha256=hashlib.sha256(target.read_bytes()).hexdigest(), source_sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
        print(f"{len(books)}/95 {b['corpus']}: {len(group)} = {new} + {missing}", flush=True)
    failures.extend(unaudited_books(log, rows))
    unresolved = list(csv.DictReader((ROOT/'data/highlighted/unresolved.csv').open(encoding='utf-8-sig')))
    missing = [r for r in rows if not r['shown']]
    if supplement:
        rejection_map = {(a['corpus'],a['excel_row']):a for a in supplement['rejected']}
        for r in missing:
            a = rejection_map.get((r['corpus'],r['excel_row']))
            if a and a.get('existing_xrefs'):
                r.update(referenced_existing=1,reference_xref=a['existing_xrefs'][0],reference_page=a['page'],review_reason=a['reason'])
            else:
                r['review_reason']='원문에서 일치 위치 미확인. OCR 변환 오류 여부 검토 필요'
    old_missing = Counter(tuple(nfc(r[k]) for k in ('말뭉치','파일','키워드','등록 표현','실제 매칭','줄','정본 쪽','등급')) for r in unresolved)
    new_missing = Counter(tuple(nfc(r[k]) for k in ('corpus','relpath','keyword','expression','matched','line','page','grade')) for r in missing)
    if supplemented:
        assert not (new_missing - old_missing), 'New unresolved rows appeared'
        assert sum((old_missing-new_missing).values()) == len(supplement['additions'])
    else:
        assert old_missing == new_missing, 'Unresolved inventory changed'
    assert not unexpected, unexpected[:3]
    assert not failures, failures
    counts = []
    for corpus in ('NCS','교과서'):
        for keyword in sorted({r['keyword'] for r in rows if r['corpus']==corpus}):
            for tier in sorted({r['tier'] for r in rows if r['corpus']==corpus and r['keyword']==keyword}):
                rr = [r for r in rows if (r['corpus'],r['keyword'],r['tier'])==(corpus,keyword,tier)]
                counts.append(dict(corpus=corpus, keyword=keyword, tier=tier, excel=len(rr), highlights=observed[(corpus,keyword,tier)], missing=sum(not r['shown'] for r in rr), shared=sum(r['shared'] for r in rr)))
    totals = {c:dict(books=sum(b['corpus']==c for b in books), excel=sum(r['corpus']==c for r in rows), highlights=sum(r['shown'] for r in rows if r['corpus']==c), missing=sum(not r['shown'] for r in rows if r['corpus']==c), shared=sum(r['shared'] for r in rows if r['corpus']==c), referenced_existing=sum(r['referenced_existing'] for r in rows if r['corpus']==c), unlocated=sum(not r['shown'] and not r['referenced_existing'] for r in rows if r['corpus']==c)) for c in ('NCS','교과서')}
    report = dict(generated_at=datetime.datetime.now().astimezone().isoformat(), xlsx=XLSX.name, xlsx_sha256=sha, all_rows=len(rows), totals=totals, supplemented=supplemented, added=len(supplement['additions']) if supplement else 0, missing_inventory_matches=old_missing==new_missing, unexpected_annotations=unexpected, failures=failures, original_prefix_preserved=sum(b['original_prefix_preserved'] for b in books), samples=samples, books=books, keywords=counts)
    (OUT/'audit.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    (OUT/'workbook_data.json').write_text(json.dumps(dict(report=report, rows=rows), ensure_ascii=False))
    for name, values in [('row_verification',rows),('missing',missing),('book_counts',books),('keyword_counts',counts)]:
        with (OUT/f'{name}.csv').open('w',encoding='utf-8-sig',newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(values[0]))
            w.writeheader()
            w.writerows(values)
    print(json.dumps(totals,ensure_ascii=False))


if __name__ == '__main__':
    main()
