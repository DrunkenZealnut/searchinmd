"""Regression checks: a failed translation must never be stored as if it succeeded.

Run from the repository root: python3 -m unittest outputs.test_translate_safety_health_curriculum
No network — every request goes through a fake urlopen.
"""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from outputs import translate_safety_health_curriculum as T

QUOTA = {
    "responseData": {"translatedText": "MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS FOR TODAY."},
    "quotaFinished": True,
    "responseStatus": 429,
}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def fake_urlopen(mymemory_payload, calls):
    """Google endpoints fail; MyMemory answers HTTP 200 with the given JSON body."""
    def urlopen(req, timeout=None):
        url = req.full_url
        calls.append(url)
        if "mymemory" in url:
            return FakeResponse(json.dumps(mymemory_payload).encode("utf-8"))
        if "translate.google.com/m" in url:
            return FakeResponse(b"<html>blocked</html>")
        raise OSError("rate limited")
    return urlopen


class MyMemoryStatusTests(unittest.TestCase):
    def test_only_status_200_counts_as_a_translation(self):
        ok = {"responseData": {"translatedText": "안녕"}, "responseStatus": 200, "quotaFinished": False}
        self.assertEqual(T.mymemory_text(ok), "안녕")
        self.assertEqual(T.mymemory_text(dict(ok, responseStatus="200")), "안녕")
        self.assertIsNone(T.mymemory_text(QUOTA))
        self.assertIsNone(T.mymemory_text(dict(ok, quotaFinished=True)))
        self.assertIsNone(T.mymemory_text(dict(ok, responseStatus=403)))
        self.assertIsNone(T.mymemory_text({"responseStatus": 200, "responseData": {"translatedText": "QUERY LENGTH LIMIT EXCEEDED"}}))
        self.assertIsNone(T.mymemory_text({"responseStatus": 200, "responseData": None}))

    def test_quota_response_raises_without_retrying(self):
        calls = []
        with mock.patch.object(T.urllib.request, "urlopen", fake_urlopen(QUOTA, calls)), \
                mock.patch.object(T.time, "sleep", lambda s: None):
            with self.assertRaises(T.TranslationError):
                T.google_translate("Hello world.")
        self.assertEqual(sum("mymemory" in url for url in calls), 1)


class MainCacheTests(unittest.TestCase):
    def run_main(self, directory):
        source, dest = directory / "s.md", directory / "out.md"
        source.write_text("# Title\n\nHello world.\n", encoding="utf-8")
        with mock.patch.object(sys, "argv", ["translate", str(source), str(dest)]):
            T.main()
        return dest, dest.with_suffix(".mobile-translation-cache.json")

    def test_failure_writes_no_result_and_caches_nothing(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(T.urllib.request, "urlopen", fake_urlopen(QUOTA, calls)), \
                mock.patch.object(T.time, "sleep", lambda s: None):
            with self.assertRaises(SystemExit) as stop:
                self.run_main(Path(tmp))
            self.assertIn("failed to translate", str(stop.exception))
            dest, cache = Path(tmp) / "out.md", Path(tmp) / "out.mobile-translation-cache.json"
            self.assertFalse(dest.exists())
            self.assertEqual(json.loads(cache.read_text(encoding="utf-8")), {})

    def test_success_writes_result_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(T, "google_translate", lambda s: s.replace("Hello", "안녕")):
            dest, cache = self.run_main(Path(tmp))
            self.assertIn("안녕 world.", dest.read_text(encoding="utf-8"))
            cached = json.loads(cache.read_text(encoding="utf-8"))
            self.assertTrue(any("안녕 world." in value for value in cached.values()), cached)


if __name__ == "__main__":
    unittest.main()
