#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import fitz  # type: ignore
except Exception:
    fitz = None


DIGIT_TRANSLATION = str.maketrans(
    {
        "\u06f0": "0",
        "\u06f1": "1",
        "\u06f2": "2",
        "\u06f3": "3",
        "\u06f4": "4",
        "\u06f5": "5",
        "\u06f6": "6",
        "\u06f7": "7",
        "\u06f8": "8",
        "\u06f9": "9",
        "\u0660": "0",
        "\u0661": "1",
        "\u0662": "2",
        "\u0663": "3",
        "\u0664": "4",
        "\u0665": "5",
        "\u0666": "6",
        "\u0667": "7",
        "\u0668": "8",
        "\u0669": "9",
    }
)

LETTER_TRANSLATION = str.maketrans(
    {
        "\u0643": "\u06a9",
        "\u0649": "\u06cc",
        "\u064a": "\u06cc",
        "\u0626": "\u06cc",
        "\u0623": "\u0627",
        "\u0625": "\u0627",
        "\u0622": "\u0627",
        "\u0671": "\u0627",
        "\u06c0": "\u0647",
        "\u06c1": "\u0647",
        "\u06be": "\u0647",
        "\u06d5": "\u0647",
        "\u0629": "\u0647",
        "\u0624": "\u0648",
        "\u06d5": "\u0647",
        "\u0640": "",
    }
)

CONTROL_CHAR_RE = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]")
HORIZONTAL_SPACE_RE = re.compile(r"[ \t\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]+")
MULTI_BLANK_LINES_RE = re.compile(r"\n{3,}")
ARABIC_DIACRITICS_RE = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
PUNCT_TRANSLATION = str.maketrans(
    {
        "\u060c": ",",
        "\u061b": ";",
        "\u061f": "?",
        "\u066b": ".",
        "\u066c": ",",
    }
)
VERIFICATION_PUNCT_RE = re.compile(r"[^\w\s\u0600-\u06ff]")
RTL_BIDI_CLASSES = {"R", "AL", "AN"}
LTR_BIDI_CLASSES = {"L", "EN", "ES", "ET"}
KEEP_SPACE_TOKENS = {
    "و",
    "در",
    "به",
    "از",
    "با",
    "را",
    "که",
    "تا",
    "یا",
    "اما",
    "برای",
    "بر",
    "هم",
    "نیز",
    "این",
    "آن",
    "یک",
    "نه",
    "چون",
    "اگر",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract and normalize text from a single PDF chunk with PyMuPDF."
    )
    parser.add_argument("--input-pdf", required=True, help="PDF chunk to extract.")
    parser.add_argument("--output-dir", required=True, help="Directory for JSONL and text outputs.")
    parser.add_argument(
        "--source-id",
        default=None,
        help="Optional logical source id. Defaults to the PDF stem.",
    )
    parser.add_argument(
        "--page-start",
        type=int,
        default=1,
        help="Optional first PDF page number to extract, 1-based.",
    )
    parser.add_argument(
        "--page-end",
        type=int,
        default=None,
        help="Optional last PDF page number to extract, 1-based and inclusive.",
    )
    parser.add_argument(
        "--write-page-text",
        action="store_true",
        help="Write per-page .txt files alongside the JSONL output.",
    )
    return parser.parse_args()


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def stable_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def strong_direction(text: str) -> str:
    rtl = 0
    ltr = 0
    for char in text:
        bidi = unicodedata.bidirectional(char)
        if bidi in RTL_BIDI_CLASSES:
            rtl += 1
        elif bidi in LTR_BIDI_CLASSES:
            ltr += 1
    if rtl > ltr:
        return "rtl"
    if ltr > rtl:
        return "ltr"
    return "neutral"


def token_kind(text: str) -> str:
    direction = strong_direction(text)
    if direction != "neutral":
        return direction
    if any(char.isdigit() for char in text):
        return "digit"
    if any(unicodedata.bidirectional(char) == "CS" for char in text):
        return "punct"
    return "neutral"


