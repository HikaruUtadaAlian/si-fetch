---
name: sifetch
description: Use when the user asks to download, fetch, collect, or batch-retrieve Supplementary Information, supporting information, supplemental materials, source data, extended data, appendix files, or SI (补充材料 / 附加材料 / 附件 / 补充数据) for one or more academic papers, preprints, DOIs, PMIDs, PMCIDs, arXiv IDs, or article URLs across global journals.
---

# sifetch (v2.2 — Universal Global Journal SI Engine)

## Overview

`sifetch` resolves any `DOI / PMID / PMCID / arXiv ID / article or repository URL` and downloads its Supplementary Information (SI / supporting information / source data / extended data) into per-paper folders with SHA-256 deduplication, magic-byte validation, recursive archive extraction, `manifest.jsonl`, and `report.csv`.

**Core Principle — Paywalled Article ≠ Paywalled SI:** Major commercial publishers (ACS, Elsevier/Cell/Lancet, Wiley, Springer Nature, Taylor & Francis, SAGE, RSC, OUP, CUP, LWW) publish SI openly even when the main article PDF requires a subscription. Never skip SI retrieval because an article is paywalled.

- **Tool directory:** `~/.agents/skills/sifetch/tool/`
- **Entrypoint:** `python3 ~/.agents/skills/sifetch/tool/sifetch.py` (auto-bootstraps into `~/.sifetch/cloak-venv/bin/python3` when system Python lacks Playwright)

## When to Use

- Downloading supplementary PDFs, Excel tables (`.xlsx`/`.csv`), multimedia, CIF crystal files, code bundles, source data, or peer-review files for a single paper or a batch DOI reading list.
- Retrieving SI across **103+ publishing platforms and 186+ mapped domains** worldwide (Western STEM/Medical/Humanities, Chinese SciEngine / SciOpen / ScienceDB / ChinaXiv / SIOC & Magtech 玛格泰克 / CLP Researching / Rhhz 仁和汇智 / MedNexus & Yiigle / HEP / KeAi, Japanese J-STAGE, Korean KoreaScience / Synapse, European EDP / De Gruyter Brill / Thieme / Karger / OpenEdition, Latin American SciELO / Redalyc, and all major preprints & data repositories).
- **When NOT to use:** Downloading the main full-text article PDF itself (use `paper-finder`, `webvpn-paper-fetch`, or `browser-ext-download` for main-text PDFs).

## Quick Reference

```bash
TOOL="$HOME/.agents/skills/sifetch/tool/sifetch.py"

# 1. Single paper (Tier-0 zero-browser APIs run first; auto-falls back to browser if needed)
python3 "$TOOL" "10.1016/j.celrep.2026.117942" --out ./si_downloads --unzip

# 2. Batch list (one DOI / PMID / PMCID / arXiv / URL per line)
python3 "$TOOL" --list dois.txt --out ./si_downloads --unzip

# 3. Fast zero-browser mode only (APIs + static CDNs + S3 + repositories; never opens Chrome)
python3 "$TOOL" --list dois.txt --out ./si_downloads --tier0 only --unzip

# 4. Stubborn Cloudflare hosts without repository mirrors (Wiley / OUP / RSC / PNAS)
#    --auto-kimi is ON by default (uses live browser via Kimi WebBridge :10086 when Playwright is blocked)
python3 "$TOOL" "10.1002/advs.202505058" --out ./si_downloads

# 5. Alternative browser backends (CloakBrowser stealth Chromium or manual CDP Chrome)
python3 "$TOOL" "10.1002/advs.202505058" --cloak --out ./si_downloads
python3 "$TOOL" "10.1093/nar/gkag566" --cdp http://127.0.0.1:9222 --out ./si_downloads

# 6. Optional campus WebVPN forwarding for institution-gated supplements
python3 "$TOOL" --list dois.txt --webvpn-gateway "https://webvpn.example.edu.cn" --webvpn-ticket "$TICKET"

# 7. Inspect global coverage & sanitized site-recipe cache
python3 "$TOOL" --list-publishers
python3 "$TOOL" --show-recipes
```

## 4-Tier Waterfall Architecture

