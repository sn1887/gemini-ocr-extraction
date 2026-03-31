#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

CONFIDENCE_LEVELS = {"high", "medium", "low"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Convert Gemini page JSONL outputs into corpus JSONL.")
    parser.add_argument("--books-dir", required=True, help="Directory containing per-book extraction folders.")
    parser.add_argument("--output", required=True, help="Output JSONL path.")
    parser.add_argument("--corpus-version", required=True, help="Corpus version tag.")
    parser.add_argument(
        "--include-figure-descriptions",
        action="store_true",
        help="Append figure descriptions into text field for retrieval.",
    )
    parser.add_argument(
        "--include-equation-descriptions",
        action="store_true",
        help="Append equation descriptions into text field for retrieval.",
    )
    return parser.parse_args()


def stable_id(source_id: str, page: int) -> str:
    token = f"{source_id}::{page}"
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def safe_string(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def normalize_confidence(value: Any) -> str:
    text = safe_string(value).lower()
    return text if text in CONFIDENCE_LEVELS else "low"


def row_has_unstable_extraction(row: dict[str, Any]) -> bool:
    confidence = normalize_confidence(row.get("extraction_confidence"))
    flags = {safe_string(flag).lower() for flag in (row.get("quality_flags") or [])}
    return confidence == "low" or "unreadable" in flags or "partial_text" in flags


def build_page_text(
    row: dict[str, Any],
    *,
    include_figure_descriptions: bool,
    include_equation_descriptions: bool,
) -> str:
    chunks: list[str] = []
    raw_text = safe_string(row.get("raw_text"))
    if raw_text:
        chunks.append(raw_text)

    if include_figure_descriptions:
        figures = row.get("figures")
        if isinstance(figures, list) and not row_has_unstable_extraction(row):
            fig_lines: list[str] = []
            for index, figure in enumerate(figures, start=1):
                if not isinstance(figure, dict):
                    continue
                if normalize_confidence(figure.get("confidence")) == "low":
                    continue
                description = safe_string(figure.get("description"))
                if not description:
                    continue
                label = safe_string(figure.get("caption")) or f"Figure {index}"
                fig_lines.append(f"{label}: {description}")
            if fig_lines:
                chunks.append("Figure descriptions:\n" + "\n".join(fig_lines))

    if include_equation_descriptions:
        equations = row.get("equations")
        if isinstance(equations, list) and not row_has_unstable_extraction(row):
            eq_lines: list[str] = []
            for equation in equations:
                if not isinstance(equation, dict):
                    continue
                if normalize_confidence(equation.get("confidence")) == "low":
                    continue
                raw = safe_string(equation.get("raw")) or safe_string(equation.get("verbatim_latex"))
                latex = safe_string(equation.get("latex")) or safe_string(equation.get("normalized_latex"))
                description = safe_string(equation.get("description"))
                parts = [item for item in (raw, latex, description) if item]
                if parts:
                    eq_lines.append(" | ".join(parts))
            if eq_lines:
                chunks.append("Equations:\n" + "\n".join(eq_lines))

    return "\n\n".join(item for item in chunks if item).strip()


def iter_page_rows(books_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for pages_path in sorted(books_dir.glob("*/pages.jsonl")):
        for line in pages_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    return rows


def main() -> None:
    args = parse_args()
    books_dir = Path(args.books_dir)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    rows = iter_page_rows(books_dir)
    if not rows:
        raise SystemExit(f"No page rows found under {books_dir}")

    written = 0
    with output_path.open("w", encoding="utf-8") as out:
        for row in rows:
            source_id = safe_string(row.get("source_id"))
            if not source_id:
                continue
            page = row.get("page_number")
            if not isinstance(page, int):
                try:
                    page = int(str(page))
                except Exception:
                    continue
            text = build_page_text(
                row,
                include_figure_descriptions=bool(args.include_figure_descriptions),
                include_equation_descriptions=bool(args.include_equation_descriptions),
            )
            metadata = {
                "title": safe_string(row.get("title")) or source_id,
                "subject_category": safe_string(row.get("subject_category")) or "social_science",
                "subject": safe_string(row.get("subject")) or "unknown",
                "grade_band": safe_string(row.get("grade_band")) or "unknown",
                "language": safe_string(row.get("language")) or "fa",
                "source_type": safe_string(row.get("source_type")) or "explanation",
                "source_id": source_id,
                "copyright": safe_string(row.get("copyright")) or "Afghanistan Ministry of Education",
                "license": safe_string(row.get("license")) or "Public Domain",
                "retrieval_weight": float(row.get("retrieval_weight", 1.0) or 1.0),
                "page": page,
                "pdf_page": int(row.get("pdf_page_number", page) or page),
                "printed_page_label": safe_string(row.get("printed_page_label")) or None,
                "printed_page_number": (
                    int(row.get("printed_page_number"))
                    if row.get("printed_page_number") is not None
                    else None
                ),
                "extraction_profile": safe_string(row.get("extraction_profile")) or "general_v1",
                "corpus_version": args.corpus_version,
                "chapter_title": safe_string(row.get("chapter_title")) or None,
                "topic_title": safe_string(row.get("topic_title")) or None,
                "quality_flags": row.get("quality_flags", []),
                "extraction_confidence": safe_string(row.get("extraction_confidence")) or "low",
            }
            record = {
                "id": stable_id(source_id, page),
                "text": text,
                "metadata": metadata,
            }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            written += 1
    print(f"done records={written} output={output_path}")


if __name__ == "__main__":
    main()
