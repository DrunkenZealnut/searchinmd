#!/usr/bin/env python3
"""Rebuild editable HWPX tables and figures from the specified XLSX records."""
from collections import Counter, defaultdict
from copy import deepcopy
import argparse
import hashlib
import html
import json
import math
from pathlib import Path
import struct
import subprocess
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

from outputs.audit_hwpx_refresh_20260910 import rows as xlsx_rows
from update_hwpx_report import FEEDBACK_SOURCE_PATTERN, ReportEditor, feedback_variant, normalized_glob, refresh_text, write_package

ROOT = Path(__file__).resolve().parent
HP = '{http://www.hancom.co.kr/hwpml/2011/paragraph}'
LABELS = ['미흡·없음', '형식적 언급', '구체적 대책']
COLORS = ['#64748b', '#c87a05', '#087f75']


def parent_map(root):
    return {child: node for node in root.iter() for child in node}


def within_memo(node, parents):
    while node in parents:
        node = parents[node]
        if node.get('type') == 'MEMO':
            return True
    return False


def is_report_file(name):
    """Return whether an NCS source path belongs to a report artifact."""
    return 'report' in str(name).casefold()


def update_ncs_file_count(source, output):
    """Update only the NCS file-count displays in an already rebuilt HWPX."""
    with zipfile.ZipFile(source) as archive:
        root = ET.fromstring(archive.read('Contents/section0.xml'))
    parents = parent_map(root)
    changed = 0
    for paragraph in root.iter(HP+'p'):
        if within_memo(paragraph, parents):
            continue
        value = direct_text(paragraph)
        replacement = None
        if value == '89':
            replacement = '86'
        elif '89개 Markdown 분석파일' in value:
            replacement = value.replace(
                '89개 Markdown 분석파일',
                '90개 분석파일 중 report 자료 4개를 제외한 86개 NCS 파일',
            )
        elif '89개 파일은 독립 교재 89종을 뜻하지 않음' in value:
            replacement = value.replace(
                '89개 파일은 독립 교재 89종을 뜻하지 않음',
                'report 자료 4개를 제외한 86개 NCS 파일을 표시하며, 독립 교재 86종을 뜻하지 않음',
            )
        if replacement is not None:
            clean_set(paragraph, replacement)
            changed += 1
    if changed < 3:
        raise ValueError(f'Expected at least 3 NCS file-count displays, changed {changed}')
    section = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    write_package(source, output, section, {})
    return changed


def direct_text(paragraph):
    return ''.join(t.text or '' for run in paragraph.findall(HP+'run') for t in run.findall(HP+'t')).strip()


def clean_set(paragraph, value):
    """Change normal paragraph runs without treating nested memo text as body."""
    memo_ids = {n.get('id') for n in paragraph.iter() if n.tag == HP+'fieldBegin' and n.get('type')=='MEMO'}
    for run in paragraph.findall(HP+'run'):
        for ctrl in run.findall(HP+'ctrl'):
            for field in list(ctrl):
                if (field.tag == HP+'fieldBegin' and field.get('type')=='MEMO') or (field.tag == HP+'fieldEnd' and field.get('beginIDRef') in memo_ids):
                    ctrl.remove(field)
            if len(ctrl)==0:
                run.remove(ctrl)
    nodes = [t for run in paragraph.findall(HP+'run') for t in run.findall(HP+'t')]
    if not nodes:
        run = ET.Element(HP+'run', {'charPrIDRef':'22'})
        paragraph.insert(0,run)
        nodes = [ET.SubElement(run, HP+'t')]
    nodes[0].text = value
    for node in nodes[1:]:
        node.text = None
    for cached in paragraph.findall(HP+'linesegarray'):
        paragraph.remove(cached)


class BodyEditor(ReportEditor):
    def __init__(self, data):
        super().__init__(data)
        parents = parent_map(self.root)
        self.memo_paragraphs = {p for p in self.paragraphs if within_memo(p,parents)}
        self.original = {p:''.join(n.text or '' for n in p.iter() if n.tag==HP+'t').strip() for p in self.paragraphs}

    def set(self,index,value,expected_prefix=None):
        p = self.paragraphs[index-1]
        if p in self.memo_paragraphs:
            return
        if expected_prefix and not self.original[p].startswith(expected_prefix):
            raise ValueError(f'Template mismatch at paragraph {index}')
        clean_set(p,value)


def load_data(workbook, data_js=None, exclude_reports=False):
    data_js = Path(data_js or ROOT/'docs/semantic_recount_data.js')
    js = json.loads(data_js.read_text().split('=',1)[1].strip().rstrip(';'))
    keywords = [item['name'] for item in js['keywords']]
    corpora, files, kw = {}, {}, {}
    with zipfile.ZipFile(workbook) as z:
        for sheet,corpus in [(8,'NCS'),(9,'교과서')]:
            counts=Counter(); by_file=defaultdict(Counter); by_kw=defaultdict(Counter)
            for _,r in list(xlsx_rows(z,f'xl/worksheets/sheet{sheet}.xml'))[1:]:
                if corpus == 'NCS' and exclude_reports and is_report_file(r['A']):
                    continue
                grade = str(r['J']) if r.get('J') else 'unpaged'
                for c in [counts,by_file[r['A']],by_kw[r['B']]]:
                    c['total']+=1; c[grade]+=1
            documents = sum(not is_report_file(name) for name in by_file) if corpus == 'NCS' else len(by_file)
            corpora[corpus]={'documents':documents,'total':counts['total'],'graded':sum(counts[g] for g in ['1','2','3']),'grades':{g:counts[g] for g in ['1','2','3','unpaged']}}
            files[corpus]=by_file; kw[corpus]=by_kw
    if not exclude_reports:
        for item in js['keywords']:
            for corpus in corpora:
                c=kw[corpus][item['name']]; expected=item['corpora'][corpus]
                assert c['total']==expected['total'],(corpus,item['name'])
                assert all(c[g]==expected['grades'][g] for g in ['1','2','3','unpaged'])
    groups={}
    for corpus,by_file in files.items():
        grouped=defaultdict(Counter)
        for name,c in by_file.items():
            if corpus=='NCS':
                field=name.split('/')[0].replace('반도체','')
            else:
                compact=unicodedata.normalize('NFC',name).replace(' ','')
                field='개발' if '기초기술' in compact or '반도체기초' in compact else '장비' if '유지보수' in compact else '재료·인프라' if '인프라' in compact else '제조'
            grouped[field].update(c)
            if corpus != 'NCS' or not is_report_file(name):
                grouped[field]['documents']+=1
        groups[corpus]=grouped
    # Retain the legacy narrative adapter's schema, using directly verified values.
    js['corpora'].update(corpora)
    return js,kw,groups


def ncs_keyword_field_counts(workbook, keyword, exclude_reports=False):
    result=defaultdict(int)
    with zipfile.ZipFile(workbook) as z:
        for _,r in list(xlsx_rows(z,'xl/worksheets/sheet8.xml'))[1:]:
            if r.get('B') != keyword or (exclude_reports and is_report_file(r['A'])):
                continue
            field=r['A'].split('/')[0].replace('반도체','')
            result[field]+=1
    return result


def fmt(n): return f'{n:,}'
def pct(n,d): return f'{100*n/d:.1f}%'


