import hashlib
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parent


def paragraph_texts(xml_bytes):
    root = ET.fromstring(xml_bytes)
    texts = []
    for paragraph in (node for node in root.iter() if node.tag.endswith("}p")):
        text = "".join(
            node.text or "" for node in paragraph.iter() if node.tag.endswith("}t")
        ).strip()
        if text:
            texts.append(text)
    return texts


class UpdateHwpxReportTest(unittest.TestCase):
    def test_refreshes_occurrence_metrics_without_changing_source(self):
        source = next((ROOT / "data").glob("*수정0906_2.hwpx"))
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest()

        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary = Path(temporary_directory)
            output = temporary / "report.hwpx"
            markdown = temporary / "report.md"
            changes = temporary / "changes.md"
            result = subprocess.run(
                [
                    "python3",
                    str(ROOT / "update_hwpx_report.py"),
                    "--source",
                    str(source),
                    "--output",
                    str(output),
                    "--markdown",
                    str(markdown),
                    "--changes",
                    str(changes),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), source_hash)
            self.assertTrue(output.is_file())
            self.assertTrue(markdown.is_file())
            self.assertTrue(changes.is_file())

            with zipfile.ZipFile(output) as archive:
                self.assertEqual(archive.testzip(), None)
                section = archive.read("Contents/section0.xml")
                ET.fromstring(section)
                text = "\n".join(paragraph_texts(section))
                for image in ("image1.BMP", "image2.BMP", "image3.BMP"):
                    self.assertGreater(len(archive.read(f"BinData/{image}")), 100_000)

            expected_report_phrases = (
                "30개 중 26개 키워드에서 총 1,293건",
                "등급 1은 705건(54.5%)",
                "등급 2는 468건(36.2%)",
                "등급 3은 120건(9.3%)",
                "30개 키워드 모두에서 총 12,875건",
                "등급 판정이 가능한 12,062건",
                "등급 1은 4,869건(40.4%)",
                "등급 2는 4,713건(39.1%)",
                "등급 3은 2,480건(20.6%)",
                "페이지 미확인 813건",
            )
            for phrase in expected_report_phrases:
                self.assertIn(phrase, text)

            chapter = text.rsplit("제3장 연구 결과", 1)[1].split(
                "3. NCS 반도체 교과서의 사고, 부상, 질병 사례 분석", 1
            )[0]
            for obsolete_phrase in (
                "검출 981건",
                "총 3,405건",
                "1,519쪽(2,076건)",
                "69.4%(26.7%)",
            ):
                self.assertNotIn(obsolete_phrase, chapter)

            self.assertIn("교과서 1,293건", markdown.read_text(encoding="utf-8"))
            self.assertIn("원본 보존", changes.read_text(encoding="utf-8"))


class WritePackageGuardTest(unittest.TestCase):
    """No data/ needed: the original HWPX must never be the output."""

    def make_source(self, directory):
        source = directory / "source.hwpx"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("mimetype", "application/hwp+zip")
            archive.writestr("Contents/section0.xml", "<old/>")
        return source

    def test_refuses_to_overwrite_the_source(self):
        from update_hwpx_report import write_package

        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary = Path(temporary_directory)
            source = self.make_source(temporary)
            before = source.read_bytes()
            (temporary / "link.hwpx").symlink_to(source)
            for target in (source, temporary / "." / "source.hwpx", temporary / "link.hwpx"):
                with self.assertRaises(ValueError):
                    write_package(source, target, b"<new/>", {})
            self.assertEqual(source.read_bytes(), before)

    def test_writes_a_different_output(self):
        from update_hwpx_report import write_package

        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary = Path(temporary_directory)
            source = self.make_source(temporary)
            output = temporary / "out" / "report.hwpx"
            write_package(source, output, b"<new/>", {})
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(archive.namelist()[0], "mimetype")
                self.assertEqual(archive.read("Contents/section0.xml"), b"<new/>")


if __name__ == "__main__":
    unittest.main()
