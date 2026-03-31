from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from extract_textbooks import (
    GENERAL_EXTRACTION_PROFILE,
    MATH_EXTRACTION_PROFILE,
    PHYSICAL_SCIENCE_EXTRACTION_PROFILE,
    build_extraction_profiles,
    derive_page_anchor_fields,
    extraction_profile_for_subject,
    infer_metadata,
    normalize_page_record,
    validate_with_schema,
)


ROOT = Path(__file__).resolve().parent.parent


class ScienceExtractionV2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profile_assets = build_extraction_profiles(general_page_schema_path=ROOT / "schemas" / "gemini_page.schema.json")

    def test_subject_routing(self) -> None:
        self.assertEqual(extraction_profile_for_subject("mathematics"), MATH_EXTRACTION_PROFILE)
        self.assertEqual(extraction_profile_for_subject("physics"), PHYSICAL_SCIENCE_EXTRACTION_PROFILE)
        self.assertEqual(extraction_profile_for_subject("chemistry"), PHYSICAL_SCIENCE_EXTRACTION_PROFILE)
        self.assertEqual(extraction_profile_for_subject("biology"), GENERAL_EXTRACTION_PROFILE)

        self.assertEqual(infer_metadata(Path("G10-Dr-Math.pdf")).subject, "mathematics")
        self.assertEqual(infer_metadata(Path("G10-Dr-Physic.pdf")).subject, "physics")
        self.assertEqual(infer_metadata(Path("G10-Dr-Chemistry.pdf")).subject, "chemistry")
        self.assertEqual(infer_metadata(Path("G10-Dr-Biology.pdf")).subject, "biology")

    def test_general_profile_still_validates(self) -> None:
        payload = {
            "page_number": 4,
            "pdf_page_number": 4,
            "printed_page_label": "۱",
            "printed_page_number": 1,
            "chapter_title": "عنوان",
            "topic_title": None,
            "headers": ["سرعنوان"],
            "raw_text": "متن صفحه",
            "equations": [],
            "tables": [],
            "figures": [],
            "qa_signals": {
                "contains_exercise": False,
                "contains_worked_example": False,
                "contains_definition": True,
                "contains_questions": False,
            },
            "quality_flags": ["none"],
            "extraction_confidence": "high",
            "integrity_notes": None,
        }
        row = normalize_page_record(profile_name=GENERAL_EXTRACTION_PROFILE, expected_page=4, payload=payload)
        validate_with_schema(
            validator=self.profile_assets[GENERAL_EXTRACTION_PROFILE].page_validator,
            payload=row,
            label="general page",
        )
        self.assertIn("qa_signals", row)
        self.assertNotIn("problem_signals", row)

    def test_math_profile_normalizes_and_validates(self) -> None:
        payload = {
            "page_number": 13,
            "pdf_page_number": 13,
            "printed_page_label": "۶",
            "printed_page_number": 6,
            "chapter_title": "درس",
            "topic_title": None,
            "headers": ["تمرین"],
            "raw_text": "اگر $\\frac{x^2+1}{x}$ باشد.",
            "equations": [
                {
                    "kind": "equation",
                    "verbatim_latex": "\\frac{x^2+1}{x}=y",
                    "normalized_latex": "\\frac{x^2+1}{x}=y",
                    "confidence": "high",
                }
            ],
            "tables": [],
            "problem_signals": {
                "contains_example": True,
                "contains_exercise": True,
                "contains_formula_rule": False,
                "contains_proof": False,
            },
            "quality_flags": ["formula_uncertain"],
            "extraction_confidence": "medium",
            "integrity_notes": "partial notation",
        }
        row = normalize_page_record(profile_name=MATH_EXTRACTION_PROFILE, expected_page=13, payload=payload)
        validate_with_schema(
            validator=self.profile_assets[MATH_EXTRACTION_PROFILE].page_validator,
            payload=row,
            label="math page",
        )
        self.assertEqual(row["equations"][0]["kind"], "equation")
        self.assertIn("problem_signals", row)
        self.assertNotIn("qa_signals", row)

    def test_physical_science_profile_normalizes_and_validates(self) -> None:
        payload = {
            "page_number": 22,
            "pdf_page_number": 22,
            "printed_page_label": "۱۵",
            "printed_page_number": 15,
            "chapter_title": "فصل",
            "topic_title": "واکنش",
            "headers": ["فعالیت"],
            "raw_text": "واکنش $H_2 + O_2 \\rightarrow H_2O$",
            "equations": [],
            "tables": [],
            "scientific_notation_blocks": [
                {
                    "kind": "reaction",
                    "verbatim_text": "H2 + O2 -> H2O",
                    "normalized_latex": "H_2 + O_2 \\rightarrow H_2O",
                    "confidence": "high",
                }
            ],
            "diagram_text": [
                {
                    "role": "axis_label",
                    "text": "زمان",
                    "confidence": "high",
                }
            ],
            "problem_signals": {
                "contains_experiment": True,
                "contains_definition": False,
                "contains_example": True,
                "contains_questions": False,
            },
            "quality_flags": ["none"],
            "extraction_confidence": "high",
            "integrity_notes": None,
        }
        row = normalize_page_record(
            profile_name=PHYSICAL_SCIENCE_EXTRACTION_PROFILE,
            expected_page=22,
            payload=payload,
        )
        validate_with_schema(
            validator=self.profile_assets[PHYSICAL_SCIENCE_EXTRACTION_PROFILE].page_validator,
            payload=row,
            label="physical page",
        )
        self.assertEqual(row["scientific_notation_blocks"][0]["kind"], "reaction")
        self.assertEqual(row["diagram_text"][0]["role"], "axis_label")

    def test_science_prompts_expose_v2_contract(self) -> None:
        math_prompt = (ROOT / "prompts" / "math_page_batch_prompt_v2.md").read_text(encoding="utf-8")
        physical_prompt = (ROOT / "prompts" / "physical_science_page_batch_prompt_v2.md").read_text(encoding="utf-8")
        self.assertIn("verbatim_latex", math_prompt)
        self.assertIn("problem_signals", math_prompt)
        self.assertIn("printed_page_label", math_prompt)
        self.assertIn("فهرست", math_prompt)
        self.assertIn("scientific_notation_blocks", physical_prompt)
        self.assertIn("diagram_text", physical_prompt)
        self.assertIn("\\\\rightarrow", physical_prompt)
        self.assertIn("{}^{235}_{92}U", physical_prompt)
        self.assertIn("فهرست", physical_prompt)

    def test_printed_page_label_does_not_become_wrong_numeric_page(self) -> None:
        printed_page_label, printed_page_number = derive_page_anchor_fields(
            expected_page=7,
            payload={
                "page_number": 1,
                "pdf_page_number": 1,
                "printed_page_label": "ح",
                "printed_page_number": None,
            },
        )
        self.assertEqual(printed_page_label, "ح")
        self.assertIsNone(printed_page_number)

    def test_printed_page_number_can_be_derived_from_label(self) -> None:
        printed_page_label, printed_page_number = derive_page_anchor_fields(
            expected_page=13,
            payload={
                "page_number": 13,
                "pdf_page_number": 13,
                "printed_page_label": "۶",
                "printed_page_number": None,
            },
        )
        self.assertEqual(printed_page_label, "۶")
        self.assertEqual(printed_page_number, 6)

    def test_toc_page_recovers_inline_table_rows(self) -> None:
        payload = {
            "page_number": 5,
            "pdf_page_number": 5,
            "printed_page_label": "۳",
            "printed_page_number": 3,
            "chapter_title": None,
            "topic_title": "فهرست",
            "headers": ["فهرست"],
            "raw_text": "فهرست\nفصل اول .......... ۱۲\nفصل دوم .......... ۲۴",
            "equations": [],
            "tables": [],
            "problem_signals": {
                "contains_example": False,
                "contains_exercise": False,
                "contains_formula_rule": False,
                "contains_proof": False,
            },
            "quality_flags": ["none"],
            "extraction_confidence": "high",
            "integrity_notes": None,
        }
        row = normalize_page_record(profile_name=MATH_EXTRACTION_PROFILE, expected_page=5, payload=payload)
        self.assertEqual(len(row["tables"]), 1)
        self.assertIn("| فصل اول | ۱۲ |", row["tables"][0]["markdown"])
        self.assertEqual(row["tables"][0]["confidence"], "high")
        self.assertNotIn("table_uncertain", row["quality_flags"])

    def test_toc_page_recovers_chapter_level_rows_when_page_refs_are_isolated(self) -> None:
        payload = {
            "page_number": 7,
            "pdf_page_number": 7,
            "printed_page_label": "ح",
            "printed_page_number": None,
            "chapter_title": None,
            "topic_title": "فهرست",
            "headers": ["فهرست"],
            "raw_text": (
                "فهرست\n"
                "فصل ششم: اعداد مختلط\n"
                "جمع و تفریق اعداد مختلط\n"
                "فصل هفتم: هندسه تحلیلی\n"
                "معادله یک خط مستقیم\n"
                "۲۷۷\n"
                "٣٠٥"
            ),
            "equations": [],
            "tables": [],
            "problem_signals": {
                "contains_example": False,
                "contains_exercise": False,
                "contains_formula_rule": False,
                "contains_proof": False,
            },
            "quality_flags": ["none"],
            "extraction_confidence": "high",
            "integrity_notes": None,
        }
        row = normalize_page_record(profile_name=MATH_EXTRACTION_PROFILE, expected_page=7, payload=payload)
        self.assertEqual(len(row["tables"]), 1)
        self.assertIn("| فصل ششم: اعداد مختلط | ۲۷۷ |", row["tables"][0]["markdown"])
        self.assertIn("| فصل هفتم: هندسه تحلیلی | ٣٠٥ |", row["tables"][0]["markdown"])
        self.assertIn("table_uncertain", row["quality_flags"])
        self.assertIn("layout_complex", row["quality_flags"])
        self.assertIn("partially recoverable", row["integrity_notes"])

    def test_corpus_converter_accepts_math_v2_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            book_dir = root / "books" / "G10-Dr-Math"
            book_dir.mkdir(parents=True, exist_ok=True)
            row = {
                "page_number": 7,
                "pdf_page_number": 7,
                "printed_page_label": "۳",
                "printed_page_number": 3,
                "chapter_title": "فصل اول",
                "topic_title": "پولینوم",
                "headers": [],
                "raw_text": "متن با $x^2$",
                "equations": [
                    {
                        "kind": "expression",
                        "verbatim_latex": "x^2",
                        "normalized_latex": "x^2",
                        "confidence": "high",
                    }
                ],
                "tables": [],
                "problem_signals": {
                    "contains_example": False,
                    "contains_exercise": True,
                    "contains_formula_rule": False,
                    "contains_proof": False,
                },
                "quality_flags": ["none"],
                "extraction_confidence": "high",
                "integrity_notes": None,
                "source_id": "G10-Dr-Math",
                "title": "G10-Dr-Math",
                "grade_band": "10",
                "language": "fa",
                "subject_category": "math",
                "subject": "mathematics",
                "extraction_profile": "math_v2",
                "source_type": "explanation",
                "copyright": "Afghanistan Ministry of Education",
                "license": "Public Domain",
                "retrieval_weight": 1.0,
            }
            (book_dir / "pages.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
            output_path = root / "corpus.jsonl"
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "to_corpus_jsonl.py"),
                    "--books-dir",
                    str(root / "books"),
                    "--output",
                    str(output_path),
                    "--corpus-version",
                    "test-v2",
                ],
                check=True,
                cwd=ROOT,
            )
            records = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["metadata"]["extraction_profile"], "math_v2")
            self.assertEqual(records[0]["metadata"]["printed_page_number"], 3)


if __name__ == "__main__":
    unittest.main()