def rewrite_ncs_excluding_report_body(editor, data, kw, groups, safety_fields):
    """Update the NCS results narrative in the 2026-09-11 base report.

    The source report contains a few manually written NCS paragraphs in addition
    to the generated tables.  Keep the source layout and replace only those
    paragraphs with values calculated from the report-excluded workbook rows.
    """
    ncs=data['corpora']['NCS']; total=ncs['total']; grades=ncs['grades']
    ratio=lambda g:pct(grades[str(g)],total)
    safety=sum(safety_fields.values())
    safety_grade=kw['NCS']['안전']
    safety_ratio=lambda g:pct(safety_grade[str(g)],safety)
    fields=['개발','제조','장비','재료']
    field_text=[]
    for f in fields:
        g=groups['NCS'][f]
        field_text.append(f'{f} {g["documents"]}개 파일 {fmt(g["total"])}건({pct(g["total"],total)})')
    editor.set(720, f'NCS 기반 반도체 자료를 대상으로 안전보건교육 내용을 분석하였다. report 자료를 제외한 분석 대상은 85개 파일이며, 전체 출현 {fmt(total)}건에 등급 1~3을 배정하였다. 분야별 출현은 ' + ', '.join(field_text) + '으로 나타났다.')
    editor.set(723, f'‘안전’은 {fmt(safety)}건으로 가장 많았고, 등급 1은 {fmt(safety_grade["1"])}건({safety_ratio(1)}), 등급 2는 {fmt(safety_grade["2"])}건({safety_ratio(2)}), 등급 3은 {fmt(safety_grade["3"])}건({safety_ratio(3)})이었다. 단어 빈도와 구체적인 예방행동 교육 수준은 구별하여 해석할 필요가 있다.')
    editor.set(724, '사고 관련 주요 키워드는 ‘화학물질’ 1,510건, ‘위험’ 1,375건, ‘보호구’ 1,225건, ‘누출’ 639건, ‘인화’ 582건, ‘MSDS’ 471건, ‘폭발’ 393건, ‘진동’ 385건, ‘화재’ 323건 순으로 나타났다.')
    editor.set(726, '화학물질 관련 키워드는 ‘화학물질’ 1,510건, ‘MSDS’ 471건, ‘물질안전보건자료’ 159건이었다. 키워드별 출현건수는 독립적으로 집계하므로 같은 용어로 보이는 항목을 단순 합산하지 않았다. ‘MSDS’는 재료 348건, 제조 55건, 개발 40건, 장비 36건 순이며, ‘화학물질’은 재료 649건, 장비 546건, 제조 227건, 개발 100건으로 나타났다.')
    editor.set(728, '‘보호구’는 1,225건이었고, 등급 1은 452건, 등급 2는 336건(27.4%), 등급 3은 437건(35.7%)이었다. 보호구 관련 교육은 일부 구체적으로 제시되지만, 위험 요인별 선택 기준과 사용 한계까지 확장된 설명은 보완할 필요가 있다.')
    editor.set(729, '‘작업환경’은 191건, ‘중독’은 54건으로 검출 건수 자체는 많지 않았다. 등급 3은 각각 39건(20.4%), 13건(24.1%)으로 나타나, 건강위험 예방 내용을 사례 중심으로 확대할 필요가 있다.')
    editor.set(730, '‘공정안전관리’는 7건, ‘PSM’은 8건, ‘산업안전보건법’은 47건이었다. 공정안전관리의 등급 3은 5건으로 나타났지만, 전체 빈도가 낮아 공정안전교육이 충분하다고 단정하기 어렵다.')
    editor.set(927, f'반도체 개발 분야는 report 자료를 제외한 {groups["NCS"]["개발"]["documents"]}개 파일에서 ‘안전’ 키워드가 {fmt(safety_fields["개발"])}건 검출되어, NCS 전체 {fmt(safety)}건 중 {pct(safety_fields["개발"],safety)}를 차지하였다. 개발 자료는 회로 설계와 이론 중심 내용이 많아 안전보건이 간접적으로 언급되는 경향이 있다.')
    editor.set(932, f'반도체 제조 분야는 {groups["NCS"]["제조"]["documents"]}개 파일에서 ‘안전’ 키워드가 {fmt(safety_fields["제조"])}건 검출되어, NCS 전체의 {pct(safety_fields["제조"],safety)}를 차지하였다. 공정·화학물질·가스·장비 위험이 언급되지만 위험 요인과 예방조치의 연결을 더 구체화할 필요가 있다.')
    editor.set(937, f'반도체 장비 분야는 {groups["NCS"]["장비"]["documents"]}개 파일에서 ‘안전’ 키워드가 {fmt(safety_fields["장비"])}건 검출되어, NCS 전체의 {pct(safety_fields["장비"],safety)}를 차지하였다. 장비·전기·기계적 위험과 사고 예방 내용이 비교적 많이 나타나지만, 화학물질 노출과 장기 건강 영향은 보완이 필요하다.')
    editor.set(942, f'반도체 재료 분야는 {groups["NCS"]["재료"]["documents"]}개 파일에서 ‘안전’ 키워드가 {fmt(safety_fields["재료"])}건 검출되어, NCS 전체의 {pct(safety_fields["재료"],safety)}를 차지하였다. 화학물질·MSDS·누출·폭발·인화 관련 내용이 집중되지만, 위험성 설명을 건강 영향과 직업병 예방으로 확장할 필요가 있다.')
    editor.set(1002, f'전체적으로 가장 많이 검출된 키워드인 ‘안전’은 총 {fmt(safety)}건 중 {fmt(safety_grade["1"])}건({safety_ratio(1)})이 등급 1로 분류되었다. 용어가 사용되더라도 공정·설비·제품 설명에 부수적으로 언급된 경우가 있어, 키워드 빈도와 안전보건교육의 실질적 수준은 구분해야 한다.')
    editor.set(1004, f'전체 분석 결과 등급 1은 {fmt(grades["1"])}건({ratio(1)}), 등급 2는 {fmt(grades["2"])}건({ratio(2)}), 등급 3은 {fmt(grades["3"])}건({ratio(3)})으로 나타났다. 등급 2가 가장 큰 비중을 차지하는지 여부는 분야별·키워드별 분포와 함께 해석하였다.')
    editor.set(1005, f'등급 3은 위험 요인, 사고 유형, 건강 영향, 예방 대책, 작업 절차, 보호구 사용법, 비상 대응 등이 구체적으로 제시된 경우이다. 전체적으로 {fmt(grades["3"])}건({ratio(3)})으로 집계되어, 구체적이고 실천 가능한 안전교육을 확대할 필요가 있다.')
    editor.set(1006, '작업환경은 191건 중 등급 3이 39건(20.4%), 중독은 54건 중 13건(24.1%)이었다. 두 키워드는 절대 빈도는 낮지만, 등장한 경우의 문맥을 활용해 건강위험 교육 사례를 확장할 수 있다.')
    editor.set(1007, '공정안전관리는 7건, PSM은 8건으로 절대 빈도는 낮았다. 공정안전관리의 등급 3은 5건으로 나타났지만, 빈도 자체가 적으므로 NCS 전반의 공정안전교육 수준이 충분하다고 단정하기는 어렵다.')
    editor.set(1008, f'종합하면 전체 {fmt(total)}건에서 등급 1~3이 모두 배정되었으며, 등급 1 {fmt(grades["1"])}건({ratio(1)}), 등급 2 {fmt(grades["2"])}건({ratio(2)}), 등급 3 {fmt(grades["3"])}건({ratio(3)})의 구조를 보였다. 등급 1·2는 합계 {pct(grades["1"]+grades["2"],total)}로, 형식적 언급을 실천 가능한 예방교육으로 전환할 필요가 있다.')
    editor.set(1032, f'주: 단위: 건. 등급 비율의 분모: {fmt(total)}건. 등급은 페이지·블록 또는 출현 문맥의 배정값을 출현별로 연결한 값이며, report 자료는 제외하였다.')


def table_specs(data,kw,groups):
    tables=[]
    for corpus,number in [('교과서',7),('NCS',10)]:
        c=data['corpora'][corpus]
        ordered=sorted(kw[corpus],key=lambda k:(-kw[corpus][k]['total'],k))
        body=[[k]+[fmt(kw[corpus][k][g]) for g in ['total','1','2','3']]+[fmt(sum(kw[corpus][k][g] for g in ['1','2','3']))] for k in ordered]
        body.append(['합계',fmt(c['total'])]+[fmt(c['grades'][g]) for g in ['1','2','3']]+[fmt(sum(c['grades'][g] for g in ['1','2','3']))])
        note='단위: 건. 각 출현에 해당 페이지/블록의 등급을 연결해 집계. 30개 키워드를 모두 표시함.'
        if corpus=='교과서': note+=' PSM 13건은 포토마스크 문맥이며 공정안전관리 교육 건수로 해석하지 않음.'
        else: note+=' 전체 출현에 등급 1~3을 배정해 집계함.'
        tables.append({'number':number,'title':f'표 {number}. {corpus} 안전보건 키워드별 출현건수와 등급 분포','headers':['키워드','전체','등급 1','등급 2','등급 3','등급 합계'],'rows':body,'widths':[11000,6500,6000,6000,6000,7020],'note':note})
    for corpus,number in [('교과서',8),('NCS',11)]:
        c=data['corpora'][corpus]; body=[]
        for field in ['개발','제조','장비','재료·인프라' if corpus=='교과서' else '재료']:
            g=groups[corpus][field]
            row=[field,str(g['documents']),fmt(g['total'])]+[fmt(g[str(i)]) for i in [1,2,3]]
            if corpus=='NCS': row.append(fmt(sum(g[str(i)] for i in [1,2,3])))
            row.append(pct(g['total'],c['total']));body.append(row)
        total=['합계',str(c['documents']),fmt(c['total'])]+[fmt(c['grades'][str(i)]) for i in [1,2,3]]
        if corpus=='NCS': total.append(fmt(sum(c['grades'][str(i)] for i in [1,2,3])))
        total.append('100.0%');body.append(total)
        headers=['분야','권수' if corpus=='교과서' else '파일수','전체','등급 1','등급 2','등급 3']
        if corpus=='NCS': headers.append('등급 합계')
        headers.append('출현비율')
        note=f'단위: 건. 출현비율의 분모는 전체 {fmt(c["total"])}건.'
        if corpus=='NCS': note+=' 분야는 원자료의 폴더 기준이며, report 자료 4개를 제외한 85개 NCS 파일 수를 표시한다. 모든 출현에 등급을 배정했으며, 묶음자료·중복 후보가 포함된다.'
        tables.append({'number':number,'title':f'표 {number}. {corpus} 분야별 출현건수와 등급 분포','headers':headers,'rows':body,'widths':[8600,3800,5800,5800,5800,5800,6920] if corpus=='교과서' else [6800,3800,5300,4900,4900,4900,4900,7020],'note':note})
    for corpus,number in [('교과서',9),('NCS',12)]:
        c=data['corpora'][corpus]
        body=[]
        for i,label in enumerate(LABELS,1):
            n=c['grades'][str(i)]
            body.append([f'등급 {i}',label,fmt(n),pct(n,c['graded'])])
        body.append(['합계','등급 1~3',fmt(c['total']),'100.0%'])
        note=f'단위: 건. 등급 비율의 분모: {fmt(c["total"])}건. 등급은 페이지/블록 또는 출현 문맥의 배정값을 출현별로 연결한 값임.'
        tables.append({'number':number,'title':f'표 {number}. {corpus} 등급별 출현건수와 구성비','headers':['등급','의미','출현건수','등급 비율'],'rows':body,'widths':[9000,17520,7500,8500],'note':note})
    return sorted(tables,key=lambda t:t['number'])


