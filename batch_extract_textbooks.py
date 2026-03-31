#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from google import genai  # type: ignore
from google.genai import types  # type: ignore

from extract_textbooks import (
    MANIFEST_SCHEMA_PATH,
    PAGE_SCHEMA_PATH,
    BookMetadata,
    ExtractionProfileAssets,
    attach_gemini_artifacts_to_rows,
    build_extraction_profiles,
    build_prompt,
    extraction_profile_for_subject,
    count_pdf_pages,
    failed_page_numbers_from_rows,
    failed_page_record,
    infer_metadata,
    iter_batches,
    list_pdf_files,
    parse_json_response,
    save_gemini_response_artifacts,
    split_pdf_batch,
    summarize_manifest,
    validate_batch_payload,
    build_validator,
    PdfReader,
)


RUN_CONFIG_NAME = "config.json"
REQUESTS_NAME = "requests.json"
JOBS_NAME = "jobs.json"
PLAN_NAME = "plan.json"
TERMINAL_JOB_STATES = {
    "JOB_STATE_SUCCEEDED",
    "JOB_STATE_FAILED",
    "JOB_STATE_CANCELLED",
    "JOB_STATE_EXPIRED",
    "JOB_STATE_PARTIALLY_SUCCEEDED",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run textbook extraction through Gemini Batch API.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare = subparsers.add_parser("prepare", help="Create a resumable batch run plan and local PDF chunks.")
    prepare.add_argument("--input-dir", required=True, help="Directory containing source PDFs.")
    prepare.add_argument("--output-dir", required=True, help="Final extraction output directory.")
    prepare.add_argument("--run-dir", required=True, help="Directory where batch-run state will be stored.")
    prepare.add_argument("--model", default="gemini-2.5-flash", help="Gemini model id.")
    prepare.add_argument("--batch-pages", type=int, default=4, help="Pages per GenerateContent request.")
    prepare.add_argument("--num-jobs", type=int, default=8, help="Number of Batch API jobs to create.")
    prepare.add_argument(
        "--max-output-tokens",
        type=int,
        default=65536,
        help="Max output tokens requested from Gemini per request.",
    )
    prepare.add_argument(
        "--page-schema",
        default=str(PAGE_SCHEMA_PATH),
        help="JSON schema used to validate normalized page records during collect.",
    )
    prepare.add_argument(
        "--manifest-schema",
        default=str(MANIFEST_SCHEMA_PATH),
        help="JSON schema used to validate manifests during collect.",
    )
    prepare.add_argument("--force", action="store_true", help="Rebuild an existing run directory.")

    submit = subparsers.add_parser("submit", help="Upload request files and create Gemini batch jobs.")
    submit.add_argument("--run-dir", required=True, help="Existing batch run directory.")
    submit.add_argument("--api-key-env", default="GEMINI_API_KEY", help="Environment variable that stores Gemini API key.")
    submit.add_argument(
        "--jobs",
        default="",
        help="Optional comma-separated job ids, for example batch_01,batch_02.",
    )

    poll = subparsers.add_parser("poll", help="Poll Gemini batch jobs until terminal or once.")
    poll.add_argument("--run-dir", required=True, help="Existing batch run directory.")
    poll.add_argument("--api-key-env", default="GEMINI_API_KEY", help="Environment variable that stores Gemini API key.")
    poll.add_argument("--watch", action="store_true", help="Keep polling until all selected jobs reach terminal states.")
    poll.add_argument("--interval-seconds", type=int, default=300, help="Polling interval in seconds when --watch is enabled.")
    poll.add_argument(
        "--jobs",
        default="",
        help="Optional comma-separated job ids, for example batch_01,batch_02.",
    )

    collect = subparsers.add_parser("collect", help="Download completed batch results and materialize book outputs.")
    collect.add_argument("--run-dir", required=True, help="Existing batch run directory.")
    collect.add_argument("--api-key-env", default="GEMINI_API_KEY", help="Environment variable that stores Gemini API key.")
    collect.add_argument(
        "--jobs",
        default="",
        help="Optional comma-separated job ids, for example batch_01,batch_02.",
    )

    cleanup = subparsers.add_parser("cleanup", help="Delete remote uploaded files for a completed batch run.")
    cleanup.add_argument("--run-dir", required=True, help="Existing batch run directory.")
    cleanup.add_argument("--api-key-env", default="GEMINI_API_KEY", help="Environment variable that stores Gemini API key.")
    cleanup.add_argument("--include-results", action="store_true", help="Also delete remote batch result files.")

    cancel = subparsers.add_parser("cancel", help="Cancel submitted Gemini batch jobs.")
    cancel.add_argument("--run-dir", required=True, help="Existing batch run directory.")
    cancel.add_argument("--api-key-env", default="GEMINI_API_KEY", help="Environment variable that stores Gemini API key.")
    cancel.add_argument(
        "--jobs",
        default="",
        help="Optional comma-separated job ids, for example batch_01,batch_02.",
    )

    status = subparsers.add_parser("status", help="Print a local summary of the batch run state.")
    status.add_argument("--run-dir", required=True, help="Existing batch run directory.")

    return parser.parse_args()


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def as_string(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def run_config_path(run_dir: Path) -> Path:
    return run_dir / RUN_CONFIG_NAME


def requests_path(run_dir: Path) -> Path:
    return run_dir / REQUESTS_NAME


def jobs_path(run_dir: Path) -> Path:
    return run_dir / JOBS_NAME


def plan_path(run_dir: Path) -> Path:
    return run_dir / PLAN_NAME


def chunks_root(run_dir: Path) -> Path:
    return run_dir / "chunks"


def prompts_root(run_dir: Path) -> Path:
    return run_dir / "prompts"


def job_inputs_root(run_dir: Path) -> Path:
    return run_dir / "job_inputs"


def job_results_root(run_dir: Path) -> Path:
    return run_dir / "job_results"


def processed_root(run_dir: Path) -> Path:
    return run_dir / "processed"


def ensure_client(api_key_env: str) -> genai.Client:
    api_key = os.getenv(api_key_env, "").strip()
    if not api_key:
        raise SystemExit(f"Missing API key in env var: {api_key_env}")
    return genai.Client(api_key=api_key)


def parse_selected_job_ids(raw_value: str) -> set[str] | None:
    parts = [item.strip() for item in raw_value.split(",") if item.strip()]
    if not parts:
        return None
    return set(parts)


def selected_jobs(jobs: list[dict[str, Any]], selected_ids: set[str] | None) -> list[dict[str, Any]]:
    if not selected_ids:
        return jobs
    return [job for job in jobs if as_string(job.get("job_id")) in selected_ids]


def request_key(source_id: str, start_page: int, end_page: int) -> str:
    return f"{source_id}:p{start_page:04d}_{end_page:04d}"


def load_run_state(run_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    config = load_json(run_config_path(run_dir))
    requests = load_json(requests_path(run_dir))
    jobs = load_json(jobs_path(run_dir))
    if not isinstance(config, dict):
        raise ValueError(f"Invalid config state in {run_dir}")
    if not isinstance(requests, list):
        raise ValueError(f"Invalid requests state in {run_dir}")
    if not isinstance(jobs, list):
        raise ValueError(f"Invalid jobs state in {run_dir}")
    return config, requests, jobs


def save_run_state(run_dir: Path, *, config: dict[str, Any], requests: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> None:
    save_json(run_config_path(run_dir), config)
    save_json(requests_path(run_dir), requests)
    save_json(jobs_path(run_dir), jobs)


def request_metadata_fields(meta: BookMetadata) -> dict[str, Any]:
    return {
        "source_id": meta.source_id,
        "title": meta.title,
        "grade_band": meta.grade_band,
        "language": meta.language,
        "subject_category": meta.subject_category,
        "subject": meta.subject,
        "source_type": meta.source_type,
        "copyright": meta.copyright,
        "license": meta.license,
        "retrieval_weight": meta.retrieval_weight,
    }


def assign_requests_to_jobs(requests: list[dict[str, Any]], num_jobs: int) -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = [
        {
            "job_id": f"batch_{index:02d}",
            "display_name": f"gemini-textbooks-batch-{index:02d}",
            "request_keys": [],
            "total_pages": 0,
            "request_count": 0,
            "input_jsonl_path": None,
            "remote_input_file_name": None,
            "batch_name": None,
            "state": None,
            "last_polled_at_utc": None,
            "submitted_at_utc": None,
            "dest_file_name": None,
            "local_results_path": None,
            "downloaded_at_utc": None,
            "collected_at_utc": None,
            "cleanup_at_utc": None,
            "error": None,
        }
        for index in range(1, max(1, num_jobs) + 1)
    ]
    totals = [0 for _ in jobs]

    for request in sorted(requests, key=lambda item: (int(item["page_count"]), as_string(item["key"])), reverse=True):
        job_index = min(range(len(jobs)), key=lambda idx: (totals[idx], len(jobs[idx]["request_keys"]), idx))
        job = jobs[job_index]
        job["request_keys"].append(request["key"])
        job["total_pages"] += int(request["page_count"])
        job["request_count"] += 1
        totals[job_index] += int(request["page_count"])
        request["job_id"] = job["job_id"]
    return jobs


def prepare_run(
    *,
    input_dir: Path,
    output_dir: Path,
    run_dir: Path,
    model: str,
    batch_pages: int,
    num_jobs: int,
    max_output_tokens: int,
    page_schema_path: Path,
    manifest_schema_path: Path,
    force: bool,
) -> None:
    if run_config_path(run_dir).exists() and not force:
        raise SystemExit(f"Run directory already exists: {run_dir}. Use --force to rebuild it.")
    if not input_dir.exists():
        raise SystemExit(f"Input directory not found: {input_dir}")
    if PdfReader is None:
        raise RuntimeError("pypdf is required for batch preparation.")

    run_dir.mkdir(parents=True, exist_ok=True)
    profile_assets = build_extraction_profiles(general_page_schema_path=page_schema_path)
    pdf_files = list_pdf_files(input_dir)
    if not pdf_files:
        raise SystemExit(f"No PDF files found in {input_dir}")

    requests: list[dict[str, Any]] = []
    books_summary: list[dict[str, Any]] = []

    for pdf_path in pdf_files:
        meta = infer_metadata(pdf_path)
        extraction_profile = extraction_profile_for_subject(meta.subject)
        active_profile = profile_assets[extraction_profile]
        reader = PdfReader(str(pdf_path))
        total_pages = count_pdf_pages(pdf_path, reader)
        books_summary.append(
            {
                "source_id": meta.source_id,
                "input_pdf": str(pdf_path),
                "total_pages": total_pages,
                "extraction_profile": extraction_profile,
            }
        )
        for start_page, end_page in iter_batches(total_pages, max(1, batch_pages)):
            key = request_key(meta.source_id, start_page, end_page)
            chunk_path = chunks_root(run_dir) / meta.source_id / f"p{start_page:04d}_{end_page:04d}.pdf"
            prompt_path = prompts_root(run_dir) / meta.source_id / f"p{start_page:04d}_{end_page:04d}.prompt.txt"
            chunk_path.parent.mkdir(parents=True, exist_ok=True)
            split_pdf_batch(
                pdf_path=pdf_path,
                reader=reader,
                start_page=start_page,
                end_page=end_page,
                output_path=chunk_path,
            )
            prompt = build_prompt(active_profile.prompt_template, meta=meta, start_page=start_page, end_page=end_page)
            prompt_path.parent.mkdir(parents=True, exist_ok=True)
            prompt_path.write_text(prompt, encoding="utf-8")
            request_entry = {
                "key": key,
                "job_id": None,
                "page_count": end_page - start_page + 1,
                "start_page": start_page,
                "end_page": end_page,
                "total_pages_in_pdf": total_pages,
                "input_pdf": str(pdf_path),
                "chunk_path": str(chunk_path),
                "prompt_path": str(prompt_path),
                "extraction_profile": extraction_profile,
                "remote_pdf_file_name": None,
                "remote_pdf_uri": None,
                "remote_pdf_uploaded_at_utc": None,
                "remote_pdf_deleted_at_utc": None,
                "processed_rows_path": None,
                "processed_at_utc": None,
                "failed_pages": [],
                "collect_status": "pending",
                "batch_result_line_path": None,
                **request_metadata_fields(meta),
            }
            requests.append(request_entry)

    jobs = assign_requests_to_jobs(requests, max(1, num_jobs))
    config = {
        "created_at_utc": now_utc_iso(),
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "run_dir": str(run_dir),
        "model": model,
        "batch_pages": max(1, batch_pages),
        "num_jobs": max(1, num_jobs),
        "max_output_tokens": max(256, int(max_output_tokens)),
        "page_schema": str(page_schema_path),
        "manifest_schema": str(manifest_schema_path),
        "books": books_summary,
        "request_count": len(requests),
        "total_pages": sum(int(item["page_count"]) for item in requests),
    }
    plan = {
        "created_at_utc": config["created_at_utc"],
        "model": model,
        "batch_pages": config["batch_pages"],
        "num_jobs": config["num_jobs"],
        "request_count": config["request_count"],
        "total_pages": config["total_pages"],
        "books": books_summary,
        "jobs": [
            {
                "job_id": job["job_id"],
                "request_count": job["request_count"],
                "total_pages": job["total_pages"],
            }
            for job in jobs
        ],
    }
    save_run_state(run_dir, config=config, requests=requests, jobs=jobs)
    save_json(plan_path(run_dir), plan)
    print(f"prepared run={run_dir} requests={len(requests)} jobs={len(jobs)} pages={config['total_pages']}")


def prompt_text_from_request(request: dict[str, Any]) -> str:
    prompt_path = Path(as_string(request.get("prompt_path")))
    return prompt_path.read_text(encoding="utf-8")


def build_batch_request_line(request: dict[str, Any], *, prompt_text: str, model: str, max_output_tokens: int) -> dict[str, Any]:
    remote_pdf_uri = as_string(request.get("remote_pdf_uri"))
    if not remote_pdf_uri:
        raise ValueError(f"Request {request.get('key')} is missing remote_pdf_uri")
    return {
        "key": request["key"],
        "request": {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt_text},
                        {
                            "file_data": {
                                "mime_type": "application/pdf",
                                "file_uri": remote_pdf_uri,
                            }
                        },
                    ],
                }
            ],
            "generation_config": {
                "temperature": 0.0,
                "max_output_tokens": max_output_tokens,
                "response_mime_type": "application/json",
            },
        },
    }


