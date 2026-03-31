# Gemini Flash Textbook Extraction (Isolated)

This directory contains an isolated extraction pipeline for Kankor textbooks
using `Gemini 2.5 Flash`.

It is intentionally decoupled from existing ingestion scripts in `scripts/`.

## Goals

- Preserve textbook integrity page-by-page.
- Capture chapter/topic cues when present.
- Preserve equations, tables, and textual structure.
- Route STEM subjects through science-specific extraction profiles.
- Emit structured JSON that can be validated and traced.

## Output Artifacts

For each textbook (`<source_id>`):

- `output/books/<source_id>/pages.jsonl`:
  one JSON record per page extraction.
- `output/books/<source_id>/manifest.json`:
  extraction summary and quality counters.
- `output/books/<source_id>/gemini_raw/`:
  raw Gemini responses, prompts, and parse metadata for every saved API reply.

Corpus build:

- `output/corpus/kankor_corpus_gemini.jsonl`:
  normalized records in existing repository corpus format.

## Directory Layout

- `extract_textbooks.py`: main Gemini extraction runner.
- `to_corpus_jsonl.py`: converter from page-level JSONL to corpus JSONL.
- `DESIGN.md`: extraction architecture and edge-case handling.
- `prompts/page_batch_prompt.md`: extraction prompt template.
- `prompts/math_page_batch_prompt_v2.md`: math-specific extraction prompt.
- `prompts/physical_science_page_batch_prompt_v2.md`: physics/chemistry extraction prompt.
- `schemas/gemini_page.schema.json`: page output contract.
- `schemas/gemini_math_page_v2.schema.json`: math output contract.
- `schemas/gemini_physical_science_page_v2.schema.json`: physics/chemistry output contract.
- `schemas/gemini_book_manifest.schema.json`: textbook manifest contract.
- `TASKS.md`: execution checklist and edge-case coverage.

## Requirements

- Python 3.10+
- `google-genai`
- `pypdf`
- `GEMINI_API_KEY` environment variable set

Install example:

```bash
pip install -r gemini_flash_pdf/requirements.txt
```

## Extraction Run

```bash
python gemini_flash_pdf/extract_textbooks.py \
  --input-dir data/raw_pdfs \
  --output-dir data/gemini_extraction \
  --model gemini-2.5-flash \
  --batch-pages 12 \
  --min-batch-pages 1 \
  --max-output-tokens 65536 \
  --max-retries 2 \
  --retry-low-confidence-pages
```

Runtime output includes a per-book progress bar with percentage and ETA.
If a batch returns missing pages, the extractor automatically retries with smaller
sub-ranges instead of silently accepting dropped pages.
If the model returns empty placeholder pages (for example, "not provided in OCR output"),
those ranges are also retried with smaller sub-ranges.
If `--retry-low-confidence-pages` is enabled, suspicious pages are retried one-by-one
instead of trusting the first batch output.

Pilot run (first 2 books):

```bash
python gemini_flash_pdf/extract_textbooks.py \
  --input-dir data/raw_pdfs \
  --output-dir data/gemini_extraction \
  --model gemini-2.5-flash \
  --limit 2
```

Balanced sharding for large runs (for example, 8 operational batches with similar page counts):

```bash
python gemini_flash_pdf/make_input_shards.py \
  --input-dir data/raw_pdfs \
  --output-dir data/raw_pdfs_sharded_8 \
  --num-shards 8 \
  --mode symlink
```

This creates `batch_01` through `batch_08` plus a `plan.json` summary.
Then run the extractor once per shard:

```bash
python gemini_flash_pdf/extract_textbooks.py \
  --input-dir data/raw_pdfs_sharded_8/batch_01 \
  --output-dir data/gemini_extraction_full \
  --model gemini-2.5-flash \
  --batch-pages 4 \
  --min-batch-pages 1 \
  --max-output-tokens 65536 \
  --max-retries 2 \
  --retry-low-confidence-pages
```

Repeat the same command for `batch_02` through `batch_08`.
Because the shard directories contain disjoint PDFs, all 8 runs can safely share the same `--output-dir`.

## Gemini Batch API Run

For lower-cost offline extraction, use the async Gemini Batch API runner.
This keeps local state on disk so you can safely close your laptop and resume later.

1. Prepare a run with local split-PDF chunks and 8 Gemini batch jobs:

```bash
python gemini_flash_pdf/batch_extract_textbooks.py prepare \
  --input-dir data/raw_pdfs \
  --output-dir data/gemini_batch_output \
  --run-dir data/gemini_batch_runs/run_001 \
  --model gemini-2.5-flash \
  --batch-pages 4 \
  --num-jobs 8
```

2. Submit the 8 jobs:

```bash
python gemini_flash_pdf/batch_extract_textbooks.py submit \
  --run-dir data/gemini_batch_runs/run_001
```

3. Poll until jobs finish. This is resumable and can be run again after a restart:

```bash
python gemini_flash_pdf/batch_extract_textbooks.py poll \
  --run-dir data/gemini_batch_runs/run_001 \
  --watch \
  --interval-seconds 300
```

Terminal states include `JOB_STATE_SUCCEEDED`, `JOB_STATE_FAILED`,
`JOB_STATE_CANCELLED`, and `JOB_STATE_EXPIRED`. The runner also treats
`JOB_STATE_PARTIALLY_SUCCEEDED` as terminal so polling does not hang forever.

4. Download and materialize results into the same `pages.jsonl`, `manifest.json`,
and `gemini_raw/` layout used by the synchronous extractor:

```bash
python gemini_flash_pdf/batch_extract_textbooks.py collect \
  --run-dir data/gemini_batch_runs/run_001
```

5. Optional: delete remote uploaded request files after everything is collected:

```bash
python gemini_flash_pdf/batch_extract_textbooks.py cleanup \
  --run-dir data/gemini_batch_runs/run_001 \
  --include-results
```

Useful status check:

```bash
python gemini_flash_pdf/batch_extract_textbooks.py status \
  --run-dir data/gemini_batch_runs/run_001
```

## Build Corpus JSONL

```bash
python gemini_flash_pdf/to_corpus_jsonl.py \
  --books-dir data/gemini_extraction/books \
  --output data/gemini_extraction/corpus/kankor_corpus_gemini.jsonl \
  --corpus-version kankor-corpus@2026.03-gemini
```

## Integrity Strategy

- Keep strict page numbering.
- Keep PDF page index separate from printed page numbers visible inside the book.
- Use automatic extraction profiles:
  `general_v1` for prose-heavy subjects, `math_v2` for mathematics, and
  `physical_science_v2` for physics/chemistry.
- Never silently drop a page:
  failed pages are tracked in manifest and returned with quality flags.
- Store only `raw_text` (single source of truth, no translation field).
- Prompt policy is Persian/Dari instructions with strict "no translation":
  mixed-script pages (Dari/Pashto/Arabic/English) stay in original script.
- Science profiles keep `raw_text` canonical and use inline LaTeX for 2D notation.
- Preserve source references (`source_id`, `grade_band`, `page`) for citations.
- Validate normalized page and manifest output against local JSON schemas.
- Empty or unreadable pages are normalized to empty structured fields instead of
  keeping speculative figure/table/equation content.
- Persist raw Gemini replies even when parsing fails, so malformed JSON can be
  repaired later instead of being lost.
