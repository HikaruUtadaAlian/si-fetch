#!/usr/bin/env python3
"""sifetch v2.0 - Universal Supplementary Information (SI) downloader for global journals.

Architecture (Waterfall Multi-Channel Engine, co-designed with GPT-6.3 Astra):
------------------------------------------------------------------------------
  Tier 0 (Zero-Browser APIs, Static CDNs, Cloud Buckets & Repositories, ~1-4s):
    - Elsevier/Cell/Lancet static CDN (`ars.els-cdn.com` `1-s2.0-{PII}-mmc1..N`)
    - Figshare API v2 `:resource_doi:` search (unlocks ACS, Taylor & Francis,
      SAGE, Royal Society, Microbiology Society, PLOS, ChemRxiv, Springer/Nature
      Figshare portals with ZERO Cloudflare!)
    - Crossref `relation`/`link` + DataCite `IsSupplementTo` + EMBL-EBI BioStudies
    - AWS PMC Open Data S3 (`pmc-oa-opendata`) + Europe PMC JATS XML + NCBI OA tgz
    - Publisher native APIs/CDNs: Frontiers v4, eLife v2, bioRxiv/medRxiv JATS,
      PLOS, Copernicus, Research Square, IEEE media REST, J-STAGE `_supplement`,
      arXiv `/e-print/`

  Tier 1 & 2 (Real Browser DOM + Shadow DOM + SPA Hidden JSON State):
    - Playwright (Chrome / CDP / CloakBrowser) -> auto-fallback to user's live
      browser via Kimi WebBridge for stubborn Cloudflare publishers (Wiley, OUP,
      RSC, PNAS, MDPI, regional portals).
    - Strict post-navigation DOI/PII identity verification prevents wrong-tab
      hijacking and `recipes.json` cross-domain poisoning.

  Tier 3 (Automatic Repository Landing-Page Expansion):
    - Any candidate link pointing to Figshare, Zenodo, Dryad, OSF, Mendeley Data,
      Dataverse, or BioStudies is expanded into raw files via official REST APIs.

  Tier 4 (Verification, Multi-Archive Unpacking & Manifest):
    - Magic-byte validation, HTML/challenge rejection, main-PDF & reference-list
      exclusion, recursive `.zip` / `.tar.gz` / `.tgz` / `.gz` extraction,
      `manifest.jsonl` + `report.csv`.
"""

from __future__ import annotations

import argparse
import base64
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tarfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile

_CLOAK_VENV_PY = Path.home() / ".sifetch" / "cloak-venv" / "bin" / "python3"

try:
    from playwright.sync_api import TimeoutError as PWTimeout, sync_playwright
except Exception:  # pragma: no cover
    try:
        from patchright.sync_api import TimeoutError as PWTimeout, sync_playwright
    except Exception:
        sync_playwright = None

        class PWTimeout(Exception):
            pass

import human_check
import recipes
import resolvers
import rules

UA = resolvers.UA

FILE_CTYPES = {
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "text/csv": ".csv",
    "text/plain": ".txt",
    "text/tab-separated-values": ".tsv",
    "application/octet-stream": ".bin",
    "application/json": ".json",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "chemical/x-cif": ".cif",
    "image/tiff": ".tif",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "application/postscript": ".eps",
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/x-msvideo": ".avi",
    "video/webm": ".webm",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "application/gzip": ".gz",
    "application/x-gzip": ".gz",
    "application/x-tar": ".tar",
    "application/x-rar-compressed": ".rar",
    "application/x-7z-compressed": ".7z",
    "application/x-hdf": ".h5",
    "application/x-netcdf": ".nc",
    "application/x-sas-data": ".sas7bdat",
    "application/x-stata": ".dta",
    "application/x-spss": ".sav",
    "application/vnd.r": ".rds",
}

LOGFILE = None


def log(msg: str, level: str = "info") -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {level:<5} {msg}"
    print(line, flush=True)
    if LOGFILE:
        try:
            with open(LOGFILE, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


def launch_chromium_safe(pw, headless: bool = True, extra_args: list[str] | None = None):
    """Launch Playwright Chromium, falling back to installed Google Chrome when headless shell is missing."""
    eargs = list(extra_args or [])
    last_err = None
    for ch in ("chrome", None, "msedge"):
        try:
            kw: dict = {"headless": headless, "args": eargs}
            if ch:
                kw["channel"] = ch
            return pw.chromium.launch(**kw)
        except Exception as e:
            last_err = e
            continue
    raise RuntimeError(f"could not launch Chrome or Chromium: {last_err}")


def _discover_cloak_binary() -> str:
    """Locate an installed CloakBrowser Chromium binary so it never hangs re-downloading 173 MB."""
    env_bin = os.environ.get("CLOAKBROWSER_BINARY_PATH") or ""
    if env_bin and os.path.exists(os.path.expanduser(env_bin)):
        return os.path.expanduser(env_bin)
    cb_root = Path.home() / ".cloakbrowser"
    if cb_root.is_dir():
        cands = sorted(cb_root.glob("chromium-*/Chromium.app/Contents/MacOS/Chromium"), reverse=True)
        for c in cands:
            if c.is_file() and os.access(c, os.X_OK):
                return str(c)
    return ""


# --------------------------------------------------------------------------- #
# 1. resolve: DOI / PMID / PMCID / URL / Repository ID
# --------------------------------------------------------------------------- #

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>]+)", re.I)
PMCID_RE = re.compile(r"\b(PMC\d{4,9})\b", re.I)
ARXIV_RE = re.compile(r"\barxiv\.org/(?:abs|pdf|html|e-print)/([0-9]{4}\.[0-9]{4,5}|[a-z\-]+/\d{7})", re.I)
NATURE_ID_RE = re.compile(
    r"nature\.com/(?:articles|letters|nbt|nchembio|nmeth|nphys)/([a-z]*\d{4,5}-\d{3}-\d{3,5}-[\dxX]|nature\d{4,8})",
    re.I,
)
ZENODO_REC_RE = re.compile(r"zenodo\.org/records?/(\d{4,12})", re.I)
FIGSHARE_ART_RE = re.compile(r"figshare\.com/articles/[^/]+/[^/]+/(\d{5,12})", re.I)


def doi_from_url(url: str) -> str:
    """Best-effort DOI recovery from a bare article or repository URL (no network)."""
    plain = urllib.parse.unquote(url or "")
    m = DOI_RE.search(plain)
    if m:
        d = m.group(1).rstrip(".,;)/")
        for sfx in (".pdf", ".full", "/full", "/html", "/meta", "/abstract"):
            if d.lower().endswith(sfx):
                d = d[: -len(sfx)]
        return d
    m = NATURE_ID_RE.search(plain)
    if m:
        return "10.1038/" + m.group(1)
    m = ARXIV_RE.search(plain)
    if m:
        return "10.48550/arXiv." + m.group(1)
    m = ZENODO_REC_RE.search(plain)
    if m:
        return "10.5281/zenodo." + m.group(1)
    m = FIGSHARE_ART_RE.search(plain)
    if m:
        return "10.6084/m9.figshare." + m.group(1)
    return ""


@dataclass
class Paper:
    raw: str
    doi: str = ""
    pmid: str = ""
    pmcid: str = ""
    pii: str = ""
    url: str = ""
    publisher: str = ""
    title: str = ""
    journal: str = ""
    year: str = ""
    source: str = ""
    has_suppl: str = ""
    crossref: dict = field(default_factory=dict, repr=False)

    @property
    def slug(self) -> str:
        base = self.doi or self.pmcid or self.pmid or self.url
        base = re.sub(r"^https?://", "", base)
        base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_")
        return base[:120] or "paper"


def _http_get(url: str, timeout: int = 25, headers: dict | None = None) -> tuple[int, bytes, dict]:
    return resolvers.robust_http_get(url, timeout=timeout, headers=headers)


def resolve(query: str, use_crossref: bool = True, use_epmc: bool = True) -> Paper:
    """Normalize any identifier (DOI, PMID, PMCID, arXiv, URL, title) into a Paper."""
    q = (query or "").strip()
    p = Paper(raw=q)

    if q.lower().startswith(("http://", "https://")):
        p.url = q
        p.doi = doi_from_url(q)
        p.pii = resolvers.derive_elsevier_pii(p.doi, q)
        m = PMCID_RE.search(q)
        if m:
            p.pmcid = m.group(1).upper()
        p.source = "url"
    else:
        m = DOI_RE.search(q)
        m2 = PMCID_RE.search(q)
        m_arx = re.match(r"^arxiv:([0-9]{4}\.[0-9]{4,5}|[a-z\-]+/\d{7})(?:v\d+)?$", q, re.I)
        if m:
            p.doi = m.group(1).rstrip(".,;)")
            p.source = "doi"
        elif m2:
            p.pmcid = m2.group(1).upper()
            p.source = "pmcid"
        elif m_arx:
            p.doi = f"10.48550/arXiv.{m_arx.group(1)}"
            p.url = f"https://arxiv.org/abs/{m_arx.group(1)}"
            p.source = "arxiv"
        elif q.isdigit():
            p.pmid = q
            p.source = "pmid"
        else:
            p.source = "query"

    if p.source == "query" and use_crossref:
        url = "https://api.crossref.org/works?" + urllib.parse.urlencode(
            {"query.bibliographic": q, "rows": 1, "select": "DOI,title,container-title,URL,publisher,alternative-id"}
        )
        code, body, _ = _http_get(url)
        if code == 200:
            try:
                item = json.loads(body)["message"]["items"][0]
                p.doi = item.get("DOI", "")
                p.title = (item.get("title") or [""])[0]
                p.journal = (item.get("container-title") or [""])[0]
                p.publisher = item.get("publisher", "")
                p.url = item.get("URL", "") or p.url
                p.pii = resolvers.derive_elsevier_pii(p.doi, p.url, item)
            except Exception:
                pass

    if (p.pmid or p.pmcid) and not p.doi and use_epmc:
        conv = ncbi_idconv(p)
        if conv.get("doi"):
            p.doi = conv["doi"]
        p.pmcid = p.pmcid or conv.get("pmcid", "")
        p.pmid = p.pmid or conv.get("pmid", "")

    if p.doi and use_crossref:
        code, body, _ = _http_get(
            "https://api.crossref.org/works/" + urllib.parse.quote(p.doi, safe="/"),
            timeout=12,
        )
        if code == 200:
            try:
                msg = json.loads(body)["message"]
                p.crossref = msg
                p.title = (msg.get("title") or [p.title])[0]
                p.journal = (msg.get("container-title") or [p.journal])[0]
                p.publisher = msg.get("publisher", p.publisher)
                p.url = (
                    (msg.get("resource") or {}).get("primary", {}).get("URL")
                    or (msg.get("URL") or "")
                    or p.url
                )
                issued = (msg.get("issued") or {}).get("date-parts") or [[""]]
                p.year = str(issued[0][0] or "")
                p.pii = p.pii or resolvers.derive_elsevier_pii(p.doi, p.url, msg)
            except Exception as e:
                log(f"crossref parse failed for {p.doi}: {e}", "warn")

    if use_epmc and (p.doi or p.pmid or p.pmcid):
        epmc = epmc_lookup(p)
        if epmc:
            p.pmcid = p.pmcid or epmc.get("pmcid", "")
            p.pmid = p.pmid or epmc.get("pmid", "")
            p.doi = p.doi or epmc.get("doi", "")
            p.title = p.title or epmc.get("title", "")
            p.journal = p.journal or epmc.get("journal", "")
            p.has_suppl = epmc.get("hasSuppl", "") or ""

    if use_epmc and not p.pmcid and (p.doi or p.pmid):
        conv = ncbi_idconv(p)
        if conv:
            p.pmcid = conv.get("pmcid") or ""
            p.pmid = p.pmid or (conv.get("pmid") or "")
            p.doi = p.doi or (conv.get("doi") or "")

    if p.url and "linkinghub.elsevier.com/retrieve/pii/" in p.url:
        p.url = p.url.replace(
            "https://linkinghub.elsevier.com/retrieve/pii/",
            "https://www.sciencedirect.com/science/article/pii/",
        )
        p.pii = p.pii or resolvers.derive_elsevier_pii(p.doi, p.url)

    if p.doi:
        canon = rules.landing_url(p.doi)
        proxy = (not p.url) or p.source == "doi" or "doi.org" in p.url or p.url.startswith("https://dx.")
        if canon and proxy:
            p.url = canon
    if not p.url and p.pmcid:
        p.url = f"https://pmc.ncbi.nlm.nih.gov/articles/{p.pmcid}/"
    if not p.url and p.doi:
        p.url = "https://doi.org/" + p.doi
    return p


def ncbi_idconv(p: Paper) -> dict:
    ids = p.doi or p.pmcid or (p.pmid if p.pmid else "")
    if not ids:
        return {}
    url = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/?" + urllib.parse.urlencode(
        {"ids": ids, "format": "json", "tool": "sifetch", "email": "sifetch@example.com"}
    )
    code, body, _ = _http_get(url, timeout=10)
    if code != 200:
        return {}
    try:
        recs = json.loads(body).get("records") or []
        if not recs:
            return {}
        return {
            "pmcid": recs[0].get("pmcid") or "",
            "pmid": str(recs[0].get("pmid") or ""),
            "doi": recs[0].get("doi") or "",
        }
    except Exception:
        return {}


def epmc_lookup(p: Paper) -> dict:
    if p.pmcid:
        query = f'PMCID:"{p.pmcid}"'
    elif p.pmid:
        query = f"EXT_ID:{p.pmid} AND SRC:MED"
    else:
        query = f'DOI:"{p.doi}"'
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode(
        {"query": query, "format": "json", "resultType": "core", "pageSize": 1}
    )
    code, body, _ = _http_get(url, timeout=10)
    if code != 200:
        return {}
    try:
        res = json.loads(body)["resultList"]["result"][0]
    except Exception:
        return {}
    return {
        "pmcid": res.get("pmcid", ""),
        "pmid": str(res.get("pmid", "") or ""),
        "doi": res.get("doi", ""),
        "title": res.get("title", ""),
        "journal": (res.get("journalInfo") or {}).get("journal", {}).get("title", ""),
        "hasSuppl": res.get("hasSuppl", "N"),
    }


FRONTIERS_DOI_RE = re.compile(r"^10\.3389/[a-z0-9]+\.(\d{4})\.(\d+)$", re.I)


def frontiers_article_id(doi: str) -> str:
    m = FRONTIERS_DOI_RE.match((doi or "").strip())
    return m.group(2) if m else ""


