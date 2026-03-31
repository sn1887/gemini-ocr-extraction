from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from batch_extract_textbooks import (
    assign_requests_to_jobs,
    batch_result_error,
    batch_result_key,
    build_batch_request_line,
    response_object_from_batch_line,
    response_text_from_response_object,
    save_json,
    write_book_outputs,
)

from extract_textbooks import MANIFEST_SCHEMA_PATH


ROOT = Path(__file__).resolve().parent.parent


class BatchExtractTextbooksTests(unittest.TestCase):
    def test_assign_requests_to_jobs_balances_pages(self) -> None:
        requests = [
            {"key": "a", "page_count": 8},
            {"key": "b", "page_count": 7},
            {"key": "c", "page_count": 6},
            {"key": "d", "page_count": 5},
            {"key": "e", "page_count": 4},
            {"key": "f", "page_count": 3},
        ]
        jobs = assign_requests_to_jobs(requests, 2)
        self.assertEqual(len(jobs), 2)
        totals = sorted(int(job["total_pages"]) for job in jobs)
        self.assertEqual(sum(totals), 33)
        self.assertLessEqual(totals[1] - totals[0], 1)
        self.assertTrue(all(request.get("job_id") for request in requests))

    def test_build_batch_request_line_references_uploaded_pdf(self) -> None:
        request = {
            "key": "G10-Dr-Math:p0001_0004",
            "remote_pdf_uri": "https://example.test/file.pdf",
        }
        payload = build_batch_request_line(
            request,
            prompt_text="PROMPT",
            model="gemini-2.5-flash",
            max_output_tokens=65536,
        )
        self.assertEqual(payload["key"], request["key"])
        parts = payload["request"]["contents"][0]["parts"]
        self.assertEqual(parts[0]["text"], "PROMPT")
        self.assertEqual(parts[1]["file_data"]["file_uri"], "https://example.test/file.pdf")
        self.assertEqual(payload["request"]["generation_config"]["response_mime_type"], "application/json")

    def test_batch_result_helpers_parse_successful_response(self) -> None:
        payload = {
            "key": "request-1",
            "response": {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "{\"pages\": []}"},
                            ]
                        }
                    }
                ]
            },
        }
        self.assertEqual(batch_result_key(payload), "request-1")
        self.assertIsNone(batch_result_error(payload))
        response_object = response_object_from_batch_line(payload)
        self.assertIsInstance(response_object, dict)
        self.assertEqual(response_text_from_response_object(response_object), "{\"pages\": []}")

    def test_batch_result_helpers_parse_error_response(self) -> None:
        payload = {
            "metadata": {"key": "request-2"},
            "error": {"code": 13, "message": "internal"},
        }
        self.assertEqual(batch_result_key(payload), "request-2")
        self.assertEqual(batch_result_error(payload), "13:internal")
        self.assertIsNone(response_object_from_batch_line(payload))

    def test_write_book_outputs_materializes_pages_and_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            run_dir = root / "run"
            output_dir = root / "output"
            run_dir.mkdir(parents=True, exist_ok=True)
            processed_dir = run_dir / "processed" / "G10-Dr-Math"
            processed_dir.mkdir(parents=True, exist_ok=True)

            row1 = {
                "page_number": 1,
                "pdf_page_number": 1,
                "printed_page_label": "۱",
                "printed_page_number": 1,
                "chapter_title": "فصل اول",
                "topic_title": None,
                "headers": [],
                "raw_text": "متن ۱",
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
            row2 = {
                **row1,
                "page_number": 2,
                "pdf_page_number": 2,
                "printed_page_label": "۲",
                "printed_page_number": 2,
                "raw_text": "متن ۲",
            }
            processed_one = processed_dir / "req1.rows.json"
            processed_two = processed_dir / "req2.rows.json"
            save_json(
                processed_one,
                {
                    "key": "req1",
                    "collect_status": "processed",
                    "failed_pages": [],
                    "rows": [row1],
                },
            )
            save_json(
                processed_two,
                {
                    "key": "req2",
                    "collect_status": "processed",
                    "failed_pages": [],
                    "rows": [row2],
                },
            )

            config = {
                "output_dir": str(output_dir),
                "manifest_schema": str(MANIFEST_SCHEMA_PATH),
                "model": "gemini-2.5-flash",
            }
            requests = [
                {
                    "key": "req1",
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
                    "input_pdf": str(root / "G10-Dr-Math.pdf"),
                    "total_pages_in_pdf": 2,
                    "processed_rows_path": str(processed_one),
                },
                {
                    "key": "req2",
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
                    "input_pdf": str(root / "G10-Dr-Math.pdf"),
                    "total_pages_in_pdf": 2,
                    "processed_rows_path": str(processed_two),
                },
            ]
            jobs = [
                {
                    "job_id": "batch_01",
                    "state": "JOB_STATE_SUCCEEDED",
                    "request_count": 2,
                    "total_pages": 2,
                }
            ]

            write_book_outputs(run_dir, config=config, requests=requests, jobs=jobs)

            pages_path = output_dir / "books" / "G10-Dr-Math" / "pages.jsonl"
            manifest_path = output_dir / "books" / "G10-Dr-Math" / "manifest.json"
            self.assertTrue(pages_path.exists())
            self.assertTrue(manifest_path.exists())
            page_lines = [json.loads(line) for line in pages_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(page_lines), 2)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["processing_state"]["status"], "completed")
            self.assertEqual(manifest["processing_state"]["pages_done"], 2)


if __name__ == "__main__":
    unittest.main()