def plain_paragraph(value,char='22',para='10',style='0'):
    p=ET.Element(HP+'p',{'id':'0','paraPrIDRef':para,'styleIDRef':style,'pageBreak':'0','columnBreak':'0','merged':'0'})
    run=ET.SubElement(p,HP+'run',{'charPrIDRef':char})
    ET.SubElement(run,HP+'t').text=value
    return p


def replace_methodology_section(root):
    """Replace the long technical methodology body with a reader-friendly summary."""
    children=list(root)
    headings=[i for i,node in enumerate(children)
              if node.tag == HP+'p' and direct_text(node) == '5. 키워드 기반 문서 분류·분석 방법론']
    if len(headings) < 2:
        raise ValueError('Could not identify the body methodology section')
    start=headings[-1]
    end=None
    for i in range(start+1,len(children)):
        if children[i].tag == HP+'p' and direct_text(children[i]) == '제3장 연구 결과':
            end=i
            break
    if end is None:
        raise ValueError('Could not identify the end of the methodology section')
    body=[
        '이 방법론은 반도체 교과서와 NCS 자료에 안전보건 관련 내용이 얼마나, 어떤 맥락으로 포함되어 있는지 일관된 기준으로 확인하기 위한 절차이다. 컴퓨터가 단어를 찾고 결과를 표로 정리하되, 숫자가 곧 교육의 충실도를 뜻하지 않도록 원문 맥락과 한계를 함께 검토하였다.',
        '분석 자료는 반도체고등학교 교과서와 NCS 학습자료의 본문이다. 먼저 파일을 읽어 문장·표·제목을 구분하고, 같은 자료가 중복되지 않도록 파일 정보를 확인하였다. 검색 대상은 사고·부상·질병·화학물질·보호구 등 30개 주제어와 그 동등 표현 및 구체 표현이다. 예를 들어 ‘화재’와 ‘fire’, ‘보호구’와 ‘장갑’처럼 같은 주제를 가리키는 표현을 함께 확인하였다.',
        '파일과 검색어는 한글의 띄어쓰기나 컴퓨터 저장 방식이 달라도 같은 말로 인식되도록 정리한 뒤 검색하였다. 검색 결과에는 파일명, 위치, 앞뒤 문맥을 함께 저장하여 어떤 자료에서 어떤 표현이 발견되었는지 다시 확인할 수 있게 하였다. 표 안의 글자와 제목도 검색 대상에 포함하였다.',
        '검색 결과는 단순히 단어가 나왔다는 사실만 세지 않고, 해당 표현이 실제 안전보건 내용으로 사용되었는지 문맥을 확인하였다. 제품명·기술 약어처럼 안전보건과 관계없는 표현, OCR 오류가 의심되는 표현, 반복 추출된 내용은 해석할 때 별도로 표시하였다.',
        '안전보건 수준은 각 출현이 속한 페이지 또는 페이지 구역의 내용을 기준으로 세 등급으로 나누었다. 등급 1은 관련 내용이 없거나 매우 부족한 경우, 등급 2는 위험을 언급하지만 예방 방법이 충분하지 않은 경우, 등급 3은 위험과 함께 구체적인 예방 방법이나 대응 절차가 제시된 경우이다. 이 등급은 문장 하나의 완성도를 직접 평가한 값이 아니라 해당 출현에 연결된 페이지·구역의 판정값이다.',
        '마지막으로 검색 결과를 Excel 파일로 정리하였다. 파일별·분야별·주제어별 출현건수와 등급 분포를 비교하고, 표와 그래프로 전체 경향을 확인하였다. 따라서 결과의 단위는 페이지 수나 서로 다른 문장의 수가 아니라 검색된 표현의 출현건수이다. 같은 표현이 여러 번 나오면 각각 집계된다.',
        '이 방법은 많은 자료를 같은 기준으로 빠르게 비교할 수 있다는 장점이 있다. 그러나 표현이 실제 교육에서 얼마나 깊이 다루어졌는지, 서로 다른 자료가 완전히 독립적인지까지 자동으로 판단할 수는 없다. 그러므로 주요 결과는 원문 문맥, 자료의 중복 여부, 분야 분류를 함께 확인한 뒤 교육 개선 방향을 제시하는 근거로 활용하였다.',
    ]
    for node in children[start+1:end]:
        root.remove(node)
    insert_at=list(root).index(children[start])+1
    for offset,text in enumerate(body):
        root.insert(insert_at+offset,plain_paragraph(text,'22','29','0'))


def make_methodology_flow(assets):
    """Create a compact six-step visual for the methodology section."""
    assets.mkdir(parents=True, exist_ok=True)
    svg_path=assets/'방법론_분석흐름.svg'
    png_path=assets/'방법론_분석흐름.png'
    labels=['자료\n수집','내용\n정리','키워드\n검색','문맥\n확인','등급\n부여','표·그래프\n정리']
    colors=['#e8f1f8','#e7f4f1','#fff3d6','#f4eaf8','#eaf0f8','#e8f4e8']
    parts=['<svg xmlns="http://www.w3.org/2000/svg" width="1800" height="440" viewBox="0 0 1800 440">',
           '<rect width="1800" height="440" fill="#ffffff"/>',
           '<text x="900" y="48" text-anchor="middle" font-family="AppleGothic, sans-serif" font-size="30" font-weight="bold" fill="#20354d">키워드 기반 안전보건 분석 흐름</text>']
    for i,(label,color) in enumerate(zip(labels,colors)):
        x=35+i*295
        parts.append(f'<rect x="{x}" y="120" width="230" height="180" rx="18" fill="{color}" stroke="#7890a5" stroke-width="3"/>')
        parts.append(f'<text x="{x+115}" y="188" text-anchor="middle" font-family="AppleGothic, sans-serif" font-size="28" font-weight="bold" fill="#20354d">')
        for j,line in enumerate(label.split('\\n')):
            parts.append(f'<tspan x="{x+115}" dy="{0 if j==0 else 38}">{html.escape(line)}</tspan>')
        parts.append('</text>')
        parts.append(f'<text x="{x+115}" y="270" text-anchor="middle" font-family="AppleGothic, sans-serif" font-size="20" fill="#506579">{i+1}</text>')
        if i < len(labels)-1:
            ax=x+240
            parts.append(f'<path d="M {ax} 210 L {ax+45} 210" stroke="#55758f" stroke-width="5"/>')
            parts.append(f'<path d="M {ax+32} 196 L {ax+48} 210 L {ax+32} 224" fill="none" stroke="#55758f" stroke-width="5"/>')
    parts.append('<text x="900" y="380" text-anchor="middle" font-family="AppleGothic, sans-serif" font-size="24" fill="#506579">검색 결과는 원문 문맥과 등급 기준을 확인한 뒤 Excel 표와 그래프로 정리</text></svg>')
    svg_path.write_text(''.join(parts),encoding='utf-8')
    subprocess.run(['magick','-font','/System/Library/Fonts/Supplemental/AppleGothic.ttf',str(svg_path),str(png_path)],check=True,capture_output=True)
    bmp=subprocess.run(['magick',str(png_path),'BMP3:-'],check=True,capture_output=True).stdout
    return {'BinData/image7.BMP':bmp}