def word_text(word: Any) -> str:
    if isinstance(word, dict):
        text = word.get("text")
        if isinstance(text, str):
            return text
        chars = word.get("chars")
        if isinstance(chars, list):
            pieces: list[str] = []
            for item in chars:
                if isinstance(item, dict):
                    value = item.get("c")
                    if isinstance(value, str):
                        pieces.append(value)
            return "".join(pieces)
        return ""
    if isinstance(word, (tuple, list)) and len(word) >= 5:
        return word[4] if isinstance(word[4], str) else ""
    return ""


def extract_page_text(page: Any) -> str:
    words = page.get_text("words", sort=False) or []
    if not words:
        text = page.get_text("text", sort=True)
        if text:
            return text
        blocks = page.get_text("blocks", sort=True) or []
        parts: list[str] = []
        for block in blocks:
            if not isinstance(block, (tuple, list)) or len(block) < 5:
                continue
            block_text = block[4]
            if isinstance(block_text, str) and block_text.strip():
                parts.append(block_text)
        return "\n".join(parts)

    lines: dict[tuple[int, int], list[tuple[float, float, int, str]]] = defaultdict(list)
    line_meta: dict[tuple[int, int], tuple[float, float]] = {}

    for index, word in enumerate(words):
        if not isinstance(word, (tuple, list)) or len(word) < 8:
            continue
        x0, y0, x1, y1 = float(word[0]), float(word[1]), float(word[2]), float(word[3])
        text = word_text(word)
        if not text.strip():
            continue
        key = (int(word[5]), int(word[6]))
        lines[key].append((x0, x1, index, text))
        if key not in line_meta:
            line_meta[key] = (y0, x0)
        else:
            prev_y0, prev_x0 = line_meta[key]
            line_meta[key] = (min(prev_y0, y0), min(prev_x0, x0))

    rendered_lines: list[tuple[float, float, str]] = []
    for key, line_words in lines.items():
        sample_text = " ".join(item[3] for item in line_words)
        direction = strong_direction(sample_text)
        if direction == "rtl":
            ordered = sorted(line_words, key=lambda item: (item[0], item[2]), reverse=True)
        else:
            ordered = sorted(line_words, key=lambda item: (item[0], item[2]))
        merged_tokens: list[str] = []
        prev_box: tuple[float, float] | None = None
        for x0, x1, _, text in ordered:
            token = text.strip()
            if not token:
                continue
            if not merged_tokens:
                merged_tokens.append(token)
                prev_box = (x0, x1)
                continue
            prev = merged_tokens[-1]
            prev_kind = token_kind(prev)
            curr_kind = token_kind(token)
            if prev_box is None:
                gap = 999.0
            elif direction == "rtl":
                gap = max(0.0, prev_box[0] - x1)
            else:
                gap = max(0.0, x0 - prev_box[1])
            attach = (
                prev_kind == curr_kind == "rtl"
                and gap <= 4.5
                and prev not in KEEP_SPACE_TOKENS
                and token not in KEEP_SPACE_TOKENS
                and (
                    (len(prev) <= 2 and len(token) <= 8)
                    or (len(prev) <= 3 and len(token) <= 6)
                    or (len(prev) <= 4 and len(token) <= 5)
                )
            )
            if attach:
                merged_tokens[-1] = prev + token
                prev_box = (min(prev_box[0], x0), max(prev_box[1], x1)) if prev_box else (x0, x1)
                continue
            merged_tokens.append(token)
            prev_box = (x0, x1)
        line_text = " ".join(merged_tokens)
        y0, x0 = line_meta[key]
        rendered_lines.append((y0, x0, line_text))

    rendered_lines.sort(key=lambda item: (item[0], item[1]))
    return "\n".join(item[2] for item in rendered_lines)


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = CONTROL_CHAR_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u200b", "")
    text = text.replace("\ufeff", "")
    text = text.replace("\u00ad", "")
    text = text.replace("\u200d", "").replace("\u200c", "")
    text = text.translate(LETTER_TRANSLATION)
    text = text.translate(PUNCT_TRANSLATION)
    text = HORIZONTAL_SPACE_RE.sub(" ", text)
    text = MULTI_BLANK_LINES_RE.sub("\n\n", text)
    lines = [ARABIC_DIACRITICS_RE.sub("", line).strip() for line in text.split("\n")]
    return "\n".join(lines).strip()