def upload_request_pdf(client: genai.Client, request: dict[str, Any]) -> tuple[str, str]:
    chunk_path = Path(as_string(request.get("chunk_path")))
    uploaded = client.files.upload(
        file=str(chunk_path),
        config=types.UploadFileConfig(
            display_name=as_string(request.get("key")),
            mime_type="application/pdf",
        ),
    )
    return as_string(uploaded.name), as_string(uploaded.uri)


def submit_jobs(run_dir: Path, *, api_key_env: str, selected_ids: set[str] | None) -> None:
    config, requests, jobs = load_run_state(run_dir)
    requests_by_key = {as_string(item["key"]): item for item in requests}
    client = ensure_client(api_key_env)
    chosen_jobs = selected_jobs(jobs, selected_ids)
    if not chosen_jobs:
        raise SystemExit("No matching jobs selected.")

    for job in chosen_jobs:
        if as_string(job.get("batch_name")):
            print(f"skip {job['job_id']}: batch already created as {job['batch_name']}")
            continue
        request_lines: list[dict[str, Any]] = []
        for key in job.get("request_keys") or []:
            request = requests_by_key[as_string(key)]
            if not as_string(request.get("remote_pdf_uri")) or not as_string(request.get("remote_pdf_file_name")):
                remote_name, remote_uri = upload_request_pdf(client, request)
                request["remote_pdf_file_name"] = remote_name
                request["remote_pdf_uri"] = remote_uri
                request["remote_pdf_uploaded_at_utc"] = now_utc_iso()
                save_run_state(run_dir, config=config, requests=requests, jobs=jobs)
            request_lines.append(
                build_batch_request_line(
                    request,
                    prompt_text=prompt_text_from_request(request),
                    model=as_string(config["model"]),
                    max_output_tokens=int(config["max_output_tokens"]),
                )
            )

        input_jsonl_path = job_inputs_root(run_dir) / f"{job['job_id']}.requests.jsonl"
        input_jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        with input_jsonl_path.open("w", encoding="utf-8") as handle:
            for line in request_lines:
                handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        job["input_jsonl_path"] = str(input_jsonl_path)

        if not as_string(job.get("remote_input_file_name")):
            uploaded_input = client.files.upload(
                file=str(input_jsonl_path),
                config=types.UploadFileConfig(
                    display_name=f"{job['job_id']}-requests",
                    mime_type="jsonl",
                ),
            )
            job["remote_input_file_name"] = as_string(uploaded_input.name)
            save_run_state(run_dir, config=config, requests=requests, jobs=jobs)

        batch_job = client.batches.create(
            model=as_string(config["model"]),
            src=as_string(job["remote_input_file_name"]),
            config={"display_name": job["display_name"]},
        )
        job["batch_name"] = as_string(batch_job.name)
        job["state"] = batch_job.state.name if batch_job.state is not None else None
        job["submitted_at_utc"] = now_utc_iso()
        if batch_job.dest is not None and getattr(batch_job.dest, "file_name", None):
            job["dest_file_name"] = as_string(batch_job.dest.file_name)
        job["error"] = None
        save_run_state(run_dir, config=config, requests=requests, jobs=jobs)
        print(f"submitted {job['job_id']} -> {job['batch_name']}")