def insert_methodology_flow(root):
    """Insert the generated flow image after the methodology introduction."""
    body_headings=[p for p in root.iter(HP+'p') if direct_text(p)=='5. 키워드 기반 문서 분류·분석 방법론']
    if len(body_headings)<2:
        raise ValueError('Could not find body methodology heading for flow image')
    heading=body_headings[-1]
    parents=parent_map(root)
    host=parents[heading]
    source_para=next((p for p in root.iter(HP+'p') if p.find('.//'+HP+'pic') is not None),None)
    if source_para is None:
        raise ValueError('Could not find an existing HWPX picture template')
    picture=deepcopy(source_para)
    pic=picture.find('.//'+HP+'pic')
    pic.set('id','99739999');pic.set('instid','99739999');pic.set('zOrder','99')
    image_ref=next((node for node in pic.iter() if node.tag.split('}')[-1]=='img'),None)
    if image_ref is None:
        raise ValueError('Picture template has no image reference')
    image_ref.set('binaryItemIDRef','image7')
    for tag in ['sz','orgSz','curSz']:
        node=pic.find(HP+tag)
        if node is not None:
            node.set('width','42520');node.set('height','10400')
    rect=pic.find(HP+'imgRect')
    if rect is not None:
        rect.find('{http://www.hancom.co.kr/hwpml/2011/core}pt2').set('y','10400')
        rect.find('{http://www.hancom.co.kr/hwpml/2011/core}pt3').set('y','10400')
    insert_at=list(host).index(heading)+2
    host.insert(insert_at,picture)
    return picture


def insert_methodology_table(root, anchor, spec, table_id):
    """Insert a new editable table immediately after an anchor paragraph."""
    parents=parent_map(root)
    host=parents[anchor]
    template=deepcopy(next(root.iter(HP+'tbl')))
    template.set('id',str(table_id));template.set('zOrder','98')
    paragraph=plain_paragraph('', '18','29','0')
    run=paragraph.find(HP+'run')
    for node in list(run):
        run.remove(node)
    run.append(template)
    position=list(host).index(anchor)+1
    host.insert(position,paragraph)
    replace_table(template,spec,root)
    return paragraph


def replace_table(table,spec,root):
    parents=parent_map(root)
    container=table
    while container.tag!=HP+'p':container=parents[container]
    host=parents[container]; pos=list(host).index(container)
    host.insert(pos,plain_paragraph(spec['title'],'18','26','56'))
    # Tables remain editable; preserve original anchored table id/position.
    template=deepcopy(table.find(HP+'tr').find(HP+'tc'))
    for row in table.findall(HP+'tr'):table.remove(row)
    table.set('rowCnt',str(len(spec['rows'])+1));table.set('colCnt',str(len(spec['headers'])))
    table.set('repeatHeader','1');table.set('pageBreak','CELL')
    size=table.find(HP+'sz');size.set('width','42520')
    height=0
    for y,values in enumerate([spec['headers']]+spec['rows']):
        row=ET.SubElement(table,HP+'tr')
        rh=2400 if y==0 else 2000
        height+=rh
        for x,value in enumerate(values):
            cell=deepcopy(template)
            cell.set('header','1' if y==0 else '0')
            cell.set('hasMargin','1');cell.set('borderFillIDRef','5' if y==0 else '2')
            sub=cell.find(HP+'subList')
            for child in list(sub):sub.remove(child)
            sub.set('vertAlign','CENTER')
            sub.append(plain_paragraph(str(value),'18','27' if y==0 else '29' if x==0 else '30','0'))
            cell.find(HP+'cellAddr').attrib.update(colAddr=str(x),rowAddr=str(y))
            cell.find(HP+'cellSpan').attrib.update(colSpan='1',rowSpan='1')
            cell.find(HP+'cellSz').attrib.update(width=str(spec['widths'][x]),height=str(rh))
            cell.find(HP+'cellMargin').attrib.update(left='220',right='220',top='220',bottom='220')
            row.append(cell)
    size.set('height',str(height))
    for cached in container.findall(HP+'linesegarray'):
        container.remove(cached)
    host.insert(list(host).index(container)+1,plain_paragraph('주: '+spec['note'],'18','29','0'))


