"""Integration checks: catch lost content, duplicate/missing QR targets, broken assets."""
from collections import Counter
import importlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

HP='{http://www.hancom.co.kr/hwpml/2011/paragraph}'
ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'data/반도체 기초보고서_20260917_편집완료.hwpx'

class SourceLayoutTests(unittest.TestCase):
    def test_source_layout_contract(self):
        # Missing QR insertion, URL reassignment, content loss or image replacement
        # must fail this test, even if the HWPX still opens successfully.
        try:mod=importlib.import_module('outputs.refine_hwpx_sources')
        except ModuleNotFoundError:self.fail('Source-layout editor has not been implemented')
        with tempfile.TemporaryDirectory(prefix='hwpx-sources-test-') as tmp:
            out=Path(tmp)/'result.hwpx';assets=Path(tmp)/'assets'
            report=mod.refine(SOURCE,out,assets)
            self.assertEqual(len(report['qr']),12)
            self.assertEqual(len(set(q['url'] for q in report['qr'])),12)
            self.assertEqual(report['qr'][0]['url'],'https://www.researchgate.net/publication/365279933')
            self.assertEqual(report['qr'][6]['url'],'https://files.eric.ed.gov/fulltext/EJ1395161.pdf')
            self.assertEqual(report['qr'][-1]['url'],'https://www.mext.go.jp')
            with zipfile.ZipFile(SOURCE) as a,zipfile.ZipFile(out) as b:
                old=ET.fromstring(a.read('Contents/section0.xml'))
                new=ET.fromstring(b.read('Contents/section0.xml'))
                # Exact original text fragments must remain (relocation allowed).
                def texts(r):return Counter(''.join(t.itertext()) for t in r.iter(HP+'t') if ''.join(t.itertext()).strip())
                self.assertFalse(texts(old)-texts(new),'Original text removed or rewritten')
                paragraphs=new.findall(HP+'p')
                mext_index=next(i for i,p in enumerate(paragraphs) if '자료 바로가기 · 기관 홈페이지 · 일본 문부과학성' in ''.join(p.itertext()))
                self.assertIn('이러한 교과목에서는 장비 사용 방법', ''.join(paragraphs[mext_index-1].itertext()),
                              'MEXT QR must follow MEXT discussion, not another institution\'s figure')
                for tag,count in [('footNote',36),('pic',18),('tbl',39)]:
                    self.assertEqual(len(list(new.iter(HP+tag))),count)
                for name in a.namelist():
                    if name.startswith('BinData/'):
                        self.assertEqual(a.read(name),b.read(name),name)
                for tag in ('footNote','fieldBegin'):
                    x=[ET.tostring(n) for n in old.iter(HP+tag) if tag=='footNote' or n.get('type')=='MEMO']
                    y=[ET.tostring(n) for n in new.iter(HP+tag) if tag=='footNote' or n.get('type')=='MEMO']
                    self.assertEqual(x,y)
                manifest=ET.fromstring(b.read('Contents/content.hpf'))
                for n in manifest.iter('{http://www.idpf.org/2007/opf/}item'):
                    self.assertIn(n.get('href'),b.namelist())
                self.assertIsNone(b.testzip())
            decoded=mod.decode_images([assets/(q['id']+'.png') for q in report['qr']])
            self.assertEqual([x['payloads'] for x in decoded],[[q['url']] for q in report['qr']])
            before=out.read_bytes()
            with self.assertRaises(FileExistsError):mod.refine(SOURCE,out,assets)
            self.assertEqual(out.read_bytes(),before)

if __name__=='__main__':unittest.main()
