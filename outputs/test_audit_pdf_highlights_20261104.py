"""Regression checks for the highlight audit: a book it never opened must fail the audit.

Run from the repository root: python3.13 -m unittest outputs.test_audit_pdf_highlights_20261104
Needs pymupdf and openpyxl only because the audit module imports them; no data/ is read.
"""
import unittest

try:
    from outputs import audit_pdf_highlights_20261104 as A
except ModuleNotFoundError as exc:  # fitz / openpyxl absent
    A, MISSING = None, exc
else:
    MISSING = None

ROWS = [
    {"corpus": "NCS", "relpath": "a/A.md"},
    {"corpus": "NCS", "relpath": "a/A.md"},
    {"corpus": "NCS", "relpath": "b/B.md"},
    {"corpus": "교과서", "relpath": "C/C.md"},
]
BOOKS = [{"corpus": c, "relpath": p} for c, p in [("NCS", "a/A.md"), ("NCS", "b/B.md"), ("교과서", "C/C.md")]]


@unittest.skipIf(A is None, f"audit module needs {MISSING}")
class UnauditedBooksTests(unittest.TestCase):
    def test_every_book_audited_is_clean(self):
        self.assertEqual(A.unaudited_books({"books": BOOKS}, ROWS), [])
        self.assertEqual(A.unaudited_books({"books": BOOKS, "failed_books": []}, ROWS), [])

    def test_ocr_skipped_book_is_a_failure(self):
        log = {"books": BOOKS[:2], "failed_books": [dict(BOOKS[2], pdf="", rows=1, error="Vision")]}
        self.assertEqual(A.unaudited_books(log, ROWS), ["OCR 실패로 건너뛴 권: 교과서 C/C.md"])

    def test_book_missing_from_the_log_is_a_failure(self):
        self.assertEqual(A.unaudited_books({"books": BOOKS[1:]}, ROWS), ["감사하지 않은 권: NCS a/A.md"])

    def test_book_without_workbook_rows_is_not_a_failure(self):
        log = {"books": BOOKS + [{"corpus": "NCS", "relpath": "z/Z.md"}]}
        self.assertEqual(A.unaudited_books(log, ROWS), [])

    def test_paths_compare_in_nfc(self):
        import unicodedata
        nfd = [dict(r, relpath=unicodedata.normalize("NFD", "교과서/" + r["relpath"])) for r in ROWS]
        log = {"books": [dict(b, relpath=unicodedata.normalize("NFC", "교과서/" + b["relpath"])) for b in BOOKS]}
        self.assertEqual(A.unaudited_books(log, nfd), [])


if __name__ == "__main__":
    unittest.main()