def poll_jobs(run_dir: Path, *, api_key_env: str, selected_ids: set[str] | None, watch: bool, interval_seconds: int) -> None:
    config, requests, jobs = load_run_state(run_dir)
    del requests, config
    client = ensure_client(api_key_env)
    chosen_jobs = selected_jobs(jobs, selected_ids)
    if not chosen_jobs:
        raise SystemExit("No matching jobs selected.")

    while True:
        all_terminal = True
        for job in chosen_jobs:
            batch_name = as_string(job.get("batch_name"))
            if not batch_name:
                continue
            batch_job = client.batches.get(name=batch_name)
            state_name = batch_job.state.name if batch_job.state is not None else "JOB_STATE_UNSPECIFIED"
            job["state"] = state_name
            job["last_polled_at_utc"] = now_utc_iso()
            if batch_job.dest is not None and getattr(batch_job.dest, "file_name", None):
                job["dest_file_name"] = as_string(batch_job.dest.file_name)
            if batch_job.error is not None:
                job["error"] = getattr(batch_job.error, "message", None) or as_string(batch_job.error)
            print(f"{job['job_id']}: {state_name}")
            if state_name not in TERMINAL_JOB_STATES:
                all_terminal = False
        save_json(jobs_path(run_dir), jobs)
        if not watch or all_terminal:
            break
        time.sleep(max(1, int(interval_seconds)))


