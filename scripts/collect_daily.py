#!/usr/bin/env python3
"""Daily RSS discovery and conservative corresponding-author enrichment for NS."""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from html import unescape
from pathlib import Path
from urllib.parse import urlparse

import feedparser
import requests
from bs4 import BeautifulSoup
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
OUT = Path("output/daily")
FIELDS = ["正文", "通讯单位", "假_通讯单位", "通讯作者", "DOI", "标题", "发表日期",
          "大类", "小类", "具体方向", "备注", "Week", "来源", "重点", "重点概览", "Comment"]

FEEDS = [
    ("Nature", "https://www.nature.com/nature.rss"),
    ("Nature Energy", "https://www.nature.com/nenergy.rss"),
    ("Nature Sustainability", "https://www.nature.com/natsustain.rss"),
    ("Nature Reviews Clean Technology", "https://www.nature.com/nrct.rss"),
    ("Science", "https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=science"),
]
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "NS-journal-metadata-collector/1.0 (contact: repository maintainer)",
                        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/html;q=0.9, */*;q=0.8"})
TIMEOUT = 30


def clean(s: str) -> str:
    if hasattr(s, "get_text"):
        text = s.get_text(" ", strip=True)
    else:
        text = BeautifulSoup(str(s or ""), "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def normalize_doi(value: str) -> str:
    raw = unescape(str(value or "")).strip()
    raw = re.sub(
        r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    match = re.search(r"10\.\d{4,9}/[^\s?#<>\"']+", raw, flags=re.IGNORECASE)
    if not match:
        return ""
    doi = match.group(0).rstrip(".,;:")
    for opening, closing in (("(", ")"), ("[", "]"), ("{", "}")):
        while doi.endswith(closing) and doi.count(opening) < doi.count(closing):
            doi = doi[:-1]
    return doi.casefold()


def entry_doi(e) -> str:
    # Nature/Science RSS may expose DOI in Dublin Core rather than a Prism field.
    for key in ("doi", "dc_identifier", "prism_doi", "dc:identifier", "id"):
        value = e.get(key)
        if isinstance(value, list):
            for item in value:
                doi = normalize_doi(str(item))
                if doi:
                    return doi
        elif isinstance(value, str):
            doi = normalize_doi(value)
            if doi:
                return doi
    return normalize_doi(e.get("link") or "")


def entry_date(e):
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        val = e.get(key)
        if val:
            return datetime(*val[:6], tzinfo=ZoneInfo("UTC")).astimezone(TZ)
    raw = e.get("published") or e.get("updated") or ""
    if raw:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=ZoneInfo("UTC"))
            return dt.astimezone(TZ)
        except Exception:
            pass
    return None


def get_entry_description_html(entry) -> str:
    """Return the richest RSS summary, including content:encoded feeds."""
    for key in ("summary", "description"):
        value = entry.get(key) or ""
        if isinstance(value, str) and value.strip():
            return value
    content = entry.get("content") or []
    if isinstance(content, dict):
        content = [content]
    for item in content:
        value = item.get("value", "") if isinstance(item, dict) else str(item or "")
        if value.strip():
            return value
    return ""


def extract_rss_description_abstract(raw: str, title: str = "") -> str:
    text = clean(raw)
    if not text:
        return ""
    low = text.lower().strip()
    if low in {"null", "none", "no abstract", "n/a"}:
        return ""
    if title and low == title.strip().lower():
        return ""
    if low.startswith("latest articles for ") or low.startswith("recent articles in "):
        return ""
    if len(text) < 80:
        return ""
    return text


def get_abstract(entry, journal: str = "") -> str:
    raw = get_entry_description_html(entry)
    if journal.lower().startswith("nature"):
        # Nature RSS content:encoded often begins with citation/DOI boilerplate.
        raw = re.sub(
            r"^\s*<p\b[^>]*>.*?(?:published\s+online|doi\s*:).*?</p>\s*",
            "",
            raw,
            count=1,
            flags=re.IGNORECASE | re.DOTALL,
        )
    return extract_rss_description_abstract(raw, clean(entry.get("title", "")))


OPENALEX_URL = "https://api.openalex.org/works"
OPENALEX_SELECT = ",".join([
    "id", "doi", "title", "type", "authorships", "is_authors_truncated",
    "corresponding_author_ids", "abstract_inverted_index",
])


def reconstruct_abstract(index: dict | None) -> str:
    """Rebuild OpenAlex's abstract inverted index into a readable paragraph."""
    if not isinstance(index, dict) or not index:
        return ""
    words = {}
    for word, positions in index.items():
        if not isinstance(positions, list):
            continue
        for position in positions:
            if isinstance(position, int) and position >= 0:
                words[position] = word
    if not words:
        return ""
    return " ".join(words[i] for i in range(max(words) + 1) if i in words)


def fetch_openalex_work(doi: str) -> dict | None:
    """Look up a work by DOI. OpenAlex API key is optional."""
    doi = normalize_doi(doi)
    if not doi:
        return None
    params = {
        "filter": f"doi:{doi}",
        "per_page": 5,
        "select": OPENALEX_SELECT,
    }
    api_key = os.getenv("OPENALEX_API_KEY", "").strip()
    if api_key:
        params["api_key"] = api_key
    mailto = os.getenv("OPENALEX_MAILTO", "").strip()
    if mailto:
        params["mailto"] = mailto

    last_error = None
    for attempt in range(4):
        try:
            response = SESSION.get(OPENALEX_URL, params=params, timeout=TIMEOUT)
            if response.status_code == 429 or response.status_code >= 500:
                wait = min(2 ** attempt, 12)
                retry_after = response.headers.get("Retry-After")
                if retry_after:
                    try:
                        wait = max(wait, min(float(retry_after), 20))
                    except ValueError:
                        pass
                if attempt < 3:
                    time.sleep(wait)
                    continue
            response.raise_for_status()
            results = response.json().get("results", [])
            if not results:
                return None
            # The DOI filter can also match a DOI attached to a work location.
            # Prefer an exact canonical DOI match, otherwise use the filtered result.
            exact = [w for w in results if normalize_doi(w.get("doi", "" ) or "").lower() == doi.lower()]
            work = exact[0] if exact else results[0]
            # Work-list responses may truncate very long bylines to 100 authors.
            # Fetch the single-work record when OpenAlex explicitly says it did.
            if work.get("is_authors_truncated") and work.get("id"):
                work_id = str(work["id"]).rstrip("/").split("/")[-1]
                detail_params = {}
                if api_key:
                    detail_params["api_key"] = api_key
                if mailto:
                    detail_params["mailto"] = mailto
                detail = SESSION.get(
                    f"{OPENALEX_URL}/{work_id}", params=detail_params, timeout=TIMEOUT
                )
                detail.raise_for_status()
                work = detail.json()
            return work
        except requests.RequestException as exc:
            last_error = exc
            if attempt < 3:
                time.sleep(min(2 ** attempt, 12))
    raise RuntimeError(f"OpenAlex request failed: {type(last_error).__name__ if last_error else 'unknown'}")


def clean_affiliation(value: str) -> str:
    """Remove contact details and URL noise from affiliation text, not institution names."""
    text = clean(value)
    text = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "", text, flags=re.I)
    text = re.sub(r"https?://\S+", "", text, flags=re.I)
    text = re.sub(r"^the reviewer is at\s+", "", text, flags=re.I)
    text = re.sub(r"\s*\|\s*", "；", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" .,;；:|")


def extract_last_corresponding_author(work: dict | None) -> dict:
    """
    Select the last explicitly marked corresponding author in byline order.
    Never infer correspondence from author_position='last' or from institutions
    attached to the work as a whole.
    """
    if not isinstance(work, dict):
        return {"author": "", "affiliations": [], "status": "openalex_work_not_found"}

    work_type = str(work.get("type") or "").lower()
    work_title = str(work.get("title") or "").strip().lower()
    correction_prefixes = (
        "author correction:", "publisher correction:", "correction:",
        "erratum:", "corrigendum:",
    )
    if work_type == "erratum" or work_title.startswith(correction_prefixes):
        return {
            "author": "",
            "affiliations": [],
            "status": "openalex_non_correspondence_item",
        }

    authorships = work.get("authorships") or []
    corresponding_ids = set(work.get("corresponding_author_ids") or [])
    marked = []
    for authorship in authorships:
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author") or {}
        author_id = author.get("id") if isinstance(author, dict) else None
        is_corresponding = authorship.get("is_corresponding") is True
        # The work-level ID list is also an explicit OpenAlex correspondence marker.
        if is_corresponding or (author_id and author_id in corresponding_ids):
            marked.append(authorship)

    if not marked:
        return {
            "author": "",
            "affiliations": [],
            "status": "openalex_no_explicit_corresponding_author",
        }

    # OpenAlex authorships preserve the published byline order.
    selected = marked[-1]
    author_obj = selected.get("author") or {}
    name = clean(selected.get("raw_author_name") or
                 (author_obj.get("display_name") if isinstance(author_obj, dict) else ""))

    affiliations = [
        clean_affiliation(value) for value in (selected.get("raw_affiliation_strings") or [])
        if clean_affiliation(value)
    ]
    if not affiliations:
        affiliations = [
            clean_affiliation(item.get("raw_affiliation_string", ""))
            for item in (selected.get("affiliations") or [])
            if isinstance(item, dict) and clean_affiliation(item.get("raw_affiliation_string", ""))
        ]
    if not affiliations:
        affiliations = [
            clean_affiliation(item.get("display_name", ""))
            for item in (selected.get("institutions") or [])
            if isinstance(item, dict) and clean_affiliation(item.get("display_name", ""))
        ]

    return {
        "author": name,
        "affiliations": list(dict.fromkeys(affiliations)),
        "status": "openalex_corresponding_author_found" if name else "openalex_corresponding_author_name_missing",
        "author_position": selected.get("author_position", ""),
        "affiliation_source": (
            "raw_affiliation_strings" if selected.get("raw_affiliation_strings")
            else "affiliations" if selected.get("affiliations")
            else "institutions" if selected.get("institutions")
            else "none"
        ),
    }


def translate_text(abstract: str, affiliations: list[str]) -> tuple[str, str, str]:
    key = os.getenv("ZAI_API_KEY", "").strip()
    if not key:
        return "", "", "translation_skipped_no_ZAI_API_KEY"
    url = os.getenv("ZAI_API_URL", "https://open.bigmodel.cn/api/paas/v4/chat/completions")
    model = os.getenv("ZAI_MODEL", "glm-5.2")
    prompt = {
        "abstract": abstract,
        "affiliations": affiliations,
        "instruction": "Translate the abstract into accurate academic Chinese as exactly one natural paragraph. Translate each institution name into Chinese while preserving the original name in parentheses only when needed to disambiguate. Do not add facts. Return JSON with keys abstract_zh and affiliations_zh (array, same order)."
    }
    try:
        resp = SESSION.post(url, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                            json={"model": model, "temperature": 0.1,
                                  "messages": [{"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}],
                                  "response_format": {"type": "json_object"}}, timeout=90)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        data = json.loads(content)
        return clean(data.get("abstract_zh", "")), "；".join(clean(x) for x in data.get("affiliations_zh", []) if clean(x)), ""
    except Exception as exc:
        return "", "", f"translation_failed:{type(exc).__name__}"


def collect(target: date):
    OUT.mkdir(parents=True, exist_ok=True)
    start = datetime.combine(target, datetime.min.time(), tzinfo=TZ)
    end = start + timedelta(days=1)
    records = {}
    for journal, feed_url in FEEDS:
        try:
            feed = feedparser.parse(SESSION.get(feed_url, timeout=TIMEOUT).content)
        except Exception as exc:
            print(f"[WARN] feed failed {journal}: {exc}", file=sys.stderr)
            continue
        for e in feed.entries:
            dt = entry_date(e)
            if not dt or not (start <= dt < end):
                continue
            doi = entry_doi(e)
            if not doi:
                continue
            records.setdefault(doi.lower(), {"journal": journal, "entry": e, "date": dt, "doi": doi})

    rows = []
    for item in records.values():
        e, journal, doi, dt = item["entry"], item["journal"], item["doi"], item["date"]
        title = clean(e.get("title", ""))
        abstract = get_abstract(e, journal)
        comment = []
        author, affiliation = "", ""
        try:
            work = fetch_openalex_work(doi)
            time.sleep(0.12)
            extracted = extract_last_corresponding_author(work)
            author = extracted["author"]
            raw_affiliations = extracted["affiliations"]
            if raw_affiliations:
                _, affiliation, trans_err = translate_text("", raw_affiliations)
                if trans_err:
                    comment.append(trans_err)
            elif author:
                comment.append("OpenAlex 已识别通讯作者，但未提供可关联的单位")
            elif extracted["status"] == "openalex_non_correspondence_item":
                comment.append("更正或勘误类条目，不适用通讯作者字段")
            else:
                comment.append("OpenAlex 未提供明确通讯作者标记；未用最后作者代替")
            comment.append(f"通讯作者数据来源：OpenAlex/{extracted['status']}")
            if extracted.get("author_position"):
                comment.append(f"通讯作者在作者序列中的位置：{extracted['author_position']}")
            if extracted.get("affiliation_source"):
                comment.append(f"单位原始字段：{extracted['affiliation_source']}")
            if work and not abstract:
                abstract = reconstruct_abstract(work.get("abstract_inverted_index"))
                if abstract:
                    comment.append("摘要补充来源：OpenAlex abstract_inverted_index")
        except Exception as exc:
            comment.append(f"OpenAlex 查询失败:{type(exc).__name__}")
        body, _, trans_err = translate_text(abstract, [])
        if trans_err:
            comment.append(trans_err)
        if not abstract:
            comment.append("RSS及OpenAlex均未取得摘要")
        if not author:
            comment.append("通讯作者字段留空，未以最后作者代替")
        iso_year, iso_week, _ = dt.isocalendar()
        rows.append({
            "正文": body, "通讯单位": affiliation, "假_通讯单位": "", "通讯作者": author,
            "DOI": f"https://doi.org/{doi}", "标题": title,
            "发表日期": dt.isoformat(timespec="seconds"), "大类": "", "小类": "",
            "具体方向": "", "备注": "", "Week": f"{iso_year}-W{iso_week:02d}",
            "来源": journal, "重点": "", "重点概览": "", "Comment": "；".join(comment)
        })
    rows.sort(key=lambda r: (r["发表日期"], r["DOI"]))
    path = OUT / f"{target.isoformat()}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows to {path}")
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", help="China-local publication date YYYY-MM-DD; defaults to yesterday")
    args = parser.parse_args()
    target = date.fromisoformat(args.date) if args.date else datetime.now(TZ).date() - timedelta(days=1)
    collect(target)


if __name__ == "__main__":
    main()
