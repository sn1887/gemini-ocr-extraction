#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from extract_textbooks import PdfReader, count_pdf_pages

try:
    import fitz  # type: ignore
except Exception:
    fitz = None


@dataclass(frozen=True)
class PdfEntry:
    source_path: Path
    relative_path: Path
    page_count: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Split source PDFs into balanced shard directories by page count.")
    parser.add_argument("--input-dir", required=True, help="Directory containing source PDF files.")
    parser.add_argument("--output-dir", required=True, help="Directory where shard folders will be created.")
    parser.add_argument("--num-shards", type=int, default=8, help="Number of balanced shard folders to create.")
    parser.add_argument(
        "--mode",
        choices=["symlink", "copy"],
        default="symlink",
        help="Use symlinks by default to avoid duplicating large PDFs.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Show the plan without creating shard folders.")
    return parser.parse_args()


def list_pdf_entries(input_dir: Path) -> list[PdfEntry]:
    pdf_files = sorted(path for path in input_dir.rglob("*.pdf") if path.is_file())
    if not pdf_files:
        raise SystemExit(f"No PDF files found in {input_dir}")
    if PdfReader is None and fitz is None:
        raise RuntimeError("Either pypdf or PyMuPDF is required to count PDF pages.")

    entries: list[PdfEntry] = []
    for pdf_path in pdf_files:
        reader = PdfReader(str(pdf_path)) if PdfReader is not None else None
        page_count = count_pdf_pages(pdf_path, reader)
        entries.append(
            PdfEntry(
                source_path=pdf_path,
                relative_path=pdf_path.relative_to(input_dir),
                page_count=page_count,
            )
        )
    return entries


def assign_entries_to_shards(entries: list[PdfEntry], num_shards: int) -> list[list[PdfEntry]]:
    shards: list[list[PdfEntry]] = [[] for _ in range(num_shards)]
    totals = [0 for _ in range(num_shards)]
    for entry in sorted(entries, key=lambda item: (item.page_count, str(item.relative_path)), reverse=True):
        shard_index = min(range(num_shards), key=lambda idx: (totals[idx], len(shards[idx]), idx))
        shards[shard_index].append(entry)
        totals[shard_index] += entry.page_count
    return shards


def shard_total_pages(entries: list[PdfEntry]) -> int:
    return sum(entry.page_count for entry in entries)


def ensure_link(source_path: Path, destination_path: Path) -> None:
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    if destination_path.exists() or destination_path.is_symlink():
        if destination_path.is_symlink() and destination_path.resolve() == source_path.resolve():
            return
        raise FileExistsError(f"Destination already exists and does not match source: {destination_path}")
    destination_path.symlink_to(source_path.resolve())


def ensure_copy(source_path: Path, destination_path: Path) -> None:
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    if destination_path.exists():
        if destination_path.is_file() and destination_path.resolve() == source_path.resolve():
            return
        raise FileExistsError(f"Destination already exists: {destination_path}")
    shutil.copy2(source_path, destination_path)


def write_plan(output_dir: Path, *, input_dir: Path, shards: list[list[PdfEntry]], mode: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    plan = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "mode": mode,
        "num_shards": len(shards),
        "total_pdfs": sum(len(entries) for entries in shards),
        "total_pages": sum(shard_total_pages(entries) for entries in shards),
        "shards": [
            {
                "shard_id": f"batch_{index:02d}",
                "total_pdfs": len(entries),
                "total_pages": shard_total_pages(entries),
                "pdfs": [
                    {
                        "source_path": str(entry.source_path),
                        "relative_path": str(entry.relative_path),
                        "page_count": entry.page_count,
                    }
                    for entry in sorted(entries, key=lambda item: str(item.relative_path))
                ],
            }
            for index, entries in enumerate(shards, start=1)
        ],
    }
    (output_dir / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")


def materialize_shards(output_dir: Path, *, shards: list[list[PdfEntry]], mode: str) -> None:
    creator = ensure_link if mode == "symlink" else ensure_copy
    for index, entries in enumerate(shards, start=1):
        shard_dir = output_dir / f"batch_{index:02d}"
        shard_dir.mkdir(parents=True, exist_ok=True)
        for entry in entries:
            creator(entry.source_path, shard_dir / entry.relative_path)


def print_summary(shards: list[list[PdfEntry]]) -> None:
    total_pages = sum(shard_total_pages(entries) for entries in shards)
    print(f"planned shards={len(shards)} total_pages={total_pages}")
    for index, entries in enumerate(shards, start=1):
        print(
            f"batch_{index:02d}: pdfs={len(entries)} pages={shard_total_pages(entries)}"
        )


def main() -> None:
    args = parse_args()
    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    num_shards = max(1, int(args.num_shards))
    if not input_dir.exists():
        raise SystemExit(f"Input directory not found: {input_dir}")

    entries = list_pdf_entries(input_dir)
    shards = assign_entries_to_shards(entries, num_shards)
    print_summary(shards)

    if args.dry_run:
        return

    write_plan(output_dir, input_dir=input_dir, shards=shards, mode=args.mode)
    materialize_shards(output_dir, shards=shards, mode=args.mode)
    print(f"wrote shards to {output_dir}")
    print(f"plan saved at {output_dir / 'plan.json'}")


if __name__ == "__main__":
    main()