def cancel_jobs(run_dir: Path, *, api_key_env: str, selected_ids: set[str] | None) -> None:
    config, requests, jobs = load_run_state(run_dir)
    del requests, config
    client = ensure_client(api_key_env)
    chosen_jobs = selected_jobs(jobs, selected_ids)
    if not chosen_jobs:
        raise SystemExit("No matching jobs selected.")

    for job in chosen_jobs:
        batch_name = as_string(job.get("batch_name"))
        if not batch_name:
            print(f"skip {job['job_id']}: no remote batch created")
            continue
        state_name = as_string(job.get("state"))
        if state_name in TERMINAL_JOB_STATES:
            print(f"skip {job['job_id']}: already terminal ({state_name})")
            continue
        try:
            batch_job = client.batches.cancel(name=batch_name)
            if batch_job is None:
                job["state"] = "JOB_STATE_CANCELLED"
                job["error"] = None
            else:
                job["state"] = batch_job.state.name if batch_job.state is not None else "JOB_STATE_CANCELLED"
                if batch_job.error is not None:
                    job["error"] = getattr(batch_job.error, "message", None) or as_string(batch_job.error)
                else:
                    job["error"] = None
        except Exception as exc:
            job["cancel_error"] = as_string(exc)
            print(f"failed {job['job_id']}: {exc}")
            continue
        job["cancelled_at_utc"] = now_utc_iso()
        print(f"cancelled {job['job_id']}: {batch_name}")
    save_json(jobs_path(run_dir), jobs)