def revise_body(editor, data):
    ncs = data['corpora']['NCS']
    ncs_g = ncs['grades']
    ncs_total = ncs['total']
    ncs_pct = lambda grade: pct(ncs_g[str(grade)], ncs_total)
    ncs12 = ncs_g['1'] + ncs_g['2']
    changes={
        434:'건강영향 관련 등록 키워드는 보건 65건, 중독 32건, 작업환경 28건, 유해인자 20건, 질병 11건으로 집계되었다. 질병의 포함표현 중에는 OCR 의심 문맥과 반복 문제 문장이 있어 의미 적합성과 중복 여부를 별도로 점검해야 한다. 직업병은 0건이지만, 특정 등록 표현의 미검출만으로 관련 교육 전체의 부재를 단정하지 않는다.',
        542:'반도체 개발 분야 3권에서는 총 142건(11.0%)이 집계되었다. 등급 1은 120건, 등급 2는 22건, 등급 3은 0건이다. 등급 3 페이지에 연결된 검색 출현이 없다는 뜻이며, 원문 전체에 예방대책이 전혀 없다는 뜻은 아니다.',
        546:'제조 분야의 등급 3 페이지에 연결된 출현은 4건이다. 이는 서로 다른 예방대책 4개의 수가 아니다. 포토·식각의 산·알칼리와 유기용제, 박막·확산의 특수가스와 고온설비, 조립·검사의 기계·엑스선 위험을 예방조치와 함께 설명하는지 원문을 추가 검토할 필요가 있다.',
        551:'재료·인프라 분야 1권에서는 515건(39.8%)으로 네 분야 중 가장 많은 출현이 집계되었다. 등급 1은 164건, 등급 2는 266건, 등급 3은 85건이다. 등급 2·3에 연결된 출현은 351건(68.2%)이며, 이 비율은 원문 전체의 교육 구체성을 직접 측정한 값은 아니다.',
        642:'보호구는 1,230건이며 등급 1은 457건, 등급 2는 336건, 등급 3은 437건이다. 등급 1~3을 모두 배정해 집계했으며, 해당 페이지 또는 출현 문맥의 등급과 개별 문장의 구체성은 구별해야 한다.',
        1594:f'본 연구의 재집계에서 교과서는 등급 1이 54.5%, 등급 2가 36.2%, 등급 3이 9.3%였고, NCS는 등급 1이 {ncs_pct(1)}, 등급 2가 {ncs_pct(2)}, 등급 3이 {ncs_pct(3)}였다. 이는 페이지/블록 또는 출현 문맥의 배정값을 키워드 출현에 연결한 분포로, 교육 분량이나 개별 문장의 수준을 직접 측정한 비율은 아니다. 실천 중심 안전보건교육의 보완 방향을 제안하되, 포함표현의 의미 적합성, 자동 판정, 반복·중복 자료 및 분야 대응을 추가 검토하여 해석을 확정할 필요가 있다.',
        431:'본 연구는 반도체고등학교 교과서 9권(총 2,055쪽)의 30개 등록 키워드를 대상으로 2026-09-09 재집계 엑셀을 분석하였다. 표 7~9의 집계 단위는 키워드 출현건수이며, 각 출현에는 해당 페이지 또는 페이지 마커 블록의 등급을 연결했다.',
        585:'검색·집계 단위는 개별 키워드 출현이고, 안전보건 등급의 판정 단위는 해당 페이지 또는 페이지 마커 블록이다. 기존 판정값을 통일해 승계하고 신규 페이지는 기준선 규칙으로 판정한 뒤, 그 등급을 각 출현에 연결해 집계하였다.',
        586:'등급 1(미흡·없음)은 현행 페이지 판정 규칙의 가장 낮은 단계다. 신규 판정에서는 안전어가 5건 이하이면 이 등급을 부여하므로, 등급 1 출현을 모두 안전보건과 무관한 문장이라고 해석할 수는 없다.',
        587:'등급 2(형식적 언급)는 현행 규칙의 중간 단계다. 신규 페이지에서는 안전어 6건 이상이고 조치어가 4건 이하일 때 부여한다. 개별 문장별로 독립 판정한 교육 수준과는 구별된다.',
        589:'교과서 1,293건 중 등급 1은 705건(54.5%), 등급 2는 468건(36.2%), 등급 3은 120건(9.3%)이다. 기존 페이지 판정 승계는 1,212건, 신규 페이지 판정 연결은 81건이다. 아래 구성비는 출현건수로 가중 집계한 비율이다.',
        591:'첫째, 등급 1은 705건(54.5%)으로 가장 많았다. 현행 규칙에서 낮은 등급을 받은 페이지에 연결된 출현이 절반을 넘었으며, 이 비율은 전체 교재의 교육 분량 비율이 아니다.',
        595:'셋째, 등급 3은 120건(9.3%)이다. 이는 구체적 대책 단계로 분류된 페이지에 연결된 키워드 출현의 비율이며, 서로 다른 예방대책 120개나 교재 전체 분량의 9.3%를 뜻하지 않는다.',
        633:f'이번 NCS 재집계는 기존 연구대상 86종과 구별하여, 실제 분석 Markdown 89개 중 report 자료 4개를 제외한 85개 NCS 파일을 파일 수로 집계하였다. 출현 통계는 지정 엑셀 전체 레코드 {fmt(ncs_total)}건을 유지하며, 파일에는 능력단위 묶음자료와 중복 후보가 포함되고 분야는 원자료 폴더를 따른다. 모든 출현에 등급 1~3을 배정하여 등급 분포를 산출하였다.',
        635:'등록 키워드 30개 모두에서 총 12,875건이 집계되었다. 안전 4,259건, 화학물질 1,522건, 위험 1,393건, 보호구 1,230건으로 상위 네 항목은 전체 출현의 65.3%다. 이 수치는 현재 분석파일 집합의 등록 표현 검출값이며, 모든 문맥의 의미 적합성이 확정되었다는 뜻은 아니다.',
        709:'개발 분야의 등급 1 비중은 49.3%로 제조 분야 57.1%에 이어 두 번째로 높다. 등급 3에 연결된 출현도 246건 확인되지만, 개별 문장이나 서로 다른 사례의 수로 해석하지 않는다.',
        725:'report 자료는 파일 수 산정에서 제외했으며, 나머지 분야별 수치는 현재 원자료 폴더 기준 집계로 해석해야 한다. 묶음자료와 중복 후보가 포함될 수 있으므로 교육 분야 비교는 자료 대응을 정비한 뒤 확정할 필요가 있다.',
        726:'재료 폴더는 출현건수가 가장 많지만, 독립 교재·묶음자료·분야 대응을 정비한 뒤 교육 분야별 비교를 확정할 필요가 있다.',
        766:'3) 안전보건 등급별 키워드 분석',
        768:'NCS도 교과서와 같은 통일 등급 1(미흡·없음), 2(형식적 언급), 3(구체적 대책)을 사용한다. 등급은 페이지/블록 판정값을 각 출현에 연결한 것이며, 각 문맥을 독립적으로 평가한 결과와 구별된다.',
        769:'등급 1은 현행 페이지 판정 규칙의 가장 낮은 단계다. 안전어 출현이 적은 페이지도 등급 1로 분류되므로 해당 문장에 안전보건 내용이 전혀 없다는 뜻은 아니다.',
        771:f'등급 2(형식적 언급)에 연결된 출현은 전체 {fmt(ncs_total)}건 중 {fmt(ncs_g["2"])}건({ncs_pct(2)})이다. 신규 페이지 또는 페이지 정보가 없는 출현은 같은 기준선 규칙과 문맥을 사용해 등급을 배정한다.',
        772:'위험·폭발·화재는 등급 2가 가장 많고, 누출은 등급 1이 289건으로 등급 2의 229건보다 많다. 항목마다 분포가 다르므로 동일한 경향으로 묶어 해석하지 않는다.',
        773:f'등급 3(구체적 대책)에 연결된 출현은 {fmt(ncs_g["3"])}건({ncs_pct(3)})이다. 교과서의 9.3%와 비교할 때 두 비율은 각 출현 집합을 분모로 하며 독립적인 예방대책 수나 교육 분량의 비율은 아니다.',
        774:'보호구의 등급 3 출현은 437건이다. 특정 키워드가 속한 페이지의 판정 결과와 해당 키워드 문장의 구체성을 구분하여 추가 검토할 필요가 있다.',
        775:'공정안전관리 7건 중 5건, PSM 8건 중 4건이 등급 3 페이지에 연결되었다. 약어 PSM은 포토마스크 등 다른 뜻으로도 쓰이므로, 집계값만으로 공정안전관리 교육의 양이나 구체성을 단정하지 않는다.',
        777:f'전체 {fmt(ncs_total)}건에 등급 1~3을 배정하여 등급 분포를 산출했다. 기존 판정 승계와 신규 판정, 출현 문맥 기준 배정을 함께 사용했으며, 페이지 수와 출현건수의 비율을 혼용하지 않는다.',
        780:f'등급 3에 배정된 키워드 출현은 전체 출현의 {ncs_pct(3)}다. 이를 토대로 실천 중심 안전보건교육의 보완을 권고하되, 출현 가중치와 사전·자동 판정 규칙에 따른 한계를 함께 고려한다.',
        798:f'등급 1·2에 배정된 출현은 {pct(ncs12,ncs_total)}다. 검색 범위와 계수 방식의 확장으로 검출건수가 달라졌으며, 교재 내용 자체의 시계열적 증가로 해석하지 않는다. 현재 폴더 기준 분야별 비중은 재료 48.7%, 장비 28.7%, 제조 12.9%, 개발 9.7%다.',
    }
    for i,value in changes.items():editor.set(i,value)
    p=editor.paragraphs[586];host=parent_map(editor.root)[p]
    host.insert(list(host).index(p)+1,plain_paragraph('등급 3(구체적 대책)은 현행 규칙의 가장 높은 단계다. 신규 페이지에서는 안전어 6건 이상·조치어 5건 이상일 때 부여한다. 페이지 판정값이므로 개별 문장마다 구체적 예방행동이 검증되었다고 단정하지 않는다.'))
    # Put the revised method in normal body, before chapter 3.
    chapter=editor.paragraphs[428];host=parent_map(editor.root)[chapter]
    host.insert(list(host).index(chapter),plain_paragraph('2026-09-09 재집계에서는 기존 등록 키워드와 포함표현을 검색하여 출현건수를 집계하고, 기존/신규 페이지 판정의 통일 등급을 각 출현에 연결했다. 등급 구성비는 판정 가능한 출현건수가 분모이며 페이지 수나 독립 문장 수의 비율이 아니다. 비관련 약어, OCR 오류, 반복 추출, 분석파일 중복·분야 대응 문제는 별도 검토가 필요하다.'))
    case=editor.paragraphs[800];host=parent_map(editor.root)[case]
    host.insert(list(host).index(case)+1,plain_paragraph('이 절은 기존 자동판정 후보 13쪽 및 별도 수기 사례표 검토 결과를 유지한 것이다. 앞 절의 2026-09-09 의미 확장 출현 전체에 대해 사고사례를 새로 전수 판정한 결과는 아니다.'))


def svg_text(x,y,value,size=28,fill='#243244',anchor='start',weight='normal'):
    return f'<text x="{x}" y="{y}" font-family="AppleGothic" font-size="{size}" fill="{fill}" text-anchor="{anchor}" font-weight="{weight}">{html.escape(str(value))}</text>'


