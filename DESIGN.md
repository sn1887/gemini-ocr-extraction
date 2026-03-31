# Extraction Design: Gemini Flash Textbook Pipeline

## Scope

This design extracts textbook content from scanned or noisy PDFs into
page-grounded structured JSON, then converts it into corpus JSONL for
embedding/indexing.

Primary target:
- Preserve textbook integrity.
- Avoid omission of educationally relevant content.
- Improve extraction of mixed scripts and formula-heavy pages.
- Route STEM subjects through science-specific prompts and schemas.

## Core Principles

1. Preserve PDF `page_number` fidelity as a hard constraint.
2. Never silently drop pages.
3. Keep one canonical text field: `raw_text` (no translated/clean copy).
4. Keep non-text elements (tables, equations, diagram text) explicitly structured when helpful.
5. Keep extraction auditable via per-book manifests and page quality flags.

## Pipeline Stages

1. Discovery
- Recursively enumerate PDFs from input directory.
- Infer source metadata from naming convention (grade/language/subject).

2. Batch preparation
- Split each textbook into page batches (default `12` pages/request).
- If a batch returns missing pages, recursively split the range into smaller
  sub-ranges down to `--min-batch-pages`.

3. Gemini extraction
- Model: `gemini-2.5-flash`.
- Prompt: strict JSON-only response with subject-routed profile contracts.
- Temperature: `0.0`.
- Retry policy: bounded retries with exponential backoff.

4. Normalization and integrity guards
- Parse JSON response robustly (with fallback extraction from wrapped text).
- Validate page coverage for every requested page in batch.
- Generate explicit failure records for missing pages.
- Normalize confidence, quality flags, and optional fields.

5. Persistence
- Write page-level output as `pages.jsonl`.
- Write quality counters and failed pages as `manifest.json`.
- Save raw Gemini responses, prompts, and parse metadata per batch for later repair.

6. Corpus conversion
- Convert page output into repository corpus JSONL shape.
- Optionally append figure/equation descriptions to text for retrieval.

## Output Contracts

Page record includes:
- `page_number`
- `pdf_page_number`
- `printed_page_label`, `printed_page_number`
- `chapter_title`, `topic_title`, `headers`
- `raw_text`
- profile-specific structured fields such as `equations[]`, `tables[]`,
  `scientific_notation_blocks[]`, `diagram_text[]`
- `qa_signals` or `problem_signals`
- `quality_flags`, `extraction_confidence`, `integrity_notes`
- source metadata (`source_id`, `grade_band`, etc.)

Manifest includes:
- pages extracted, pages failed
- failed page numbers
- quality summary counters

## Edge Cases and Handling

1. Missing page in model output
- Action: synthesize a failure record for the missing page.
- Retry behavior: treat model placeholder pages (empty text + OCR-missing notes)
  as retryable omissions and split further.

2. Non-JSON model output
- Action: strip code-fence if present, parse nearest JSON object, else fail batch.

3. Overly large response / truncation
- Action: keep small page batches, request larger output token caps, and
  automatically split failing ranges.

4. Formula uncertainty
- Action: keep `raw`, optional `latex`, and `formula_uncertain` quality flag.

5. Figure-heavy pages
- Action: science profiles capture only visible diagram text, not freeform figure summaries.

6. Mixed script pages (Pashto/Dari/English/Arabic)
- Action: preserve the original script exactly and never translate.

7. Unreadable pages
- Action: still emit record with `unreadable` flag and low confidence.

8. Dependency/runtime gaps
- Action: fail fast with actionable error (`google-genai`, `pypdf`).

## Integrity Controls

1. Page coverage check per batch.
2. Confidence downgrade for empty/partial text.
3. Quality flags capture uncertainty dimensions:
- `unreadable`
- `partial_text`
- `formula_uncertain`
- `table_uncertain`
- `figure_uncertain`
- `layout_complex`

## Cost and Throughput Controls

1. Batch by pages to control output-token growth.
2. Limit retries to avoid runaway cost.
3. Add optional `--limit` for pilot runs.
4. Keep per-book manifests for rerun targeting.

## Recommended Rollout

1. Pilot with 2-3 books across languages and STEM.
2. Evaluate completeness on a manually labeled sample.
3. Compare retrieval quality before/after on representative queries.
4. Scale to all textbooks with budget caps and daily progress checkpoints.