def batch_result_key(payload: dict[str, Any]) -> str | None:
    for container in (payload, payload.get("metadata"), payload.get("request"), payload.get("response"), payload.get("status")):
        if isinstance(container, dict):
            key = as_string(container.get("key"))
            if key:
                return key
            metadata = container.get("metadata")
            if isinstance(metadata, dict):
                key = as_string(metadata.get("key"))
                if key:
                    return key
    return None


def batch_result_error(payload: dict[str, Any]) -> str | None:
    error_value = payload.get("error")
    if isinstance(error_value, dict):
        message = as_string(error_value.get("message"))
        code = as_string(error_value.get("code"))
        return f"{code}:{message}".strip(":") or None
    if error_value is not None:
        return as_string(error_value) or None

    status_value = payload.get("status")
    if isinstance(status_value, dict):
        message = as_string(status_value.get("message"))
        code = as_string(status_value.get("code"))
        if message or code:
            return f"{code}:{message}".strip(":") or None
    if status_value is not None and not isinstance(status_value, dict):
        text = as_string(status_value)
        if text:
            return text
    response_value = payload.get("response")
    if isinstance(response_value, dict):
        nested_error = response_value.get("error")
        if isinstance(nested_error, dict):
            message = as_string(nested_error.get("message"))
            code = as_string(nested_error.get("code"))
            return f"{code}:{message}".strip(":") or None
    return None


def response_object_from_batch_line(payload: dict[str, Any]) -> dict[str, Any] | None:
    response = payload.get("response")
    if isinstance(response, dict):
        return response
    if isinstance(payload.get("candidates"), list):
        return payload
    inline_response = payload.get("inlineResponse")
    if isinstance(inline_response, dict):
        return inline_response
    return None


def response_text_from_response_object(payload: dict[str, Any]) -> str:
    text_value = payload.get("text")
    if isinstance(text_value, str) and text_value.strip():
        return text_value
    candidates = payload.get("candidates")
    if not isinstance(candidates, list):
        raise ValueError("Batch response did not include candidates.")
    parts: list[str] = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        content = candidate.get("content")
        if not isinstance(content, dict):
            continue
        raw_parts = content.get("parts")
        if not isinstance(raw_parts, list):
            continue
        for part in raw_parts:
            if not isinstance(part, dict):
                continue
            value = part.get("text")
            if isinstance(value, str) and value.strip():
                parts.append(value)
    if not parts:
        raise ValueError("Batch response did not contain extractable text parts.")
    return "\n".join(parts)


def save_processed_request(
    *,
    run_dir: Path,
    request: dict[str, Any],
    rows: list[dict[str, Any]],
    failed_pages: list[int],
    collect_status: str,
    batch_line_payload: dict[str, Any],
) -> None:
    processed_path = processed_root(run_dir) / request["source_id"] / f"{request['key'].replace(':', '__')}.rows.json"
    processed_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "key": request["key"],
        "collect_status": collect_status,
        "failed_pages": failed_pages,
        "rows": rows,
        "saved_at_utc": now_utc_iso(),
        "batch_line": batch_line_payload,
    }
    save_json(processed_path, payload)
    request["processed_rows_path"] = str(processed_path)
    request["processed_at_utc"] = payload["saved_at_utc"]
    request["failed_pages"] = failed_pages
    request["collect_status"] = collect_status


def enrich_rows(rows: list[dict[str, Any]], request: dict[str, Any]) -> list[dict[str, Any]]:
    metadata = {
        "source_id": request["source_id"],
        "title": request["title"],
        "grade_band": request["grade_band"],
        "language": request["language"],
        "subject_category": request["subject_category"],
        "subject": request["subject"],
        "extraction_profile": request["extraction_profile"],
        "source_type": request["source_type"],
        "copyright": request["copyright"],
        "license": request["license"],
        "retrieval_weight": request["retrieval_weight"],
    }
    return [{**row, **metadata} for row in rows]


def processed_rows_for_request(request: dict[str, Any]) -> tuple[list[dict[str, Any]], list[int]]:
    processed_path_value = as_string(request.get("processed_rows_path"))
    if not processed_path_value:
        return [], []
    payload = load_json(Path(processed_path_value))
    if not isinstance(payload, dict):
        return [], []
    rows = payload.get("rows") if isinstance(payload.get("rows"), list) else []
    failed_pages = payload.get("failed_pages") if isinstance(payload.get("failed_pages"), list) else []
    return rows, [int(item) for item in failed_pages if isinstance(item, int)]