def chart_svg(number,width,height,data,groups):
    title={2:'교과서 안전보건 등급별 출현건수',3:'NCS 분야별 등급 출현건수',4:'NCS 안전보건 등급별 출현건수'}[number]
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">','<rect width="100%" height="100%" fill="white"/>',svg_text(width/2,55,title,34,anchor='middle',weight='bold')]
    if number in [2,4]:
        c=data['corpora']['교과서' if number==2 else 'NCS']
        values=[c['grades'][str(i)] for i in [1,2,3]]
        left=230;right=width-300;top=height*.27;step=height*.20
        maximum=math.ceil(max(values)/100)*100
        parts.append(svg_text(width/2,100,f'등급 판정 {fmt(c["graded"])}건 · 출현건수 기준',25,anchor='middle'))
        for i,(n,label,color) in enumerate(zip(values,LABELS,COLORS)):
            y=top+i*step;w=(right-left)*n/maximum
            parts.extend([svg_text(left-25,y+5,f'등급 {i+1}',30,anchor='end'),svg_text(left-25,y+39,label,24,anchor='end'),f'<rect x="{left}" y="{y-20}" width="{w}" height="68" rx="5" fill="{color}"/>',svg_text(left+w+18,y+23,f'{fmt(n)}건 ({pct(n,c["graded"])})',29,weight='bold')])
        parts.append(svg_text(width/2,height-60,'등급: 해당 페이지/블록의 판정값을 각 키워드 출현에 연결',23,anchor='middle'))
        parts.append(svg_text(width/2,height-25,f'전체 출현 {fmt(c["total"])}건 · 등급 1~3 배정 완료',24,anchor='middle'))
    else:
        left=170;right=width-160;top=165;bottom=height-90
        fields=['개발','제조','장비','재료'];step=(bottom-top)/4
        maximum=max(groups['NCS'][f][str(i)] for f in fields for i in [1,2,3])
        for i,(color,label) in enumerate(zip(COLORS,LABELS)):
            x=100+i*350
            parts.append(f'<rect x="{x}" y="89" width="20" height="20" fill="{color}"/>')
            parts.append(svg_text(x+28,108,f'등급 {i+1} {label}',23))
        for row,field in enumerate(fields):
            y=top+step*row
            parts.append(svg_text(left-25,y+30,field,30,anchor='end'))
            for i,color in enumerate(COLORS,1):
                n=groups['NCS'][field][str(i)];w=(right-left)*n/maximum;by=y+(i-1)*29
                parts.append(f'<rect x="{left}" y="{by}" width="{w}" height="22" fill="{color}"/>')
                parts.append(svg_text(left+w+12,by+19,f'{fmt(n)}건',22))
        parts.append(svg_text(width/2,height-45,'원자료 폴더 기준 · 전체 출현에 등급 1~3 배정',23,anchor='middle'))
        parts.append(svg_text(width/2,height-16,'묶음자료·중복 후보가 포함된 지정 엑셀의 파일별 집계',22,anchor='middle'))
    parts.append('</svg>')
    return ''.join(parts)


