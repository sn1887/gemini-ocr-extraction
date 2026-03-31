# Gemini Extraction Tasks

## Phase 1: Baseline pipeline

- [x] Create isolated extraction directory.
- [x] Define page-level extraction schema.
- [x] Define textbook manifest schema.
- [x] Implement batch PDF extraction CLI using Gemini Flash.
- [x] Implement retries and error logging for failed batches.
- [x] Persist per-page JSONL and textbook manifests.
- [x] Implement conversion into repository corpus JSONL.

## Phase 2: Quality hardening

- [x] Add schema validation against JSON schema files during extraction.
- [x] Add optional second-pass per-page retry for low-confidence pages.
- [ ] Add language-aware cleanup pass for `ps/fa/ar/en` punctuation spacing.
- [ ] Add figure deduplication (same diagram repeated across pages).
- [ ] Add equation normalization (`latex` + plaintext fallback).
- [ ] Add table normalization with markdown and row-level confidence.

## Phase 3: Production operations

- [ ] Add resumable checkpoint file per textbook.
- [ ] Add rate-limit adaptive backoff and jitter.
- [ ] Add cost usage logger (`input_tokens`, `output_tokens`, estimated USD).
- [ ] Add daily budget guard and stop conditions.
- [ ] Add run summary dashboard JSON across all books.

## Phase 4: Evaluation

- [ ] Build gold-set pages across subjects (math, physics, languages).
- [ ] Measure extraction completeness against manual labels.
- [ ] Measure formula preservation quality.
- [ ] Measure chapter/topic detection precision.
- [ ] Compare retrieval quality before vs after Gemini extraction.