def write_book_outputs(run_dir: Path, *, config: dict[str, Any], requests: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> None:
    output_root = Path(as_string(config["output_dir"]))
    manifest_validator = build_validator(Path(as_string(config["manifest_schema"])))
    requests_by_source: dict[str, list[dict[str, Any]]] = {}
    for request in requests:
        requests_by_source.setdefault(as_string(request["source_id"]), []).append(request)

    for source_id, source_requests in requests_by_source.items():
        all_rows: list[dict[str, Any]] = []
        failed_pages: list[int] = []
        for request in source_requests:
            rows, request_failed_pages = processed_rows_for_request(request)
            all_rows.extend(rows)
            failed_pages.extend(request_failed_pages)
        if not all_rows:
            continue
        all_rows_sorted = sorted(all_rows, key=lambda item: int(item.get("page_number", 0)))
        book_dir = output_root / "books" / source_id
        book_dir.mkdir(parents=True, exist_ok=True)
        pages_path = book_dir / "pages.jsonl"
        with pages_path.open("w", encoding="utf-8") as handle:
            for row in all_rows_sorted:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")

        first = source_requests[0]
        meta = BookMetadata(
            source_id=source_id,
            title=as_string(first["title"]),
            grade_band=as_string(first["grade_band"]),
            language=as_string(first["language"]),
            subject_category=as_string(first["subject_category"]),
            subject=as_string(first["subject"]),
            source_type=as_string(first["source_type"]),
            copyright=as_string(first["copyright"]),
            license=as_string(first["license"]),
            retrieval_weight=float(first["retrieval_weight"]),
        )
        manifest = summarize_manifest(
            pdf_path=Path(as_string(first["input_pdf"])),
            meta=meta,
            extraction_profile=as_string(first["extraction_profile"]),
            model=as_string(config["model"]),
            total_pages=int(first["total_pages_in_pdf"]),
            page_records=all_rows_sorted,
            failed_pages=failed_pages,
            manifest_validator=manifest_validator,
        )
        expected_request_count = len(source_requests)
        processed_request_count = sum(1 for request in source_requests if as_string(request.get("processed_rows_path")))
        unique_pages_done = len({int(item.get("page_number")) for item in all_rows_sorted if isinstance(item.get("page_number"), int)})
        manifest["processing_state"] = {
            "status": "completed" if processed_request_count == expected_request_count else "in_progress",
            "pages_done": unique_pages_done,
            "total_pages": int(first["total_pages_in_pdf"]),
            "requests_done": processed_request_count,
            "total_requests": expected_request_count,
            "batch_jobs_terminal": sum(
                1 for job in jobs if as_string(job.get("state")) in TERMINAL_JOB_STATES
            ),
            "total_batch_jobs": len(jobs),
        }
        if processed_request_count != expected_request_count:
            manifest["notes"] = "Partial manifest snapshot while batch collection is still in progress."
        save_json(book_dir / "manifest.json", manifest)


def process_batch_result_line(
    *,
    run_dir: Path,
    config: dict[str, Any],
    request: dict[str, Any],
    profile_assets: dict[str, ExtractionProfileAssets],
    line_payload: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[int], str]:
    prompt_text = prompt_text_from_request(request)
    book_dir = Path(as_string(config["output_dir"])) / "books" / request["source_id"]
    debug_root = book_dir / "gemini_raw"
    response_object = response_object_from_batch_line(line_payload)
    line_error = batch_result_error(line_payload)
    raw_artifact_text = ""
    rows: list[dict[str, Any]]
    failed_pages: list[int]
    collect_status = "failed"

    if response_object is None:
        raw_artifact_text = json.dumps(line_payload, ensure_ascii=False, indent=2)
        saved = save_gemini_response_artifacts(
            debug_root=debug_root,
            start_page=int(request["start_page"]),
            end_page=int(request["end_page"]),
            attempt_index=0,
            prompt=prompt_text,
            raw_response_text=raw_artifact_text,
            parse_error=line_error or "missing_response_object",
        )
        rows = [
            failed_page_record(
                profile_name=as_string(request["extraction_profile"]),
                page_number=page,
                reason=f"batch_result_error:{line_error or 'missing_response_object'}",
            )
            for page in range(int(request["start_page"]), int(request["end_page"]) + 1)
        ]
        attach_gemini_artifacts_to_rows(rows=rows, saved_artifacts=saved, book_dir=book_dir)
        rows = enrich_rows(rows, request)
        failed_pages = failed_page_numbers_from_rows(rows)
        return rows, failed_pages, collect_status

    parse_error: str | None = line_error
    try:
        raw_response_text = response_text_from_response_object(response_object)
        raw_artifact_text = raw_response_text
    except Exception as exc:
        parse_error = parse_error or str(exc)
        raw_response_text = ""
        raw_artifact_text = json.dumps(line_payload, ensure_ascii=False, indent=2)

    saved = save_gemini_response_artifacts(
        debug_root=debug_root,
        start_page=int(request["start_page"]),
        end_page=int(request["end_page"]),
        attempt_index=0,
        prompt=prompt_text,
        raw_response_text=raw_artifact_text,
        parse_error=parse_error,
    )

    if parse_error and not raw_response_text:
        rows = [
            failed_page_record(
                profile_name=as_string(request["extraction_profile"]),
                page_number=page,
                reason=f"batch_result_error:{parse_error}",
            )
            for page in range(int(request["start_page"]), int(request["end_page"]) + 1)
        ]
        attach_gemini_artifacts_to_rows(rows=rows, saved_artifacts=saved, book_dir=book_dir)
        rows = enrich_rows(rows, request)
        failed_pages = failed_page_numbers_from_rows(rows)
        return rows, failed_pages, collect_status

    try:
        batch_payload = parse_json_response(raw_response_text)
        rows, failed_pages, _ = validate_batch_payload(
            profile_name=as_string(request["extraction_profile"]),
            payload=batch_payload,
            start_page=int(request["start_page"]),
            end_page=int(request["end_page"]),
            page_validator=profile_assets[as_string(request["extraction_profile"])].page_validator,
        )
        attach_gemini_artifacts_to_rows(rows=rows, saved_artifacts=saved, book_dir=book_dir)
        rows = enrich_rows(rows, request)
        failed_pages = failed_page_numbers_from_rows(rows)
        collect_status = "processed"
        return rows, failed_pages, collect_status
    except Exception as exc:
        rows = [
            failed_page_record(
                profile_name=as_string(request["extraction_profile"]),
                page_number=page,
                reason=f"batch_parse_error:{exc}",
            )
            for page in range(int(request["start_page"]), int(request["end_page"]) + 1)
        ]
        attach_gemini_artifacts_to_rows(rows=rows, saved_artifacts=saved, book_dir=book_dir)
        rows = enrich_rows(rows, request)
        failed_pages = failed_page_numbers_from_rows(rows)
        return rows, failed_pages, collect_status


def collect_jobs(run_dir: Path, *, api_key_env: str, selected_ids: set[str] | None) -> None:
    config, requests, jobs = load_run_state(run_dir)
    selected = selected_jobs(jobs, selected_ids)
    if not selected:
        raise SystemExit("No matching jobs selected.")

    client: genai.Client | None = None
    if any(as_string(job.get("batch_name")) for job in selected):
        client = ensure_client(api_key_env)

    profile_assets = build_extraction_profiles(general_page_schema_path=Path(as_string(config["page_schema"])))
    requests_by_key = {as_string(item["key"]): item for item in requests}

    for job in selected:
        state_name = as_string(job.get("state"))
        if state_name not in TERMINAL_JOB_STATES and client is not None and as_string(job.get("batch_name")):
            batch_job = client.batches.get(name=as_string(job["batch_name"]))
            state_name = batch_job.state.name if batch_job.state is not None else "JOB_STATE_UNSPECIFIED"
            job["state"] = state_name
            job["last_polled_at_utc"] = now_utc_iso()
            if batch_job.dest is not None and getattr(batch_job.dest, "file_name", None):
                job["dest_file_name"] = as_string(batch_job.dest.file_name)
            if batch_job.error is not None:
                job["error"] = getattr(batch_job.error, "message", None) or as_string(batch_job.error)
            save_run_state(run_dir, config=config, requests=requests, jobs=jobs)
        if state_name not in TERMINAL_JOB_STATES:
            print(f"skip {job['job_id']}: state={state_name or 'unknown'} is not terminal")
            continue
        dest_file_name = as_string(job.get("dest_file_name"))
        if dest_file_name and not as_string(job.get("local_results_path")):
            if client is None:
                client = ensure_client(api_key_env)
            result_bytes = client.files.download(file=dest_file_name)
            local_results_path = job_results_root(run_dir) / f"{job['job_id']}.results.jsonl"
            local_results_path.parent.mkdir(parents=True, exist_ok=True)
            local_results_path.write_bytes(result_bytes)
            job["local_results_path"] = str(local_results_path)
            job["downloaded_at_utc"] = now_utc_iso()
            save_run_state(run_dir, config=config, requests=requests, jobs=jobs)

        local_results_path_value = as_string(job.get("local_results_path"))
        if not local_results_path_value:
            print(f"skip {job['job_id']}: no local results file available")
            continue

        seen_keys: set[str] = set()
        lines = Path(local_results_path_value).read_text(encoding="utf-8").splitlines()
        for raw_line in lines:
            if not raw_line.strip():
                continue
            try:
                line_payload = json.loads(raw_line)
            except Exception as exc:
                print(f"warn {job['job_id']}: could not parse result line: {exc}")
                continue
            if not isinstance(line_payload, dict):
                continue
            key = batch_result_key(line_payload)
            if not key or key not in requests_by_key:
                continue
            seen_keys.add(key)
            request = requests_by_key[key]
            if as_string(request.get("processed_rows_path")):
                continue
            batch_line_path = job_results_root(run_dir) / f"{job['job_id']}__{key.replace(':', '__')}.line.json"
            save_json(batch_line_path, line_payload)
            request["batch_result_line_path"] = str(batch_line_path)

            rows, failed_pages, collect_status = process_batch_result_line(
                run_dir=run_dir,
                config=config,
                request=request,
                profile_assets=profile_assets,
                line_payload=line_payload,
            )
            save_processed_request(
                run_dir=run_dir,
                request=request,
                rows=rows,
                failed_pages=failed_pages,
                collect_status=collect_status,
                batch_line_payload=line_payload,
            )
            save_run_state(run_dir, config=config, requests=requests, jobs=jobs)

        expected_keys = {as_string(item) for item in (job.get("request_keys") or [])}
        missing_keys = expected_keys - seen_keys
        for key in sorted(missing_keys):
            request = requests_by_key[key]
            if as_string(request.get("processed_rows_path")):
                continue
            missing_payload = {
                "key": key,
                "error": {
                    "message": "missing_result_line_in_job_output",
                },
            }
            rows, failed_pages, collect_status = process_batch_result_line(
                run_dir=run_dir,
                config=config,
                request=request,
                profile_assets=profile_assets,
                line_payload=missing_payload,
            )
            save_processed_request(
                run_dir=run_dir,
                request=request,
                rows=rows,
                failed_pages=failed_pages,
                collect_status=collect_status,
                batch_line_payload=missing_payload,
            )
            save_run_state(run_dir, config=config, requests=requests, jobs=jobs)

        job["collected_at_utc"] = now_utc_iso()
        save_run_state(run_dir, config=config, requests=requests, jobs=jobs)

    write_book_outputs(run_dir, config=config, requests=requests, jobs=jobs)
    print(f"collected results into {config['output_dir']}")


def cleanup_remote_files(run_dir: Path, *, api_key_env: str, include_results: bool) -> None:
    config, requests, jobs = load_run_state(run_dir)
    del config
    client = ensure_client(api_key_env)

    for request in requests:
        remote_pdf_file_name = as_string(request.get("remote_pdf_file_name"))
        if remote_pdf_file_name and not as_string(request.get("remote_pdf_deleted_at_utc")):
            try:
                client.files.delete(name=remote_pdf_file_name)
            except Exception:
                pass
            request["remote_pdf_deleted_at_utc"] = now_utc_iso()
            save_json(requests_path(run_dir), requests)

    for job in jobs:
        remote_input_file_name = as_string(job.get("remote_input_file_name"))
        if remote_input_file_name and not as_string(job.get("cleanup_at_utc")):
            try:
                client.files.delete(name=remote_input_file_name)
            except Exception:
                pass
        if include_results:
            dest_file_name = as_string(job.get("dest_file_name"))
            if dest_file_name:
                try:
                    client.files.delete(name=dest_file_name)
                except Exception:
                    pass
        job["cleanup_at_utc"] = now_utc_iso()
        save_json(jobs_path(run_dir), jobs)
    print(f"cleanup complete for {run_dir}")


def print_status(run_dir: Path) -> None:
    config, requests, jobs = load_run_state(run_dir)
    print(f"run_dir={run_dir}")
    print(f"model={config['model']} batch_pages={config['batch_pages']} num_jobs={config['num_jobs']}")
    processed_requests = sum(1 for item in requests if as_string(item.get("processed_rows_path")))
    uploaded_pdfs = sum(1 for item in requests if as_string(item.get("remote_pdf_uri")))
    print(f"requests={len(requests)} uploaded_pdfs={uploaded_pdfs} processed_requests={processed_requests}")
    for job in jobs:
        print(
            f"{job['job_id']}: state={as_string(job.get('state')) or 'not-submitted'} "
            f"requests={job['request_count']} pages={job['total_pages']} "
            f"batch_name={as_string(job.get('batch_name')) or '-'}"
        )


def main() -> None:
    args = parse_args()
    command = args.command
    if command == "prepare":
        prepare_run(
            input_dir=Path(args.input_dir),
            output_dir=Path(args.output_dir),
            run_dir=Path(args.run_dir),
            model=args.model,
            batch_pages=max(1, int(args.batch_pages)),
            num_jobs=max(1, int(args.num_jobs)),
            max_output_tokens=max(256, int(args.max_output_tokens)),
            page_schema_path=Path(args.page_schema),
            manifest_schema_path=Path(args.manifest_schema),
            force=bool(args.force),
        )
        return
    if command == "submit":
        submit_jobs(
            Path(args.run_dir),
            api_key_env=args.api_key_env,
            selected_ids=parse_selected_job_ids(args.jobs),
        )
        return
    if command == "poll":
        poll_jobs(
            Path(args.run_dir),
            api_key_env=args.api_key_env,
            selected_ids=parse_selected_job_ids(args.jobs),
            watch=bool(args.watch),
            interval_seconds=max(1, int(args.interval_seconds)),
        )
        return
    if command == "collect":
        collect_jobs(
            Path(args.run_dir),
            api_key_env=args.api_key_env,
            selected_ids=parse_selected_job_ids(args.jobs),
        )
        return
    if command == "cleanup":
        cleanup_remote_files(
            Path(args.run_dir),
            api_key_env=args.api_key_env,
            include_results=bool(args.include_results),
        )
        return
    if command == "cancel":
        cancel_jobs(
            Path(args.run_dir),
            api_key_env=args.api_key_env,
            selected_ids=parse_selected_job_ids(args.jobs),
        )
        return
    if command == "status":
        print_status(Path(args.run_dir))
        return
    raise SystemExit(f"Unsupported command: {command}")


if __name__ == "__main__":
    main()
