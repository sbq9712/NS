#!/usr/bin/env python3
"""Audit OpenAlex corresponding-author metadata against a fixed RSS-derived DOI sample."""
from __future__ import annotations

import csv
import json
import os
import time
from collections import defaultdict
from pathlib import Path

try:
    from .collect_daily import fetch_openalex_work, extract_last_corresponding_author, normalize_doi
except ImportError:  # Direct execution: python scripts/audit_openalex_sample.py
    from collect_daily import fetch_openalex_work, extract_last_corresponding_author, normalize_doi

SAMPLE = Path("data/openalex_audit_sample.json")
OUT = Path("output/audits")
FIELDS = ["journal", "doi", "work_found", "corresponding_author_found",
          "last_corresponding_author", "affiliations_found", "affiliations",
          "status", "author_position"]


def main() -> int:
    payload = json.loads(SAMPLE.read_text(encoding="utf-8"))
    items = payload["items"]
    rows = []
    stats = defaultdict(lambda: {"sample": 0, "work_found": 0,
                                  "corresponding_author_found": 0, "affiliations_found": 0})
    for item in items:
        journal = item["journal"]
        doi = normalize_doi(item["doi"])
        stat = stats[journal]
        stat["sample"] += 1
        try:
            work = fetch_openalex_work(doi)
            extracted = extract_last_corresponding_author(work)
            author = extracted.get("author", "")
            affiliations = extracted.get("affiliations", [])
            if work:
                stat["work_found"] += 1
            if author:
                stat["corresponding_author_found"] += 1
            if affiliations:
                stat["affiliations_found"] += 1
            rows.append({
                "journal": journal,
                "doi": doi,
                "work_found": bool(work),
                "corresponding_author_found": bool(author),
                "last_corresponding_author": author,
                "affiliations_found": bool(affiliations),
                "affiliations": " | ".join(affiliations),
                "status": extracted.get("status", ""),
                "author_position": extracted.get("author_position", ""),
            })
        except Exception as exc:
            rows.append({
                "journal": journal, "doi": doi, "work_found": False,
                "corresponding_author_found": False, "last_corresponding_author": "",
                "affiliations_found": False, "affiliations": "",
                "status": f"request_error:{type(exc).__name__}", "author_position": "",
            })
        time.sleep(0.12)

    OUT.mkdir(parents=True, exist_ok=True)
    csv_path = OUT / "openalex-corresponding-author-audit.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    summary = {
        "sample_size": len(items),
        "by_journal": {},
        "totals": {
            "work_found": sum(v["work_found"] for v in stats.values()),
            "corresponding_author_found": sum(v["corresponding_author_found"] for v in stats.values()),
            "affiliations_found": sum(v["affiliations_found"] for v in stats.values()),
        },
        "note": "Coverage is not the same as correctness. The sample has not been manually adjudicated; compare returned author/affiliation pairs with publisher records before claiming accuracy.",
    }
    for journal, value in stats.items():
        summary["by_journal"][journal] = {
            **value,
            "work_match_rate": round(value["work_found"] / value["sample"], 3) if value["sample"] else 0,
            "corresponding_author_coverage": round(value["corresponding_author_found"] / value["sample"], 3) if value["sample"] else 0,
            "affiliation_coverage": round(value["affiliations_found"] / value["sample"], 3) if value["sample"] else 0,
        }
    json_path = OUT / "openalex-corresponding-author-audit-summary.json"
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
