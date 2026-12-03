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
    return re.sub(r"\\s+", " ", text).strip()


def normalize_doi(value: str) -> str:
    value = (value or "").strip()
    value = re.sub(r"^https?://(dx\.)?doi\.org/", "", value, flags=re.I)
    value = re.sub(r"^doi:\s*", "", value, flags=re.I)
    return value.strip().rstrip(" .")


def entry_doi(e) -> str:
    for key in ("prism_doi", "doi"):
        if e.get(key):
            return normalize_doi(str(e.get(key)))
    for link in e.get("links", []) or []:
        href = link.get("href", "")
        if "doi.org/" in href:
            return normalize_doi(href)
    m = re.search(r"10\.\d{4,9}/[-._;()/:A-Z0-9]+", e.get("link", ""), re.I)
    return normalize_doi(m.group(0)) if m else ""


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


def get_abstract(e) -> str:
    return clean(e.get("summary") or e.get("description") or "")


def parse_jats(soup: BeautifulSoup):
    """Return last explicitly corresponding author and its linked affiliations, if marked."""
    root = soup
    contribs = root.find_all(lambda t: t.name and t.name.split(":")[-1] == "contrib"
                             and (t.get("contrib-type") or "").lower() == "author")
    corresponding = []
    for c in contribs:
        is_corr = str(c.get("corresp", "")).lower() in {"yes", "true", "1"}
        is_corr = is_corr or c.find(lambda t: t.name and t.name.split(":")[-1] == "xref"
                                    and "corresp" in str(t.get("ref-type", "")).lower()) is not None
        if not is_corr:
            continue
        name = clean(c.find(lambda t: t.name and t.name.split(":")[-1] == "name") or c)
        if not name:
            name = clean(" ".join(x.get_text(" ", strip=True) for x in c.find_all(["given-names", "surname"])))
        ids = []
        for x in c.find_all(lambda t: t.name and t.name.split(":")[-1] == "xref"
                            and "aff" in str(t.get("ref-type", "")).lower()):
            rid = x.get("rid", "")
            ids.extend(rid.split())
        affs = []
        for aid in ids:
            node = root.find(id=aid)
            if node:
                affs.append(clean(node))
        if not affs:
            affs = [clean(x) for x in c.find_all(lambda t: t.name and t.name.split(":")[-1] == "aff")]
        corresponding.append((name, list(dict.fromkeys(a for a in affs if a))))
    if corresponding:
        return corresponding[-1], "jats_explicit_corresp"
    return None, ""



def fetch_europe_pmc_jats(doi: str):
    """Fetch openly available JATS full text from Europe PMC, if deposited."""
    if not doi:
        return None
    try:
        api = SESSION.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": f'EXT_ID:"{doi}"', "format": "json", "pageSize": 5},
            timeout=TIMEOUT,
        )
        api.raise_for_status()
        results = api.json().get("resultList", {}).get("result", [])
        for record in results:
            pmcid = record.get("pmcid")
            if not pmcid or str(record.get("isOpenAccess", "")).upper() != "Y":
                continue
            xml = SESSION.get(
                f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML",
                timeout=TIMEOUT,
            )
            if xml.ok and "<article" in xml.text[:5000]:
                soup = BeautifulSoup(xml.content, "xml")
                result, method = parse_jats(soup)
                abstract_node = soup.find(lambda t: t.name and t.name.split(":")[-1] == "abstract")
                abstract = clean(abstract_node) if abstract_node else ""
                if result:
                    return {"corresponding_author": result, "affiliations": result[1],
                            "method": "europe_pmc_" + method, "abstract": abstract, "published": ""}
    except Exception as exc:
        print(f"[WARN] Europe PMC enrichment failed for {doi}: {type(exc).__name__}", file=sys.stderr)
    return None

def parse_html_article(url: str, doi: str = ""):
    jats_result = fetch_europe_pmc_jats(doi)
    if jats_result:
        return jats_result
    response = SESSION.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    jats, method = parse_jats(soup)
    if jats:
        return {"corresponding_author": jats[0], "affiliations": jats[1],
                "method": method, "abstract": "", "published": ""}

    # Publisher pages may expose article metadata, but citation_author alone does
    # not identify corresponding authors. Never infer correspondence from order.
    meta = {}
    for tag in soup.find_all("meta"):
        name = (tag.get("name") or tag.get("property") or "").lower()
        content = tag.get("content", "").strip()
        if name and content:
            meta.setdefault(name, []).append(content)

    abstract = ""
    for key in ("description", "og:description", "citation_abstract"):
        if meta.get(key):
            abstract = clean(meta[key][0])
            break

    published = ""
    for key in ("citation_publication_date", "citation_date", "article:published_time"):
        if meta.get(key):
            published = meta[key][0]
            break

    # Parse explicit correspondence labels from visible publisher HTML.
    text = clean(soup.get_text(" ", strip=True))
    corr_names = []
    for m in re.finditer(r"(?:correspondence|corresponding author)\s*[:：]\s*([^.;]{2,160})", text, re.I):
        candidate = clean(m.group(1))
        if candidate:
            corr_names.append(candidate)
    if corr_names:
        # Without reliable author-to-affiliation linkage, retain author only.
        return {"corresponding_author": (corr_names[-1], []), "affiliations": [],
                "method": "publisher_html_correspondence_label_only",
                "abstract": abstract, "published": published}
    return {"corresponding_author": None, "affiliations": [],
            "method": "no_explicit_correspondence_marker",
            "abstract": abstract, "published": published}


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
        url = e.get("link", "")
        abstract = get_abstract(e)
        comment = []
        author, affiliation = "", ""
        method = "not_attempted"
        try:
            enriched = parse_html_article(url, doi)
            if not abstract:
                abstract = enriched.get("abstract", "")
            if enriched.get("published"):
                try:
                    # Prefer RSS publication timestamp for consistent daily-window
                    # filtering; page publication string is retained only as evidence.
                    pass
                except Exception:
                    pass
            ca = enriched.get("corresponding_author")
            if ca:
                author = ca[0]
                affs = ca[1] or enriched.get("affiliations", [])
                if affs:
                    _, affiliation, trans_err = translate_text("", affs)
                    if trans_err:
                        comment.append(trans_err)
                else:
                    comment.append("通讯单位未能从原文明确关联，需人工核验")
                method = enriched.get("method", "")
            else:
                comment.append("原文未找到可确认的通讯作者标记，需人工核验")
                method = enriched.get("method", "")
        except Exception as exc:
            comment.append(f"原文获取或解析失败:{type(exc).__name__}")
        body, _, trans_err = translate_text(abstract, [])
        if trans_err:
            comment.append(trans_err)
        if not abstract:
            comment.append("RSS及原文均未取得摘要")
        if not author:
            comment.append("通讯作者字段留空，未以最后作者代替")
        if method:
            comment.append(f"提取依据:{method}")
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