def verification_normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = CONTROL_CHAR_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u200b", "")
    text = text.replace("\ufeff", "")
    text = text.replace("\u00ad", "")
    text = text.replace("\u200d", "").replace("\u200c", "")
    text = text.translate(DIGIT_TRANSLATION)
    text = text.translate(LETTER_TRANSLATION)
    text = text.translate(PUNCT_TRANSLATION)
    text = text.replace("ـ", "")
    text = ARABIC_DIACRITICS_RE.sub("", text)
    text = VERIFICATION_PUNCT_RE.sub(" ", text)
    text = HORIZONTAL_SPACE_RE.sub(" ", text)
    text = MULTI_BLANK_LINES_RE.sub("\n\n", text)
    lines = [line.strip() for line in text.split("\n")]
    return "\n".join(lines).strip().casefold()


def page_record(
    *,
    source_id: str,
    pdf_path: Path,
    page_number: int,
    raw_text: str,
) -> dict[str, Any]:
    normalized_text = normalize_text(raw_text)
    verification_text = verification_normalize(raw_text)
    return {
        "source_id": source_id,
        "input_pdf": str(pdf_path),
        "page_number": page_number,
        "pdf_page_number": page_number,
        "extracted_at_utc": now_utc_iso(),
        "raw_text": raw_text,
        "normalized_text": normalized_text,
        "verification_text": verification_text,
        "raw_text_sha256": stable_hash(raw_text),
        "normalized_text_sha256": stable_hash(normalized_text),
        "verification_text_sha256": stable_hash(verification_text),
        "raw_char_count": len(raw_text),
        "normalized_char_count": len(normalized_text),
        "verification_char_count": len(verification_text),
        "line_count": len([line for line in normalized_text.splitlines() if line.strip()]),
    }


def main() -> None:
    args = parse_args()
    if fitz is None:
        raise SystemExit("PyMuPDF is not installed. Install it with: pip install PyMuPDF")

    input_pdf = Path(args.input_pdf)
    output_dir = Path(args.output_dir)
    if not input_pdf.exists():
        raise SystemExit(f"Input PDF not found: {input_pdf}")

    source_id = args.source_id or input_pdf.stem
    output_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(str(input_pdf))
    try:
        total_pages = int(doc.page_count)
        start_page = max(1, int(args.page_start))
        end_page = int(args.page_end) if args.page_end is not None else total_pages
        end_page = min(end_page, total_pages)
        if start_page > end_page:
            raise SystemExit(f"Invalid page range: {start_page}-{end_page}")

        jsonl_path = output_dir / "pages.jsonl"
        manifest_path = output_dir / "manifest.json"

        page_records: list[dict[str, Any]] = []
        with jsonl_path.open("w", encoding="utf-8") as handle:
            for page_number in range(start_page, end_page + 1):
                page = doc.load_page(page_number - 1)
                raw_text = extract_page_text(page)
                record = page_record(
                    source_id=source_id,
                    pdf_path=input_pdf,
                    page_number=page_number,
                    raw_text=raw_text,
                )
                page_records.append(record)
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

                if args.write_page_text:
                    page_path = output_dir / "pages" / f"p{page_number:04d}.txt"
                    page_path.parent.mkdir(parents=True, exist_ok=True)
                    page_path.write_text(raw_text, encoding="utf-8")

        manifest = {
            "source_id": source_id,
            "input_pdf": str(input_pdf),
            "total_pages_in_pdf": total_pages,
            "page_start": start_page,
            "page_end": end_page,
            "page_count": len(page_records),
            "generated_at_utc": now_utc_iso(),
            "output_jsonl": str(jsonl_path),
            "notes": "Raw PyMuPDF text plus conservative normalization for verification.",
        }
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        print(f"wrote {len(page_records)} pages to {jsonl_path}")
        print(f"manifest: {manifest_path}")
    finally:
        doc.close()


if __name__ == "__main__":
    main()
