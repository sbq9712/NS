#!/usr/bin/env python3
"""Retry recent daily CSV rows whose OpenAlex work was not yet indexed."""
from __future__ import annotations

import argparse
import csv
import time
from datetime import date, datetime, timedelta
from pathlib import Path

try:
    from .collect_daily import (
        TZ, fetch_openalex_work, extract_last_corresponding_author,
        normalize_doi, translate_text,
    )
except ImportError:  # Direct execution: python scripts/backfill_openalex_recent.py
    from collect_daily import (
        TZ, fetch_openalex_work, extract_last_corresponding_author,
        normalize_doi, translate_text,
    )

DAILY_DIR = Path("output/daily")


def is_retryable(row: dict) -> bool:
    comment = row.get("Comment", "")
    retry_markers = (
        "openalex_work_not_found",
        "OpenAlex 查询失败",
        "OpenAlex回补暂不可用",
        "未提供可关联的单位",
        "仍未提供关联单位",
        "translation_skipped_no_ZAI_API_KEY",
        "translation_failed",
    )
    return any(marker in comment for marker in retry_markers)

def backfill(days: int = 7) -> int:
    today = datetime.now(TZ).date()
    cutoff = today - timedelta(days=max(days - 1, 0))
    changed_files = 0
    checked = 0
    updated = 0

    for path in sorted(DAILY_DIR.glob("????-??-??.csv")):
        try:
            file_date = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if not cutoff <= file_date <= today:
            continue

        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            fieldnames = reader.fieldnames or []
            rows = list(reader)
        if not fieldnames:
            continue

        changed = False
        for row in rows:
            if not is_retryable(row):
                continue
            doi = normalize_doi(row.get("DOI", ""))
            if not doi:
                continue
            checked += 1
            try:
                work = fetch_openalex_work(doi)
                time.sleep(0.12)
                extracted = extract_last_corresponding_author(work)
            except Exception as exc:
                row["Comment"] = (row.get("Comment", "") + f"；OpenAlex回补暂不可用:{type(exc).__name__}").strip("；")
                changed = True
                continue

            if not work:
                continue

            old_comment = row.get("Comment", "")
            old_comment = old_comment.replace(
                "通讯作者数据来源：OpenAlex/openalex_work_not_found",
                "通讯作者数据来源：OpenAlex/openalex_corresponding_author_found",
            )
            old_comment = old_comment.replace(
                "OpenAlex 查询失败:HTTPError",
                "OpenAlex 回补后已找到论文记录",
            )
            author = extracted.get("author", "")
            affiliations = extracted.get("affiliations", [])
            if not author:
                old_comment = old_comment.replace(
                    "通讯作者数据来源：OpenAlex/openalex_corresponding_author_found",
                    "通讯作者数据来源：OpenAlex/openalex_no_explicit_corresponding_author",
                )
                old_comment += "；OpenAlex已找到论文，但未提供明确通讯作者标记"
                row["Comment"] = old_comment.strip("；")
                changed = True
                continue

            row["通讯作者"] = author
            if affiliations:
                _, translated_affiliations, trans_err = translate_text("", affiliations)
                if translated_affiliations:
                    row["通讯单位"] = translated_affiliations
                if trans_err:
                    old_comment += f"；{trans_err}"
            else:
                old_comment += "；OpenAlex已识别通讯作者，但仍未提供关联单位"

            old_comment = old_comment.replace(
                "通讯作者数据来源：OpenAlex/openalex_work_not_found",
                "通讯作者数据来源：OpenAlex/openalex_corresponding_author_found",
            )
            old_comment += f"；OpenAlex回补日期：{today.isoformat()}"
            row["Comment"] = old_comment.strip("；")
            updated += 1
            changed = True

        if changed:
            with path.open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
            changed_files += 1

    print(f"OpenAlex recent backfill: checked={checked}, updated={updated}, files_changed={changed_files}")
    return updated


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7, help="Retry recent CSVs within this many China-local days")
    args = parser.parse_args()
    backfill(max(args.days, 1))


if __name__ == "__main__":
    main()
