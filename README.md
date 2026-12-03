# NS — Nature & Science Corresponding Author Dataset

Daily collection of articles from Nature, Nature Energy, Nature Sustainability, Nature Reviews Clean Technology, and Science.

RSS/Atom is used for article discovery. Corresponding-author identity and affiliation are enriched from article-level publisher HTML or structured full text; the last-listed author is never assumed to be the corresponding author.

The fixed CSV schema is:

`正文, 通讯单位, 假_通讯单位, 通讯作者, DOI, 标题, 发表日期, 大类, 小类, 具体方向, 备注, Week, 来源, 重点, 重点概览, Comment`

Daily output is written to `output/daily/YYYY-MM-DD.csv` for the previous `Asia/Shanghai` calendar day.

## Setup

Add GitHub Actions secret `ZAI_API_KEY`. Optional Actions variables:
- `ZAI_API_URL` (default: `https://open.bigmodel.cn/api/paas/v4/chat/completions`)
- `ZAI_MODEL` (default: `glm-5.2`)

The workflow runs daily at 10:00 China Standard Time. It uses the RSS feed for the five selected journals, deduplicates by DOI, fetches article pages / available JATS full text, and conservatively extracts the last explicitly marked corresponding author and their linked affiliation(s). If this cannot be verified, the fields remain blank and the reason is recorded in `Comment`.

Fields without a defined enrichment rule are left blank. No classification, importance, or corresponding-author data is invented. Do not commit credentials or licensed full text.

## Local run

```bash
pip install -r requirements.txt
export ZAI_API_KEY="..."
python scripts/collect_daily.py
```

Use `--date YYYY-MM-DD` to collect a specific China-local publication date.