#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import os
import re
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from jsonschema import Draft202012Validator
except Exception:
    Draft202012Validator = None  # type: ignore[assignment]

try:
    from pypdf import PdfReader, PdfWriter
except Exception:
    PdfReader = None  # type: ignore[assignment]
    PdfWriter = None  # type: ignore[assignment]

try:
    import fitz  # type: ignore
except Exception:
    fitz = None


PROMPT_TEMPLATE_PATH = Path(__file__).resolve().parent / "prompts" / "page_batch_prompt.md"
MATH_PROMPT_TEMPLATE_PATH = Path(__file__).resolve().parent / "prompts" / "math_page_batch_prompt_v2.md"
PHYSICAL_SCIENCE_PROMPT_TEMPLATE_PATH = Path(__file__).resolve().parent / "prompts" / "physical_science_page_batch_prompt_v2.md"
PAGE_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "gemini_page.schema.json"
MATH_PAGE_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "gemini_math_page_v2.schema.json"
PHYSICAL_SCIENCE_PAGE_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "gemini_physical_science_page_v2.schema.json"
MANIFEST_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "gemini_book_manifest.schema.json"

SUBJECT_MAP: dict[str, tuple[str, str]] = {
    "math": ("math", "mathematics"),
    "physic": ("natural_science", "physics"),
    "chemistry": ("natural_science", "chemistry"),
    "biology": ("natural_science", "biology"),
    "computer": ("natural_science", "computer_science"),
    "history": ("social_science", "history"),
    "geography": ("social_science", "geography"),
    "civic": ("social_science", "civic_education"),
    "islamic": ("social_science", "islamic_studies"),
    "tafseer": ("social_science", "tafseer"),
    "english": ("languages", "english"),
    "dari": ("languages", "dari"),
    "pashto": ("languages", "pashto"),
}

LANG_MAP: dict[str, str] = {
    "dr": "fa",
    "ps": "ps",
    "ar": "ar",
    "en": "en",
}

CONFIDENCE_LEVELS = {"high", "medium", "low"}
FIGURE_TYPES = {"diagram", "chart", "drawing", "image", "other"}
GENERAL_EXTRACTION_PROFILE = "general_v1"
MATH_EXTRACTION_PROFILE = "math_v2"
PHYSICAL_SCIENCE_EXTRACTION_PROFILE = "physical_science_v2"
MATH_EQUATION_KINDS = {"expression", "equation", "inequality", "system", "function"}
SCIENTIFIC_NOTATION_KINDS = {"formula", "reaction", "unit_expression", "isotope"}
DIAGRAM_TEXT_ROLES = {"axis_label", "legend", "annotation", "node_label", "caption_text", "other"}
TOC_MARKERS = {"فهرست", "فهرست مطالب", "محتویات", "محتويات", "contents", "table of contents"}
PAGE_REFERENCE_CHARS = "0-9۰-۹٠-٩"
PAGE_REFERENCE_ONLY_RE = re.compile(rf"^[{PAGE_REFERENCE_CHARS}]+(?:\s*[\.\u06d4…·•]+\s*)?$")
TOC_INLINE_ROW_RE = re.compile(
    rf"^(?P<title>.+?)(?:\s*[\.\u06d4…·•]{{2,}}\s*|\s{{2,}})(?P<page>[{PAGE_REFERENCE_CHARS}]+)\s*$"
)
TOC_CHAPTER_LINE_RE = re.compile(r"^(?:فصل|درس|باب|chapter)\b", re.IGNORECASE)


@dataclass
class BookMetadata:
    source_id: str
    title: str
    grade_band: str
    language: str
    subject_category: str
    subject: str
    source_type: str = "explanation"
    copyright: str = "Afghanistan Ministry of Education"
    license: str = "Public Domain"
    retrieval_weight: float = 1.0


@dataclass
class SavedGeminiResponse:
    response_path: Path
    metadata_path: Path
    prompt_path: Path


@dataclass(frozen=True)
class ExtractionProfileAssets:
    name: str
    prompt_template: str
    page_validator: Any | None


class GeminiClientAdapter:
    def __init__(self, *, model: str, api_key: str, max_output_tokens: int) -> None:
        try:
            from google import genai  # type: ignore
            from google.genai import types  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise RuntimeError(
                "google-genai is required. Install it with: pip install google-genai"
            ) from exc
        self._genai = genai
        self._types = types
        self.model = model
        self.max_output_tokens = max(256, int(max_output_tokens))
        self.client = genai.Client(api_key=api_key)

    def extract_batch_text(self, *, batch_pdf_path: Path, prompt: str) -> str:
        uploaded = self.client.files.upload(file=str(batch_pdf_path))
        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=[uploaded, prompt],
                config=self._types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=self.max_output_tokens,
                    response_mime_type="application/json",
                ),
            )
        finally:
            try:
                self.client.files.delete(name=uploaded.name)
            except Exception:
                pass
        return self._response_text(response)

    @staticmethod
    def _response_text(response: Any) -> str:
        text = getattr(response, "text", None)
        if isinstance(text, str) and text.strip():
            return text
        candidates = getattr(response, "candidates", None)
        if not candidates:
            raise ValueError("Gemini returned no text candidates.")
        parts: list[str] = []
        for candidate in candidates:
            content = getattr(candidate, "content", None)
            if content is None:
                continue
            for part in getattr(content, "parts", []) or []:
                value = getattr(part, "text", None)
                if isinstance(value, str) and value.strip():
                    parts.append(value)
        if not parts:
            raise ValueError("Gemini response did not contain extractable text.")
        return "\n".join(parts)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract textbook pages with Gemini Flash.")
    parser.add_argument("--input-dir", required=True, help="Directory containing source PDF files.")
    parser.add_argument("--output-dir", required=True, help="Directory for extraction outputs.")
    parser.add_argument("--model", default="gemini-2.5-flash", help="Gemini model id.")
    parser.add_argument("--batch-pages", type=int, default=12, help="Pages per extraction request.")
    parser.add_argument(
        "--min-batch-pages",
        type=int,
        default=1,
        help="Smallest page range used for adaptive split retries.",
    )
    parser.add_argument("--max-retries", type=int, default=2, help="Retries per failed batch.")
    parser.add_argument("--sleep-seconds", type=float, default=0.25, help="Delay between batches.")
    parser.add_argument(
        "--max-output-tokens",
        type=int,
        default=65536,
        help="Max output tokens requested from Gemini per call.",
    )
    parser.add_argument("--api-key-env", default="GEMINI_API_KEY", help="Environment variable that stores Gemini API key.")
    parser.add_argument("--force", action="store_true", help="Re-run books even if manifest exists.")
    parser.add_argument("--limit", type=int, default=None, help="Optional max number of books for pilot runs.")
    parser.add_argument(
        "--retry-low-confidence-pages",
        action="store_true",
        help="Retry failed or low-confidence pages individually after a batch response.",
    )
    parser.add_argument(
        "--page-schema",
        default=str(PAGE_SCHEMA_PATH),
        help="JSON schema used to validate normalized page records.",
    )
    parser.add_argument(
        "--manifest-schema",
        default=str(MANIFEST_SCHEMA_PATH),
        help="JSON schema used to validate manifest records.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Build plan only, do not call Gemini.")
    return parser.parse_args()