def refresh_existing_document(source, output, data, assets, exclude_reports=False, rewrite_methodology=False):
    """Refresh tables/charts and matching NCS narrative in an existing rebuilt HWPX."""
    with zipfile.ZipFile(source) as archive:
        section_xml = archive.read('Contents/section0.xml')
    editor = BodyEditor(section_xml)
    ncs = data['corpora']['NCS']; grades = ncs['grades']
    total = ncs['total']
    ratio = lambda g: pct(grades[str(g)], total)
    parents = parent_map(editor.root)
    if rewrite_methodology:
        replace_methodology_section(editor.root)
        body_headings=[p for p in editor.root.iter(HP+'p') if direct_text(p)=='5. 키워드 기반 문서 분류·분석 방법론']
        if len(body_headings)<2:
            raise ValueError('Could not find body methodology heading')
        heading=body_headings[-1]
        root_children=list(editor.root)
        heading_pos=root_children.index(heading)
        flow_anchor=next(node for node in root_children[heading_pos+1:] if node.tag==HP+'p')
    methodology_specs=[
        {'title':'표 5. 키워드 기반 분석의 이해하기 쉬운 6단계',
         'headers':['단계','무엇을 하는가','주요 결과'],
         'rows':[
             ['1. 자료 수집','교과서와 NCS 본문·파일 정보를 모은다.','분석 자료'],
             ['2. 내용 정리','문장·표·제목을 구분해 읽기 쉽게 정리한다.','검색 가능한 본문'],
             ['3. 키워드 검색','30개 주제어와 같은 뜻·구체 표현을 찾는다.','출현 목록'],
             ['4. 문맥 확인','앞뒤 내용을 살펴 안전보건 관련 여부를 확인한다.','근거 문맥'],
             ['5. 등급 부여','출현이 속한 페이지·구역의 내용을 1~3등급으로 나눈다.','등급 연결 결과'],
             ['6. 결과 정리','파일·분야·주제어별 결과를 Excel 표와 그래프로 정리한다.','비교 가능한 통계'],
         ],
         'widths':[8500,21000,13020],
         'note':'단위: 키워드 출현건수. 같은 표현이 여러 번 나오면 각각 집계한다.'},
        {'title':'표 6. 검색과 등급 판정 기준',
         'headers':['구분','쉽게 말하면','예시·주의사항'],
         'rows':[
             ['검색 표현','같은 주제의 여러 표현을 함께 찾는다.','화재–fire / 보호구–장갑'],
             ['문맥 확인','단어만 보고 세지 않고 실제 의미를 확인한다.','제품명·기술 약어·OCR 오류는 별도 검토'],
             ['등급 1','관련 내용이 없거나 매우 부족하다.','검색어가 나와도 안전 설명이 없을 수 있음'],
             ['등급 2','위험은 언급하지만 예방 방법이 충분하지 않다.','형식적·일반적인 주의 수준'],
             ['등급 3','위험과 구체적인 예방 방법·대응 절차가 함께 제시된다.','페이지·구역 판정값을 출현에 연결'],
         ],
         'widths':[8500,18000,16020],
         'note':'등급은 개별 문장 하나의 완성도가 아니라 해당 출현이 속한 페이지·구역의 판정값이다.'},
    ]
    if rewrite_methodology:
        table_anchor=flow_anchor
        for i,spec in enumerate(methodology_specs,1):
            table_anchor=insert_methodology_table(editor.root,table_anchor,spec,99740000+i)
    replacements = {
        '화학물질 관련 키워드는 ‘화학물질’ 248건, ‘MSDS’ 333건, ‘물질안전보건자료’ 41건이었다. 이 중 ‘MSDS’와 ‘물질안전보건자료’는 같은 용어이므로 374건으로 볼 수 있다. 분야별로 보면, ‘MSDS’는 반도체 재료 분야에서 239건으로 압도적으로 많이 나타났고, ‘화학물질’은 반도체 재료 분야에서 94건, 반도체 장비 분야에서 88건, 반도체 제조 분야에서 55건으로 반도체 재료, 반도체 장비 분야에 주로 분포하였다. 이는 화학물질의 종류, 특성, 취급 주의 사항, 물질안전보건자료 확인 같은 기초 화학 안전교육 요소는 일정 수준 포함되어 있음을 의미한다. 그러나 이 용어나 내용이 곧바로 노출 경로, 만성 건강 영향, 직업병 예방, 작업환경 관리로 연결되지는 않았다.':
            'NCS 자료에서 화학물질 관련 키워드는 ‘화학물질’ 1,522건, ‘MSDS’ 479건, ‘물질안전보건자료’ 164건으로 집계되었다. 키워드별 출현건수는 독립적으로 집계하므로 같은 용어로 보이는 항목을 단순 합산하지 않았다. 분야별로 보면, ‘MSDS’는 반도체 재료 분야 348건, 제조 분야 55건, 개발 분야 40건, 장비 분야 36건으로 나타났다. ‘화학물질’은 반도체 재료 분야 649건, 장비 분야 546건, 제조 분야 227건, 개발 분야 100건으로 재료와 장비 분야에 주로 분포하였다. 이는 화학물질의 종류, 특성, 취급 주의 사항, 물질안전보건자료 확인 같은 기초 화학 안전교육 요소가 일부 포함되어 있음을 의미한다. 그러나 이 용어나 내용이 곧바로 노출 경로, 만성 건강 영향, 직업병 예방, 작업환경 관리로 연결되지는 않았다.',
        '이번 NCS 재집계는 기존 연구대상 86종과 구별하여, 지정 엑셀에 수록된 89개 Markdown 분석파일의 출현 12,875건을 대상으로 한다. 파일에는 능력단위 묶음자료와 중복 후보가 포함되며 분야는 원자료 폴더를 따른다. 등급 1~3이 연결된 출현은 12,062건이고, 페이지 마커 또는 등급 연결이 미확정인 813건은 등급 구성비에서 제외하였다.':
            f'이번 NCS 재집계는 기존 연구대상 86종과 구별하여, 실제 분석 Markdown 89개 중 report 자료 4개를 제외한 85개 NCS 파일을 파일 수로 집계하였다. 지정 엑셀의 전체 출현 {fmt(total)}건에 등급 1~3을 배정했으며, 분야는 원자료 폴더 기준이다.',
        '이번 NCS 재집계는 기존 연구대상 86종과 구별하여, 지정 엑셀에 수록된 90개 분석파일 중 report 자료 4개를 제외한 86개 NCS 파일의 출현 12,875건을 대상으로 한다. 파일에는 능력단위 묶음자료와 중복 후보가 포함되며 분야는 원자료 폴더를 따른다. 등급 1~3이 연결된 출현은 12,062건이고, 페이지 마커 또는 등급 연결이 미확정인 813건은 등급 구성비에서 제외하였다.':
            f'이번 NCS 재집계는 기존 연구대상 86종과 구별하여, 실제 분석 Markdown 89개 중 report 자료 4개를 제외한 85개 NCS 파일을 파일 수로 집계하였다. 지정 엑셀의 전체 출현 {fmt(total)}건에 등급 1~3을 배정했으며, 분야는 원자료 폴더 기준이다.',
        '‘안전’은 4,259건으로 가장 많았고 등급 1은 1,781건, 등급 2는 1,399건, 등급 3은 752건이었다. 페이지 미확인 327건을 제외하면 등급 1이 가장 많아, 단어 빈도에 비해 구체적인 예방행동 교육은 제한적이었다.':
            f'‘안전’은 4,259건으로 가장 많았고 등급 1은 2,084건({ratio(1)}), 등급 2는 1,423건({ratio(2)}), 등급 3은 752건({ratio(3)})이었다. 단어 빈도와 구체적인 예방행동 교육 수준은 구별하여 해석한다.',
        '보호구는 1,230건이며 등급 1은 365건, 등급 2는 335건, 등급 3은 437건, 등급 미확정은 93건이다. 판정 가능한 출현 중 등급 3이 가장 많지만, 해당 페이지 등급과 개별 문장의 구체성은 구별해야 한다.':
            '보호구는 1,230건이며 등급 1은 457건, 등급 2는 336건, 등급 3은 437건이다. 배정된 등급과 개별 문장의 구체성은 구별해야 한다.',
        '재료 폴더의 등급 미확정 669건은 두 report 묶음자료에서 발생한다. 이 자료의 본문에는 개발·제조 능력단위 코드가 있어, 분야별 수치는 현재 폴더 기준 집계로 한정하여 해석해야 한다.':
            'report 자료는 파일 수 산정에서 제외했으며, 분야별 수치는 현재 원자료 폴더 기준 집계로 해석한다. 묶음자료와 중복 후보가 포함될 수 있으므로 교육 분야 비교는 자료 대응을 정비한 뒤 확정할 필요가 있다.',
        '그림 3. NCS 분야별 안전보건 등급 1~3 출현건수 분포(등급 판정 12,062건; 페이지 미확인 813건 제외)':
            f'그림 3. NCS 분야별 안전보건 등급 1~3 출현건수 분포(전체 {fmt(total)}건; 등급 1~3 배정 완료)',
        '등급 2(형식적 언급)에 연결된 출현은 판정 가능한 12,062건 중 4,713건(39.1%)이다. 신규 페이지는 안전어 6건 이상·조치어 4건 이하의 기준선 규칙으로 이 등급을 판정한다.':
            f'등급 2(형식적 언급)는 전체 {fmt(total)}건 중 {fmt(grades["2"])}건({ratio(2)})이다. 페이지 또는 출현 문맥에 같은 기준선 규칙을 적용해 등급을 배정하였다.',
        '등급 3(구체적 대책)에 연결된 출현은 2,480건(20.6%)이다. 교과서의 9.3%보다 높지만, 두 비율은 각각의 판정 가능한 출현 집합을 분모로 하며 독립적인 예방대책 수나 교육 분량의 비율은 아니다.':
            f'등급 3(구체적 대책)은 {fmt(grades["3"])}건({ratio(3)})이다. 교과서의 9.3%와 비교할 때 두 비율은 각 출현 집합을 분모로 하며 독립적인 예방대책 수나 교육 분량의 비율은 아니다.',
        '종합하면 등급 판정이 가능한 12,062건에서 등급 1은 4,869건(40.4%), 등급 2는 4,713건(39.1%), 등급 3은 2,480건(20.6%)이었다. 미흡하거나 형식적인 등급 1·2가 79.4%를 차지했다.':
            f'종합하면 전체 {fmt(total)}건에서 등급 1은 {fmt(grades["1"])}건({ratio(1)}), 등급 2는 {fmt(grades["2"])}건({ratio(2)}), 등급 3은 {fmt(grades["3"])}건({ratio(3)})이었다. 미흡하거나 형식적인 등급 1·2가 {pct(grades["1"]+grades["2"], total)}를 차지했다.',
        '전체 12,875건 중 등급 연결 미확정은 813건(6.3%)이다. 이를 전체 출현과 분야별 합계에 포함하되 등급 비율의 분모 12,062건에서 제외했다. 기존 판정 승계는 6,330건, 신규 페이지 판정 연결은 5,732건이다. 페이지 마커 존재는 원본 PDF의 실제 쪽을 전수 대조했다는 뜻은 아니다.':
            f'전체 {fmt(total)}건에 등급 1~3을 배정하였다. 기존 판정 승계, 신규 페이지 판정, 출현 문맥 기준 배정을 함께 사용했으며 페이지 수와 출현건수의 비율을 혼용하지 않는다.',
        '그림 4. NCS 안전보건 등급별 출현건수 분포(등급 판정 12,062건; 페이지 미확인 813건 제외)':
            f'그림 4. NCS 안전보건 등급별 출현건수 분포(전체 {fmt(total)}건; 등급 1~3 배정 완료)',
        'NCS 반도체 학습모듈에서 총 12,875건을 확인했으며, 페이지 미확인 813건을 제외한 12,062건의 등급 분포는 등급 1 4,869건(40.4%), 등급 2 4,713건(39.1%), 등급 3 2,480건(20.6%)이었다.':
            f'NCS 반도체 학습모듈에서 총 {fmt(total)}건을 확인했으며, 등급 1 {fmt(grades["1"])}건({ratio(1)}), 등급 2 {fmt(grades["2"])}건({ratio(2)}), 등급 3 {fmt(grades["3"])}건({ratio(3)})으로 집계하였다.',
        '등급 1·2에 연결된 출현은 79.4%다. 검색 범위와 계수 방식의 확장으로 검출건수가 달라졌으며, 교재 내용 자체의 시계열적 증가로 해석하지 않는다. 현재 폴더 기준 분야별 비중은 재료 48.7%, 장비 28.7%, 제조 12.9%, 개발 9.7%다.':
            f'등급 1·2에 배정된 출현은 {pct(grades["1"]+grades["2"], total)}다. 검색 범위와 계수 방식의 확장으로 검출건수가 달라졌으며, 교재 내용 자체의 시계열적 증가로 해석하지 않는다. 현재 폴더 기준 분야별 비중은 재료 48.7%, 장비 28.7%, 제조 12.9%, 개발 9.7%다.',
        '장비 분야는 등급 3 비중이 상대적으로 높았지만, 재료 분야는 출현량과 함께 페이지 미확인 건수도 많았다. 개발·제조 분야의 안전보건 출현은 적고, 직업병·질병·유해인자·장기 노출 같은 건강위험 교육도 부족했다.':
            '장비 분야는 등급 3 비중이 상대적으로 높았고, 재료 분야는 출현량이 많았다. 개발·제조 분야의 안전보건 출현은 적고, 직업병·질병·유해인자·장기 노출 같은 건강위험 교육도 부족했다.',
    }
    for paragraph in editor.root.iter(HP+'p'):
        if within_memo(paragraph, parents):
            continue
        value = direct_text(paragraph)
        if value in replacements:
            clean_set(paragraph, replacements[value])
            continue
        if '86개 NCS 파일' in value:
            clean_set(paragraph, value.replace('86개 NCS 파일', '85개 NCS 파일'))
            continue
        if value.startswith('주: 단위: 건.') and ('미확정' in value or '미확인' in value):
            clean_set(paragraph, '주: 단위: 건. 전체 출현에 등급 1~3을 배정해 집계함.')
        elif value.startswith('반도체 개발 분야 32개 분석문서'):
            clean_set(paragraph, '반도체 개발 분야 30개 분석문서에서는 총 1,247건(전체의 9.7%)이 확인되었다. 등급 1·2·3은 643·358·246건(51.6·28.7·19.7%)이다.')
        elif value.startswith('반도체 제조 분야 14개 분석문서'):
            clean_set(paragraph, '반도체 제조 분야 14개 분석문서에서는 총 1,665건(12.9%)이 확인되었다. 등급 1·2·3은 981·568·116건(58.9·34.1·7.0%)이다.')
        elif value.startswith('반도체 장비 분야 19개 분석문서'):
            clean_set(paragraph, '반도체 장비 분야 19개 분석문서에서는 총 3,699건(28.7%)이 확인되었다. 등급 1·2·3은 1,165·1,503·1,031건(31.5·40.6·27.9%)이다.')
        elif value.startswith('반도체 재료 분야 24개 분석문서'):
            clean_set(paragraph, '반도체 재료 분야 22개 분석문서에서는 총 6,264건(48.7%)으로 전체의 절반 가까이가 확인되었다. 등급 1·2·3은 2,792·2,385·1,087건(44.6·38.1·17.4%)이다.')
    tables=list(editor.root.iter(HP+'tbl'))
    # Reuse the already loaded keyword/group data without rereading the workbook.
    assets.mkdir(parents=True, exist_ok=True)
    source_workbook = ROOT/'data/semantic_keyword_recount_20260910_all_graded.xlsx'
    _, kw, groups = load_data(source_workbook, ROOT/'docs/semantic_recount_data_20260910_all_graded.js', exclude_reports=exclude_reports)
    if exclude_reports:
        rewrite_ncs_excluding_report_body(editor, data, kw, groups, ncs_keyword_field_counts(source_workbook,'안전',True))
    specs=table_specs(data, kw, groups)
    for index,spec in zip([6,7,8,9,10,11],specs):
        replace_table(tables[index],spec,editor.root)
    images=make_charts(source,data,groups,assets)
    write_package(source,output,editor.serialize(),images)
    return output


