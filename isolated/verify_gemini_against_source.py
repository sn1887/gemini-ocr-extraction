#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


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
        "\u0640": "",
    }
)

CONTROL_CHAR_RE = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]")
SPACE_RE = re.compile(r"\s+")
ARABIC_DIACRITICS_RE = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
TOKEN_RE = re.compile(r"[0-9]+|[A-Za-z]+|[\u0600-\u06FF]+")

COMMON_FUNCTION_TOKENS = {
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
    "م",
}


@dataclass(frozen=True)
class PageText:
    page_number: int
    clean_text: str
    canonical_text: str
    index_map: list[int]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify Gemini page text against source verification text."
    )
    parser.add_argument("--gemini-pages", required=True, help="Gemini pages.jsonl path.")
    parser.add_argument("--source-pages", required=True, help="Source verification pages.jsonl path.")
    parser.add_argument("--output-dir", required=True, help="Directory for the verification report.")
    parser.add_argument(
        "--gemini-field",
        default="raw_text",
        help="Gemini text field to compare. Defaults to raw_text.",
    )
    parser.add_argument(
        "--source-field",
        default="verification_text",
        help="Source text field to compare. Defaults to verification_text.",
    )
    return parser.parse_args()


def load_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if isinstance(row, dict):
            rows.append(row)
    return rows


def normalize_for_compare(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = CONTROL_CHAR_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u200b", "").replace("\ufeff", "").replace("\u00ad", "")
    text = text.replace("\u200d", "").replace("\u200c", "")
    text = text.translate(DIGIT_TRANSLATION)
    text = text.translate(LETTER_TRANSLATION)
    text = text.replace("،", " ").replace("؛", " ").replace("؟", " ").replace(",", " ")
    text = text.replace("ـ", "")
    text = ARABIC_DIACRITICS_RE.sub("", text)
    text = SPACE_RE.sub(" ", text)
    return text.strip().casefold()


def canonicalize(text: str) -> PageText:
    clean_text = normalize_for_compare(text)
    index_map: list[int] = []
    canonical_chars: list[str] = []
    for index, char in enumerate(clean_text):
        if char.isspace():
            continue
        canonical_chars.append(char)
        index_map.append(index)
    return PageText(
        page_number=0,
        clean_text=clean_text,
        canonical_text="".join(canonical_chars),
        index_map=index_map,
    )


def page_text_from_row(row: dict[str, Any], field: str, page_number: int) -> PageText:
    raw = row.get(field)
    if not isinstance(raw, str):
        raw = ""
    canonical = canonicalize(raw)
    return PageText(
        page_number=page_number,
        clean_text=canonical.clean_text,
        canonical_text=canonical.canonical_text,
        index_map=canonical.index_map,
    )


def page_key(row: dict[str, Any]) -> int | None:
    page = row.get("page_number")
    if isinstance(page, int):
        return page
    try:
        return int(str(page))
    except Exception:
        return None


def span_from_map(text: str, index_map: list[int], start: int, end: int) -> str:
    if start >= end or not index_map:
        return ""
    start_index = index_map[start]
    end_index = index_map[end - 1] + 1
    return text[start_index:end_index].strip()


def grouped_spans(
    opcodes: list[tuple[str, int, int, int, int]],
    source: PageText,
    gemini: PageText,
) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            continue
        gemini_span = span_from_map(gemini.clean_text, gemini.index_map, j1, j2)
        source_span = span_from_map(source.clean_text, source.index_map, i1, i2)
        if not gemini_span and not source_span:
            continue
        candidate = gemini_span if tag in {"insert", "replace"} else source_span
        spans.append(
            {
                "tag": tag,
                "source_span": source_span or None,
                "gemini_span": gemini_span or None,
                "source_char_count": i2 - i1,
                "gemini_char_count": j2 - j1,
                "contains_digit": any(ch.isdigit() for ch in candidate),
                "contains_common_token": any(token in COMMON_FUNCTION_TOKENS for token in TOKEN_RE.findall(candidate)),
            }
        )
    return spans


def main() -> None:
    args = parse_args()
    gemini_path = Path(args.gemini_pages)
    source_path = Path(args.source_pages)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    gemini_rows = load_rows(gemini_path)
    source_rows = load_rows(source_path)
    source_by_page = {page_key(row): row for row in source_rows if page_key(row) is not None}

    report_pages: list[dict[str, Any]] = []
    all_inserted_spans: Counter[str] = Counter()
    all_digit_spans: Counter[str] = Counter()
    total_similarity = 0.0
    compared = 0

    for gemini_row in gemini_rows:
        page_number = page_key(gemini_row)
        if page_number is None:
            continue
        source_row = source_by_page.get(page_number)
        if source_row is None:
            report_pages.append(
                {
                    "page_number": page_number,
                    "status": "missing_source_page",
                }
            )
            continue

        gemini = page_text_from_row(gemini_row, args.gemini_field, page_number)
        source = page_text_from_row(source_row, args.source_field, page_number)
        matcher = SequenceMatcher(None, source.canonical_text, gemini.canonical_text)
        opcodes = matcher.get_opcodes()
        spans = grouped_spans(opcodes, source, gemini)

        inserted = sum(span["gemini_char_count"] for span in spans if span["tag"] in {"insert", "replace"})
        deleted = sum(span["source_char_count"] for span in spans if span["tag"] in {"delete", "replace"})
        similarity = matcher.ratio()
        total_similarity += similarity
        compared += 1

        for span in spans:
            if span["tag"] in {"insert", "replace"} and span["gemini_span"]:
                all_inserted_spans[span["gemini_span"]] += 1
                if span["contains_digit"]:
                    all_digit_spans[span["gemini_span"]] += 1

        report_pages.append(
                {
                    "page_number": page_number,
                    "similarity": round(similarity, 4),
                    "source_char_count": len(source.canonical_text),
                    "gemini_char_count": len(gemini.canonical_text),
                    "inserted_char_count": inserted,
                    "deleted_char_count": deleted,
                    "inserted_spans": [span for span in spans if span["tag"] in {"insert", "replace"}],
                    "source_text_preview": source.clean_text[:500],
                    "gemini_text_preview": gemini.clean_text[:500],
                }
            )

    report = {
        "gemini_pages": str(gemini_path),
        "source_pages": str(source_path),
        "compared_pages": compared,
        "average_similarity": round(total_similarity / compared, 4) if compared else 0.0,
        "total_suspicious_inserted_chars": sum(
            span["gemini_char_count"]
            for page in report_pages
            for span in page.get("inserted_spans", [])
            if isinstance(span, dict) and span.get("tag") in {"insert", "replace"}
        ),
        "pages": report_pages,
        "top_inserted_spans": [
            {"span": span, "count": count}
            for span, count in all_inserted_spans.most_common(25)
        ],
        "top_digit_spans": [
            {"span": span, "count": count}
            for span, count in all_digit_spans.most_common(25)
        ],
    }

    report_path = output_dir / "verification_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    summary_path = output_dir / "verification_summary.txt"
    lines = [
        f"compared_pages={compared}",
        f"average_similarity={report['average_similarity']}",
        f"total_suspicious_inserted_chars={report['total_suspicious_inserted_chars']}",
        "top_inserted_spans:",
    ]
    for item in report["top_inserted_spans"][:10]:
        lines.append(f"  {item['count']}: {item['span']}")
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"wrote {report_path}")
    print(f"wrote {summary_path}")


if __name__ == "__main__":
    main()
