#!/usr/bin/env python3
import re
import sys
from pathlib import Path

TAG_RE = re.compile(r"<[^>]+>")
URL_RE = re.compile(r"(?:https?://|www\.)[^\s)<>]+")
TOK_RE = re.compile(r"ZZKEEP\d+Z+")

HEADING_MAP = {
    "Foreword": "서문",
    "Overview": "개요",
    "Contents": "목차",
    "Acknowledgments": "감사의 말",
    "Introduction": "서론",
    "Lesson Plan": "수업 계획",
    "Student Objectives": "학생 학습목표",
    "Preparation": "준비",
    "Homework": "숙제",
}


def protected(line):
    return TAG_RE.findall(line) + URL_RE.findall(line)


def main():
    source, dest = map(Path, sys.argv[1:3])
    src = source.read_text(encoding="utf-8").splitlines()
    out = dest.read_text(encoding="utf-8").splitlines()
    assert len(src) == len(out), (len(src), len(out))
    fixed = []
    for s, d in zip(src, out):
        # Images and page anchors are structural assets, never translate them.
        if "![](" in s or s.strip().startswith("<!-- page:"):
            fixed.append(s)
            continue
        # Put source HTML tags and URLs back where the translation service left
        # a placeholder behind (or split a Markdown link).
        original_protected = protected(s)
        for token in list(TOK_RE.finditer(d)):
            number = int(re.search(r"\d+", token.group(0)).group(0))
            value = original_protected[number] if number < len(original_protected) else ""
            d = d.replace(token.group(0), value, 1)
        d = d.replace("] (", "](").replace("]  (", "](")
        if s.startswith("|") and d.count("|") < s.count("|"):
            d += " |" * (s.count("|") - d.count("|"))
        # Keep heading depth/Markdown emphasis valid even when the translator
        # inserted spaces between hashes or emphasis markers.
        hm = re.match(r"^(#{1,6})\s+", s)
        if hm:
            body = re.sub(r"^\s*#{1,6}\s*", "", d)
            body = re.sub(r"\*\s+\*", "**", body)
            body = re.sub(r"\s+\*\s+\*", "**", body)
            body = HEADING_MAP.get(body.strip(), body)
            d = hm.group(1) + " " + body.strip()
        # Common service artefact: a placeholder survives at the end of a URL.
        d = TOK_RE.sub("", d)
        fixed.append(d)
    dest.write_text("\n".join(fixed) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
