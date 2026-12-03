# NS — Nature & Science Corresponding Author Dataset

Daily collection of articles from five journals:

- Nature
- Nature Energy
- Nature Sustainability
- Nature Reviews Clean Technology
- Science

## Collection method

RSS/Atom is used only to discover articles and obtain the publisher DOI, title, publication date and abstract. Corresponding-author metadata is looked up by DOI through the OpenAlex Works API; this avoids depending on publisher-page scraping or open JATS/XML availability.

For each work, the collector reads the ordered `authorships` list and selects the last author explicitly marked by OpenAlex as corresponding (`authorships[].is_corresponding`, with `corresponding_author_ids` as an explicit-ID cross-check). The affiliation is taken from that same authorship, preferring `raw_affiliation_strings`, then its raw-affiliation mapping, then the linked institution names.

The collector never treats the last-listed author as corresponding by default. It also does not infer a person from `corresponding_institution_ids` alone. If OpenAlex has no explicit corresponding-author marker, the author and affiliation fields remain blank and the reason is recorded in `Comment`.

OpenAlex's corresponding-author coverage is not complete. Missing metadata is therefore an expected outcome for some articles, not a reason to guess. The audit workflow measures coverage across a fixed sample; coverage is not the same as correctness, so returned pairs should be manually spot-checked against publisher records.

## Fixed CSV schema

`正文, 通讯单位, 假_通讯单位, 通讯作者, DOI, 标题, 发表日期, 大类, 小类, 具体方向, 备注, Week, 来源, 重点, 重点概览, Comment`

- 正文: Chinese translation of the RSS abstract, one paragraph. If the RSS abstract is absent, the OpenAlex inverted abstract index is used when available.
- 通讯单位: Chinese translation of the selected corresponding author's linked affiliation(s).
- 通讯作者: the last explicitly marked corresponding author in byline order, using the source's raw author name.
- DOI: canonical `https://doi.org/...` URL.
- 标题: original English title.
- 发表日期: RSS publication timestamp, converted to Asia/Shanghai.
- 来源: full journal title.
- Week: ISO week of the publication date.
- Fields without a defined enrichment rule remain blank; classifications and importance labels are not invented.

Daily output is written to `output/daily/YYYY-MM-DD.csv` for the previous `Asia/Shanghai` calendar day.

## GitHub Actions setup

Required repository Actions secret:

- `ZAI_API_KEY`: GLM-compatible API key for translating abstracts and affiliations.

Optional Actions secret / variable:

- `OPENALEX_API_KEY`: optional OpenAlex key; the API works without a key, while a key raises the daily request budget.
- `OPENALEX_MAILTO`: optional contact email for polite API use.
- `ZAI_API_URL` (default: `https://open.bigmodel.cn/api/paas/v4/chat/completions`)
- `ZAI_MODEL` (default: `glm-5.2`)

The daily workflow runs at 10:00 China Standard Time and processes the previous China-local calendar day. It deduplicates by DOI, then retries unresolved OpenAlex records and missing affiliations in the most recent seven daily CSVs so records indexed late by OpenAlex can be enriched on a later run. It commits the resulting CSVs to this repository.

## OpenAlex coverage audit

The repository includes a 50-DOI sample selected from the upstream `literature-rss-spider` daily CSVs (10 per journal). The `OpenAlex corresponding-author audit` workflow checks whether each DOI resolves, whether an explicit corresponding author is marked, and whether that author's affiliation is available. It uploads CSV and JSON coverage reports as a workflow artifact.

The 50-DOI audit currently found OpenAlex work records for 49/50 items, explicit corresponding-author records for 44/50, and linked affiliations for 42/50. By journal, corresponding-author coverage was Nature 9/10, Nature Energy 8/10, Nature Sustainability 9/10, Nature Reviews Clean Technology 10/10, and Science 8/10. One Nature sample was an author-correction notice; the collector now leaves correspondence fields blank for correction/erratum records instead of carrying over a corresponding author from the underlying research article. These are coverage figures, not accuracy scores; the sample is not a manually adjudicated gold-standard set. Initial publisher spot-checks confirmed the selected last corresponding author for one Nature Energy paper and one Nature Sustainability paper. Additional manual spot-checks are still needed, especially for Science and records with unusual affiliation strings.

## Local run

```bash
pip install -r requirements.txt
export ZAI_API_KEY="..."
python scripts/collect_daily.py
```

Use `--date YYYY-MM-DD` to collect a specific China-local publication date.

Run unit tests with:

```bash
python -m unittest discover -s tests -v
```

Do not commit credentials, private API keys, or licensed full text.
