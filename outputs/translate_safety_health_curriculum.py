#!/usr/bin/env python3
"""Translate a Markdown curriculum to Korean while preserving its structure."""
from __future__ import annotations

import concurrent.futures
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path


API = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=ko&dt=t&q="
MOBILE_API = "https://translate.google.com/m?sl=en&tl=ko&q="
TAG_RE = re.compile(r"<[^>]+>")
URL_RE = re.compile(r"(?:https?://|www\.)[^\s)<>]+")
PLACEHOLDER = "ZZKEEP{n}ZZ"


class TranslationError(RuntimeError):
    """Every translation service failed for a piece of text."""


def mymemory_text(data: dict) -> str | None:
    """Return MyMemory's translation, or None for an error delivered inside HTTP 200.

    Quota exhaustion and rejected requests come back as HTTP 200 with the error
    message in translatedText, so the status fields decide, not the HTTP code.
    """
    if str(data.get("responseStatus")) != "200" or data.get("quotaFinished"):
        return None
    value = (data.get("responseData") or {}).get("translatedText")
    if not value or value.startswith(("QUERY LENGTH LIMIT", "MYMEMORY WARNING")):
        return None
    return value


def google_translate(text: str) -> str:
    if not text.strip():
        return text
    # The mobile result page is less aggressively rate-limited than the
    # undocumented JSON endpoint and accepts up to 2,048 source characters.
    if len(text) <= 1900:
        try:
            url = MOBILE_API + urllib.parse.quote(text, safe="")
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=25) as response:
                page = response.read().decode("utf-8", "ignore")
            match = re.search(r'<div class="result-container">(.*?)</div>', page, re.S)
            if match:
                result = html.unescape(match.group(1))
                if result:
                    return result
        except Exception:
            pass
    last = None
    for attempt in range(4):
        try:
            url = API + urllib.parse.quote(text, safe="")
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=5) as response:
                data = json.loads(response.read().decode("utf-8"))
            result = "".join(part[0] for part in data[0] if part and part[0])
            if result:
                return result
        except Exception as exc:  # network throttling is retried
            last = exc
            break
    # The public Google endpoint rate-limits long runs. MyMemory is used as a
    # bounded fallback (anonymous requests accept up to 500 characters).
    parts = []
    if "ZXNEWLINEZX" in text:
        current = ""
        for item in text.split("ZXNEWLINEZX"):
            candidate = (current + "ZXNEWLINEZX" + item) if current else item
            if len(candidate) > 450 and current:
                parts.append(current)
                current = item
            else:
                current = candidate
        if current:
            parts.append(current)
    else:
        remaining = text
        while len(remaining) > 450:
            cut = remaining.rfind(" ", 0, 450)
            cut = cut if cut > 50 else 450
            parts.append(remaining[:cut])
            remaining = remaining[cut:]
        if remaining:
            parts.append(remaining)

    def translate_mymemory(part):
        for attempt in range(4):
            try:
                query = urllib.parse.urlencode({"q": part, "langpair": "en|ko"})
                req = urllib.request.Request(
                    "https://api.mymemory.translated.net/get?" + query,
                    headers={"User-Agent": "Mozilla/5.0"},
                )
                with urllib.request.urlopen(req, timeout=30) as response:
                    data = json.loads(response.read().decode("utf-8"))
                value = mymemory_text(data)
                if value is not None:
                    return value
                if data.get("quotaFinished"):
                    break  # retrying cannot help until the daily quota resets
            except Exception:
                time.sleep(1.0 * (attempt + 1))
        # 원문을 번역 결과처럼 돌려주면 캐시에 남아 다음 실행이 다시 번역하지 않는다.
        raise TranslationError(f"translation failed for {len(part)} characters")

    # Requests are independent; parallelism keeps a long curriculum practical.
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(parts) or 1)) as pool:
        translated = list(pool.map(translate_mymemory, parts))
    return "".join(translated)


