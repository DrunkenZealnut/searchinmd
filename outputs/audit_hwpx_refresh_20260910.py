"""Read-only audit of XLSX records, dashboard data and refreshed HWPX.

Run from repository root. Writes only audit artifacts, never source inputs.
"""
from collections import Counter, defaultdict
import fnmatch
import hashlib
import json
from pathlib import Path
import re
import subprocess
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'docs/03-analysis/data/hwpx-refresh-audit-20260910'
S = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


def rows(archive, member):
    shared = []
    if 'xl/sharedStrings.xml' in archive.namelist():
        shared = [''.join(x.itertext()) for x in ET.fromstring(archive.read('xl/sharedStrings.xml'))]
    for row in ET.fromstring(archive.read(member)).iter(S + 'row'):
        values = {}
        for cell in row:
            col = re.sub(r'\d', '', cell.attrib['r'])
            value = cell.find(S + 'v')
            if cell.get('t') == 'inlineStr':
                values[col] = ''.join(n.text or '' for n in cell.iter(S + 't'))
            elif cell.get('t') == 's':
                values[col] = shared[int(value.text)]
            elif value is not None:
                values[col] = float(value.text) if '.' in value.text else int(value.text)
            else:
                values[col] = None
        yield int(row.get('r')), values


def text(node):
    return ''.join(n.text or '' for n in node.iter() if n.tag.endswith('}t')).strip()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    workbook = ROOT / 'data/semantic_keyword_recount_20260909.xlsx'
    # 파일명의 검토자 실명 자리는 `*` 로 두고 유일한 일치를 찾는다 — 공개 저장소의 소스에 실명을 적지 않는다.
    pattern = '교정-교정-반도체 교재_피드백(0905)_*_분석데이터수정_20260909.hwpx'
    matches = [p for p in (ROOT / 'data').iterdir() if fnmatch.fnmatchcase(unicodedata.normalize('NFC', p.name), pattern)]
    if len(matches) != 1:
        raise FileNotFoundError(f'Expected one file matching {pattern!r}, found {len(matches)}')
    report = matches[0]
    js = ROOT / 'docs/semantic_recount_data.js'
    data = json.loads(js.read_text().split('=', 1)[1].strip().rstrip(';'))
    evidence = {'sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (workbook, report, js)}}
    details, summary = {}, {}
    issues = []
    with zipfile.ZipFile(workbook) as archive:
        evidence['xlsx_crc'] = archive.testzip()
        evidence['readme'] = [r for _, r in rows(archive, 'xl/worksheets/sheet1.xml')]
        for index, corpus in [(8, 'NCS'), (9, '교과서')]:
            details[corpus] = list(rows(archive, f'xl/worksheets/sheet{index}.xml'))[1:]
        for index, row in list(rows(archive, 'xl/worksheets/sheet3.xml'))[1:]:
            summary[(row['A'], row['B'])] = (index, row)
        evidence['file_summary_checked_rows'] = 0
        evidence['corpora'] = {}
        for corpus, records in details.items():
            by_kw, by_file = defaultdict(Counter), defaultdict(Counter)
            grade_sources, pages = Counter(), defaultdict(set)
            for index, row in records:
                grade = str(row['J']) if row.get('J') else 'unpaged'
                for counts in (by_kw[row['B']], by_file[row['A']]):
                    counts['total'] += 1
                    counts[grade] += 1
                    counts[row['E']] += 1
                grade_sources[row['M']] += 1
                if row.get('G'): pages[(row['A'], row['G'])].add(grade)
            for item in data['keywords']:
                actual = by_kw[item['name']]
                expected = item['corpora'][corpus]
                _, sr = summary[(corpus, item['name'])]
                for key, col in [('total', 'I'), ('1', 'M'), ('2', 'N'), ('3', 'O'), ('unpaged', 'P')]:
                    jsvalue = expected['total'] if key == 'total' else expected['grades'][key]
                    if actual[key] != jsvalue or actual[key] != sr[col]:
                        issues.append([corpus, item['name'], key, actual[key], jsvalue, sr[col]])
            by_file_keyword = defaultdict(Counter)
            for _, row in records:
                c = by_file_keyword[(row['A'],row['B'])]
                c['total'] += 1
                c[str(row['J']) if row.get('J') else 'unpaged'] += 1
            sheet = 6 if corpus=='NCS' else 7
            for _, row in list(rows(archive, f'xl/worksheets/sheet{sheet}.xml'))[1:]:
                c=by_file_keyword[(row['A'],row['B'])]
                for key,col in [('total','F'),('1','I'),('2','J'),('3','K'),('unpaged','L')]:
                    if c[key]!=row[col]: issues.append(['file summary',corpus,row['A'],row['B'],key])
                evidence['file_summary_checked_rows']+=1
            grouped = defaultdict(Counter)
            for name, counts in by_file.items():
                grouped[name.split('/')[0]].update(counts)
            codes = defaultdict(list)
            for name in by_file:
                match = re.search(r'LM\d{10}', name)
                if match: codes[match.group()].append(name)
            evidence['corpora'][corpus] = {
                'records': len(records), 'grades': dict(sum((Counter({k:v for k,v in c.items() if k in ['1','2','3','unpaged']}) for c in by_file.values()), Counter())),
                'grade_sources': dict(grade_sources), 'keywords': by_kw, 'files': by_file,
                'groups': grouped, 'module_codes': len(codes),
                'duplicate_codes': {k:v for k,v in codes.items() if len(v)>1},
                'page_grade_conflicts': sum(len(g)>1 for g in pages.values()),
            }
        evidence['ncs_report_file_inventory'] = []
        for name,c in evidence['corpora']['NCS']['files'].items():
            if 'report' not in name: continue
            source=(ROOT/'data/markdown/ncs'/name).read_text()
            codes=Counter(re.findall(r'190306\d{4}(?:_\d+v\d+)?',source))
            evidence['ncs_report_file_inventory'].append({'file':name,'records':c['total'],'opening':source[:1600],'unique_codes':len(codes),'code_prefixes':dict(Counter(k[:8] for k in codes))})
        evidence['examples'] = {}
        for corpus in details:
            for keyword in ['PSM', '부상', '질병', '보호구']:
                selection = [(i,r) for i,r in details[corpus] if r['B']==keyword]
                evidence['examples'][corpus+'_'+keyword] = selection if corpus=='교과서' and keyword in ['질병','PSM'] else selection[:5]

    with zipfile.ZipFile(report) as archive:
        evidence['hwpx_crc'] = archive.testzip()
        root = ET.fromstring(archive.read('Contents/section0.xml'))
        evidence['images'] = {n: {'size':len(archive.read(n)), 'sha256':hashlib.sha256(archive.read(n)).hexdigest()} for n in archive.namelist() if n.startswith('BinData/')}
        for i in [1,2,3]:
            image=archive.read(f'BinData/image{i}.BMP')
            subprocess.run(['magick','bmp:-',str(OUT/f'image{i}.png')],input=image,check=True,capture_output=True)
    paragraphs = [(p, text(p)) for p in root.iter() if p.tag.endswith('}p') and text(p)]
    parent = {child: node for node in root.iter() for child in node}
    def in_memo(node):
        while node in parent:
            node = parent[node]
            if node.get('type') == 'MEMO': return True
        return False
    body = [(i, ''.join(n.text or '' for n in p.iter() if n.tag.endswith('}t') and not in_memo(n)).strip()) for i,(p,_) in enumerate(paragraphs,1) if not in_memo(p)]
    OUT.joinpath('report-body-no-memos.txt').write_text('\n'.join(f'P{i:04d}\t{t}' for i,t in body),encoding='utf-8')
    evidence['empty_body_with_memo'] = [i for i,t in body if not t and 430<=i<=800]
    OUT.joinpath('report-paragraphs.txt').write_text('\n'.join(f'P{i:04d}\t{t}' for i,(_,t) in enumerate(paragraphs,1)), encoding='utf-8')
    tables = []
    for table in (n for n in root.iter() if n.tag.endswith('}tbl')):
        table_rows = [[text(cell) for cell in row if cell.tag.endswith('}tc')] for row in table if row.tag.endswith('}tr')]
        tables.append(table_rows)
    evidence['tables'] = tables
    table_checks = []
    for table in tables:
        if len(table)>1 and table[1] == ['키워드', '언급 건수', '주요 특징', '해석']:
            corpus = '교과서' if len(table)>20 else 'NCS'
            for row in table[2:]:
                if row[0] not in evidence['corpora'][corpus]['keywords']: continue
                item = evidence['corpora'][corpus]['keywords'][row[0]]
                numbers = re.findall(r'등급 1·2·3: ([\d,]+)·([\d,]+)·([\d,]+)건',row[2])
                correct = int(row[1].replace(',','')) == item['total'] and numbers and [int(v.replace(',','')) for v in numbers[0]] == [item.get(k,0) for k in ['1','2','3']]
                table_checks.append([corpus,row[0],correct])
                if not correct: issues.append(['hwpx table',corpus,row])
    evidence['table_keyword_checks'] = table_checks
    fields = defaultdict(Counter)
    for name,c in evidence['corpora']['교과서']['files'].items():
        compact=unicodedata.normalize('NFC',name).replace(' ','')
        group = '개발' if '기초기술' in compact or '반도체기초' in compact else '장비' if '유지보수' in compact else '재료·인프라' if '인프라' in compact else '제조'
        fields[group].update(c)
    evidence['textbook_fields']=fields
    checks=[]
    def number(s): return int(re.sub(r'[^\d]','',s))
    for row in tables[7][2:6]:
        c=fields[row[0].replace('반도체 ','')]
        expected=f"{c['total']/1293*100:.1f}% / {c['1']}·{c['2']}·{c['3']}"
        checks.append(['표8',row[0],number(row[3])==c['total'] and row[4]==expected])
    for row in tables[10][2:6]:
        c=evidence['corpora']['NCS']['groups'][row[0].replace(' ','')]
        checks.append(['표11',row[0],number(row[2])==c['total'] and row[3]=='·'.join(f'{c[g]:,}' for g in ['1','2','3']) and number(row[4])==c.get('unpaged',0) and row[5]==f"{c['total']/12875*100:.1f}"])
    for table_index,corpus,denom in [(8,'교과서',1293),(11,'NCS',12062)]:
        for g,row in enumerate(tables[table_index][2:5],1):
            c=evidence['corpora'][corpus]['grades'][str(g)]
            offset=2 if corpus=='교과서' else 1
            checks.append(['표9' if corpus=='교과서' else '표12',g,number(row[offset])==c and row[offset+1]==f'{c/denom*100:.1f}%'])
    evidence['field_grade_table_checks']=checks
    issues.extend([row for row in checks if not row[-1]])
    evidence['bundle_table7']={'names':['사망','끼임','산업안전보건법','MSDS','추락','공정안전관리','직업병','물질안전보건자료'], 'counts':[evidence['corpora']['교과서']['keywords'].get(k,{}).get('total',0) for k in ['사망','끼임','산업안전보건법','MSDS','추락','공정안전관리','직업병','물질안전보건자료']]}
    evidence['numeric_mismatches'] = issues
    OUT.joinpath('evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
    appendix=['# 엑셀 매칭상세 독립 재집계 (2026-09-10)','', '| 영역 | 키워드 | 출현 | 등급1 | 등급2 | 등급3 | 미확정 |','|---|---|---:|---:|---:|---:|---:|']
    for corpus in ['교과서','NCS']:
        for keyword in [item['name'] for item in data['keywords']]:
            c=evidence['corpora'][corpus]['keywords'].get(keyword,{})
            appendix.append('| '+' | '.join([corpus,keyword]+[str(c.get(k,0)) for k in ['total','1','2','3','unpaged']])+' |')
    OUT.joinpath('keyword-recount.md').write_text('\n'.join(appendix)+'\n',encoding='utf-8')
    print('Evidence:', OUT)
    print('Numeric mismatches:', issues)
    print('Keyword table checks:',len(table_checks), 'passed:',sum(r[2] for r in table_checks))
    for corpus, item in evidence['corpora'].items():
        print(corpus, item['records'], item['grades'], item['grade_sources'], 'module codes',item['module_codes'])
        print('Duplicate codes:',item['duplicate_codes'])


if __name__ == '__main__':
    main()