def infer_metadata(pdf_path: Path) -> BookMetadata:
    stem = pdf_path.stem
    match = re.match(r"^G(?P<grade>\d+)-(?P<lang>[A-Za-z]{2})-(?P<subject>.+)$", stem)
    if match:
        grade_band = match.group("grade")
        lang_code = LANG_MAP.get(match.group("lang").lower(), "fa")
        subj_raw = match.group("subject").lower()
    else:
        parts = stem.split("-")
        grade_band = parts[0].lstrip("G") if parts else "unknown"
        lang_code = LANG_MAP.get(parts[1].lower(), "fa") if len(parts) > 1 else "fa"
        subj_raw = "-".join(parts[2:]).lower() if len(parts) > 2 else "unknown"

    subj_raw = subj_raw.replace("_", "-")
    subject_category, subject = "social_science", subj_raw
    for key, (cat, subj) in SUBJECT_MAP.items():
        if key in subj_raw:
            subject_category, subject = cat, subj
            break

    return BookMetadata(
        source_id=stem,
        title=stem,
        grade_band=grade_band,
        language=lang_code,
        subject_category=subject_category,
        subject=subject,
    )


def parse_json_response(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        payload = json.loads(text)
        if not isinstance(payload, dict):
            raise ValueError("Top-level payload must be a JSON object.")
        return payload
    except Exception:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("Could not locate JSON object in Gemini response.")
        payload = json.loads(text[start : end + 1])
        if not isinstance(payload, dict):
            raise ValueError("Top-level payload must be a JSON object.")
        return payload


def load_prompt_template() -> str:
    return PROMPT_TEMPLATE_PATH.read_text(encoding="utf-8")


def load_prompt_template_from(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_json_schema(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Schema at {path} must be a JSON object.")
    return payload


def build_validator(schema_path: Path) -> Any | None:
    if Draft202012Validator is None:
        raise RuntimeError("jsonschema is required. Install it with: pip install jsonschema")
    return Draft202012Validator(load_json_schema(schema_path))


def validate_with_schema(*, validator: Any | None, payload: dict[str, Any], label: str) -> None:
    if validator is None:
        return
    errors = sorted(validator.iter_errors(payload), key=lambda item: list(item.path))
    if not errors:
        return
    first = errors[0]
    path = ".".join(str(part) for part in first.path) or "<root>"
    raise ValueError(f"{label} schema validation failed at {path}: {first.message}")


def build_prompt(template: str, *, meta: BookMetadata, start_page: int, end_page: int) -> str:
    prompt = template
    replacements = {
        "{{SOURCE_ID}}": meta.source_id,
        "{{TITLE}}": meta.title,
        "{{GRADE_BAND}}": meta.grade_band,
        "{{LANGUAGE}}": meta.language,
        "{{SUBJECT}}": meta.subject,
        "{{START_PAGE}}": str(start_page),
        "{{END_PAGE}}": str(end_page),
    }
    for key, value in replacements.items():
        prompt = prompt.replace(key, value)
    return prompt


def extraction_profile_for_subject(subject: str) -> str:
    if subject == "mathematics":
        return MATH_EXTRACTION_PROFILE
    if subject in {"physics", "chemistry"}:
        return PHYSICAL_SCIENCE_EXTRACTION_PROFILE
    return GENERAL_EXTRACTION_PROFILE


def build_extraction_profiles(*, general_page_schema_path: Path) -> dict[str, ExtractionProfileAssets]:
    return {
        GENERAL_EXTRACTION_PROFILE: ExtractionProfileAssets(
            name=GENERAL_EXTRACTION_PROFILE,
            prompt_template=load_prompt_template_from(PROMPT_TEMPLATE_PATH),
            page_validator=build_validator(general_page_schema_path),
        ),
        MATH_EXTRACTION_PROFILE: ExtractionProfileAssets(
            name=MATH_EXTRACTION_PROFILE,
            prompt_template=load_prompt_template_from(MATH_PROMPT_TEMPLATE_PATH),
            page_validator=build_validator(MATH_PAGE_SCHEMA_PATH),
        ),
        PHYSICAL_SCIENCE_EXTRACTION_PROFILE: ExtractionProfileAssets(
            name=PHYSICAL_SCIENCE_EXTRACTION_PROFILE,
            prompt_template=load_prompt_template_from(PHYSICAL_SCIENCE_PROMPT_TEMPLATE_PATH),
            page_validator=build_validator(PHYSICAL_SCIENCE_PAGE_SCHEMA_PATH),
        ),
    }


def save_gemini_response_artifacts(
    *,
    debug_root: Path,
    start_page: int,
    end_page: int,
    attempt_index: int,
    prompt: str,
    raw_response_text: str,
    parse_error: str | None,
) -> SavedGeminiResponse:
    debug_root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    stem = f"p{start_page:04d}_{end_page:04d}_attempt{attempt_index + 1:02d}_{timestamp}"
    prompt_path = debug_root / f"{stem}.prompt.txt"
    response_path = debug_root / f"{stem}.response.txt"
    metadata_path = debug_root / f"{stem}.meta.json"

    prompt_path.write_text(prompt, encoding="utf-8")
    response_path.write_text(raw_response_text, encoding="utf-8")
    metadata = {
        "start_page": start_page,
        "end_page": end_page,
        "attempt": attempt_index + 1,
        "saved_at_utc": datetime.now(timezone.utc).isoformat(),
        "parse_status": "failed" if parse_error else "ok",
        "parse_error": parse_error,
        "prompt_path": str(prompt_path),
        "response_path": str(response_path),
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return SavedGeminiResponse(
        response_path=response_path,
        metadata_path=metadata_path,
        prompt_path=prompt_path,
    )


def as_string(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
    return default


def as_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    output: list[str] = []
    for item in value:
        text = as_string(item)
        if text:
            output.append(text)
    return output


def normalize_confidence(value: Any) -> str:
    level = as_string(value, default="low").lower()
    return level if level in CONFIDENCE_LEVELS else "low"


def parse_page_number(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    try:
        text = as_string(value)
        if not text:
            return None
        text = re.sub(r"[\.\u06d4…·•]+$", "", text).strip()
        if not text:
            return None
        return int(text)
    except Exception:
        return None


def response_page_number(payload: dict[str, Any]) -> int | None:
    page_number = parse_page_number(payload.get("pdf_page_number"))
    if page_number is not None:
        return page_number
    return parse_page_number(payload.get("page_number"))


def normalize_general_equations(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    output: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        output.append(
            {
                "raw": as_string(item.get("raw")),
                "latex": as_string(item.get("latex")) or None,
                "description": as_string(item.get("description")) or None,
                "confidence": normalize_confidence(item.get("confidence")),
            }
        )
    return output


def normalize_math_equations(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    output: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        kind = as_string(item.get("kind"), default="expression").lower()
        if kind not in MATH_EQUATION_KINDS:
            kind = "expression"
        verbatim_latex = as_string(item.get("verbatim_latex"))
        if not verbatim_latex:
            continue
        output.append(
            {
                "kind": kind,
                "verbatim_latex": verbatim_latex,
                "normalized_latex": as_string(item.get("normalized_latex")) or None,
                "confidence": normalize_confidence(item.get("confidence")),
            }
        )
    return output


def normalize_tables(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    output: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        markdown = as_string(item.get("markdown"))
        if not markdown:
            continue
        output.append(
            {
                "title": as_string(item.get("title")) or None,
                "markdown": markdown,
                "notes": as_string(item.get("notes")) or None,
                "confidence": normalize_confidence(item.get("confidence")),
            }
        )
    return output


def normalize_figures(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    output: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        figure_type = as_string(item.get("type"), default="other").lower()
        if figure_type not in FIGURE_TYPES:
            figure_type = "other"
        output.append(
            {
                "figure_id": as_string(item.get("figure_id")) or None,
                "type": figure_type,
                "caption": as_string(item.get("caption")) or None,
                "description": as_string(item.get("description")),
                "text_in_figure": as_string(item.get("text_in_figure")) or None,
                "confidence": normalize_confidence(item.get("confidence")),
            }
        )
    return output


def normalize_scientific_notation_blocks(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    output: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        kind = as_string(item.get("kind"), default="formula").lower()
        if kind not in SCIENTIFIC_NOTATION_KINDS:
            kind = "formula"
        verbatim_text = as_string(item.get("verbatim_text"))
        if not verbatim_text:
            continue
        output.append(
            {
                "kind": kind,
                "verbatim_text": verbatim_text,
                "normalized_latex": as_string(item.get("normalized_latex")) or None,
                "confidence": normalize_confidence(item.get("confidence")),
            }
        )
    return output


def normalize_diagram_text(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    output: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        role = as_string(item.get("role"), default="other").lower()
        if role not in DIAGRAM_TEXT_ROLES:
            role = "other"
        text = as_string(item.get("text"))
        if not text:
            continue
        output.append(
            {
                "role": role,
                "text": text,
                "confidence": normalize_confidence(item.get("confidence")),
            }
        )
    return output


def normalize_quality_flags(value: Any) -> list[str]:
    flags = as_string_list(value)
    if not flags:
        return ["none"]
    seen: set[str] = set()
    output: list[str] = []
    for flag in flags:
        lowered = flag.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        output.append(lowered)
    return output


def derive_page_anchor_fields(*, expected_page: int, payload: dict[str, Any]) -> tuple[str | None, int | None]:
    printed_page_label = as_string(payload.get("printed_page_label")) or None
    printed_page_number = parse_page_number(payload.get("printed_page_number"))
    if printed_page_number is None and printed_page_label is not None:
        printed_page_number = parse_page_number(printed_page_label)
    returned_page_number = parse_page_number(payload.get("page_number"))
    returned_pdf_page_number = parse_page_number(payload.get("pdf_page_number"))
    fallback_returned_page = None
    if returned_page_number is not None and returned_page_number != expected_page:
        fallback_returned_page = returned_page_number
    elif returned_pdf_page_number is not None and returned_pdf_page_number != expected_page:
        fallback_returned_page = returned_pdf_page_number

    if printed_page_label is None and fallback_returned_page is not None and payload.get("page_number") is not None:
        payload_page_text = as_string(payload.get("page_number"))
        if payload_page_text:
            printed_page_label = payload_page_text
    if printed_page_number is None and printed_page_label is None and fallback_returned_page is not None:
        printed_page_number = fallback_returned_page
    return printed_page_label, printed_page_number


def append_quality_flag(flags: list[str], flag: str) -> list[str]:
    output = [item for item in flags if item != "none"]
    if flag not in output:
        output.append(flag)
    return output or ["none"]


def merge_integrity_notes(existing: str | None, extra: str) -> str:
    if not existing:
        return extra
    if extra in existing:
        return existing
    return f"{existing} | {extra}"


def normalize_marker_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip(" :؛،.()[]{}").lower()


def is_toc_page(*, topic_title: str | None, headers: list[str], raw_text: str) -> bool:
    candidates = [topic_title or "", *headers]
    for value in candidates:
        if normalize_marker_text(value) in TOC_MARKERS:
            return True
    first_non_empty_line = ""
    for line in raw_text.splitlines():
        text = as_string(line)
        if text:
            first_non_empty_line = text
            break
    return normalize_marker_text(first_non_empty_line) in TOC_MARKERS


def toc_page_reference_label(line: str) -> str | None:
    text = as_string(line)
    if not text:
        return None
    if PAGE_REFERENCE_ONLY_RE.fullmatch(text):
        return re.sub(r"\s*[\.\u06d4…·•]+\s*$", "", text).strip() or None
    return None


def toc_inline_row(line: str) -> tuple[str, str] | None:
    text = as_string(line)
    if not text:
        return None
    match = TOC_INLINE_ROW_RE.fullmatch(text)
    if not match:
        return None
    title = as_string(match.group("title"))
    page_reference = as_string(match.group("page"))
    if not title or not page_reference:
        return None
    return title, page_reference


def is_toc_heading_line(line: str) -> bool:
    text = as_string(line)
    return bool(text and TOC_CHAPTER_LINE_RE.match(text))


def markdown_escape_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ").strip()


def build_markdown_table(rows: list[tuple[str, str]]) -> str:
    lines = ["| entry_title | page_reference |", "| --- | --- |"]
    for title, page_reference in rows:
        lines.append(f"| {markdown_escape_cell(title)} | {markdown_escape_cell(page_reference)} |")
    return "\n".join(lines)


def synthesize_toc_table(raw_text: str) -> dict[str, Any] | None:
    lines = [as_string(line) for line in raw_text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return None

    filtered_lines: list[str] = []
    for line in lines:
        normalized = normalize_marker_text(line)
        if normalized in TOC_MARKERS or normalized in {"صفحه", "page"}:
            continue
        filtered_lines.append(line)

    inline_rows: list[tuple[str, str]] = []
    for line in filtered_lines:
        row = toc_inline_row(line)
        if row is not None:
            inline_rows.append(row)
    if len(inline_rows) >= 2:
        return {
            "title": "table_of_contents",
            "markdown": build_markdown_table(inline_rows),
            "notes": "Recovered from inline TOC rows in raw_text after Gemini omitted tables[].",
            "confidence": "high",
        }

    page_references = [page_ref for line in filtered_lines if (page_ref := toc_page_reference_label(line)) is not None]
    heading_lines = [line for line in filtered_lines if is_toc_heading_line(line)]
    if page_references and len(page_references) == len(heading_lines):
        paired_rows = list(zip(heading_lines, page_references))
        return {
            "title": "table_of_contents",
            "markdown": build_markdown_table(paired_rows),
            "notes": "Recovered chapter-level TOC rows from isolated page references; subsection rows remained ambiguous.",
            "confidence": "medium",
        }
    return None


def recover_toc_tables(
    *,
    topic_title: str | None,
    headers: list[str],
    raw_text: str,
    tables: list[dict[str, Any]],
    flags: list[str],
    integrity_notes: str | None,
) -> tuple[list[dict[str, Any]], list[str], str | None]:
    if not raw_text or not is_toc_page(topic_title=topic_title, headers=headers, raw_text=raw_text):
        return tables, flags, integrity_notes
    if tables:
        return tables, flags, integrity_notes

    synthesized = synthesize_toc_table(raw_text)
    if synthesized is not None:
        updated_flags = flags
        updated_notes = integrity_notes
        if synthesized["confidence"] != "high":
            updated_flags = append_quality_flag(updated_flags, "table_uncertain")
            updated_flags = append_quality_flag(updated_flags, "layout_complex")
            updated_notes = merge_integrity_notes(
                updated_notes,
                "TOC rows were only partially recoverable from linearized raw_text; subsection pairings may be incomplete.",
            )
        else:
            updated_notes = merge_integrity_notes(
                updated_notes,
                "TOC table synthesized from raw_text because Gemini omitted tables[].",
            )
        return [synthesized], updated_flags, updated_notes

    updated_flags = append_quality_flag(flags, "table_uncertain")
    updated_flags = append_quality_flag(updated_flags, "layout_complex")
    updated_notes = merge_integrity_notes(
        integrity_notes,
        "TOC page detected, but page references could not be paired reliably from linearized raw_text.",
    )
    return tables, updated_flags, updated_notes


def normalize_boolean_signals(value: Any, keys: list[str]) -> dict[str, bool]:
    payload = value if isinstance(value, dict) else {}
    return {key: as_bool(payload.get(key)) for key in keys}


def failed_page_record(*, profile_name: str, page_number: int, reason: str) -> dict[str, Any]:
    reason_tag = as_string(reason, default="unknown_error")
    base_record: dict[str, Any] = {
        "page_number": page_number,
        "pdf_page_number": page_number,
        "printed_page_label": None,
        "printed_page_number": None,
        "chapter_title": None,
        "topic_title": None,
        "headers": [],
        "raw_text": "",
        "quality_flags": ["unreadable", "partial_text"],
        "extraction_confidence": "low",
        "integrity_notes": f"Extraction failed: {reason_tag}",
    }
    if profile_name == GENERAL_EXTRACTION_PROFILE:
        return {
            **base_record,
            "equations": [],
            "tables": [],
            "figures": [],
            "qa_signals": {
                "contains_exercise": False,
                "contains_worked_example": False,
                "contains_definition": False,
                "contains_questions": False,
            },
        }
    if profile_name == MATH_EXTRACTION_PROFILE:
        return {
            **base_record,
            "equations": [],
            "tables": [],
            "problem_signals": {
                "contains_example": False,
                "contains_exercise": False,
                "contains_formula_rule": False,
                "contains_proof": False,
            },
        }
    return {
        **base_record,
        "equations": [],
        "tables": [],
        "scientific_notation_blocks": [],
        "diagram_text": [],
        "problem_signals": {
            "contains_experiment": False,
            "contains_definition": False,
            "contains_example": False,
            "contains_questions": False,
        },
    }


def normalize_general_page_record(*, expected_page: int, payload: dict[str, Any]) -> dict[str, Any]:
    raw_text = as_string(payload.get("raw_text"))
    printed_page_label, printed_page_number = derive_page_anchor_fields(expected_page=expected_page, payload=payload)
    integrity_notes = as_string(payload.get("integrity_notes")) or None

    qa_signals = payload.get("qa_signals", {})
    if not isinstance(qa_signals, dict):
        qa_signals = {}

    flags = normalize_quality_flags(payload.get("quality_flags"))
    if not raw_text and "partial_text" not in flags:
        flags.append("partial_text")

    confidence = normalize_confidence(payload.get("extraction_confidence"))
    if not raw_text:
        confidence = "low"
        flags = [flag for flag in flags if flag != "none"]
        chapter_title = None
        topic_title = None
        headers: list[str] = []
        equations: list[dict[str, Any]] = []
        tables: list[dict[str, Any]] = []
        figures: list[dict[str, Any]] = []
        qa_payload = {
            "contains_exercise": False,
            "contains_worked_example": False,
            "contains_definition": False,
            "contains_questions": False,
        }
    else:
        chapter_title = as_string(payload.get("chapter_title")) or None
        topic_title = as_string(payload.get("topic_title")) or None
        headers = as_string_list(payload.get("headers"))
        equations = normalize_general_equations(payload.get("equations"))
        tables = normalize_tables(payload.get("tables"))
        figures = normalize_figures(payload.get("figures"))
        qa_payload = {
            "contains_exercise": as_bool(qa_signals.get("contains_exercise")),
            "contains_worked_example": as_bool(qa_signals.get("contains_worked_example")),
            "contains_definition": as_bool(qa_signals.get("contains_definition")),
            "contains_questions": as_bool(qa_signals.get("contains_questions")),
        }
        tables, flags, integrity_notes = recover_toc_tables(
            topic_title=topic_title,
            headers=headers,
            raw_text=raw_text,
            tables=tables,
            flags=flags,
            integrity_notes=integrity_notes,
        )

    return {
        "page_number": expected_page,
        "pdf_page_number": expected_page,
        "printed_page_label": printed_page_label,
        "printed_page_number": printed_page_number,
        "chapter_title": chapter_title,
        "topic_title": topic_title,
        "headers": headers,
        "raw_text": raw_text,
        "equations": equations,
        "tables": tables,
        "figures": figures,
        "qa_signals": qa_payload,
        "quality_flags": flags,
        "extraction_confidence": confidence,
        "integrity_notes": integrity_notes,
    }


def normalize_math_page_record(*, expected_page: int, payload: dict[str, Any]) -> dict[str, Any]:
    raw_text = as_string(payload.get("raw_text"))
    printed_page_label, printed_page_number = derive_page_anchor_fields(expected_page=expected_page, payload=payload)
    flags = normalize_quality_flags(payload.get("quality_flags"))
    integrity_notes = as_string(payload.get("integrity_notes")) or None
    if not raw_text and "partial_text" not in flags:
        flags.append("partial_text")
    confidence = normalize_confidence(payload.get("extraction_confidence"))
    if not raw_text:
        confidence = "low"
        flags = [flag for flag in flags if flag != "none"]
        chapter_title = None
        topic_title = None
        headers: list[str] = []
        equations: list[dict[str, Any]] = []
        tables: list[dict[str, Any]] = []
        problem_signals = {
            "contains_example": False,
            "contains_exercise": False,
            "contains_formula_rule": False,
            "contains_proof": False,
        }
    else:
        chapter_title = as_string(payload.get("chapter_title")) or None
        topic_title = as_string(payload.get("topic_title")) or None
        headers = as_string_list(payload.get("headers"))
        equations = normalize_math_equations(payload.get("equations"))
        tables = normalize_tables(payload.get("tables"))
        problem_signals = normalize_boolean_signals(
            payload.get("problem_signals"),
            ["contains_example", "contains_exercise", "contains_formula_rule", "contains_proof"],
        )
        tables, flags, integrity_notes = recover_toc_tables(
            topic_title=topic_title,
            headers=headers,
            raw_text=raw_text,
            tables=tables,
            flags=flags,
            integrity_notes=integrity_notes,
        )
    return {
        "page_number": expected_page,
        "pdf_page_number": expected_page,
        "printed_page_label": printed_page_label,
        "printed_page_number": printed_page_number,
        "chapter_title": chapter_title,
        "topic_title": topic_title,
        "headers": headers,
        "raw_text": raw_text,
        "equations": equations,
        "tables": tables,
        "problem_signals": problem_signals,
        "quality_flags": flags,
        "extraction_confidence": confidence,
        "integrity_notes": integrity_notes,
    }


def normalize_physical_science_page_record(*, expected_page: int, payload: dict[str, Any]) -> dict[str, Any]:
    raw_text = as_string(payload.get("raw_text"))
    printed_page_label, printed_page_number = derive_page_anchor_fields(expected_page=expected_page, payload=payload)
    flags = normalize_quality_flags(payload.get("quality_flags"))
    integrity_notes = as_string(payload.get("integrity_notes")) or None
    if not raw_text and "partial_text" not in flags:
        flags.append("partial_text")
    confidence = normalize_confidence(payload.get("extraction_confidence"))
    if not raw_text:
        confidence = "low"
        flags = [flag for flag in flags if flag != "none"]
        chapter_title = None
        topic_title = None
        headers: list[str] = []
        equations: list[dict[str, Any]] = []
        tables: list[dict[str, Any]] = []
        scientific_notation_blocks: list[dict[str, Any]] = []
        diagram_text: list[dict[str, Any]] = []
        problem_signals = {
            "contains_experiment": False,
            "contains_definition": False,
            "contains_example": False,
            "contains_questions": False,
        }
    else:
        chapter_title = as_string(payload.get("chapter_title")) or None
        topic_title = as_string(payload.get("topic_title")) or None
        headers = as_string_list(payload.get("headers"))
        equations = normalize_math_equations(payload.get("equations"))
        tables = normalize_tables(payload.get("tables"))
        scientific_notation_blocks = normalize_scientific_notation_blocks(payload.get("scientific_notation_blocks"))
        diagram_text = normalize_diagram_text(payload.get("diagram_text"))
        problem_signals = normalize_boolean_signals(
            payload.get("problem_signals"),
            ["contains_experiment", "contains_definition", "contains_example", "contains_questions"],
        )
        tables, flags, integrity_notes = recover_toc_tables(
            topic_title=topic_title,
            headers=headers,
            raw_text=raw_text,
            tables=tables,
            flags=flags,
            integrity_notes=integrity_notes,
        )
    return {
        "page_number": expected_page,
        "pdf_page_number": expected_page,
        "printed_page_label": printed_page_label,
        "printed_page_number": printed_page_number,
        "chapter_title": chapter_title,
        "topic_title": topic_title,
        "headers": headers,
        "raw_text": raw_text,
        "equations": equations,
        "tables": tables,
        "scientific_notation_blocks": scientific_notation_blocks,
        "diagram_text": diagram_text,
        "problem_signals": problem_signals,
        "quality_flags": flags,
        "extraction_confidence": confidence,
        "integrity_notes": integrity_notes,
    }


def normalize_page_record(*, profile_name: str, expected_page: int, payload: dict[str, Any]) -> dict[str, Any]:
    if profile_name == MATH_EXTRACTION_PROFILE:
        return normalize_math_page_record(expected_page=expected_page, payload=payload)
    if profile_name == PHYSICAL_SCIENCE_EXTRACTION_PROFILE:
        return normalize_physical_science_page_record(expected_page=expected_page, payload=payload)
    return normalize_general_page_record(expected_page=expected_page, payload=payload)


def validate_batch_payload(
    *,
    profile_name: str,
    payload: dict[str, Any],
    start_page: int,
    end_page: int,
    page_validator: Any | None,
) -> tuple[list[dict[str, Any]], list[int], list[int]]:
    pages = payload.get("pages")
    if not isinstance(pages, list):
        generated = [
            failed_page_record(profile_name=profile_name, page_number=page, reason="missing_pages_array")
            for page in range(start_page, end_page + 1)
        ]
        all_pages = list(range(start_page, end_page + 1))
        return generated, all_pages, all_pages

    by_page: dict[int, dict[str, Any]] = {}
    ordered_pages: list[dict[str, Any]] = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        ordered_pages.append(page)
        page_number = response_page_number(page)
        if page_number is None:
            continue
        by_page[page_number] = page

    output: list[dict[str, Any]] = []
    failed_pages: list[int] = []
    missing_pages: list[int] = []
    for expected_page in range(start_page, end_page + 1):
        raw_page = by_page.get(expected_page)
        recovered_by_single_page_fallback = False
        if raw_page is None and start_page == end_page and len(ordered_pages) == 1:
            # Gemini sometimes returns the visible printed page number from the book
            # instead of the requested PDF page index. For single-page batches, the
            # lone page object is still the correct payload to normalize.
            raw_page = ordered_pages[0]
            recovered_by_single_page_fallback = True
        if raw_page is None:
            output.append(
                failed_page_record(profile_name=profile_name, page_number=expected_page, reason="page_missing_from_response")
            )
            failed_pages.append(expected_page)
            missing_pages.append(expected_page)
            continue
        normalized = normalize_page_record(profile_name=profile_name, expected_page=expected_page, payload=raw_page)
        if recovered_by_single_page_fallback:
            returned_page_number = response_page_number(raw_page)
            if returned_page_number is not None and returned_page_number != expected_page:
                note = f"Model returned page_number {returned_page_number}; normalized to requested PDF page {expected_page}."
                existing_note = as_string(normalized.get("integrity_notes"))
                normalized["integrity_notes"] = f"{note} {existing_note}".strip()
        try:
            validate_with_schema(
                validator=page_validator,
                payload=normalized,
                label=f"page {expected_page}",
            )
        except Exception as exc:
            normalized = failed_page_record(profile_name=profile_name, page_number=expected_page, reason=str(exc))
            missing_pages.append(expected_page)
        output.append(normalized)
        if normalized["extraction_confidence"] == "low" and "none" not in normalized["quality_flags"]:
            failed_pages.append(expected_page)
    return output, failed_pages, missing_pages


def is_quota_error(message: str | None) -> bool:
    if not message:
        return False
    lowered = message.lower()
    return (
        "resource_exhausted" in lowered
        or "quota" in lowered
        or "429" in lowered
        or "rate limit" in lowered
    )


def is_retryable_omission_row(row: dict[str, Any]) -> bool:
    raw_text = as_string(row.get("raw_text"))
    if raw_text:
        return False
    flags = {as_string(item).lower() for item in (row.get("quality_flags") or [])}
    note = as_string(row.get("integrity_notes")).lower()
    if "unreadable" in flags:
        return False
    if "not provided in the ocr output" in note:
        return True
    if "ocr output" in note and "empty" in note:
        return True
    # Empty low-confidence page with only partial_text is usually model omission,
    # not actual unreadable page content.
    return bool(flags) and flags.issubset({"partial_text"})


def replace_rows_by_page(
    *,
    rows: list[dict[str, Any]],
    replacements: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen_pages: set[int] = set()
    for row in rows:
        page_number = row.get("page_number")
        if isinstance(page_number, int) and page_number in replacements:
            output.append(replacements[page_number])
            seen_pages.add(page_number)
            continue
        output.append(row)
    for page_number in sorted(replacements):
        if page_number not in seen_pages:
            output.append(replacements[page_number])
    return sorted(output, key=lambda item: int(item.get("page_number", 0)))


def failed_page_numbers_from_rows(rows: list[dict[str, Any]]) -> list[int]:
    failed: list[int] = []
    for row in rows:
        page_number = row.get("page_number")
        if not isinstance(page_number, int):
            continue
        confidence = normalize_confidence(row.get("extraction_confidence"))
        flags = {as_string(flag).lower() for flag in (row.get("quality_flags") or [])}
        if confidence == "low" and "none" not in flags:
            failed.append(page_number)
    return sorted(set(failed))


def attach_gemini_artifacts_to_rows(
    *,
    rows: list[dict[str, Any]],
    saved_artifacts: SavedGeminiResponse | None,
    book_dir: Path,
) -> None:
    if saved_artifacts is None:
        return
    response_rel = os.path.relpath(saved_artifacts.response_path, book_dir)
    metadata_rel = os.path.relpath(saved_artifacts.metadata_path, book_dir)
    prompt_rel = os.path.relpath(saved_artifacts.prompt_path, book_dir)
    for row in rows:
        row["gemini_raw_response_path"] = response_rel
        row["gemini_raw_response_meta_path"] = metadata_rel
        row["gemini_prompt_path"] = prompt_rel


def extract_range_rows(
    *,
    profile_name: str,
    pdf_path: Path,
    reader: Any | None,
    tmp_root: Path,
    debug_root: Path,
    adapter: GeminiClientAdapter,
    prompt_template: str,
    meta: BookMetadata,
    start_page: int,
    end_page: int,
    max_retries: int,
    sleep_seconds: float,
    min_batch_pages: int,
    page_validator: Any | None,
    retry_low_confidence_pages: bool,
) -> tuple[list[dict[str, Any]], list[int]]:
    range_size = max(0, end_page - start_page + 1)
    batch_file = tmp_root / f"{meta.source_id}_p{start_page}_{end_page}.pdf"
    split_pdf_batch(
        pdf_path=pdf_path,
        reader=reader,
        start_page=start_page,
        end_page=end_page,
        output_path=batch_file,
    )
    prompt = build_prompt(prompt_template, meta=meta, start_page=start_page, end_page=end_page)

    batch_payload: dict[str, Any] | None = None
    error_text: str | None = None
    saved_artifacts: SavedGeminiResponse | None = None
    for attempt in range(max_retries + 1):
        raw_response_text: str | None = None
        try:
            raw_response_text = adapter.extract_batch_text(batch_pdf_path=batch_file, prompt=prompt)
            batch_payload = parse_json_response(raw_response_text)
            saved_artifacts = save_gemini_response_artifacts(
                debug_root=debug_root,
                start_page=start_page,
                end_page=end_page,
                attempt_index=attempt,
                prompt=prompt,
                raw_response_text=raw_response_text,
                parse_error=None,
            )
            error_text = None
            break
        except Exception as exc:
            error_text = str(exc)
            if raw_response_text is not None:
                saved_artifacts = save_gemini_response_artifacts(
                    debug_root=debug_root,
                    start_page=start_page,
                    end_page=end_page,
                    attempt_index=attempt,
                    prompt=prompt,
                    raw_response_text=raw_response_text,
                    parse_error=error_text,
                )
            if attempt < max_retries:
                backoff = sleep_seconds * float(2 ** attempt)
                time.sleep(max(0.0, backoff))

    if batch_payload is None:
        # Quota/rate-limit errors should not recursively fan out into more API calls.
        if range_size > max(1, min_batch_pages) and not is_quota_error(error_text):
            mid = start_page + (range_size // 2) - 1
            left_rows, left_failed = extract_range_rows(
                profile_name=profile_name,
                pdf_path=pdf_path,
                reader=reader,
                tmp_root=tmp_root,
                debug_root=debug_root,
                adapter=adapter,
                prompt_template=prompt_template,
                meta=meta,
                start_page=start_page,
                end_page=mid,
                max_retries=max_retries,
                sleep_seconds=sleep_seconds,
                min_batch_pages=min_batch_pages,
                page_validator=page_validator,
                retry_low_confidence_pages=retry_low_confidence_pages,
            )
            right_rows, right_failed = extract_range_rows(
                profile_name=profile_name,
                pdf_path=pdf_path,
                reader=reader,
                tmp_root=tmp_root,
                debug_root=debug_root,
                adapter=adapter,
                prompt_template=prompt_template,
                meta=meta,
                start_page=mid + 1,
                end_page=end_page,
                max_retries=max_retries,
                sleep_seconds=sleep_seconds,
                min_batch_pages=min_batch_pages,
                page_validator=page_validator,
                retry_low_confidence_pages=retry_low_confidence_pages,
            )
            return left_rows + right_rows, left_failed + right_failed
        reason = "batch_error"
        if error_text:
            reason = f"batch_error:{error_text[:160]}"
        rows = [
            failed_page_record(profile_name=profile_name, page_number=page, reason=reason)
            for page in range(start_page, end_page + 1)
        ]
        attach_gemini_artifacts_to_rows(rows=rows, saved_artifacts=saved_artifacts, book_dir=debug_root.parent)
        return rows, list(range(start_page, end_page + 1))

    rows, failed, missing = validate_batch_payload(
        profile_name=profile_name,
        payload=batch_payload,
        start_page=start_page,
        end_page=end_page,
        page_validator=page_validator,
    )
    attach_gemini_artifacts_to_rows(rows=rows, saved_artifacts=saved_artifacts, book_dir=debug_root.parent)
    retryable_omissions = [
        int(item.get("page_number"))
        for item in rows
        if isinstance(item.get("page_number"), int) and is_retryable_omission_row(item)
    ]
    if retry_low_confidence_pages and range_size > 1:
        retry_targets = sorted(set(failed) | set(missing) | set(retryable_omissions))
        if retry_targets:
            replacement_rows: dict[int, dict[str, Any]] = {}
            for page_number in retry_targets:
                retried_rows, _ = extract_range_rows(
                    profile_name=profile_name,
                    pdf_path=pdf_path,
                    reader=reader,
                    tmp_root=tmp_root,
                    debug_root=debug_root,
                    adapter=adapter,
                    prompt_template=prompt_template,
                    meta=meta,
                    start_page=page_number,
                    end_page=page_number,
                    max_retries=max_retries,
                    sleep_seconds=sleep_seconds,
                    min_batch_pages=1,
                    page_validator=page_validator,
                    retry_low_confidence_pages=False,
                )
                if retried_rows:
                    replacement_rows[page_number] = retried_rows[0]
            merged_rows = replace_rows_by_page(rows=rows, replacements=replacement_rows)
            return merged_rows, failed_page_numbers_from_rows(merged_rows)
    if (missing or retryable_omissions) and range_size > max(1, min_batch_pages):
        mid = start_page + (range_size // 2) - 1
        left_rows, left_failed = extract_range_rows(
            profile_name=profile_name,
            pdf_path=pdf_path,
            reader=reader,
            tmp_root=tmp_root,
            debug_root=debug_root,
            adapter=adapter,
            prompt_template=prompt_template,
            meta=meta,
            start_page=start_page,
            end_page=mid,
            max_retries=max_retries,
            sleep_seconds=sleep_seconds,
            min_batch_pages=min_batch_pages,
            page_validator=page_validator,
            retry_low_confidence_pages=retry_low_confidence_pages,
        )
        right_rows, right_failed = extract_range_rows(
            profile_name=profile_name,
            pdf_path=pdf_path,
            reader=reader,
            tmp_root=tmp_root,
            debug_root=debug_root,
            adapter=adapter,
            prompt_template=prompt_template,
            meta=meta,
            start_page=mid + 1,
            end_page=end_page,
            max_retries=max_retries,
            sleep_seconds=sleep_seconds,
            min_batch_pages=min_batch_pages,
            page_validator=page_validator,
            retry_low_confidence_pages=retry_low_confidence_pages,
        )
        return left_rows + right_rows, left_failed + right_failed
    return rows, failed


def count_pdf_pages(pdf_path: Path, reader: Any | None) -> int:
    if reader is not None:
        return len(reader.pages)
    if fitz is None:
        raise RuntimeError("Either pypdf or PyMuPDF is required to read PDF pages.")
    doc = fitz.open(str(pdf_path))
    try:
        return int(doc.page_count)
    finally:
        doc.close()


def split_pdf_batch(
    *,
    pdf_path: Path,
    reader: Any | None,
    start_page: int,
    end_page: int,
    output_path: Path,
) -> None:
    if reader is not None and PdfWriter is not None:
        writer = PdfWriter()
        for page_index in range(start_page - 1, end_page):
            writer.add_page(reader.pages[page_index])
        with output_path.open("wb") as f:
            writer.write(f)
        return
    if fitz is None:
        raise RuntimeError("Either pypdf or PyMuPDF is required to split PDFs into batches.")
    doc = fitz.open(str(pdf_path))
    batch = fitz.open()
    try:
        batch.insert_pdf(doc, from_page=start_page - 1, to_page=end_page - 1)
        batch.save(str(output_path))
    finally:
        batch.close()
        doc.close()


def iter_batches(total_pages: int, batch_size: int) -> list[tuple[int, int]]:
    batches: list[tuple[int, int]] = []
    start = 1
    while start <= total_pages:
        end = min(total_pages, start + batch_size - 1)
        batches.append((start, end))
        start = end + 1
    return batches


def format_seconds(value: float) -> str:
    total = max(0, int(round(value)))
    hours = total // 3600
    minutes = (total % 3600) // 60
    seconds = total % 60
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def progress_bar(current: int, total: int, *, width: int = 24) -> str:
    if total <= 0:
        return "[" + ("-" * width) + "]"
    ratio = min(1.0, max(0.0, current / float(total)))
    complete = int(math.floor(ratio * width))
    return "[" + ("#" * complete) + ("-" * (width - complete)) + "]"


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in records:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def summarize_manifest(
    *,
    pdf_path: Path,
    meta: BookMetadata,
    extraction_profile: str,
    model: str,
    total_pages: int,
    page_records: list[dict[str, Any]],
    failed_pages: list[int],
    manifest_validator: Any | None = None,
) -> dict[str, Any]:
    low_conf = sum(1 for item in page_records if item.get("extraction_confidence") == "low")
    pages_with_figures = sum(1 for item in page_records if item.get("figures"))
    pages_with_equations = sum(1 for item in page_records if item.get("equations"))
    pages_with_tables = sum(1 for item in page_records if item.get("tables"))
    pages_with_exercises = sum(
        1
        for item in page_records
        if (
            isinstance(item.get("qa_signals"), dict) and bool(item["qa_signals"].get("contains_exercise"))
        )
        or (
            isinstance(item.get("problem_signals"), dict) and bool(item["problem_signals"].get("contains_exercise"))
        )
    )
    pages_with_questions = sum(
        1
        for item in page_records
        if (
            isinstance(item.get("qa_signals"), dict) and bool(item["qa_signals"].get("contains_questions"))
        )
        or (
            isinstance(item.get("problem_signals"), dict) and bool(item["problem_signals"].get("contains_questions"))
        )
    )
    pages_formula_uncertain = sum(
        1
        for item in page_records
        if "formula_uncertain" in {as_string(flag).lower() for flag in (item.get("quality_flags") or [])}
    )

    manifest = {
        "source_id": meta.source_id,
        "title": meta.title,
        "grade_band": meta.grade_band,
        "language": meta.language,
        "extraction_profile": extraction_profile,
        "model": model,
        "input_pdf": str(pdf_path),
        "total_pages_in_pdf": total_pages,
        "pages_extracted": len(page_records) - len(set(failed_pages)),
        "pages_failed": len(set(failed_pages)),
        "failed_page_numbers": sorted(set(failed_pages)),
        "quality_summary": {
            "low_confidence_pages": low_conf,
            "pages_with_figures": pages_with_figures,
            "pages_with_equations": pages_with_equations,
            "pages_with_tables": pages_with_tables,
            "pages_with_exercises": pages_with_exercises,
            "pages_with_questions": pages_with_questions,
            "pages_formula_uncertain": pages_formula_uncertain,
        },
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "notes": None,
    }
    validate_with_schema(
        validator=manifest_validator,
        payload=manifest,
        label=f"manifest {meta.source_id}",
    )
    return manifest


def process_book(
    *,
    pdf_path: Path,
    output_root: Path,
    adapter: GeminiClientAdapter | None,
    profile_assets: dict[str, ExtractionProfileAssets],
    model: str,
    batch_pages: int,
    min_batch_pages: int,
    max_retries: int,
    sleep_seconds: float,
    dry_run: bool,
    force: bool,
    manifest_validator: Any | None,
    retry_low_confidence_pages: bool,
    book_position: int | None = None,
    total_books: int | None = None,
) -> None:
    meta = infer_metadata(pdf_path)
    extraction_profile = extraction_profile_for_subject(meta.subject)
    active_profile = profile_assets[extraction_profile]
    book_dir = output_root / "books" / meta.source_id
    manifest_path = book_dir / "manifest.json"
    pages_path = book_dir / "pages.jsonl"
    debug_root = book_dir / "gemini_raw"

    if manifest_path.exists() and not force:
        print(f"skip {meta.source_id}: manifest exists")
        return
    if PdfReader is None and fitz is None:
        raise RuntimeError("Install pypdf or PyMuPDF to process PDF files.")

    reader = PdfReader(str(pdf_path)) if PdfReader is not None else None
    total_pages = count_pdf_pages(pdf_path, reader)
    batches = iter_batches(total_pages, batch_pages)
    book_prefix = ""
    if book_position is not None and total_books is not None and total_books > 0:
        book_prefix = f"[book {book_position}/{total_books}] "
    print(f"{book_prefix}extract {meta.source_id}: pages={total_pages}, batches={len(batches)}")

    if dry_run:
        manifest = {
            "source_id": meta.source_id,
            "title": meta.title,
            "grade_band": meta.grade_band,
            "language": meta.language,
            "extraction_profile": extraction_profile,
            "model": model,
            "input_pdf": str(pdf_path),
            "total_pages_in_pdf": total_pages,
            "pages_extracted": 0,
            "pages_failed": total_pages,
            "failed_page_numbers": list(range(1, total_pages + 1)),
            "quality_summary": {
                "low_confidence_pages": total_pages,
                "pages_with_figures": 0,
                "pages_with_equations": 0,
                "pages_with_tables": 0,
            },
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "notes": "dry_run=true: no Gemini extraction executed.",
        }
        book_dir.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    if adapter is None:
        raise RuntimeError("Gemini adapter is not available.")

    book_dir.mkdir(parents=True, exist_ok=True)
    pages_path.write_text("", encoding="utf-8")

    page_records: list[dict[str, Any]] = []
    failed_pages: list[int] = []
    book_start = time.monotonic()

    with tempfile.TemporaryDirectory(prefix=f"gemini_extract_{meta.source_id}_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        total_batches = len(batches)
        pages_done = 0
        for batch_index, (start_page, end_page) in enumerate(batches, start=1):
            elapsed = time.monotonic() - book_start
            avg_batch = elapsed / float(batch_index) if batch_index > 0 else 0.0
            remaining = max(0, total_batches - batch_index)
            eta = avg_batch * float(remaining)
            line = (
                f"{book_prefix}{meta.source_id} "
                f"{progress_bar(pages_done, total_pages)} "
                f"{pages_done}/{total_pages} "
                f"({(pages_done / max(1, total_pages)) * 100.0:5.1f}%) "
                f"ETA {format_seconds(eta)}"
            )
            print(line, end="\r", flush=True)
            rows, failed = extract_range_rows(
                profile_name=extraction_profile,
                pdf_path=pdf_path,
                reader=reader,
                tmp_root=tmp_root,
                debug_root=debug_root,
                adapter=adapter,
                prompt_template=active_profile.prompt_template,
                meta=meta,
                start_page=start_page,
                end_page=end_page,
                max_retries=max_retries,
                sleep_seconds=sleep_seconds,
                min_batch_pages=min_batch_pages,
                page_validator=active_profile.page_validator,
                retry_low_confidence_pages=retry_low_confidence_pages,
            )
            rows_sorted = sorted(rows, key=lambda item: int(item.get("page_number", 0)))
            enriched_batch_records: list[dict[str, Any]] = []
            for page in rows_sorted:
                enriched = {
                    **page,
                    "source_id": meta.source_id,
                    "title": meta.title,
                    "grade_band": meta.grade_band,
                    "language": meta.language,
                    "subject_category": meta.subject_category,
                    "subject": meta.subject,
                    "extraction_profile": extraction_profile,
                    "source_type": meta.source_type,
                    "copyright": meta.copyright,
                    "license": meta.license,
                    "retrieval_weight": meta.retrieval_weight,
                }
                enriched_batch_records.append(enriched)

            with pages_path.open("a", encoding="utf-8") as f:
                for row in enriched_batch_records:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")

            page_records.extend(enriched_batch_records)
            failed_pages.extend(failed)

            manifest_snapshot = summarize_manifest(
                pdf_path=pdf_path,
                meta=meta,
                extraction_profile=extraction_profile,
                model=model,
                total_pages=total_pages,
                page_records=page_records,
                failed_pages=failed_pages,
                manifest_validator=manifest_validator,
            )
            manifest_snapshot["processing_state"] = {
                "status": "in_progress",
                "pages_done": pages_done + max(0, end_page - start_page + 1),
                "total_pages": total_pages,
                "batches_done": batch_index,
                "total_batches": total_batches,
                "progress_percent": round(
                    ((pages_done + max(0, end_page - start_page + 1)) / max(1, total_pages)) * 100.0,
                    2,
                ),
            }
            manifest_snapshot["notes"] = "Partial manifest snapshot while extraction is still running."
            manifest_path.write_text(json.dumps(manifest_snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

            pages_done += max(0, end_page - start_page + 1)
            if sleep_seconds > 0:
                time.sleep(sleep_seconds)
        elapsed = time.monotonic() - book_start
        done_line = (
            f"{book_prefix}{meta.source_id} "
            f"{progress_bar(total_pages, total_pages)} "
            f"{total_pages}/{total_pages} (100.0%) "
            f"elapsed {format_seconds(elapsed)}"
        )
        print(done_line)

    manifest = summarize_manifest(
        pdf_path=pdf_path,
        meta=meta,
        extraction_profile=extraction_profile,
        model=model,
        total_pages=total_pages,
        page_records=page_records,
        failed_pages=failed_pages,
        manifest_validator=manifest_validator,
    )
    manifest["processing_state"] = {
        "status": "completed",
        "pages_done": total_pages,
        "total_pages": total_pages,
        "batches_done": len(batches),
        "total_batches": len(batches),
        "progress_percent": 100.0,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def list_pdf_files(input_dir: Path) -> list[Path]:
    files = sorted(path for path in input_dir.rglob("*.pdf") if path.is_file())
    return files


def main() -> None:
    args = parse_args()
    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    if not input_dir.exists():
        raise SystemExit(f"Input directory not found: {input_dir}")

    pdf_files = list_pdf_files(input_dir)
    if args.limit is not None and args.limit > 0:
        pdf_files = pdf_files[: args.limit]
    if not pdf_files:
        raise SystemExit(f"No PDF files found in {input_dir}")

    profile_assets = build_extraction_profiles(general_page_schema_path=Path(args.page_schema))
    manifest_validator = build_validator(Path(args.manifest_schema))
    api_key = os.getenv(args.api_key_env, "").strip()
    adapter: GeminiClientAdapter | None = None
    if not args.dry_run:
        if not api_key:
            raise SystemExit(f"Missing API key in env var: {args.api_key_env}")
        adapter = GeminiClientAdapter(
            model=args.model,
            api_key=api_key,
            max_output_tokens=max(256, int(args.max_output_tokens)),
        )

    total_books = len(pdf_files)
    for index, pdf_path in enumerate(pdf_files, start=1):
        process_book(
            pdf_path=pdf_path,
            output_root=output_dir,
            adapter=adapter,
            profile_assets=profile_assets,
            model=args.model,
            batch_pages=args.batch_pages,
            min_batch_pages=max(1, int(args.min_batch_pages)),
            max_retries=max(0, int(args.max_retries)),
            sleep_seconds=max(0.0, float(args.sleep_seconds)),
            dry_run=bool(args.dry_run),
            force=bool(args.force),
            manifest_validator=manifest_validator,
            retry_low_confidence_pages=bool(args.retry_low_confidence_pages),
            book_position=index,
            total_books=total_books,
        )
    print(f"done books={total_books} output={output_dir}")


if __name__ == "__main__":
    main()