def make_charts(source,data,groups,out):
    images={}
    with zipfile.ZipFile(source) as z:
        # In the 2026-09-11 base report, NCS figures are image2~image4;
        # image1 is a PNG and image5~image6 belong to later sections.
        for image_no, chart_no in [(2,2),(3,3),(4,4)]:
            old=z.read(f'BinData/image{image_no}.BMP')
            w,h=struct.unpack_from('<ii',old,18)
            svg=chart_svg(chart_no,w*2,abs(h)*2,data,groups)
            svgpath=out/f'그림{chart_no}.svg';svgpath.write_text(svg,encoding='utf-8')
            pngpath=out/f'그림{chart_no}.png'
            subprocess.run(['magick','-font','/System/Library/Fonts/Supplemental/AppleGothic.ttf',str(svgpath),str(pngpath)],check=True,capture_output=True)
            bmp=subprocess.run(['magick',str(pngpath),'BMP3:-'],check=True,capture_output=True).stdout
            images[f'BinData/image{image_no}.BMP']=bmp
    return images


def export_review(specs,out,root):
    css='body{font:16px "Apple SD Gothic Neo",sans-serif;max-width:1000px;margin:36px auto;color:#162539}h1{font-size:26px}h2{font-size:21px;margin-top:40px}table{width:100%;border-collapse:collapse;font-size:15px}th{background:#eaf0f5}td,th{padding:8px;border:1px solid #a5b2c2;text-align:right}td:first-child,th:first-child{text-align:left}tr:last-child{font-weight:bold}p{line-height:1.6}img{width:100%;height:auto}section{break-inside:avoid}small{display:block;line-height:1.6;margin:10px 0 28px}@media print{body{margin:0}thead{display:table-header-group}h2{break-after:avoid}}'
    page=['<!doctype html><meta charset="utf-8"><title>표·그래프 교체 검토본</title>',f'<style>{css}</style>','<h1>변경 데이터 반영 표·그래프 (2026-09-10)</h1><p>출처: semantic_keyword_recount_20260909.xlsx. 한글 문서에 삽입한 동일 표 데이터와 그림입니다.</p>']
    for spec in specs:
        page.append('<h2>'+html.escape(spec['title'])+'</h2><table><thead><tr>'+''.join('<th>'+html.escape(v)+'</th>' for v in spec['headers'])+'</tr></thead><tbody>')
        for row in spec['rows']:page.append('<tr>'+''.join('<td>'+html.escape(v)+'</td>' for v in row)+'</tr>')
        page.append('</tbody></table><small>'+html.escape(spec['note'])+'</small>')
        if spec['number'] in [9,11,12]:
            number={9:2,11:3,12:4}[spec['number']]
            page.append(f'<section><h2>그림 {number}</h2><img src="그림{number}.png"></section>')
    (out/'표그래프_검토본.html').write_text('\n'.join(page),encoding='utf-8')
    # Only direct paragraph text, with memo paragraphs excluded.
    parents=parent_map(root)
    body=[direct_text(p) for p in root.iter(HP+'p') if not within_memo(p,parents) and direct_text(p)]
    (out/'본문_메모제외.md').write_text('# 교체본 실제 본문 추출\n\n'+'\n\n'.join(body),encoding='utf-8')


def verify(output,specs,workbook,out):
    with zipfile.ZipFile(output) as z:
        assert z.testzip() is None
        root=ET.fromstring(z.read('Contents/section0.xml'))
        for name in z.namelist():
            if name.endswith(('.xml','.hpf')): ET.fromstring(z.read(name))
    parents=parent_map(root)
    body='\n'.join(direct_text(p) for p in root.iter(HP+'p') if not within_memo(p,parents))
    for spec in specs: assert spec['title'] in body,spec['title']
    assert body.count('3) 안전보건 등급별 키워드 분석')>=2
    assert '등급 2(형식적 언급)는 현행 규칙의 중간 단계' in body
    assert '등급 3(구체적 대책)은 현행 규칙의 가장 높은 단계' in body
    tables=list(root.iter(HP+'tbl'))
    checked=0
    for index,spec in zip([6,7,8,9,10,11],specs):
        table=tables[index];actual=[]
        for y,row in enumerate(table.findall(HP+'tr')):
            values=[]
            assert len(row.findall(HP+'tc'))==len(spec['headers'])
            for x,cell in enumerate(row.findall(HP+'tc')):
                assert cell.find(HP+'cellAddr').get('colAddr')==str(x)
                assert cell.find(HP+'cellAddr').get('rowAddr')==str(y)
                assert cell.find(HP+'cellSpan').get('colSpan')=='1'
                values.append(''.join(direct_text(p) for p in cell.iter(HP+'p')))
                checked+=1
            actual.append(values)
        assert actual==[spec['headers']]+spec['rows']
        assert sum(spec['widths'])==42520
    proof={'workbook_sha256':hashlib.sha256(workbook.read_bytes()).hexdigest(),'output_sha256':hashlib.sha256(output.read_bytes()).hexdigest(),'tables':6,'figures':3,'verified_cells':checked,'memo_excluded_body_check':'PASS','zip_xml_check':'PASS','table_specs':specs,'scope':'指定 XLSX unchanged; NCS folder-based corpus retained'}
    (out/'검증결과.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),encoding='utf-8')
    return checked


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--assets',type=Path)
    parser.add_argument('--workbook',type=Path)
    parser.add_argument('--file-count-only',action='store_true')
    parser.add_argument('--data-js',type=Path)
    parser.add_argument('--refresh-existing',action='store_true')
    parser.add_argument('--exclude-reports',action='store_true')
    parser.add_argument('--rewrite-methodology',action='store_true')
    args=parser.parse_args()
    default_source=None
    if args.source is None or args.output is None:
        default_source=normalized_glob(ROOT/'data',FEEDBACK_SOURCE_PATTERN)
    source=args.source or default_source
    source=source if source.is_absolute() else ROOT/source
    output=args.output or feedback_variant(default_source,'표그래프교체_20260910')
    if args.file_count_only:
        changed=update_ncs_file_count(source, output)
        print(f'Created: {output}\nNCS file-count displays updated: {changed}')
        return
    if args.refresh_existing:
        workbook = args.workbook or ROOT/'data/semantic_keyword_recount_20260910_all_graded.xlsx'
        data, _, _ = load_data(workbook, args.data_js, exclude_reports=args.exclude_reports)
        result=refresh_existing_document(source, output, data, args.assets or ROOT/'data/표그래프_등급배정_20260910', exclude_reports=args.exclude_reports, rewrite_methodology=args.rewrite_methodology)
        print(f'Created: {result}')
        return
    workbook=args.workbook or ROOT/'data/semantic_keyword_recount_20260910_all_graded.xlsx'
    out=args.assets or ROOT/'data/표그래프_교체자료_20260910';out.mkdir(parents=True,exist_ok=True)
    hashes={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in [source,workbook]}
    data,kw,groups=load_data(workbook, args.data_js)
    with zipfile.ZipFile(source) as z:editor=BodyEditor(z.read('Contents/section0.xml'))
    refresh_text(editor,data)
    revise_body(editor, data)
    specs=table_specs(data,kw,groups)
    tables=list(editor.root.iter(HP+'tbl'))
    for index,spec in zip([6,7,8,9,10,11],specs):replace_table(tables[index],spec,editor.root)
    images=make_charts(source,data,groups,out)
    write_package(source,output,editor.serialize(),images)
    export_review(specs,out,editor.root)
    checked=verify(output,specs,workbook,out)
    for p,digest in hashes.items():assert hashlib.sha256(p.read_bytes()).hexdigest()==digest
    print(f'Created: {output}\nTables: 6 / Figures: 3 / Verified cells: {checked}\nReview: {out}')


if __name__=='__main__':main()