def parse_frontiers_supplemental(payload: bytes | str) -> list[dict]:
    try:
        data = json.loads(payload)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        url = item.get("downloadUrl") or item.get("url") or ""
        if not str(url).startswith("http"):
            continue
        out.append({"name": item.get("name") or "", "url": url})
    return out


def frontiers_supplementary(paper: Paper, dest: Path, timeout: int = 45) -> list[dict]:
    art = frontiers_article_id(paper.doi)
    if not art:
        return []
    api = f"https://www.frontiersin.org/api/v4/articles/{art}/supplemental-data"
    code, body, _ = _http_get(api, timeout=timeout, headers={"Accept": "application/json"})
    if code != 200 or not body:
        return []
    items = parse_frontiers_supplemental(body)
    if not items:
        return []
    out: list[dict] = []
    dest.mkdir(parents=True, exist_ok=True)
    for i, item in enumerate(items[:20], 1):
        url = item.get("url") or ""
        name = item.get("name") or os.path.basename(urllib.parse.urlparse(url).path) or f"si{i}"
        log(f"  frontiers api: {name} -> {url[:90]}")
        code2, blob, hdrs = _http_get(url, timeout=max(timeout, 90))
        if blob and b"Preparing to download" in blob[:2000]:
            return pmc_supplementary_browser(paper.pmcid, dest, timeout=max(timeout, 120))
        if code2 not in (200, 206) or not blob:
            out.append({"url": url, "ok": False, "note": f"HTTP {code2}"})
            continue
        ctype = (hdrs.get("Content-Type") or hdrs.get("content-type") or "").split(";")[0]
        ext = sniff_ext(blob, ctype, url)
        fname = safe_name(name if "." in os.path.basename(name) else name + ext, f"si{i}{ext}")
        path, dup = save_bytes(dest, fname, blob, dest)
        out.append({
            "url": url, "text": name, "kind": "frontiers-api", "score": 500,
            "ok": True, "file": str(path), "bytes": len(blob),
            "sha256": hashlib.sha256(blob).hexdigest(), "ctype": ctype, "note": "",
            "dup": dup,
        })
    return out


def epmc_supplementary(p: Paper, dest: Path, timeout: int = 90, attempts: int = 2) -> list[Path]:
    """Europe PMC bulk SI zip endpoint (supplemented in v2 by faster AWS PMC S3 in Tier 0)."""
    if not p.pmcid:
        return []
    if p.has_suppl and p.has_suppl.upper() != "Y":
        return []
    url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{p.pmcid}/supplementaryFiles"
    body, headers = b"", {}
    for attempt in range(attempts):
        t0 = time.time()
        code, body, headers = _http_get(url, timeout=timeout, headers={"Accept": "application/zip"})
        log(f"  europepmc: attempt {attempt+1} -> HTTP {code} in {time.time()-t0:.0f}s")
        if code != 200 or len(body) < 512:
            body = b""
            continue
        ctype = (headers.get("Content-Type") or headers.get("content-type") or "").lower()
        if b"PK" not in body[:4] and "zip" not in ctype:
            body = b""
            continue
        declared = headers.get("Content-Length") or headers.get("content-length")
        if declared and str(declared).isdigit() and len(body) != int(declared):
            log(f"  europepmc: truncated ({len(body)}/{declared} bytes), retrying", "warn")
            body = b""
            continue
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as zf:
                if not zf.namelist():
                    raise zipfile.BadZipFile("empty archive")
        except Exception as e:
            log(f"  europepmc: incomplete zip ({type(e).__name__}), retrying", "warn")
            body = b""
            continue
        break
    if not body:
        return []
    dest.mkdir(parents=True, exist_ok=True)
    zpath = dest / f"{p.slug}__europepmc_supplementaryFiles.zip"
    zpath.write_bytes(body)
    log(f"  europepmc: {len(body)/1024:.0f} KB zip -> {zpath.name}")
    try:
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(dest / "unzipped")
    except Exception as e:
        log(f"  europepmc: extract failed: {e}", "warn")
        return []
    return [zpath]


# --------------------------------------------------------------------------- #
# 2. session: Playwright + real Chrome / CloakBrowser
# --------------------------------------------------------------------------- #

STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
window.chrome = window.chrome || {runtime: {}};
const origQuery = window.navigator.permissions && window.navigator.permissions.query;
if (origQuery) {
  window.navigator.permissions.query = (p) => (
    p && p.name === 'notifications'
      ? Promise.resolve({state: Notification.permission})
      : origQuery(p)
  );
}
"""


def build_session(pw, args):
    """Return `(browser, context, closer)`. CDP attach wins over launching."""
    if getattr(args, "cloak", False):
        cb_bin = _discover_cloak_binary()
        if cb_bin:
            os.environ.setdefault("CLOAKBROWSER_BINARY_PATH", cb_bin)
        os.environ.setdefault("CLOAKBROWSER_AUTO_UPDATE", "false")
        try:
            import cloakbrowser
        except Exception as e:
            raise RuntimeError(f"cloakbrowser not installed: {e}")
        cb_args = ["--no-proxy-server"] if getattr(args, "no_proxy", False) else []
        # NOTE: Do NOT pass humanize=True (causes startup hang per cloakbrowser-re)
        browser = cloakbrowser.launch(headless=not getattr(args, "headful", True), args=cb_args)
        ctx = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 900})
        log(f"session: CloakBrowser ({cb_bin or 'default'})")
        return browser, ctx, lambda: browser.close()

    if getattr(args, "patchright", False):
        channels = [args.channel or "chrome", None]
        last = None
        for ch in channels:
            try:
                browser = pw.chromium.launch(
                    channel=ch, headless=not args.headful,
                    args=["--disable-blink-features=AutomationControlled",
                          "--no-first-run", "--no-default-browser-check"]
                         + (["--no-proxy-server"] if getattr(args, "no_proxy", False) else []),
                )
                ctx = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 900})
                log(f"session: patchright launch (channel={ch or 'bundled'})")
                return browser, ctx, lambda: browser.close()
            except Exception as e:
                last = e
        raise RuntimeError(f"patchright could not start: {last}")

    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--disable-features=IsolateOrigins,site-per-process",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
    ]
    if getattr(args, "no_proxy", False):
        launch_args.append("--no-proxy-server")
    if args.cdp:
        log(f"session: attaching to running Chrome at {args.cdp}")
        browser = pw.chromium.connect_over_cdp(args.cdp, timeout=30000)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context(accept_downloads=True)
        ctx.add_init_script(STEALTH_JS)
        return browser, ctx, lambda: browser.close()

    profile = Path(os.path.expanduser(args.profile))
    profile.mkdir(parents=True, exist_ok=True)
    # Remove stale SingletonLock if a previous Chromium crashed
    lock_file = profile / "SingletonLock"
    if lock_file.is_symlink() and not lock_file.exists():
        lock_file.unlink(missing_ok=True)

    channels = [args.channel] if args.channel else ["chrome", None, "msedge"]
    last_err = None
    for ch in channels:
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(profile),
                channel=ch,
                headless=not args.headful,
                accept_downloads=True,
                args=launch_args,
                viewport={"width": 1440, "height": 900},
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
            )
            ctx.add_init_script(STEALTH_JS)
            log(f"session: persistent profile {profile} (channel={ch or 'bundled chromium'})")
            return None, ctx, lambda: ctx.close()
        except Exception as e:
            last_err = e
            continue
    raise RuntimeError(f"could not start a browser: {last_err}")


CONSENT_TEXTS = [
    "Accept all", "Accept All", "Accept all cookies", "Accept Cookies", "I accept",
    "同意", "接受全部", "接受所有", "同意并继续", "Allow all", "Got it", "OK",
]
CONSENT_SELECTORS = [
    "#onetrust-accept-btn-handler",
    "button#accept-recommended-btn-handler",
    "[data-testid='cookie-policy-accept']",
    "button.js-accept-all-cookies",
    ".cc-allow",
    "#qc-cmp2-ui button[mode='primary']",
    "button:has-text('Accept all')",
    "button:has-text('Accept')",
]

CHALLENGE_TITLES = (
    "just a moment", "checking your browser", "attention required", "please wait",
    "verify you are human", "confirm you are human", "human verification",
    "请稍候", "正在验证", "安全验证", "人机验证", "ddos-guard", "are you a robot",
)


def dismiss_consent(page) -> None:
    for sel in CONSENT_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=2500)
                page.wait_for_timeout(500)
                return
        except Exception:
            continue
    for txt in CONSENT_TEXTS:
        try:
            loc = page.get_by_role("button", name=txt, exact=False).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=2000)
                page.wait_for_timeout(400)
                return
        except Exception:
            continue


def wait_for_challenge(page, seconds: int) -> bool:
    title = (page.title() or "").lower()
    if not any(t in title for t in CHALLENGE_TITLES):
        return True
    log(f"  challenge interstitial detected: {page.title()!r} (timeout={seconds}s)", "warn")
    try:
        page.bring_to_front()
    except Exception:
        pass
    deadline = time.time() + seconds
    while time.time() < deadline:
        page.wait_for_timeout(1500)
        dismiss_consent(page)
        title = (page.title() or "").lower()
        if not any(t in title for t in CHALLENGE_TITLES):
            log("  interstitial cleared")
            return True
    return False


def warm_up_and_retry(page, url: str, args) -> bool:
    p = urllib.parse.urlparse(url)
    root = f"{p.scheme}://{p.netloc}/"
    log(f"  warming up {root} then retrying article URL", "warn")
    try:
        page.bring_to_front()
    except Exception:
        pass
    try:
        page.goto(root, wait_until="domcontentloaded", timeout=45000)
    except Exception as e:
        log(f"  warm-up navigation failed: {e}", "warn")
        return False
    if not wait_for_challenge(page, max(args.challenge_wait, 20)):
        return False
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1800)
        dismiss_consent(page)
    except Exception as e:
        log(f"  retry navigation failed: {e}", "warn")
        return False
    return wait_for_challenge(page, args.challenge_wait)


# --------------------------------------------------------------------------- #
# 3. extract: Multilingual DOM + Shadow DOM + SPA Hidden JSON State Scorer
# --------------------------------------------------------------------------- #

EXTRACT_JS = r"""
(args) => {
  const SEL = args.selectors || [];
  const LEARNED = args.learned || [];
  const MAX = args.max || 60;
  const LITE = !!args.lite;
  const ANCHOR_CAP = LITE ? 1100 : 4500;
  const RULE_CAP = LITE ? 16 : 45;

  // Multilingual SI label matcher (EN, ZH, JA, KO, FR, DE, ES, PT, RU)
  const TEXT_RE = /(supplement|supporting\s+info|supporting\s+material|supporting\s+data|supplemental|additional\s+file|appendix|补充(?:材料|资料|数据|信息)?|支持信息|资源附件|附加材料|辅助材料|附件|附录|補足(?:資料|情報|データ)|電子付録|付録|보충\s*(?:자료|정보|데이터)|부록|추가\s*자료|(?:mat[ée]riel|donn[ée]es|documents?)\s+(?:suppl[ée]mentaires?|compl[ée]mentaires?)|annexes?|Zusatzmaterial|Ergänzungsmaterial|(?:material|datos|archivos?)\s+(?:suplementar(?:es)?|complementari[oa]s?)|дополнительн\w*\s+(?:материал\w*|данн\w*)|приложени[ея]|\bmedia\b|mmc\d|moesm|source\s+data|dataset|data\s+sheet|\bsi\b|peer\s*review|reporting\s+summary|extended\s+data|expanded\s+view|(?:data|table|figure|movie|video|method|text|document|file)\s+s\d)/i;

  const URL_RE  = /(suppl|supplement|supporting|moesm|mmc\d|sup-?\d|media\d|datasheet|appendix|si[_-]?\d|downloadsupplement|suppdata|dcsupplemental|article-supplement|_si_0|_suppl|\/_supplement\/|goto=supporting|ndownloader|\/anc\/|\/cms\/attachment\/|links\.lww\.com\/|\/docannexe\/|\/annexes\/|sendcif|biostudies\/files|\.s\d{2,3}(\?|#|$)|\/downloads\/file_stream\/|\/deliver\/fulltext\/.*suppdata|\/ielx\d+\/.*\/mm_|inline-supplementary-material|\/dc\d+\/embed\/|\/fileup\/.*\/suppl\/|validatevideo\.do|download\.scidb\.cn|\/sci-open\/api\/v1\/open\/file\/|filetype=zip)/i;

  const FILE_EXT = /\.(pdf|zip|docx?|xlsx?|pptx?|csv|tsv|txt|rtf|rar|7z|gz|tgz|tar|cif|fcf|tiff?|png|jpe?g|gif|svg|eps|mp4|mov|avi|webm|mp3|wav|sav|dta|rds|mat|mzml|fasta|h5|hdf5|nc|ipynb|sqlite|npy|npz|pkl)(\?|#|$)/i;

  // Exclude navigation, social, AND hard-drop reference lists / related-article blocks!
  const BAD_CTX = /(^|[\s_-])(nav|navbar|menu|footer|header|breadcrumb|share|social|advert|cookie|banner|subscribe|signin|login|toolbar|search|pagination|issue-toc)([\s_-]|$)/i;
  const REF_CTX = /(^|[\s_-])(references?|bibliography|ref-list|bib-list|cited-by|related-articles?|recommended|also-read|most-read|further-reading)([\s_-]|$)|^bib\d*$/i;

  const ARTIFACT_BAD = /(graphical[-_ ]?abstract|visual[-_ ]?abstract|toc[-_ ]?(?:art|graphic)|firstpage|thumbnail|thumb[-_]|cover[-_]?img|citation[-_ ]?download|xplorehelp|help_multimedia|documentation|tutorial|\.full\.pdf(\?|#|$)|[-_./]f\d+\.(?:gif|large\.jpe?g|medium\.gif)(\?|#|$)|\.large\.(?:jpe?g|png|gif)(\?|#|$)|\.(?:ris|bib|enw|nbib|html?)(\?|#|$))/i;
  const MAIN_PDF = /(^|\/)(pdf|epdf|pdfft|full|fulltext|reprint|epub|reader|article-pdf)(\/|$)|\.pdf(\?|#|$)/i;

  // Harvest page identity & canonical main-article PDF from <meta> tags
  const metas = {};
  for (const m of document.querySelectorAll('meta[name], meta[property]')) {
    const k = (m.getAttribute('name') || m.getAttribute('property') || '').toLowerCase();
    const v = (m.getAttribute('content') || '').trim();
    if (k && v && !metas[k]) metas[k] = v;
  }
  const abs = (u) => { try { return u ? new URL(u, location.href).href : null; } catch (e) { return null; } };
  const mainPdfUrl = abs(metas['citation_pdf_url'] || metas['bepress_citation_pdf_url'] || '') || '';
  const pageDoi = metas['citation_doi'] || metas['prism.doi'] || metas['dc.identifier'] || metas['bepress_citation_doi'] || '';

  // Recursive Shadow DOM collector
  function queryAllDeep(selector, cap) {
    const acc = [];
    function walk(root) {
      if (!root || acc.length >= cap) return;
      try {
        for (const el of root.querySelectorAll(selector)) {
          acc.push(el);
          if (acc.length >= cap) return;
        }
      } catch (e) { return; }
      if (LITE) return;
      const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
      for (const node of all) {
        if (node.shadowRoot) {
          walk(node.shadowRoot);
          if (acc.length >= cap) return;
        }
      }
    }
    walk(document);
    return acc;
  }

  const out = new Map();
  let counter = 0;

  const vis = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0';
  };

  function sectionOf(el) {
    let node = el, depth = 0;
    while (node && depth < 8) {
      let sib = node.previousElementSibling, hops = 0;
      while (sib && hops < 10) {
        const tag = (sib.tagName || '').toUpperCase();
        const cls = String(sib.className || '');
        if (/^H[2-6]$/.test(tag) || /heading|section-title|section-label/i.test(cls)) {
          const t = (sib.innerText || '').replace(/\s+/g, ' ').trim();
          if (t) return t.slice(0, 140);
        }
        sib = sib.previousElementSibling; hops++;
      }
      const own = String(node.className || '') + ' ' + String(node.id || '');
      if (/supplement|appendix|additional|supporting|source-data|extended-data|annexe/i.test(own)) {
        return ('[container] ' + own.replace(/\s+/g, ' ').trim()).slice(0, 140);
      }
      node = node.parentElement || (node.getRootNode && node.getRootNode().host) || null;
      depth++;
    }
    return '';
  }

  function badCtx(el) {
    let node = el, depth = 0;
    while (node && depth < 8) {
      const own = String(node.className || '') + ' ' + String(node.id || '') + ' ' +
                  (node.getAttribute ? (node.getAttribute('role') || '') : '');
      if (BAD_CTX.test(own)) return true;
      if (['NAV', 'HEADER', 'FOOTER'].includes(node.tagName)) return true;
      node = node.parentElement; depth++;
    }
    return false;
  }

  function refCtx(el) {
    let node = el, depth = 0;
    while (node && depth < 9) {
      const cls = String(node.className || '');
      const nid = String(node.id || '');
      const aria = node.getAttribute ? (node.getAttribute('aria-label') || node.getAttribute('data-title') || '') : '';
      if (REF_CTX.test(cls) || REF_CTX.test(nid) || REF_CTX.test(aria)) return true;
      node = node.parentElement; depth++;
    }
    return false;
  }

  function push(el, url, text, kind, bonus, why) {
    const h = url || '';
    const t = text || '';
    if (h && mainPdfUrl && h.split('#')[0] === mainPdfUrl.split('#')[0]) return;
    if (ARTIFACT_BAD.test(h) || ARTIFACT_BAD.test(t)) return;
    if (el && refCtx(el)) return;

    const key = h + '||' + t.slice(0, 40) + '||' + kind;
    const prev = out.get(key);
    let score = bonus || 0;
    const o = el ? sectionOf(el) : '';
    const tOk = TEXT_RE.test(t);
    const hOk = URL_RE.test(h);
    const sOk = TEXT_RE.test(o);
    if (tOk) score += 45;
    if (hOk) score += 45;
    if (sOk) score += 60;
    if (tOk && (FILE_EXT.test(h) || FILE_EXT.test(t))) score += 25;
    if (/^\s*(full\s*text|pdf|article|view|download\s*pdf|abstract|figures?)\s*$/i.test(t) && MAIN_PDF.test(h) && !hOk) score -= 75;
    if (el && badCtx(el)) score -= 85;
    if (el && !vis(el)) score -= 10;
    if (kind === 'tab' || kind === 'rule' || kind === 'spa-json') score += 35;
    if (!hOk && !tOk && !sOk && kind !== 'tab' && kind !== 'rule') score -= 40;

    let id = null;
    if (el && !el.getAttribute('data-sifetch-id')) {
      counter += 1;
      id = 'sif-' + counter;
      el.setAttribute('data-sifetch-id', id);
    } else if (el) {
      id = el.getAttribute('data-sifetch-id');
    }

    const rec = {
      url: h || null,
      text: t.slice(0, 120),
      section: o,
      kind: kind,
      score: score,
      id: id,
      visible: el ? vis(el) : true,
      why: why || [],
    };
    if (prev) {
      if (score > prev.score) out.set(key, rec);
      return;
    }
    out.set(key, rec);
  }

  // (a0) learned selectors for this domain
  LEARNED.forEach((sel) => {
    queryAllDeep(sel, RULE_CAP).forEach((el) => {
      const url = abs(el.getAttribute('href') || el.getAttribute('action') || el.getAttribute('data-href') || '');
      const text = (el.innerText || el.getAttribute('title') || el.getAttribute('aria-label') || el.getAttribute('data-title') || '').trim();
      push(el, url || '', text, 'learned', 160, ['selector:' + sel, 'learned']);
    });
  });

  // (a) publisher-specific selectors
  SEL.forEach((sel) => {
    queryAllDeep(sel, RULE_CAP).forEach((el) => {
      const url = abs(el.getAttribute('href') || el.getAttribute('action') || el.getAttribute('data-href') || '');
      const text = (el.innerText || el.getAttribute('title') || el.getAttribute('aria-label') || el.getAttribute('data-title') || '').trim();
      push(el, url || '', text, 'rule', 100, ['selector:' + sel]);
    });
  });

  // (b) every anchor on the page (including Shadow DOM when !LITE)
  queryAllDeep('a[href]', ANCHOR_CAP).forEach((a) => {
    const href = a.getAttribute('href') || '';
    if (!href || href.startsWith('#') || href.startsWith('javascript:')) return;
    const text = (a.innerText || a.getAttribute('title') || a.getAttribute('aria-label') || '').trim();
    push(a, abs(href) || '', text, 'link', 0, []);
  });

  // (b2) Ingenta / PubFactory / Annual Reviews download <form action="...">
  queryAllDeep('form[action]', 120).forEach((f) => {
    const act = f.getAttribute('action') || '';
    if (!act || !URL_RE.test(act)) return;
    const text = (f.innerText || f.getAttribute('data-title') || 'Supplemental form download').trim();
    push(f, abs(act) || '', text, 'form', 120, ['form-action']);
  });

  // (b3) Chinese Magtech onclick="chakan(flag, id, 'filename')" supplement links
  try {
    let supplBase = '';
    for (const sc of document.querySelectorAll('script')) {
      const txt = sc.textContent || '';
      const mb = txt.match(/['"]((?:https?:\/\/[^'"]+)?\/[^'"]*\/fileup\/[^'"]+\/SUPPL\/)['"]/i);
      if (mb) { supplBase = abs(mb[1]) || ''; break; }
    }
    if (supplBase) {
      queryAllDeep('[onclick*="chakan("]', 40).forEach((el) => {
        const oc = el.getAttribute('onclick') || '';
        const mm = oc.match(/chakan\([^,)]+,\s*[^,)]+,\s*['"]([^'"]+)['"]\)/);
        if (mm && mm[1]) {
          const dl = supplBase.replace(/\/+$/, '') + '/' + mm[1].replace(/^\/+/, '');
          const text = (el.innerText || mm[1]).trim();
          push(el, dl, text, 'magtech', 150, ['magtech-chakan']);
        }
      });
    }
  } catch (e) {}

  // (c) clickable tabs / accordions
  queryAllDeep('button, [role="tab"], [role="button"], summary, .tab, li.tab, a.tab', 600).forEach((el) => {
    const text = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim();
    if (!text || text.length > 65) return;
    if (!TEXT_RE.test(text)) return;
    push(el, '', text, 'tab', 60, ['tab']);
  });

  // (d) embedded viewers / iframes
  queryAllDeep('iframe[src], embed[src], object[data]', 60).forEach((el) => {
    const u = el.getAttribute('src') || el.getAttribute('data') || '';
    if (!u) return;
    push(el, abs(u) || '', (el.getAttribute('title') || '').trim(), 'frame', 20, ['frame']);
  });

  // (e) SPA Hidden State & JSON-LD Scanner (__NEXT_DATA__, __NUXT_DATA__, ld+json, window state)
  try {
    const blobs = [];
    for (const sc of document.querySelectorAll('script#__NEXT_DATA__, script#__NUXT_DATA__, script[type="application/ld+json"]')) {
      if (sc.textContent && sc.textContent.length < 1500000) blobs.push(sc.textContent);
    }
    for (const gKey of ['__INITIAL_STATE__', '__PRELOADED_STATE__', '__NUXT__', 'xplGlobal']) {
      if (window[gKey]) {
        try {
          const s = JSON.stringify(window[gKey]);
          if (s && s.length < 1500000) blobs.push(s);
        } catch (e) {}
      }
    }
    const urlFinder = /"(https?:\/\/[^"\\\s]+|\/[^"\\\s]{5,})"/g;
    for (const raw of blobs) {
      const cleaned = raw.replace(/\\u002F/gi, '/').replace(/\\\//g, '/');
      let mm;
      let hits = 0;
      while ((mm = urlFinder.exec(cleaned)) !== null && hits < 150) {
        const candStr = mm[1];
        if (!URL_RE.test(candStr)) continue;
        const u = abs(candStr);
        if (u && (FILE_EXT.test(u) || /downloadSupplement|article-supplement|ndownloader|cms\/attachment|\/attachment\//i.test(u))) {
          push(null, u, 'spa-state-si', 'spa-json', 85, ['spa-json']);
          hits++;
        }
      }
    }
  } catch (e) {}

  // (f) performance resource timing
  try {
    if (!LITE) performance.getEntriesByType('resource').forEach((e) => {
      const u = e.name || '';
      if (!FILE_EXT.test(u)) return;
      if (URL_RE.test(u)) push(null, u, 'resource-timing', 'net', 30, ['perf']);
    });
  } catch (e) {}

  const list = Array.from(out.values())
    .filter((r) => r.score >= 55)
    .sort((a, b) => b.score - a.score)
    .slice(0, MAX);

  const bodyText = document.body ? (document.body.innerText || '') : '';
  const signals = {
    title: document.title,
    url: location.href,
    pageDoi: pageDoi,
    mainPdfUrl: mainPdfUrl,
    challenge: /just a moment|checking your browser|verify you are human|confirm you are human|human verification|attention required|are you a robot|请稍候|正在验证|安全验证|请完成安全验证|请按住滑块|拖动到最右边|向右滑动完成验证|human-captcha/i.test(document.title + ' ' + location.href + ' ' + bodyText.slice(0, 2000)),
    paywalled: /(get access|purchase pdf|buy article|rent this article|subscribe to (view|read)|sign in to (view|access)|institutional access|unlock this article|do not have access)/i.test(bodyText)
      || !!document.querySelector('[id*="supp" i] a[aria-disabled="true"], a[href*="#inline-unauthorized-page"][id*="supp" i]'),
    hasSIWord: TEXT_RE.test(bodyText),
    textLen: bodyText.length,
    headings: Array.from(document.querySelectorAll('h1,h2,h3')).slice(0, 25).map((h) => (h.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 90)),
    frames: document.querySelectorAll('iframe').length,
  };
  return { candidates: list, signals: signals };
}
"""


def extract(page, url_hint: str = "", maxn: int = 60, learned: list[str] | None = None,
            lite: bool = False) -> dict:
    selectors = rules.selectors_for(url_hint or page.url)
    try:
        data = page.evaluate(
            EXTRACT_JS, {"selectors": selectors, "learned": learned or [], "max": maxn, "lite": lite}
        )
    except Exception as e:
        log(f"  extractor failed: {e}", "warn")
        return {"candidates": [], "signals": {"error": str(e)}}
    # Inspect child iframes for slider/bot CAPTCHA challenges (e.g. Wanfang, CNKI, GeeTest, Turnstile)
    sigs = data.setdefault("signals", {})
    if not sigs.get("challenge"):
        try:
            for fr in page.frames[1:]:
                fu = (fr.url or "").lower()
                if any(k in fu for k in ("captcha", "geetest", "turnstile", "hcaptcha", "verify", "sec.wanfang", "blockpuzzle")):
                    sigs["challenge"] = True
                    break
                ft = (fr.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 600)") or "")
                if re.search(r"安全验证|请完成安全验证|请按住滑块|拖动到最右边|向右滑动完成验证|verify you are human", ft, re.I):
                    sigs["challenge"] = True
                    break
        except Exception:
            pass
    data["candidates"] = merge_cands(data.get("candidates", []))
    return data


FILE_TOKEN_RE = re.compile(
    r"(moesm\d+|msoesm\w+|mmc\d+|supp?[-_]?\d[a-z0-9\-]*|s\d{3,4}|"
    r"supp(?:lementary)?[-_][a-z0-9]+|peer[-_]?review\w*|dataset\w*)",
    re.I,
)


def file_key(url: str) -> str:
    """Stable identity of a supplementary file, independent of host."""
    if not url:
        return ""
    u = urllib.parse.unquote(url)
    q = urllib.parse.urlparse(u)
    tail = q.path.rstrip("/").rsplit("/", 1)[-1]
    if q.query:
        params = urllib.parse.parse_qs(q.query)
        for k in ("id", "file", "filename", "name"):
            if params.get(k):
                tail = params[k][0]
                break
    tail = tail.lower()
    m = FILE_TOKEN_RE.search(tail)
    return m.group(1).lower() if m else tail


def merge_cands(*lists) -> list[dict]:
    """Union candidate lists, keeping highest-scoring record per file identity."""
    best: dict[str, dict] = {}
    order: list[str] = []
    for lst in lists:
        for c in lst:
            if not c:
                continue
            url = c.get("url") or ""
            key = file_key(url) if url else f"tab:{c.get('text')}"
            if not key:
                key = url or f"tab:{c.get('text')}"
            if key not in best:
                best[key] = dict(c)
                order.append(key)
            elif c.get("score", 0) > best[key].get("score", 0):
                kept_id = best[key].get("id")
                best[key].update(c)
                best[key]["id"] = c.get("id") or kept_id
    return sorted((best[k] for k in order), key=lambda c: -c.get("score", 0))


FILE_URL_RE = re.compile(
    r"\.(pdf|zip|docx?|xlsx?|pptx?|csv|tsv|txt|rtf|rar|7z|gz|tgz|tar|cif|fcf|tiff?|png|jpe?g|gif|svg|eps|"
    r"ai|psd|mp4|mov|avi|webm|mp3|wav|sav|dta|rds|rdata|mat|mzml|mzxml|fasta|fa|h5|hdf5|nc|"
    r"sas7bdat|ipynb|sqlite|npy|npz|pkl|bin)(\?|#|$)",
    re.I,
)

TRACKER_RE = re.compile(
    r"(googletagmanager|google-analytics|sgtm|doubleclick|analytics|scorecardresearch|"
    r"quantserve|adservice|amazon-adsystem|adsystem|casalemedia|crwdcntrl|3lift|"
    r"facebook|connect\.facebook|twitter|linkedin|snapchat|tiktok|bing|baidu|yandex|"
    r"hotjar|clarity\.ms|intercom|zendesk|cookiebot|usercentrics|onetrust|qualtrics|"
    r"newrelic|sentry|datadog|mixpanel|amplitude|segment\.io|fullstory)",
    re.I,
)


def looks_like_file_url(u: str) -> bool:
    return bool(FILE_URL_RE.search(u or ""))


def paper_tokens(paper: Paper) -> list[str]:
    toks: list[str] = []
    if paper.doi:
        tail = paper.doi.split("/")[-1].lower()
        if len(tail) >= 6:
            toks.append(tail)
            toks.append(tail.replace("_", "-"))
            toks.append(tail.replace("-", "_"))
    if paper.pmcid:
        toks.append(paper.pmcid.lower())
    if getattr(paper, "pii", ""):
        toks.append(paper.pii.lower())
    return toks


def belongs_to_paper(url: str, paper: Paper) -> bool:
    toks = paper_tokens(paper)
    if not toks:
        return True
    low = urllib.parse.unquote(url or "").lower()
    return any(t in low for t in toks)


ANY_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s?&#\"'<>]+", re.I)

PUBLISHER_CDN = (
    "springernature.com", "static-content.springer.com", "media.springernature.com",
    "els-cdn.com", "ars.els-cdn.com", "elsevier.com", "sciencedirect.com", "sciencedirectassets.com",
    "cell.com", "thelancet.com", "wiley.com", "onlinelibrary.wiley.com",
    "acs.org", "pubs.acs.org", "rsc.org", "pubs.rsc.org", "nature.com", "science.org",
    "pnas.org", "oup.com", "academic.oup.com", "cambridge.org",
    "tandfonline.com", "taylorandfrancis.com", "sagepub.com", "mdpi.com",
    "frontiersin.org", "plos.org", "journals.plos.org", "elifesciences.org",
    "biomedcentral.com", "springeropen.com", "karger.com", "thieme-connect.com",
    "thieme.de", "degruyter.com", "degruyterbrill.com", "brill.com",
    "lww.com", "journals.lww.com", "links.lww.com", "embopress.org", "rupress.org",
    "cshlp.org", "biologists.com", "journals.biologists.com", "jci.org",
    "liebertpub.com", "emerald.com", "iospress.com", "edpsciences.org", "aanda.org",
    "microbiologyresearch.org", "royalsocietypublishing.org", "iucr.org",
    "journals.iucr.org", "scripts.iucr.org", "siam.org", "beilstein-journals.org",
    "scichina.com", "engine.scichina.com", "sciopen.com", "researching.cn",
    "opticsjournal.net", "sioc-journal.cn", "mednexus.org", "cmj.org", "cnki.net",
    "jst.go.jp", "jstage.jst.go.jp", "koreascience.kr", "koreamed.org", "csiro.au",
    "scielo.br", "scielo.org", "openedition.org", "hal.science",
    "ieee.org", "ieeexplore.ieee.org", "acm.org", "dl.acm.org",
    "iop.org", "iopscience.iop.org", "media.iop.org", "aip.org", "pubs.aip.org",
    "aps.org", "link.aps.org", "journals.aps.org", "copernicus.org",
    "hindawi.com", "peerj.com", "f1000research.com",
    # repositories
    "figshare.com", "ndownloader.figshare.com", "dryad.org", "datadryad.org",
    "zenodo.org", "osf.io", "mendeley.com", "data.mendeley.com",
    "dataverse.harvard.edu", "ebi.ac.uk", "github.com", "raw.githubusercontent.com",
    "protocols.io", "biorxiv.org", "medrxiv.org", "chemrxiv.org",
    "researchsquare.com", "assets.researchsquare.com", "assets-eu.researchsquare.com",
    "preprints.org", "arxiv.org", "europepmc.org", "nih.gov",
    "pmc.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov", "pmc-oa-opendata.s3.amazonaws.com",
)


def _host_of(u: str) -> str:
    try:
        return (urllib.parse.urlparse(u).hostname or "").lower()
    except Exception:
        return ""


def _same_site(u: str, page_url: str) -> bool:
    h, ph = _host_of(u), _host_of(page_url)
    if not h or not ph:
        return False
    if h == ph or h.endswith("." + ph) or ph.endswith("." + h):
        return True
    if any(h == r or h.endswith("." + r) for r in rules.REPOSITORY_HOSTS):
        return True
    return any(h == c or h.endswith("." + c) for c in PUBLISHER_CDN) and any(
        ph == c or ph.endswith("." + c) for c in PUBLISHER_CDN
    )


def filter_candidates(cands: list[dict], paper: Paper, page_url: str, signals: dict | None = None) -> list[dict]:
    """Drop candidates that are clearly not this article's SI."""
    base = (page_url or "").split("#")[0].rstrip("/")
    main_pdf = ((signals or {}).get("mainPdfUrl") or "").split("#")[0].rstrip("/")
    own = {t.lower() for t in paper_tokens(paper)}
    our_doi = (paper.doi or "").lower()
    out = []
    for c in cands:
        u = c.get("url") or ""
        if not u:
            out.append(c)
            continue
        u_no_hash = u.split("#")[0].rstrip("/")
        if "#" in u and u_no_hash == base:
            continue
        if main_pdf and u_no_hash == main_pdf:
            continue
        if resolvers.ARTIFACT_EXCLUDE_RE.search(u) or resolvers.ARTIFACT_EXCLUDE_RE.search(c.get("text") or ""):
            continue

        low = urllib.parse.unquote(u).lower()
        # Allow legitimate third-party repository DOIs (10.6084/m9.figshare..., 10.5281/zenodo..., 10.5061/dryad...)
        is_repo_link = resolvers.is_repository_landing(u) or any(
            pfx in low for pfx in resolvers.REPO_DOI_PREFIXES
        )
        foreign = False
        if not is_repo_link:
            for m in ANY_DOI_RE.finditer(low):
                emb = m.group(0).rstrip(".,;)")
                if not emb:
                    continue
                if our_doi and (emb.startswith(our_doi) or our_doi.startswith(emb)):
                    continue
                tail = emb.split("/")[-1]
                if own and (tail in own or any(o in emb for o in own)):
                    continue
                foreign = True
                break
        if foreign:
            continue

        if own and not is_repo_link and not _same_site(u, page_url) and not looks_like_file_url(u):
            if not any(o in low for o in own):
                continue
        out.append(c)
    return out


def verify_page_owns_paper(signals: dict, paper: Paper) -> tuple[bool, str]:
    """Fail-closed check: reject a browser page whose metadata DOI contradicts *paper.doi*."""
    if not paper.doi or not signals:
        return True, "ok"
    want = re.sub(r"^(10\.\d{4,9})_", r"\1/", paper.doi.strip().lower())
    raw_pdoi = urllib.parse.unquote(str(signals.get("pageDoi") or "")).strip().lower()
    raw_pdoi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", raw_pdoi).rstrip(".,;/ ")
    raw_pdoi = re.sub(r"^(10\.\d{4,9})_", r"\1/", raw_pdoi)
    if raw_pdoi.startswith("10."):
        if not (raw_pdoi.startswith(want) or want.startswith(raw_pdoi)):
            return False, f"page citation_doi ({raw_pdoi}) != target DOI ({want})"
    return True, "ok"


def click_si_tabs(page, url_hint: str = "") -> tuple[list[str], list[dict]]:
    rule = rules.rule_for(url_hint or page.url)
    clicked: list[str] = []
    extras: list[dict] = []

    for label in rule.get("tabs", []):
        done = False
        locators = [
            page.get_by_role("tab", name=re.compile(re.escape(label), re.I)),
            page.get_by_role("button", name=re.compile(re.escape(label), re.I)),
            page.locator(f"summary:has-text('{label}')"),
            page.locator(f"a:has-text('{label}')"),
            page.locator(f"li:has-text('{label}')"),
        ]
        for loc in locators:
            if done:
                break
            try:
                if not loc.count() or not loc.first.is_visible():
                    continue
                el = loc.first
                href = ""
                try:
                    href = el.get_attribute("href") or ""
                except Exception:
                    pass
                if href and not href.startswith("#") and not href.lower().startswith("javascript"):
                    absolute = urllib.parse.urljoin(page.url, href)
                    if looks_like_file_url(absolute) or rules.SI_URL_RE.search(absolute):
                        extras.append({"url": absolute, "text": label, "section": label,
                                       "score": 420, "kind": "tab-link", "id": None})
                        clicked.append(f"{label}(link)")
                        done = True
                        continue
                before = page.url
                el.click(timeout=4000)
                page.wait_for_timeout(1100)
                after = page.url
                if after != before and looks_like_file_url(after):
                    extras.append({"url": after, "text": label, "section": label,
                                   "score": 460, "kind": "tab-nav", "id": None})
                    clicked.append(f"{label}(nav->file)")
                    try:
                        page.go_back(wait_until="domcontentloaded", timeout=45000)
                        page.wait_for_timeout(1200)
                    except Exception:
                        pass
                else:
                    clicked.append(label)
                done = True
            except Exception:
                continue
    return clicked, extras


# --------------------------------------------------------------------------- #
# 4. fetch + Tier-3 Repository Landing-Page Expander
# --------------------------------------------------------------------------- #

CHALLENGE_HTML_MARKERS = (
    "just a moment", "access denied", "403 forbidden", "attention required",
    "verify you are human", "cf-browser-verification", "checking your browser",
    "enable javascript and cookies", "请稍候", "人机验证", "request blocked",
)


def is_error_html(body: bytes, ctype: str) -> bool:
    if not is_html(body, ctype):
        return False
    head = body[:6000].decode("utf-8", "replace").lower()
    if any(m in head for m in CHALLENGE_HTML_MARKERS):
        return True
    return len(body) < 1200


def magic_ok(body: bytes, ext: str) -> bool:
    if not body:
        return False
    if ext == ".pdf":
        return body[:4] == b"%PDF"
    if ext in (".zip", ".docx", ".xlsx", ".pptx"):
        return body[:2] == b"PK"
    if ext in (".doc", ".xls", ".ppt"):
        return body[:4] == b"\xd0\xcf\x11\xe0"
    if ext in (".gz", ".tgz"):
        return body[:2] == b"\x1f\x8b"
    if ext == ".png":
        return body[:8] == b"\x89PNG\r\n\x1a\n"
    if ext in (".jpg", ".jpeg"):
        return body[:3] == b"\xff\xd8\xff"
    return True


PAGE_FETCH_JS = r"""
async (url) => {
  try {
    const r = await fetch(url, {credentials: 'include', redirect: 'follow'});
    const ctype = r.headers.get('content-type') || '';
    const cd = r.headers.get('content-disposition') || '';
    if (!r.ok) return {status: r.status, ctype: ctype};
    const buf = await r.arrayBuffer();
    if (buf.byteLength > 90 * 1024 * 1024) {
      return {status: r.status, ctype: ctype, cd: cd, tooBig: true, size: buf.byteLength};
    }
    const u = new Uint8Array(buf);
    let s = '';
    const C = 0x8000;
    for (let i = 0; i < u.length; i += C) {
      s += String.fromCharCode.apply(null, u.subarray(i, i + C));
    }
    return {status: r.status, ctype: ctype, cd: cd, url: r.url, b64: btoa(s)};
  } catch (e) {
    return {error: String(e)};
  }
}
"""


def page_fetch(page, url: str) -> dict:
    if page is None:
        return {}
    try:
        res = page.evaluate(PAGE_FETCH_JS, url)
    except Exception as e:
        log(f"    page-fetch failed: {e}", "warn")
        return {}
    if not isinstance(res, dict) or res.get("error") or res.get("tooBig"):
        return {}
    b64 = res.get("b64") or ""
    try:
        body = base64.b64decode(b64) if b64 else b""
    except Exception:
        body = b""
    return {
        "status": res.get("status", 0),
        "ctype": res.get("ctype", ""),
        "cd": res.get("cd", ""),
        "body": body,
        "final_url": res.get("url") or url,
    }


def _get_bytes(ctx, page, url: str, headers: dict, timeout: int = 90000) -> dict:
    out = {"status": 0, "body": b"", "ctype": "", "cd": "", "via": "request", "final_url": url}
    if ctx is not None:
        try:
            r = ctx.request.get(url, headers=headers, timeout=timeout, fail_on_status_code=False)
            out.update(status=r.status, body=r.body(),
                       ctype=r.headers.get("content-type", ""),
                       cd=r.headers.get("content-disposition", ""),
                       final_url=r.url or url)
        except Exception as e:
            log(f"    request error: {type(e).__name__}", "warn")

    if out["body"] and out["status"] < 400 and not is_error_html(out["body"], out["ctype"]):
        return out
    if out["body"] and is_error_html(out["body"], out["ctype"]):
        log("    blocked (challenge HTML) - retrying through page context", "warn")

    pf = page_fetch(page, url)
    if pf.get("body") and not is_error_html(pf["body"], pf.get("ctype", "")):
        return {
            "status": pf.get("status", 200), "body": pf["body"],
            "ctype": pf.get("ctype", ""), "cd": pf.get("cd", ""),
            "via": "page", "final_url": pf.get("final_url") or url,
        }

    # Final fallback: HTTP/1.1 curl / curl_cffi (rescues cross-origin CDN links like links.lww.com / ars.els-cdn.com)
    c_code, c_body, c_hdrs = resolvers.robust_http_get(url, timeout=max(20, timeout // 1000), headers=headers)
    if c_code in (200, 206) and c_body and not is_error_html(c_body, c_hdrs.get("content-type", "")):
        return {
            "status": c_code, "body": c_body,
            "ctype": c_hdrs.get("content-type", ""), "cd": c_hdrs.get("content-disposition", ""),
            "via": "curl", "final_url": c_hdrs.get("_final_url") or url,
        }
    return out


def parse_content_disposition(cd: str) -> str:
    if not cd:
        return ""
    m = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", cd)
    if m:
        return urllib.parse.unquote(m.group(1).strip().strip('"'))
    m = re.search(r'filename\s*=\s*"?([^";]+)"?', cd)
    if m:
        return m.group(1).strip()
    return ""


def safe_name(name: str, fallback: str) -> str:
    name = unicodedata.normalize("NFKC", name or "").strip()
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", name)
    name = re.sub(r"\s+", " ", name).strip(" ._")
    if not name or len(name) > 160:
        name = fallback
    return name


def sniff_ext(body: bytes, ctype: str, url: str) -> str:
    ctype = (ctype or "").split(";")[0].strip().lower()
    url_ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
    if body[:4] == b"%PDF":
        return ".pdf"
    if body[:2] == b"PK":
        if url_ext in (".docx", ".xlsx", ".pptx", ".zip"):
            return url_ext
        if ctype in FILE_CTYPES and FILE_CTYPES[ctype] in (".docx", ".xlsx", ".pptx", ".zip"):
            return FILE_CTYPES[ctype]
        return ".zip"
    if body[:4] == b"\xd0\xcf\x11\xe0":
        return ".doc" if ctype == "application/msword" else ".xls"
    if body[:2] == b"\x1f\x8b":
        return ".tar.gz" if url.lower().endswith(".tar.gz") else (url_ext or ".gz")
    if ctype in FILE_CTYPES and FILE_CTYPES[ctype] != ".bin":
        return FILE_CTYPES[ctype]
    if url_ext and len(url_ext) <= 7:
        return url_ext
    return ".bin"


def is_html(body: bytes, ctype: str) -> bool:
    ct = (ctype or "").lower()
    if "text/html" in ct or "application/xhtml" in ct:
        return True
    head = body[:400].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html")


HTML_LINK_RE = re.compile(
    r"""href\s*=\s*["']([^"']+\.(?:pdf|zip|docx?|xlsx?|csv|tsv|txt|cif|tiff?|sav|dta|mp4|mov)(?:\?[^"']*)?)["']"""
    r"""|href\s*=\s*["']([^"']*(?:article-supplement|downloadSupplement|suppl_file|suppdata|_si_0\d|MOESM|mmc\d|/_supplement/|/cms/attachment/)[^"']*)["']""",
    re.I,
)
HTML_META_RE = re.compile(r"""content\s*=\s*["']\s*\d+\s*;\s*url=([^"']+)["']""", re.I)


def save_bytes(dest: Path, filename: str, body: bytes, out_dir: Path) -> tuple[Path, bool]:
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / filename
    if path.exists():
        try:
            if path.stat().st_size == len(body):
                return path, True
        except OSError:
            pass
        stem, ext = os.path.splitext(filename)
        i = 2
        while (dest / f"{stem}_{i}{ext}").exists():
            i += 1
        path = dest / f"{stem}_{i}{ext}"
    path.write_bytes(body)
    return path, False


def decode_wrapped_url(url: str) -> str:
    if not url:
        return url
    m = re.search(r"elifesciences\.org/download/([A-Za-z0-9+/=_\-]+)", url)
    if m:
        token = m.group(1)
        pad = "=" * (-len(token) % 4)
        for enc in (token + pad, token.replace("-", "+").replace("_", "/") + pad):
            try:
                dec = base64.b64decode(enc).decode("utf-8", "strict")
                if dec.startswith("http"):
                    return dec
            except Exception:
                continue
    q = urllib.parse.urlparse(url)
    if q.query:
        params = urllib.parse.parse_qs(q.query)
        for key in ("u", "url", "target", "redirect", "link"):
            val = (params.get(key) or [""])[0]
            if val.startswith("http"):
                return val
    return url


def fetch_candidate(ctx, page, cand: dict, dest: Path, page_url: str, timeout: int = 90000) -> dict:
    """Fetch one SI candidate (or expand if it points to a third-party repository)."""
    url = cand.get("url") or ""
    rec = {
        "url": url, "text": cand.get("text", ""), "score": cand.get("score", 0),
        "kind": cand.get("kind", ""), "ok": False, "file": "", "bytes": 0,
        "sha256": "", "ctype": "", "note": "",
    }
    if not url:
        rec["note"] = "no url (clickable tab only)"
        return rec

    decoded = decode_wrapped_url(url)
    if decoded != url:
        rec["note"] = f"unwrapped -> {decoded[:90]}"
        url = decoded
        rec["url"] = url

    # Tier-3 Repository Expander: turn Figshare/Zenodo/Dryad/OSF/Mendeley/Dataverse/BioStudies
    # landing pages into direct file downloads via their official REST APIs!
    if resolvers.is_repository_landing(url):
        expanded = resolvers.expand_repository_target(url)
        if expanded:
            dl = resolvers.download_resolved_items(expanded, dest, max_files=6)
            if dl:
                first = dl[0]
                first["extra_files"] = dl[1:]
                return first

    if "#" in url and url.split("#")[0].rstrip("/") == (page_url or "").split("#")[0].rstrip("/"):
        rec["note"] = "in-page anchor, skipped"
        return rec

    headers = {
        "Referer": page_url,
        "Accept": "application/pdf,application/zip,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    got = _get_bytes(ctx, page, url, headers, timeout)
    body, ctype, status, cd = got["body"], got["ctype"], got["status"], got["cd"]
    final_u = got.get("final_url") or url
    if got.get("via") in ("page", "curl"):
        rec["note"] = f"{got['via']}-fetch"

    # If redirected to a repository landing page (e.g. Science /doi/suppl/... -> figshare.com/articles/...)
    if resolvers.is_repository_landing(final_u):
        expanded = resolvers.expand_repository_target(final_u)
        if expanded:
            dl = resolvers.download_resolved_items(expanded, dest, max_files=6)
            if dl:
                first = dl[0]
                first["extra_files"] = dl[1:]
                return first

    hops = 0
    while body and is_html(body, ctype) and not is_error_html(body, ctype) and hops < 2:
        html = body.decode("utf-8", "replace")
        nxt = ""
        m = HTML_META_RE.search(html)
        if m:
            nxt = m.group(1)
        if not nxt:
            links = []
            for mm in HTML_LINK_RE.finditer(html):
                u = mm.group(1) or mm.group(2) or ""
                if u:
                    links.append(u)
            si_links = [l for l in links if rules.SI_URL_RE.search(l)] or links
            nxt = si_links[0] if si_links else ""
        if not nxt:
            break
        nxt_url = urllib.parse.urljoin(final_u, nxt)
        if resolvers.is_repository_landing(nxt_url):
            expanded = resolvers.expand_repository_target(nxt_url)
            if expanded:
                dl = resolvers.download_resolved_items(expanded, dest, max_files=6)
                if dl:
                    first = dl[0]
                    first["extra_files"] = dl[1:]
                    return first
        log(f"    following landing page -> {nxt_url[:100]}", "warn")
        rec["note"] = (rec["note"] + f" | hop -> {nxt_url[:80]}").strip(" |")
        hops += 1
        got = _get_bytes(ctx, page, nxt_url, {**headers, "Referer": final_u}, timeout)
        body, ctype, status, cd = got["body"], got["ctype"], got["status"], got["cd"]
        final_u = got.get("final_url") or nxt_url
        url = nxt_url
        rec["url"] = url

    if body and is_error_html(body, ctype):
        rec["note"] = (rec["note"] + " | anti-bot/challenge page, not a file").strip(" |")
        return rec
    if status and status >= 400:
        rec["note"] = (rec["note"] + f" | HTTP {status}").strip(" |")
    if not body:
        rec["note"] = (rec["note"] + " | empty body").strip(" |")
        return rec
    if is_html(body, ctype) or body[:200].lstrip().lower().startswith(b"<!doctype"):
        rec["note"] = (rec["note"] + " | served HTML, not a file").strip(" |")
        return rec

    ext = sniff_ext(body, ctype, cd or final_u)
    if not magic_ok(body, ext):
        rec["note"] = (rec["note"] + f" | body is not a valid {ext}").strip(" |")
        return rec
    if ext in (".gif", ".png", ".jpg", ".jpeg", ".webp", ".svg") and len(body) < 8192:
        rec["note"] = (rec["note"] + f" | rejected tiny image thumbnail ({len(body)} bytes)").strip(" |")
        return rec

    name = parse_content_disposition(cd) or os.path.basename(
        urllib.parse.unquote(urllib.parse.urlparse(final_u).path.rstrip("/"))
    )
    if not name or "." not in os.path.basename(name):
        name = f"si{ext}"
    if not os.path.splitext(name)[1]:
        name += ext
    name = safe_name(name, f"si{ext}")

    path, dup = save_bytes(dest, name, body, dest)
    if dup:
        rec["note"] = (rec["note"] + " | already present").strip(" |")
    rec.update(ok=True, file=str(path), bytes=len(body),
               sha256=hashlib.sha256(body).hexdigest(), ctype=ctype.split(";")[0])
    return rec


def navigate_download(page, url: str, dest: Path, filename: str = "si.bin") -> dict | None:
    try:
        page.bring_to_front()
    except Exception:
        pass
    try:
        with page.expect_download(timeout=90000) as dl:
            page.evaluate("u => { window.location.href = u; }", url)
        d = dl.value
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / safe_name(d.suggested_filename or filename, filename)
        d.save_as(str(path))
        body = path.read_bytes()
        if not body or body[:200].lstrip().lower().startswith((b"<!doctype", b"<html")):
            path.unlink(missing_ok=True)
            return None
        return {"url": url, "text": path.name, "kind": "nav-download", "score": 700,
                "ok": True, "file": str(path), "bytes": len(body),
                "sha256": hashlib.sha256(body).hexdigest(), "ctype": "",
                "note": "navigation download"}
    except Exception as e:
        log(f"    navigation download failed: {type(e).__name__}: {str(e)[:120]}", "warn")
        return None


def click_and_capture(page, el_id: str, dest: Path, page_url: str) -> dict | None:
    if not el_id:
        return None
    sel = f'[data-sifetch-id="{el_id}"]'
    try:
        page.bring_to_front()
    except Exception:
        pass
    try:
        with page.expect_download(timeout=45000) as dl:
            page.click(sel, timeout=8000)
        d = dl.value
        dest.mkdir(parents=True, exist_ok=True)
        fname = safe_name(d.suggested_filename or "si", "si.bin")
        path = dest / fname
        d.save_as(str(path))
        body = path.read_bytes()
        if not body or body[:200].lstrip().lower().startswith((b"<!doctype", b"<html")):
            path.unlink(missing_ok=True)
            return None
        log(f"    click-download OK: {path.name} ({len(body)/1024:.0f} KB)")
        return {
            "url": d.url or page_url,
            "text": "", "score": 999, "kind": "click",
            "ok": True, "file": str(path), "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "ctype": "", "note": "click-triggered browser download",
        }
    except PWTimeout:
        pass
    except Exception as e:
        log(f"    click-download failed: {e}", "warn")

    try:
        pages = [p for p in page.context.pages if p is not page]
        for p in pages[-2:]:
            u = p.url
            if not u or u.startswith("about:"):
                continue
            r = page.context.request.get(u, headers={"Referer": page_url}, timeout=60000,
                                         fail_on_status_code=False)
            if r.status == 200 and len(r.body()) > 1024 and not is_html(r.body(), r.headers.get("content-type", "")):
                ext = sniff_ext(r.body(), r.headers.get("content-type", ""), u)
                path = dest / safe_name(f"popup{ext}", f"popup{ext}")
                dest.mkdir(parents=True, exist_ok=True)
                path.write_bytes(r.body())
                return {"url": u, "text": "", "score": 998, "kind": "popup", "ok": True,
                        "file": str(path), "bytes": len(r.body()),
                        "sha256": hashlib.sha256(r.body()).hexdigest(),
                        "ctype": "", "note": "captured from popup"}
    except Exception:
        pass
    return None


# --------------------------------------------------------------------------- #
# 5. Tier-0 Pre-Pass + Per-Paper Drivers
# --------------------------------------------------------------------------- #

def try_tier0_prepass(paper: Paper, args, run_dir: Path) -> dict | None:
    """Attempt zero-browser API/CDN/S3/Repository channels before launching any browser."""
    dest = run_dir / paper.slug
    if getattr(args, "epmc", "auto") == "first" and paper.pmcid:
        dest.mkdir(parents=True, exist_ok=True)
        files = epmc_supplementary(paper, dest, timeout=args.epmc_timeout, attempts=args.epmc_attempts)
        if files:
            rec = {
                "input": paper.raw, "doi": paper.doi, "pmcid": paper.pmcid, "pmid": paper.pmid,
                "title": paper.title, "journal": paper.journal, "publisher": paper.publisher,
                "url": paper.url, "status": "ok:epmc", "candidates": [],
                "files": [{"ok": True, "file": str(f), "bytes": f.stat().st_size,
                           "kind": "epmc", "note": "europepmc zip"} for f in files],
                "notes": ["resolved via Europe PMC bulk zip"],
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "backend": "tier0",
            }
            return rec

    if frontiers_article_id(paper.doi):
        dest.mkdir(parents=True, exist_ok=True)
        files = frontiers_supplementary(paper, dest)
        if files:
            return {
                "input": paper.raw, "doi": paper.doi, "pmcid": paper.pmcid, "pmid": paper.pmid,
                "title": paper.title, "journal": paper.journal, "publisher": paper.publisher,
                "url": paper.url, "status": "ok:frontiers", "candidates": [],
                "files": files, "notes": ["resolved via Frontiers v4 API"],
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "backend": "tier0",
            }

    if getattr(args, "tier0", "auto") == "off":
        return None

    files, tag = resolvers.resolve_and_fetch_tier0(
        paper,
        dest,
        max_files=args.max_files,
        crossref_msg=paper.crossref or None,
        webvpn_gateway=getattr(args, "webvpn_gateway", ""),
        webvpn_ticket=getattr(args, "webvpn_ticket", ""),
        log_fn=log,
    )
    if not files:
        return None

    if getattr(args, "unzip", False):
        for f in files:
            fp = f.get("file")
            if fp:
                unzip_recursive(fp)

    return {
        "input": paper.raw, "doi": paper.doi, "pmcid": paper.pmcid, "pmid": paper.pmid,
        "title": paper.title, "journal": paper.journal, "publisher": paper.publisher,
        "url": paper.url, "status": tag or "ok:tier0", "candidates": [],
        "files": files, "notes": [f"zero-browser Tier 0 hit ({tag})"],
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "backend": "tier0",
    }


def run_paper(ctx, paper: Paper, args, run_dir: Path, store=None) -> dict:
    pre = try_tier0_prepass(paper, args, run_dir)
    if pre is not None:
        return pre

    dest = run_dir / paper.slug
    dest.mkdir(parents=True, exist_ok=True)
    rec = {
        "input": paper.raw, "doi": paper.doi, "pmcid": paper.pmcid, "pmid": paper.pmid,
        "title": paper.title, "journal": paper.journal, "publisher": paper.publisher,
        "url": paper.url, "status": "start", "candidates": [], "files": [], "notes": [],
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }

    if looks_like_file_url(paper.url) and not paper.url.startswith("https://doi.org/"):
        got = fetch_candidate(
            ctx, None,
            {"url": paper.url, "text": "direct input", "score": 999, "kind": "direct"},
            dest, paper.url,
        )
        rec["files"] = [got]
        rec["status"] = "ok:direct" if got["ok"] else "error"
        return rec

    page = None
    try:
        page = ctx.new_page()
        page.set_default_timeout(60000)
        net_files: list[str] = []

        def _on_response(resp):
            try:
                ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                u = resp.url or ""
                if ct not in FILE_CTYPES or ct == "application/octet-stream":
                    return
                if TRACKER_RE.search(u):
                    return
                if re.search(r"verify_bg|captcha|loding|loading|spinner|favicon|logo|avatar|banner|/img[_-]?\d+\.(?:png|jpe?g|gif)", u, re.I):
                    return
                if ct.startswith("image/") and not rules.SI_URL_RE.search(u):
                    return
                if not rules.SI_URL_RE.search(u):
                    return
                net_files.append(u)
            except Exception:
                pass

        page.on("response", _on_response)
        resp = page.goto(paper.url, wait_until="domcontentloaded", timeout=75000)
        if resp and resp.status >= 400:
            rec["notes"].append(f"landing HTTP {resp.status}")
            if resp.status in (403, 429, 503):
                log(f"  !! landing HTTP {resp.status} - will fail over if DOM is blocked", "warn")
        page.wait_for_timeout(1600)
        dismiss_consent(page)

        if args.human_wait > 0:
            hv = human_check.handle_playwright(
                page, args.human_wait, headful=bool(getattr(args, "headful", False))
            )
            if hv.get("needed"):
                rec["notes"].append(f"human-verification: {json.dumps(hv, ensure_ascii=False)}")

        alive = wait_for_challenge(page, args.challenge_wait)
        if not alive:
            rec["notes"].append("challenge on article page - warming up site root then retrying")
            if warm_up_and_retry(page, paper.url, args):
                rec["notes"].append("challenge cleared after warm-up")
            else:
                rec["notes"].append("still challenged after warm-up")

        if args.dump_html:
            (dest / "page.html").write_text(page.content(), encoding="utf-8")
            page.screenshot(path=str(dest / "page.png"), full_page=False)

        learned = store.selectors_for(page.url) if store else []
        data1 = extract(page, page.url, args.max_candidates, learned=learned)
        signals = data1.get("signals", {})

        ok_owner, owner_msg = verify_page_owns_paper(signals, paper)
        if not ok_owner:
            rec["status"] = "error"
            rec["notes"].append(f"aborted extraction due to page DOI mismatch: {owner_msg}")
            return rec

        clicked, tab_extras = click_si_tabs(page, page.url)
        if clicked:
            rec["notes"].append("clicked tabs: " + ", ".join(clicked))
            page.wait_for_timeout(1000)

        data2 = extract(page, page.url, args.max_candidates, learned=learned) if clicked else {"candidates": []}
        net_cands = [
            {"url": u, "text": "network", "section": "", "score": 90, "kind": "net", "id": None}
            for u in dict.fromkeys(net_files)
            if belongs_to_paper(u, paper)
        ]
        handle_cands = [
            {"url": u, "text": os.path.basename(u), "section": "DOI Handle Registry", "score": 590, "kind": "doi-handle", "id": None}
            for u in (getattr(paper, "handle_si_urls", None) or [])
        ]
        cands = merge_cands(
            handle_cands, tab_extras, data2.get("candidates", []), data1.get("candidates", []), net_cands
        )
        for c in cands:
            if c.get("url"):
                c["url"] = decode_wrapped_url(c["url"])
        cands = filter_candidates(cands, paper, page.url, signals=signals)
        rec["notes"].append(f"signals: {json.dumps(signals, ensure_ascii=False)[:600]}")

        if not cands and args.ai:
            import ai_fallback

            ai_cands = ai_fallback.explore(ctx, page, paper, args)
            cands = filter_candidates(merge_cands(ai_cands, cands), paper, page.url, signals=signals)

        if signals.get("challenge"):
            cands = []

        rec["candidates"] = cands[: args.max_candidates]

        n_ok = 0
        for cand in cands:
            if n_ok >= args.max_files:
                break
            if not cand.get("url"):
                continue
            log(f"  [{cand['score']:>3}] {cand.get('kind','?'):<8} {cand['url'][:108]}")
            got = fetch_candidate(ctx, page, cand, dest, page.url)
            extras = got.pop("extra_files", [])
            got["text"] = got.get("text") or cand.get("text", "")
            rec["files"].append(got)
            if got["ok"]:
                n_ok += 1
            for ef in extras:
                if n_ok >= args.max_files:
                    break
                rec["files"].append(ef)
                if ef.get("ok"):
                    n_ok += 1
            time.sleep(max(0.0, args.delay))

        if n_ok == 0:
            for cand in cands[:4]:
                u = cand.get("url") or ""
                if not u:
                    continue
                got = navigate_download(page, u, dest, "si.bin")
                if got:
                    rec["files"].append(got)
                    n_ok += 1
                    break
        if n_ok == 0:
            for cand in cands[:8]:
                if not cand.get("id"):
                    continue
                got = click_and_capture(page, cand["id"], dest, page.url)
                if got:
                    rec["files"].append(got)
                    n_ok += 1
                    break

        if n_ok == 0 and args.epmc in ("auto", "first") and paper.pmcid:
            rescue = try_epmc_rescue(paper, dest, args)
            if rescue:
                rec["files"].extend(rescue)
                n_ok += len([x for x in rescue if x.get("ok")])

        if n_ok == 0:
            (dest / "page.html").write_text(page.content(), encoding="utf-8")
            try:
                page.screenshot(path=str(dest / "page.png"))
            except Exception:
                pass
            rec["notes"].append("no SI captured; saved page.html/page.png for triage")

        if n_ok:
            rec["status"] = "ok"
            if store is not None:
                platform = rules.rule_for(page.url).get("platform", "")
                store.record_success(page.url, platform, rec["candidates"], rec["files"],
                                     "playwright", doi=paper.doi)
        elif signals.get("challenge"):
            rec["status"] = "blocked"
        elif any(c.get("url") for c in cands):
            links = [c["url"] for c in cands if c.get("url")]
            (dest / "si_links.txt").write_text("\n".join(links) + "\n", encoding="utf-8")
            rec["status"] = "discovered"
            rec["notes"].append(f"{len(links)} SI link(s) saved to si_links.txt")
        elif signals.get("paywalled"):
            rec["status"] = "paywalled"
        else:
            rec["status"] = "empty"
    except Exception as e:
        rec["status"] = "error"
        rec["notes"].append(f"{type(e).__name__}: {e}")
        log(f"  paper failed: {e}", "error")
    finally:
        if page is not None:
            try:
                page.close()
            except Exception:
                pass

    if args.unzip:
        for f in rec["files"]:
            p = f.get("file")
            if p:
                unzip_recursive(p)

    return rec


def unzip_recursive(path: str | Path, depth: int = 2) -> list[Path]:
    """Extract `.zip` (including zip-in-zip), `.tar.gz`, `.tgz`, `.tar`, and `.gz`."""
    p = Path(path)
    if not p.is_file():
        return []
    low = p.name.lower()
    out: list[Path] = []

    if low.endswith(".zip"):
        base = p.parent / (p.stem + "_unzipped")
        try:
            with zipfile.ZipFile(p) as zf:
                zf.extractall(base)
            out.append(base)
        except Exception:
            return out
        if depth > 1:
            for inner in list(base.rglob("*.zip"))[:20]:
                try:
                    with zipfile.ZipFile(inner) as zf2:
                        nested = inner.parent / (inner.stem + "_nested")
                        zf2.extractall(nested)
                        out.append(nested)
                except Exception:
                    continue
        return out

    if low.endswith((".tar.gz", ".tgz", ".tar")):
        stem = re.sub(r"\.(?:tar\.gz|tgz|tar)$", "", p.name, flags=re.I)
        base = p.parent / (stem + "_unzipped")
        try:
            with tarfile.open(p, "r:*") as tf:
                base.mkdir(parents=True, exist_ok=True)
                base_resolved = base.resolve()
                for m in tf.getmembers():
                    target = (base / m.name).resolve()
                    if str(target).startswith(str(base_resolved)):
                        tf.extract(m, base)
            out.append(base)
        except Exception:
            return out
        return out

    if low.endswith(".gz") and not low.endswith(".tar.gz"):
        target = p.parent / p.name[:-3]
        if not target.exists():
            try:
                with gzip.open(p, "rb") as gzf:
                    target.write_bytes(gzf.read())
                out.append(target)
            except Exception:
                pass
    return out


def parse_pmc_bin_links(html: str, base: str = "https://pmc.ncbi.nlm.nih.gov") -> list[str]:
    hrefs = re.findall(r'href="([^"]*/bin/[^"]+)"', html or "")
    hrefs += re.findall(
        r'href="([^"]*supplementary[^"]*\.(?:pdf|zip|docx?|xlsx?|csv))"', html or "", re.I
    )
    out, seen = [], set()
    for href in hrefs:
        u = urllib.parse.urljoin(base, href)
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def pmc_supplementary(paper: Paper, dest: Path, timeout: int = 60) -> list[dict]:
    """Download SI from PMC: AWS S3 bucket first -> NCBI OA tgz -> PMC article page."""
    if not paper.pmcid:
        return []
    # Fast AWS S3 & NCBI OA package first (no JS PoW!)
    s3_items = resolvers.pmc_s3_supplements(paper.pmcid)
    if s3_items:
        dl = resolvers.download_resolved_items(s3_items, dest, max_files=20, timeout=timeout)
        if dl:
            return dl
    tgz = resolvers.ncbi_oa_package_supplements(paper.pmcid, dest, timeout=timeout)
    if tgz:
        return tgz

    page_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{paper.pmcid}/"
    code, body, _ = _http_get(page_url, timeout=timeout)
    if code != 200 or not body:
        return pmc_supplementary_browser(paper.pmcid, dest, timeout=max(timeout, 120))
    html = body.decode("utf-8", "replace")
    hrefs = parse_pmc_bin_links(html, page_url)
    if not hrefs:
        return pmc_supplementary_browser(paper.pmcid, dest, timeout=max(timeout, 120))
    out = []
    dest.mkdir(parents=True, exist_ok=True)
    for url in hrefs:
        name = urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(url).path)) or "si"
        code2, blob, hdrs = _http_get(url, timeout=max(timeout, 90))
        if blob and b"Preparing to download" in blob[:2000]:
            return pmc_supplementary_browser(paper.pmcid, dest, timeout=max(timeout, 120))
        if code2 != 200 or not blob:
            continue
        head = blob[:8].lower().lstrip()
        if head.startswith(b"<!doctype") or head.startswith(b"<html"):
            continue
        ctype = (hdrs.get("Content-Type") or hdrs.get("content-type") or "").split(";")[0]
        ext = sniff_ext(blob, ctype, url)
        if not os.path.splitext(name)[1]:
            name += ext
        path, _ = save_bytes(dest, safe_name(name, f"si{ext}"), blob, dest)
        out.append({
            "url": url, "text": name, "kind": "pmc", "score": 500, "ok": True,
            "file": str(path), "bytes": len(blob),
            "sha256": hashlib.sha256(blob).hexdigest(), "ctype": ctype, "note": "",
        })
        if len(out) >= 20:
            break
    if not out:
        return pmc_supplementary_browser(paper.pmcid, dest, timeout=max(timeout, 120))
    return out


def pmc_supplementary_browser(pmcid: str, dest: Path, timeout: int = 120) -> list[dict]:
    if not pmcid or sync_playwright is None:
        return []
    page_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"
    out: list[dict] = []
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as pw:
            browser = launch_chromium_safe(pw, headless=True)
            ctx = browser.new_context(accept_downloads=True)
            page = ctx.new_page()
            page.goto(page_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1500)
            links = page.eval_on_selector_all(
                "a[href*='/bin/']", "els => els.map(e => e.href).filter(Boolean)"
            )
            seen = set()
            for url in links:
                if url in seen:
                    continue
                seen.add(url)
                name = os.path.basename(urllib.parse.urlparse(url).path) or "si"
                try:
                    with page.expect_download(timeout=60000) as dl:
                        page.evaluate("u => { location.href = u; }", url)
                    d = dl.value
                    path = dest / safe_name(d.suggested_filename or name, name)
                    d.save_as(str(path))
                    blob = path.read_bytes()
                    if not blob or blob[:5].lower() in (b"<html", b"<!doc"):
                        path.unlink(missing_ok=True)
                        continue
                    out.append({"url": url, "text": d.suggested_filename or name,
                                "kind": "pmc", "score": 500, "ok": True,
                                "file": str(path), "bytes": len(blob),
                                "sha256": hashlib.sha256(blob).hexdigest(),
                                "ctype": "", "note": "pmc browser download"})
                except Exception:
                    page.goto(page_url, wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(1000)
                if len(out) >= 10:
                    break
            browser.close()
    except Exception as e:
        log(f"  pmc browser rescue failed: {e}", "warn")
    return out


def try_epmc_rescue(paper: Paper, dest: Path, args) -> list[dict]:
    if getattr(args, "epmc", "auto") == "off" or not paper.pmcid:
        return []
    if getattr(paper, "has_suppl", "") and paper.has_suppl.upper() != "Y":
        return []
    pmc = pmc_supplementary(paper, dest, timeout=getattr(args, "epmc_timeout", 60))
    if pmc:
        return pmc
    files = epmc_supplementary(
        paper, dest,
        timeout=getattr(args, "epmc_timeout", 90),
        attempts=1,
    )
    return [{"ok": True, "file": str(f), "bytes": f.stat().st_size, "kind": "epmc", "note": "europepmc zip"}
            for f in files]


def run_paper_kimi(sess, paper: Paper, args, run_dir: Path, store=None) -> dict:
    """Drive the user's real browser via Kimi WebBridge (after Tier-0 fast check)."""
    pre = try_tier0_prepass(paper, args, run_dir)
    if pre is not None:
        return pre

    dest = run_dir / paper.slug
    dest.mkdir(parents=True, exist_ok=True)
    rec = {
        "input": paper.raw, "doi": paper.doi, "pmcid": paper.pmcid, "pmid": paper.pmid,
        "title": paper.title, "journal": paper.journal, "publisher": paper.publisher,
        "url": paper.url, "status": "start", "candidates": [], "files": [], "notes": [],
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "backend": "kimi-webbridge",
    }

    try:
        sess.call("close_session", {}, timeout=15, retries=1)
    except Exception:
        pass

    cached = (store.urls_for(paper.doi) if (store and getattr(args, "kimi_cache", False)) else [])
    if cached:
        log(f"  cache: {len(cached)} validated SI URL(s) for {paper.doi}", "warn")
        hits = []
        for url in cached[:5]:
            got = sess.download_via_navigation(
                url, dest, timeout=120,
                download_dir=getattr(args, "kimi_download_dir", None),
            )
            if not got.get("ok"):
                continue
            path = Path(got["file"])
            head = path.read_bytes()[:512].lstrip().lower()
            if head.startswith((b"<!doctype", b"<html")):
                path.unlink(missing_ok=True)
                continue
            hits.append({"url": url, "text": path.name, "kind": "cache", "score": 600,
                         "ok": True, "file": str(path), "bytes": path.stat().st_size,
                         "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                         "ctype": "", "note": "cached DOI URL"})
        if hits:
            rec["files"] = hits
            rec["status"] = "ok:cache"
            return rec

    if looks_like_file_url(paper.url) and not paper.url.startswith("https://doi.org/"):
        dl = resolvers.download_resolved_items(
            [{"url": paper.url, "name": "", "source": "direct"}], dest, max_files=1
        )
        if dl:
            rec["files"] = dl
            rec["status"] = "ok:direct"
            return rec

    try:
        opened = sess.open_url(
            paper.url, wait=max(args.challenge_wait, 60),
            title_hint=paper.title, doi=paper.doi, pii=paper.pii,
        )
        if not opened:
            time.sleep(3)
            opened = sess.open_url(
                paper.url, wait=max(args.challenge_wait, 90),
                title_hint=paper.title, doi=paper.doi, pii=paper.pii,
            )
        if not opened:
            rec["notes"].append("real browser could not open or verify the article tab")
            rescue = try_epmc_rescue(paper, dest, args)
            if rescue:
                rec["files"] = rescue
                rec["status"] = "ok:epmc"
                rec["notes"].append("rescued by PMC/Europe PMC")
                return rec
            rec["status"] = "blocked"
            return rec

        if args.human_wait > 0:
            hv = human_check.handle_kimi(sess, args.human_wait)
            if hv.get("needed"):
                rec["notes"].append(f"human-verification: {json.dumps(hv, ensure_ascii=False)}")
        if not sess.wait_clear(max(args.challenge_wait, 30)):
            rec["notes"].append("challenge did not clear in user's browser")
            rescue = try_epmc_rescue(paper, dest, args)
            if rescue:
                rec["files"] = rescue
                rec["status"] = "ok:epmc"
                return rec
            rec["status"] = "blocked"
            return rec

        time.sleep(2)
        landed = sess.evaluate("(() => location.href)()") or paper.url
        rec["notes"].append(f"landed: {landed}")
        if str(landed).startswith("chrome-error://") or "chrome-error" in str(landed):
            rescue = try_epmc_rescue(paper, dest, args)
            if rescue:
                rec["files"] = rescue
                rec["status"] = "ok:pmc"
                return rec
            rec["status"] = "blocked"
            return rec

        # Re-verify tab identity after redirects settle
        ok_tab, why_tab = sess.verify_tab_identity(doi=paper.doi, pii=paper.pii)
        if not ok_tab:
            rec["status"] = "error"
            rec["notes"].append(f"aborted polluted tab: {why_tab}")
            return rec

        sess.evaluate("(() => { window.scrollTo(0, document.body.scrollHeight); return 1; })()")
        time.sleep(1.5)
        sess.evaluate("(() => { window.scrollTo(0, 0); return 1; })()")
        time.sleep(0.8)
        for label in rules.rule_for(str(landed)).get("tabs", [])[:5]:
            clicked = sess.evaluate(
                "(() => { const t = %s.toLowerCase();"
                " const nodes = Array.from(document.querySelectorAll('a,button,[role=tab],summary,li,span'));"
                " const el = nodes.find(e => (e.innerText||'').trim().toLowerCase() === t)"
                "   || nodes.find(e => { const x=(e.innerText||'').trim().toLowerCase(); return x.startsWith(t) && x.length < t.length + 14; });"
                " if (el) { el.click(); return 'clicked'; } return 'none'; })()" % json.dumps(label)
            )
            if clicked == "clicked":
                rec["notes"].append(f"clicked tab: {label}")
                time.sleep(2.5)
                sess.ensure_ready(timeout=12)
                break

        learned = store.selectors_for(str(landed)) if store else []
        data = sess.extract(rules.selectors_for(str(landed)), args.max_candidates,
                            learned=learned, lite=True)
        signals = data.get("signals", {})

        # IEEE Xplore hosts Supplemental Items on a dedicated `/document/{arnum}/media` subroute
        m_ieee = re.match(r"^(https?://ieeexplore\.ieee\.org/document/\d+)/?$", str(landed).split("?")[0].split("#")[0], re.I)
        if m_ieee and not any(
            looks_like_file_url(c.get("url") or "") or "/ielx" in (c.get("url") or "")
            for c in data.get("candidates", [])
        ):
            media_url = m_ieee.group(1) + "/media"
            has_media_link = any(
                (c.get("url") or "").rstrip("/").lower().endswith("/media")
                for c in data.get("candidates", [])
            ) or bool(sess.evaluate("(() => !!document.querySelector('a[href$=\"/media\"]'))()"))
            if has_media_link:
                rec["notes"].append(f"following IEEE media route: {media_url}")
                sess.evaluate(f"location.href = {json.dumps(media_url)}")
                time.sleep(4.0)
                sess.ensure_ready(timeout=15)
                data_m = sess.extract(rules.selectors_for(media_url), args.max_candidates,
                                      learned=learned, lite=True)
                if data_m.get("candidates"):
                    data["candidates"] = merge_cands(data_m["candidates"], data.get("candidates", []))
                if data_m.get("signals"):
                    signals = data_m["signals"]

        rec["notes"].append(f"signals: {json.dumps(signals, ensure_ascii=False)[:400]}")

        ok_owner, owner_msg = verify_page_owns_paper(signals, paper)
        if not ok_owner:
            rec["status"] = "error"
            rec["notes"].append(f"aborted due to page DOI mismatch: {owner_msg}")
            return rec

        handle_cands = [
            {"url": u, "text": os.path.basename(u), "section": "DOI Handle Registry", "score": 590, "kind": "doi-handle", "id": None}
            for u in (getattr(paper, "handle_si_urls", None) or [])
        ]
        cands = filter_candidates(
            merge_cands(handle_cands, data.get("candidates", [])),
            paper,
            signals.get("url") or str(landed),
            signals=signals,
        )
        if signals.get("challenge"):
            cands = []

        rec["candidates"] = cands[: args.max_candidates]

        n_ok = 0
        for i, cand in enumerate(cands):
            if n_ok >= args.max_files:
                break
            url = cand.get("url")
            if not url:
                continue
            url = decode_wrapped_url(url)
            log(f"  [{cand['score']:>3}] {cand.get('kind','?'):<8} {url[:105]}")

            # Tier-3 Repository API Expander on discovered links (Figshare/Zenodo/Dryad/OSF/Mendeley/Dataverse/BioStudies)
            if resolvers.is_repository_landing(url):
                expanded = resolvers.expand_repository_target(url)
                if expanded:
                    dl = resolvers.download_resolved_items(
                        expanded, dest, max_files=max(1, args.max_files - n_ok)
                    )
                    if dl:
                        rec["files"].extend(dl)
                        n_ok += len([x for x in dl if x.get("ok")])
                        continue

            tmp = f"_tmp_{i}.bin"
            got = sess.download(url, dest, tmp,
                                download_dir=getattr(args, "kimi_download_dir", None))
            if not got.get("ok"):
                rec["files"].append({**got, "text": cand.get("text", "")})
                continue
            tmp_path = Path(got["file"])
            try:
                head = tmp_path.read_bytes()[:512]
                if got.get("via") == "nav":
                    ext = os.path.splitext(tmp_path.name)[1].lower()
                    if ext in (".html", ".htm"):
                        tmp_path.unlink(missing_ok=True)
                        continue
                    if ext in (".docx", ".xlsx", ".pptx", ".zip") and head[:2] != b"PK":
                        tmp_path.unlink(missing_ok=True)
                        continue
                    if ext == ".pdf" and head[:4] != b"%PDF":
                        tmp_path.unlink(missing_ok=True)
                        continue
                    head_l = head.lower().lstrip()
                    if head_l.startswith((b"<!doctype", b"<html")):
                        tmp_path.unlink(missing_ok=True)
                        continue
                    sha = hashlib.sha256(tmp_path.read_bytes()).hexdigest()
                    rec["files"].append({
                        "url": url, "text": cand.get("text", ""), "score": cand.get("score", 0),
                        "kind": cand.get("kind", ""), "ok": True, "file": str(tmp_path),
                        "bytes": tmp_path.stat().st_size, "sha256": sha,
                        "ctype": "", "note": got.get("note", "navigation download"),
                    })
                    n_ok += 1
                    time.sleep(max(0.0, args.delay))
                    continue

                ext = sniff_ext(head, got.get("ctype", ""), got.get("final_url") or url)
                name = parse_content_disposition(got.get("cd", "")) or os.path.basename(
                    urllib.parse.unquote(urllib.parse.urlparse(got.get("final_url") or url).path.rstrip("/"))
                )
                if not name or "." not in os.path.basename(name):
                    name = f"si{i+1}{ext}"
                if not os.path.splitext(name)[1]:
                    name += ext
                final = dest / safe_name(name, f"si{i+1}{ext}")
                if final.exists():
                    stem, sfx = os.path.splitext(final.name)
                    k = 2
                    while (dest / f"{stem}_{k}{sfx}").exists():
                        k += 1
                    final = dest / f"{stem}_{k}{sfx}"
                tmp_path.rename(final)
                sha = hashlib.sha256(final.read_bytes()).hexdigest()
                rec["files"].append({
                    "url": url, "text": cand.get("text", ""), "score": cand.get("score", 0),
                    "kind": cand.get("kind", ""), "ok": True, "file": str(final),
                    "bytes": final.stat().st_size, "sha256": sha,
                    "ctype": got.get("ctype", ""), "note": "",
                })
                n_ok += 1
            except Exception as e:
                rec["notes"].append(f"post-process failed for {url}: {e}")
            time.sleep(max(0.0, args.delay))

        if n_ok == 0 and args.epmc in ("auto", "first") and paper.pmcid:
            rescue = try_epmc_rescue(paper, dest, args)
            if rescue:
                rec["files"].extend(rescue)
                n_ok += len([x for x in rescue if x.get("ok")])

        if n_ok:
            rec["status"] = "ok"
        elif signals.get("challenge"):
            rec["status"] = "blocked"
        elif any(c.get("url") for c in cands):
            links = [c["url"] for c in cands if c.get("url")]
            (dest / "si_links.txt").write_text("\n".join(links) + "\n", encoding="utf-8")
            rec["status"] = "discovered"
            rec["notes"].append(f"{len(links)} SI link(s) saved to si_links.txt")
        elif signals.get("paywalled"):
            rec["status"] = "paywalled"
        else:
            rec["status"] = "empty"
    except Exception as e:
        rec["status"] = "error"
        rec["notes"].append(f"{type(e).__name__}: {e}")
        log(f"  paper failed: {e}", "error")

    if args.unzip:
        for f in rec["files"]:
            p = f.get("file")
            if p:
                unzip_recursive(p)

    if store is not None:
        record_url = str(landed) if "landed" in locals() and landed else paper.url
        platform = rules.rule_for(record_url).get("platform", "")
        n_ok = len([f for f in rec["files"] if f.get("ok")])
        if n_ok:
            store.record_success(record_url, platform, rec["candidates"], rec["files"],
                                 "kimi", doi=paper.doi)
        else:
            store.record_miss(record_url, platform, "kimi",
                              blocked=rec["status"] in ("blocked", "error"))
    return rec


def write_manifest(run_dir: Path, rec: dict) -> None:
    with open(run_dir / "manifest.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def write_report(run_dir: Path, recs: list[dict]) -> None:
    import csv

    with open(run_dir / "report.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["input", "doi", "title", "status", "files", "total_bytes", "notes"])
        for r in recs:
            ok = [f for f in r["files"] if f.get("ok")]
            w.writerow([
                r["input"], r["doi"], r["title"][:120], r["status"], len(ok),
                sum(f.get("bytes", 0) for f in ok),
                " | ".join(r["notes"])[:400],
            ])


def load_inputs(args) -> list[str]:
    items: list[str] = []
    items.extend(args.query or [])
    for lst in args.list or []:
        path = Path(os.path.expanduser(lst))
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            items.extend([x.strip() for x in re.split(r"[,\t;]", line) if x.strip()])
    seen, out = set(), []
    for i in items:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def main_kimi(args, papers: list[Paper], pre_records: dict[int, dict], run_dir: Path) -> int:
    """Kimi WebBridge backend for papers not already resolved by Tier 0."""
    import kimi_backend

    records: list[dict] = []
    need_browser = [idx for idx in range(len(papers)) if idx not in pre_records and papers[idx].url]
    sess = None
    if need_browser:
        sess = kimi_backend.KimiSession(port=args.kimi_port, session=args.kimi_session)
        if not sess.available():
            log(f"Kimi WebBridge daemon not reachable on port {args.kimi_port}", "error")
            log("start it: ~/.kimi-webbridge/bin/kimi-webbridge start", "error")
            return 2
        log(f"backend: kimi-webbridge (user's real browser), session={args.kimi_session}")

    store = None if args.no_learn else recipes.Recipes(args.recipes)

    for idx, paper in enumerate(papers):
        if idx in pre_records:
            rec = pre_records[idx]
        elif not paper.url:
            rec = {"input": paper.raw, "status": "unresolved", "notes": ["no url"],
                   "files": [], "candidates": [], "doi": "", "title": ""}
        else:
            rec = run_paper_kimi(sess, paper, args, run_dir, store=store)
            time.sleep(args.delay)
        records.append(rec)
        write_manifest(run_dir, rec)
        ok = [f for f in rec["files"] if f.get("ok")]
        log(f"  [{idx+1}/{len(papers)}] {rec['status']}: {len(ok)} file(s), "
            f"{sum(f.get('bytes', 0) for f in ok)/1024:.0f} KB")

    write_report(run_dir, records)
    summary = {
        "papers": len(records),
        "ok": sum(1 for r in records if r["status"].startswith("ok")),
        "empty": sum(1 for r in records if r["status"] in ("empty", "blocked")),
        "error": sum(1 for r in records if r["status"] == "error"),
        "files": sum(len([f for f in r["files"] if f.get("ok")]) for r in records),
        "bytes": sum(f.get("bytes", 0) for r in records for f in r["files"] if f.get("ok")),
        "out": str(run_dir),
        "backend": "tier0+kimi",
    }
    log("done: " + json.dumps(summary, ensure_ascii=False))
    if args.json:
        print(json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=2))
    if sess is not None:
        sess.close()
    return 0 if summary["error"] == 0 else 1


def main(argv=None) -> int:
    global LOGFILE

    # Auto-reexec into ~/.sifetch/cloak-venv if current Python lacks playwright
    if (
        sync_playwright is None
        and _CLOAK_VENV_PY.is_file()
        and Path(sys.executable).resolve() != _CLOAK_VENV_PY.resolve()
        and os.environ.get("SIFETCH_NO_REEXEC") != "1"
    ):
        env = dict(os.environ, SIFETCH_NO_REEXEC="1")
        os.execve(str(_CLOAK_VENV_PY), [str(_CLOAK_VENV_PY), __file__, *(argv if argv is not None else sys.argv[1:])], env)

    ap = argparse.ArgumentParser(
        prog="sifetch",
        description="Universal Supplementary Information (SI) downloader for global academic journals.",
    )
    ap.add_argument("query", nargs="*", help="DOI / PMID / PMCID / arXiv / article or repo URL / free text")
    ap.add_argument("--list", action="append", help="file with one identifier per line (repeatable)")
    ap.add_argument("--out", default="./downloads", help="output root (default ./downloads)")
    ap.add_argument("--tier0", choices=["auto", "only", "off"], default="auto",
                    help="zero-browser API/CDN/S3/Repository waterfall mode (default: auto)")
    ap.add_argument("--list-publishers", action="store_true",
                    help="print global platform & domain coverage statistics and exit")
    ap.add_argument("--profile", default="~/.sifetch/profile", help="Chrome profile dir")
    ap.add_argument("--cdp", default="", help="attach to Chrome at e.g. http://127.0.0.1:9222")
    ap.add_argument("--channel", default="", help="chrome | chromium | msedge (default: chrome)")
    ap.add_argument("--headful", action="store_true", help="show the browser window")
    ap.add_argument("--max-candidates", type=int, default=40)
    ap.add_argument("--max-files", type=int, default=12, help="max SI files per paper")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between downloads")
    ap.add_argument("--challenge-wait", type=int, default=20, help="seconds to wait on JS interstitial")
    ap.add_argument("--human-wait", type=int, default=180,
                    help="seconds to wait for user to complete verification in visible UI (0=never wait)")
    ap.add_argument("--epmc", choices=["auto", "first", "off"], default="auto",
                    help="use PMC S3 / NCBI OA / Europe PMC rescue")
    ap.add_argument("--epmc-timeout", type=int, default=90)
    ap.add_argument("--epmc-attempts", type=int, default=2)
    ap.add_argument("--unzip", action="store_true", help="extract .zip / .tar.gz / .tgz / .gz archives")
    ap.add_argument("--ai", action="store_true", help="enable optional LLM DOM explorer fallback")
    ap.add_argument("--ai-steps", type=int, default=8)
    ap.add_argument("--cloak", action="store_true",
                    help="use CloakBrowser stealth Chromium (auto-discovers ~/.cloakbrowser binary)")
    ap.add_argument("--no-proxy", action="store_true",
                    help="launch browsers with --no-proxy-server")
    ap.add_argument("--patchright", action="store_true",
                    help="use patchright Playwright fork")
    ap.add_argument("--webvpn-gateway", default=os.environ.get("SIFETCH_WEBVPN_GATEWAY", ""),
                    help="optional university WebVPN gateway (e.g. https://webvpn.example.edu.cn)")
    ap.add_argument("--webvpn-ticket", default=os.environ.get("SIFETCH_WEBVPN_TICKET", ""),
                    help="optional wengine_vpn_ticket cookie value for WebVPN")
    ap.add_argument("--kimi", action="store_true",
                    help="use user's real browser via Kimi WebBridge for browser-tier tasks")
    ap.add_argument("--auto-kimi", dest="auto_kimi", action="store_true", default=True,
                    help="when automated browser is blocked by Cloudflare, retry via Kimi WebBridge (default: on)")
    ap.add_argument("--no-auto-kimi", dest="auto_kimi", action="store_false")
    ap.add_argument("--recipes", default="~/.sifetch/recipes.json",
                    help="learned site-recipe cache (auto-sanitized on load)")
    ap.add_argument("--no-learn", action="store_true", help="do not read/write recipe cache")
    ap.add_argument("--show-recipes", action="store_true", help="print sanitized recipe cache and exit")
    ap.add_argument("--kimi-port", type=int, default=10086)
    ap.add_argument("--kimi-session", default="sifetch")
    ap.add_argument("--kimi-cache", action="store_true",
                    help="try validated SI URLs cached for this DOI first")
    ap.add_argument("--kimi-download-dir", default="~/Downloads",
                    help="browser default download directory watched for nav downloads")
    ap.add_argument("--dump-html", action="store_true", help="save page.html/screenshot per paper")
    ap.add_argument("--dry-run", action="store_true", help="resolve metadata only, download nothing")
    ap.add_argument("--json", action="store_true", help="print summary & records as JSON at end")
    args = ap.parse_args(argv)

    if args.list_publishers:
        cov = rules.coverage()
        print(f"sifetch v2.0 coverage: {cov['platforms']} platforms, {cov['domains']} mapped domains")
        for plat, doms in cov["by_platform"].items():
            print(f"  {plat:18} ({len(doms):>2}): {', '.join(doms[:6])}{' ...' if len(doms) > 6 else ''}")
        return 0

    if args.show_recipes:
        store = recipes.Recipes(args.recipes)
        rows = store.summary(50)
        if not rows:
            print("(no recipes learned yet)")
        print(f"{'host':40} {'hits':>4} {'miss':>4}  {'backend':10} last")
        for host, hits, miss, backend, last in rows:
            print(f"{host:40} {hits:>4} {miss:>4}  {backend:10} {last}")
        print(f"\ncache: {store.path}")
        return 0

    if args.patchright:
        try:
            from patchright.sync_api import TimeoutError as _pr_timeout, sync_playwright as _pr_sync
            globals()["sync_playwright"] = _pr_sync
            globals()["PWTimeout"] = _pr_timeout
            log("backend: patchright")
        except Exception as e:
            log(f"patchright not available: {e}", "error")
            return 2

    queries = load_inputs(args)
    if not queries:
        ap.print_help()
        return 2

    run_dir = Path(os.path.expanduser(args.out))
    run_dir.mkdir(parents=True, exist_ok=True)
    LOGFILE = str(run_dir / "sifetch.log")
    log(f"sifetch v2.0: {len(queries)} item(s) -> {run_dir}")

    from concurrent.futures import ThreadPoolExecutor

    log(f"resolving {len(queries)} identifier(s) (parallel=4)...")
    with ThreadPoolExecutor(max_workers=min(4, len(queries))) as pool:
        papers = list(pool.map(resolve, queries))
    for i, p in enumerate(papers, 1):
        log(f"  ({i}/{len(papers)}) doi={p.doi or '-'} pmcid={p.pmcid or '-'} pii={p.pii or '-'} url={p.url[:85]}")

    if args.dry_run:
        for p in papers:
            d = asdict(p)
            d.pop("crossref", None)
            print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0

    # Global Tier-0 Pre-Pass BEFORE starting any browser process!
    pre_records: dict[int, dict] = {}
    if args.tier0 != "off" or args.epmc == "first":
        for idx, p in enumerate(papers):
            if not p.url and not p.doi and not p.pmcid:
                continue
            pre = try_tier0_prepass(p, args, run_dir)
            if pre is not None:
                pre_records[idx] = pre
                ok = [f for f in pre["files"] if f.get("ok")]
                log(f"  ✨ Tier-0 resolved ({p.doi or p.pmcid or p.raw}): "
                    f"{pre['status']} -> {len(ok)} file(s), "
                    f"{sum(f.get('bytes', 0) for f in ok)/1024:.0f} KB (0 browser overhead!)")

    # If every paper succeeded in Tier 0 (or `--tier0 only` was requested), finish immediately!
    remaining_indices = [i for i, p in enumerate(papers) if i not in pre_records and p.url]
    if not remaining_indices or args.tier0 == "only":
        records: list[dict] = []
        for idx, p in enumerate(papers):
            if idx in pre_records:
                rec = pre_records[idx]
            elif not p.url:
                rec = {"input": p.raw, "status": "unresolved", "notes": ["no url"],
                       "files": [], "candidates": [], "doi": "", "title": ""}
            else:
                rec = {"input": p.raw, "doi": p.doi, "title": p.title, "status": "empty",
                       "notes": ["tier0=only: no zero-browser API/CDN hit"], "files": [], "candidates": []}
            records.append(rec)
            write_manifest(run_dir, rec)
        write_report(run_dir, records)
        summary = {
            "papers": len(records),
            "ok": sum(1 for r in records if r["status"].startswith("ok")),
            "empty": sum(1 for r in records if r["status"] in ("empty", "blocked")),
            "error": sum(1 for r in records if r["status"] == "error"),
            "files": sum(len([f for f in r["files"] if f.get("ok")]) for r in records),
            "bytes": sum(f.get("bytes", 0) for r in records for f in r["files"] if f.get("ok")),
            "out": str(run_dir),
            "backend": "tier0",
        }
        log("done: " + json.dumps(summary, ensure_ascii=False))
        if args.json:
            print(json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=2))
        return 0 if summary["error"] == 0 else 1

    if args.kimi:
        return main_kimi(args, papers, pre_records, run_dir)

    if sync_playwright is None:
        log("playwright missing in current Python; falling back to Kimi WebBridge if available", "warn")
        return main_kimi(args, papers, pre_records, run_dir)

    store = None if args.no_learn else recipes.Recipes(args.recipes)
    kimi_sess = None

    def get_kimi():
        nonlocal kimi_sess
        if kimi_sess is None:
            import kimi_backend

            kimi_sess = kimi_backend.KimiSession(port=args.kimi_port, session=args.kimi_session)
        return kimi_sess

    # Prevent re-running Tier 0 inside run_paper since we already ran it above
    saved_tier0 = args.tier0
    args.tier0 = "off"

    records = []
    pw_ctx = nullcontext(None) if args.cloak else sync_playwright()
    with pw_ctx as pw:
        browser, ctx, close = build_session(pw, args)
        try:
            for idx, paper in enumerate(papers):
                if idx in pre_records:
                    rec = pre_records[idx]
                    records.append(rec)
                    write_manifest(run_dir, rec)
                    continue
                if not paper.url:
                    rec = {"input": paper.raw, "status": "unresolved", "notes": ["no url"],
                           "files": [], "candidates": [], "doi": "", "title": ""}
                    records.append(rec)
                    write_manifest(run_dir, rec)
                    continue

                log(f"({idx+1}/{len(papers)}) browser-tier: {paper.url[:90]}")
                prefer_kimi = bool(
                    store and args.auto_kimi and not args.kimi and not args.cloak
                    and (store.get(paper.url).get("backend") == "kimi")
                )
                if prefer_kimi:
                    try:
                        sess = get_kimi()
                        if sess.available():
                            log("  recipe routes this Cloudflare host to user's real browser (Kimi)", "warn")
                            rec = run_paper_kimi(sess, paper, args, run_dir, store=store)
                        else:
                            rec = run_paper(ctx, paper, args, run_dir, store=store)
                    except Exception:
                        rec = run_paper(ctx, paper, args, run_dir, store=store)
                else:
                    rec = run_paper(ctx, paper, args, run_dir, store=store)

                if (rec["status"] in ("empty", "blocked", "error")
                        and args.auto_kimi and not args.kimi):
                    try:
                        sess = get_kimi()
                        if sess.available():
                            log("  retrying in user's real browser (Kimi WebBridge)", "warn")
                            rec2 = run_paper_kimi(sess, paper, args, run_dir, store=store)
                            if len([f for f in rec2["files"] if f.get("ok")]) or not rec["files"]:
                                rec = rec2
                    except Exception as e:
                        log(f"  kimi fallback failed: {e}", "warn")

                records.append(rec)
                write_manifest(run_dir, rec)
                ok = [f for f in rec["files"] if f.get("ok")]
                log(f"  {rec['status']}: {len(ok)} file(s), "
                    f"{sum(f.get('bytes', 0) for f in ok)/1024:.0f} KB")
                time.sleep(args.delay)
        finally:
            args.tier0 = saved_tier0
            try:
                close()
            except Exception:
                pass
            if kimi_sess is not None:
                try:
                    kimi_sess.close()
                except Exception:
                    pass

    write_report(run_dir, records)
    summary = {
        "papers": len(records),
        "ok": sum(1 for r in records if r["status"].startswith("ok")),
        "empty": sum(1 for r in records if r["status"] in ("empty", "blocked")),
        "error": sum(1 for r in records if r["status"] == "error"),
        "files": sum(len([f for f in r["files"] if f.get("ok")]) for r in records),
        "bytes": sum(f.get("bytes", 0) for r in records for f in r["files"] if f.get("ok")),
        "out": str(run_dir),
    }
    log("done: " + json.dumps(summary, ensure_ascii=False))
    if args.json:
        print(json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=2))
    return 0 if summary["error"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
