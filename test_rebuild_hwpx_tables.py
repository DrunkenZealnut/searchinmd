"""Read-only checks against the generated HWPX and source detail worksheets."""
from collections import Counter, defaultdict
import hashlib
from pathlib import Path
import subprocess
import unittest
import xml.etree.ElementTree as ET
import zipfile

from outputs.audit_hwpx_refresh_20260910 import rows
from rebuild_hwpx_tables import HP, ROOT, BodyEditor, clean_set, direct_text, is_report_file, parent_map, within_memo
from update_hwpx_report import normalized_glob

ASSETS = ROOT/'data/표그래프_교체자료_20260910'
# 파일명의 검토자 실명 자리는 `*` — 소스에 적지 않는다(update_hwpx_report.FEEDBACK_SOURCE_PATTERN 참고).
OUTPUT_PATTERN = '교정-교정-반도체 교재_피드백(0905)_*_감사반영_20260910.hwpx'


class RebuiltDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.output = normalized_glob(ROOT/'data', OUTPUT_PATTERN)
        with zipfile.ZipFile(cls.output) as z:
            cls.root = ET.fromstring(z.read('Contents/section0.xml'))
        cls.tables = list(cls.root.iter(HP+'tbl'))

    def test_keyword_tables_against_xlsx_detail_rows(self):
        with zipfile.ZipFile(ROOT/'data/semantic_keyword_recount_20260909.xlsx') as z:
            for sheet, index, expected_total in [(9,6,1293),(8,9,12875)]:
                counted = defaultdict(Counter)
                for _, r in list(rows(z,f'xl/worksheets/sheet{sheet}.xml'))[1:]:
                    counted[r['B']]['total'] += 1
                    counted[r['B']][str(r.get('J') or 'unpaged')] += 1
                table_rows = self.tables[index].findall(HP+'tr')
                self.assertEqual(len(table_rows),32)  # header, all 30 keywords, sum
                totals = Counter()
                names = set()
                for tr in table_rows[1:-1]:
                    cells = [''.join(direct_text(p) for p in tc.iter(HP+'p')) for tc in tr.findall(HP+'tc')]
                    names.add(cells[0])
                    for key, value in zip(['total','1','2','3','unpaged'],cells[1:]):
                        number = int(value.replace(',',''))
                        self.assertEqual(number,counted[cells[0]][key],(sheet,cells[0],key))
                        totals[key] += number
                self.assertEqual(len(names),30)
                self.assertTrue(set(counted) <= names)
                self.assertEqual(totals['total'],expected_total)
                self.assertEqual(sum(totals[g] for g in ['1','2','3','unpaged']),expected_total)

    def test_caption_and_grade_definitions_are_not_memos(self):
        parents = parent_map(self.root)
        body = '\n'.join(direct_text(p) for p in self.root.iter(HP+'p') if not within_memo(p,parents))
        for number in range(7,13):
            self.assertIn(f'표 {number}. ',body)
        self.assertIn('등급 2(형식적 언급)는 현행 규칙의 중간 단계',body)
        self.assertIn('등급 3(구체적 대책)은 현행 규칙의 가장 높은 단계',body)
        self.assertNotIn('대부분 형식적인 수준에 머물렀으며',body)

    def test_memo_preceding_body_does_not_swallow_new_text(self):
        p = ET.fromstring(f'<p xmlns="{HP[1:-1]}"><run charPrIDRef="22"><ctrl><fieldBegin type="MEMO" id="10"><p><run><t>memo</t></run></p></fieldBegin></ctrl><t>old body</t><ctrl><fieldEnd beginIDRef="10"/></ctrl></run></p>')
        clean_set(p,'new body')
        self.assertEqual(direct_text(p),'new body')
        self.assertFalse(list(p.iter(HP+'fieldBegin')))

    def test_embedded_chart_pixels_match_review_images(self):
        with zipfile.ZipFile(self.output) as z:
            for image_number, figure_number in [(1,2),(2,3),(3,4)]:
                embedded = subprocess.run(['magick','BMP:-','-depth','8','rgba:-'],input=z.read(f'BinData/image{image_number}.BMP'),capture_output=True,check=True).stdout
                preview = subprocess.run(['magick',str(ASSETS/f'그림{figure_number}.png'),'-depth','8','rgba:-'],capture_output=True,check=True).stdout
                self.assertEqual(embedded,preview)
        for figure, labels in [(2,['705건','468건','120건']),(3,['579건','349건','246건','911건','568건','116건','1,164건','1,503건','1,031건','2,215건','2,293건','1,087건']),(4,['4,869건','4,713건','2,480건'])]:
            svg = (ASSETS/f'그림{figure}.svg').read_text()
            for label in labels:self.assertIn(label,svg)

    def test_original_workbook_is_unchanged(self):
        self.assertEqual(hashlib.sha256((ROOT/'data/semantic_keyword_recount_20260909.xlsx').read_bytes()).hexdigest(),'0de95ee3bea0ecd1b779fdbfa2a0f182bb00ea3988a85afbb80b976bf011009a')

    def test_ncs_file_count_excludes_report_files(self):
        with zipfile.ZipFile(ROOT/'data/semantic_keyword_recount_20260909.xlsx') as z:
            names = {r['A'] for _, r in rows(z, 'xl/worksheets/sheet8.xml') if r.get('A')}
        self.assertEqual(len(names), 90)
        self.assertEqual(sum(not is_report_file(name) for name in names), 86)
        self.assertTrue(all(is_report_file(name) for name in names if 'report' in name.lower()))


if __name__ == '__main__':
    unittest.main()