| Tier | Channel | Publishers / Sources Unlocked | Speed & Anti-Bot |
|---|---|---|---|
| **Tier 0** (`--tier0 auto`, default) | Official REST APIs, Static CDNs, Cloud OA Buckets, Metadata Graphs | **Elsevier / Cell / Lancet** (`ars.els-cdn.com` PII → `mmc1..N`), **ACS / T&F / SAGE / Royal Society / Microbiology Soc / PLOS / ChemRxiv** (Figshare API `:resource_doi:`), **Crossref `relation` + DataCite `IsSupplementTo` + BioStudies**, **AWS PMC Open Data S3** (`pmc-oa-opendata`) + **NCBI OA `.tar.gz`** + **Europe PMC JATS XML**, **Chinese domestic engines** (**SciEngine** `getMoopList`, **SciOpen** `get_enhance_download_url`, **ScienceDB** `getAllUrl`, **Magtech 玛格泰克** `chakan()` direct, **ChinaXiv** ZIP attachment), **Frontiers v4 API**, **eLife API**, **bioRxiv/medRxiv JATS**, **Copernicus**, **Research Square API**, **IEEE media REST**, **J-STAGE `_supplement`**, **arXiv `/e-print/`** | **1–15s/paper**, 0 browser, 0 Cloudflare |
| **Tier 1 & 2** | Playwright Chrome / CloakBrowser / CDP → auto-fallback to Kimi WebBridge (`127.0.0.1:10086`) | **Wiley** (`downloadSupplement` top-level nav), **OUP**, **RSC** (Atypon `article-supplement` & legacy `suppdata`), **PNAS**, **MDPI**, **LWW** (`links.lww.com`), **SciEngine / SciOpen / CNKI / J-STAGE / KoreaScience / SciELO / OpenEdition**, plus **Shadow DOM** & **SPA hidden JSON** (`__NEXT_DATA__`, `__INITIAL_STATE__`, `__PRELOADED_STATE__`, `xplGlobal`, JSON-LD) | 15–60s/paper, real browser session |
| **Tier 3** | Automatic Repository Multi-File API Expander | Expands any DOM link or redirect pointing to **Figshare, Zenodo, Dryad, OSF, Mendeley Data, Dataverse, ScienceDB (`scidb.cn`), or BioStudies** into raw downloadable files via public APIs (never saves SPA HTML pages) | <2s per repo |
| **Tier 4** | Anti-Contamination, Magic-Byte QC & Archive Unpacker | Verifies `%PDF` / `PK` / `\x1f\x8b` magic bytes, rejects HTML interstitials, excludes `citation_pdf_url` main PDFs / reference-list SI / graphical abstracts / `.ris`, verifies post-load `citation_doi` tab ownership, and recursively extracts `.zip` (incl. nested zips), `.tar.gz`, `.tgz`, `.tar`, `.gz` | Automatic |

## Output Structure

```text
<out>/
  <doi_slug>/                  # Validated SI files for each paper
  <doi_slug>/*_unzipped/       # Extracted contents when --unzip is passed
  manifest.jsonl               # Per-paper audit log (status, files, sha256, backend, signals)
  report.csv                   # Summary table (input, doi, title, status, files, total_bytes, notes)
  sifetch.log                  # Execution log
```

Status codes in `report.csv`:
- `ok:elsevier-cdn` / `ok:figshare` / `ok:pmc-s3` / `ok:datacite` / `ok:sciengine` / `ok:sciopen` / `ok:magtech` / `ok:chinaxiv` / `ok:frontiers` / `ok:elife-api` / `ok:biorxiv-jats` / `ok:plos-direct` / `ok:copernicus-direct` / `ok:repo-api`: downloaded in **Tier 0** without launching a browser.
- `ok` / `ok:epmc` / `ok:pmc` / `ok:cache`: downloaded via browser DOM or PMC/Europe PMC rescue.
- `discovered`: SI URLs found and written to `<doi_slug>/si_links.txt`, but transfer requires manual browser click.
- `empty`: article has no supplementary files.
- `blocked`: human-verification challenge blocked non-interactive access (never auto-click CAPTCHAs; ask the user to complete verification in the visible browser window or use `--cdp` / `--kimi`).

## Common Mistakes & Verification

| Mistake | Fix |
|---|---|
| Treating any `>10 KB` file as valid without magic-byte check | Always check `report.csv` / `manifest.jsonl`; `sifetch` enforces `%PDF` / `PK` magic bytes and deletes HTML challenge pages automatically. |
| Running bare `python3` without checking offline health after rule edits | Run `python3 ~/.agents/skills/sifetch/tool/test_offline.py` (75+ offline assertions across DOM, SPA JSON, Shadow DOM, and anti-contamination). |
| Hijacking a stale browser tab from another article on the same publisher host | Built-in `verify_tab_identity` & `verify_page_owns_paper` enforce strict DOI/PII matching and auto-sanitize `~/.sifetch/recipes.json`. |
| Attempting to script or auto-click CAPTCHA / Turnstile checkboxes | Never bypass or auto-click CAPTCHAs; rely on Tier-0 APIs/CDNs/repositories first, or let the user complete verification directly in a visible browser window (`--headful` / `--kimi`). |