def protect(text: str):
    protected = []

    def repl(match):
        protected.append(match.group(0))
        return PLACEHOLDER.format(n=len(protected) - 1)

    # Protect HTML tags and URLs; visible link text remains translatable.
    masked = TAG_RE.sub(repl, text)
    masked = URL_RE.sub(repl, masked)
    return masked, protected


def restore(text: str, protected):
    for i, value in enumerate(protected):
        text = text.replace(PLACEHOLDER.format(n=i), value)
    return text


def translate_text(text: str) -> str:
    if not re.search(r"[A-Za-z]", text):
        return text
    masked, protected = protect(text)
    translated = google_translate(masked)
    return restore(translated, protected)


def translate_table(line: str) -> str:
    # Preserve Markdown table delimiters and separator rows exactly.
    if not line.lstrip().startswith("|"):
        return translate_text(line)
    cells = line.split("|")
    out = []
    for cell in cells:
        stripped = cell.strip()
        if not stripped or re.fullmatch(r":?-{2,}:?", stripped):
            out.append(cell)
        else:
            lead = cell[: len(cell) - len(cell.lstrip())]
            trail = cell[len(cell.rstrip()):]
            out.append(lead + translate_text(stripped) + trail)
    return "|".join(out)


def should_keep(line: str) -> bool:
    s = line.strip()
    return (
        not s
        or s.startswith("<!-- page:")
        or re.fullmatch(r"!\[[^\]]*\]\([^)]*\)", s) is not None
        or s.startswith("```")
        or re.fullmatch(r"[-| :]+", s) is not None
    )


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: translate_safety_health_curriculum.py SOURCE DEST")
    source = Path(sys.argv[1])
    dest = Path(sys.argv[2])
    lines = source.read_text(encoding="utf-8").splitlines()
    # Group adjacent prose/table lines into requests. This avoids translation
    # service rate limits while the ZXNEWLINEZX sentinel preserves Markdown
    # line boundaries exactly.
    groups = []
    current = []
    chars = 0
    for idx, line in enumerate(lines):
        if should_keep(line):
            if current:
                groups.append(current)
                current, chars = [], 0
            continue
        masked, protected = protect(line)
        entry = (idx, masked, protected, line)
        if current and chars + len(masked) + 12 > 1800:
            groups.append(current)
            current, chars = [], 0
        current.append(entry)
        chars += len(masked) + 12
    if current:
        groups.append(current)

    cache_path = dest.with_suffix(".mobile-translation-cache.json")
    cache = {}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    def one(group):
        key = "\0".join(entry[1] for entry in group)
        if key in cache:
            translated = cache[key]
        else:
            payload = "ZXNEWLINEZX".join(entry[1] for entry in group)
            translated = google_translate(payload)
        pieces = translated.split("ZXNEWLINEZX")
        # If the service changes the sentinel, fall back to one line per cell.
        if len(pieces) != len(group):
            pieces = [google_translate(entry[1]) for entry in group]
        return key, translated, [(entry[0], restore(piece, entry[2])) for entry, piece in zip(group, pieces)]

    results = {}
    failed = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
        futures = {pool.submit(one, group): group for group in groups}
        for n, future in enumerate(concurrent.futures.as_completed(futures), 1):
            try:
                key, translated, translated_lines = future.result()
            except TranslationError:
                # Only successful translations reach the cache; a rerun retries the rest.
                failed.append(futures[future][0][0] + 1)
                continue
            cache[key] = translated
            results.update(translated_lines)
            if n % 20 == 0:
                cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                print(f"translated {n}/{len(groups)} groups", file=sys.stderr)
    if failed:
        cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        raise SystemExit(
            f"{len(failed)} of {len(groups)} groups failed to translate (first at line {min(failed)}); "
            f"{dest} was not written. Successful groups are cached; rerun to retry the rest."
        )
    output = []
    for idx, original in enumerate(lines):
        output.append(original if should_keep(original) else results[idx])
    dest.write_text("\n".join(output) + "\n", encoding="utf-8")
    cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {dest} ({len(output)} lines)")


if __name__ == "__main__":
    main()
