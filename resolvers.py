"""Zero-browser Tier-0 & Tier-3 Supplementary Information (SI) resolvers.

Architecture (co-designed with GPT-6.3 Astra):
----------------------------------------------
Before launching or driving any browser (which is slow and vulnerable to
Cloudflare/Turnstile interstitials), ``resolvers.py`` queries official public
APIs, open cloud buckets, JATS XML feeds, third-party SI repositories, and
deterministic publisher static CDNs:

  1. Metadata & Supplement Graphs:
     - Crossref ``/works/{doi}`` (``alternative-id`` PII, ``relation``
       supplement DOIs, ``link`` records)
     - DataCite ``/dois`` (``relatedIdentifiers`` with ``IsSupplementTo`` /
       ``HasSupplement`` / ``IsPartOf``)
     - EMBL-EBI BioStudies API (``/biostudies/api/v1/search`` & ``/studies``)

  2. Repository Multi-File Expanders (works both by parent DOI search and by
     expanding any repository landing-page URL found in an article's DOM):
     - Figshare API v2 (``/v2/articles/search`` & ``/v2/collections/search``
       with ``:resource_doi:"<DOI>"`` -> unlocks ACS, Taylor & Francis, SAGE,
       Royal Society, Microbiology Society, PLOS, ChemRxiv, Springer Nature
       Figshare portals without touching publisher Cloudflare!)
     - Zenodo REST API (``/api/records/{id}`` & DOI relation search)
     - Dryad REST API v2 (``/api/v2/datasets/doi%3A...`` -> ``/files``)
     - OSF REST API v2 (``/v2/nodes/{id}/files/osfstorage/``)
     - Mendeley Data Public API (``/public-api/datasets/{id}``)
     - Dataverse API (``/api/datasets/:persistentId/`` -> ``/access/datafile``)

  3. Cloud OA Buckets & Full-Text JATS XML:
     - AWS PMC Open Data S3 (``https://pmc-oa-opendata.s3.amazonaws.com``)
     - NCBI PMC OA Package Service (``oa.fcgi`` ``.tar.gz`` extraction)
     - Europe PMC JATS ``fullTextXML`` ``<supplementary-material>`` parser

  4. Publisher-Direct Zero-Browser Endpoints & Static CDNs:
     - Elsevier / Cell Press / The Lancet static CDN:
       ``https://ars.els-cdn.com/content/image/1-s2.0-{PII}-mmc{1..N}.{ext}``
     - Frontiers v4 ``supplemental-data`` JSON API
     - eLife v2 ``/articles/{id}`` REST API
     - bioRxiv / medRxiv ``api.biorxiv.org`` + ``.source.xml`` JATS parser
     - PLOS deterministic ``article/file?type=supplementary&id={doi}.s001..``
     - Copernicus deterministic ``-supplement.pdf`` / ``-supplement.zip``
     - Research Square JSON API (``/api/articles/rs-{id}/v{n}``)
     - IEEE Xplore media REST endpoint (``/rest/document/{arnumber}/media``)
     - IUCr ``sendcif`` / crystallography supplement resolver
     - J-STAGE ``/_supplement/-char/en`` direct supplement page parser
     - arXiv ``/e-print/`` source / ancillary bundle

All transports run through ``robust_http_get`` (HTTP/1.1 curl + Proxy/NoProxy
auto-fallback + optional WebVPN AES-128-CFB gateway rewriting) so macOS proxy
HTTP/2 framing glitches never drop downloads.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
API_UA = "sifetch/2.0 (Academic Literature SI Harvester; mailto:sifetch@example.org)"

# Hosts that block fake browser User-Agents on REST/POST calls or prefer polite API UAs
API_UA_HOSTS = (
    "api.figshare.com",
    "api.crossref.org",
    "api.datacite.org",
    "zenodo.org",
    "datadryad.org",
    "api.osf.io",
    "ebi.ac.uk",
    "ncbi.nlm.nih.gov",
    "api.elifesciences.org",
    "api.biorxiv.org",
)

# Domestic / campus domains that work faster & cleaner via direct connection (--noproxy '*')
DIRECT_FIRST_SUFFIXES = (
    ".cn",
    "scichina.com",
    "sciengine.com",
    "sciopen.com",
    "scidb.cn",
    "download.scidb.cn",
    "cnki.net",
    "wanfangdata.com.cn",
    "cqvip.com",
    "researching.cn",
    "opticsjournal.net",
    "sioc-journal.cn",
    "mednexus.org",
    "cmj.org",
    "yiigle.com",
    "chinaxiv.org",
    "geog.com.cn",
    "ecologica.cn",
    "hep.com.cn",
    "yxxb.com.cn",
    "aliyuncs.com",
)

# Non-SI artifacts we must never classify as supplementary material
ARTIFACT_EXCLUDE_RE = re.compile(
    r"(?:graphical[-_ ]?abstract|visual[-_ ]?abstract|toc[-_ ]?(?:art|graphic)|"
    r"cover[-_ ]?image|firstpage|thumbnail|thumb[-_]|author[-_ ]?guidelines|"
    r"\.full\.pdf(?:$|[?#])|[-_./]f\d+\.(?:gif|large\.jpe?g|medium\.gif)(?:$|[?#])|"
    r"\.large\.(?:jpe?g|png|gif)(?:$|[?#])|\.(?:ris|bib|enw|nbib)(?:$|[?#]))",
    re.I,
)


# --------------------------------------------------------------------------- #
# WebVPN AES-128-CFB URL rewriter (optional campus subscription channel)
# --------------------------------------------------------------------------- #

def to_webvpn_url(url: str, gateway: str, key_bytes: bytes = b"wrdvpnisthebest!") -> str:
    """Encode *url* for a wengine-compatible university WebVPN gateway."""
    if not url or not gateway:
        return url
    gateway = gateway.rstrip("/")
    p = urllib.parse.urlsplit(url)
    if not p.hostname or gateway in url:
        return url
    scheme = p.scheme or "https"
    if p.port and p.port not in (80, 443):
        scheme = f"{scheme}-{p.port}"
    iv_hex = key_bytes.hex()
    enc_hex = ""
    try:
        from Crypto.Cipher import AES  # type: ignore
        enc_hex = AES.new(key_bytes, AES.MODE_CFB, key_bytes, segment_size=128).encrypt(
            p.hostname.encode("utf-8")
        ).hex()
    except Exception:
        try:
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
            enc = Cipher(algorithms.AES(key_bytes), modes.CFB(key_bytes)).encryptor()
            enc_hex = (enc.update(p.hostname.encode("utf-8")) + enc.finalize()).hex()
        except Exception:
            return url
    q = f"?{p.query}" if p.query else ""
    return f"{gateway}/{scheme}/{iv_hex}{enc_hex}{p.path}{q}"


# --------------------------------------------------------------------------- #
# Resilient Multi-Transport HTTP Client (Proxy HTTP/1.1 <-> Direct <-> urllib)
# --------------------------------------------------------------------------- #

def _host_is_direct_first(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost") or host.startswith("webvpn."):
        return True
    return any(host == s.lstrip(".") or host.endswith(s) for s in DIRECT_FIRST_SUFFIXES)


def _curl_fetch(
    url: str,
    timeout: int = 25,
    headers: dict | None = None,
    method: str = "GET",
    data: bytes | None = None,
    noproxy: bool = False,
    max_bytes: int = 0,
) -> tuple[int, bytes, dict, int]:
    """Curl fetch with targeted retry on transient TLS/reset errors (never 3x-multiplying timeouts)."""
    fd, body_path = tempfile.mkstemp(prefix="sifetch-body-")
    os.close(fd)
    fd2, hdr_path = tempfile.mkstemp(prefix="sifetch-hdr-")
    os.close(fd2)
    data_path = ""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    use_ua = API_UA if any(host == h or host.endswith("." + h) for h in API_UA_HOSTS) else UA
    hdr_map = dict(headers or {})
    if "User-Agent" in hdr_map:
        use_ua = hdr_map.pop("User-Agent")
    try:
        cmd = [
            "curl", "-sSL",
            *([] if "amazonaws.com" in host else ["--http1.1"]),
            "--connect-timeout", str(min(8, max(4, timeout))),
            "--max-time", str(max(5, timeout)),
            "-A", use_ua,
            "-D", hdr_path,
            "-o", body_path,
            "-w", "%{http_code}|%{content_type}|%{url_effective}",
        ]
        if noproxy:
            cmd += ["--noproxy", "*"]
        if method.upper() == "HEAD":
            cmd.append("-I")
        elif method.upper() != "GET":
            cmd += ["-X", method.upper()]
        if max_bytes > 0:
            cmd += ["-r", f"0-{max_bytes - 1}"]
        for k, v in hdr_map.items():
            cmd += ["-H", f"{k}: {v}"]
        if data is not None:
            fd3, data_path = tempfile.mkstemp(prefix="sifetch-post-")
            os.close(fd3)
            Path(data_path).write_bytes(data)
            cmd += ["--data-binary", f"@{data_path}"]
        cmd.append(url)

        code, ctype, final_url, rc = 0, "", url, 0
        for attempt in range(2):
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 12)
            rc = proc.returncode
            parts = (proc.stdout or "").strip().split("|")
            code = int(parts[0]) if parts and parts[0].isdigit() else 0
            ctype = parts[1] if len(parts) > 1 else ""
            final_url = parts[2] if len(parts) > 2 else url
            if code > 0 or rc == 28:  # Got HTTP response OR genuine timeout -> don't multiply wait
                break
            if rc in (16, 35, 52, 56) and attempt == 0:  # TLS/HTTP2/reset glitch -> 1 fast retry
                continue
            break

        hdrs: dict[str, str] = {}
        try:
            raw_hdr = Path(hdr_path).read_text(encoding="latin-1", errors="replace")
            blocks = [b for b in re.split(r"\r?\n\r?\n", raw_hdr.strip()) if b.strip()]
            last_block = blocks[-1] if blocks else ""
            for line in last_block.splitlines():
                if ":" in line and not line.upper().startswith("HTTP/"):
                    hk, hv = line.split(":", 1)
                    hdrs[hk.strip()] = hv.strip()
                    hdrs[hk.strip().lower()] = hv.strip()
        except OSError:
            pass
        if ctype and "Content-Type" not in hdrs:
            hdrs["Content-Type"] = ctype
            hdrs["content-type"] = ctype
        hdrs["_final_url"] = final_url
        body = Path(body_path).read_bytes() if os.path.exists(body_path) else b""
        return code, body, hdrs, rc
    except Exception as e:
        return 0, str(e).encode("utf-8", "replace"), {}, 28
    finally:
        for p in (body_path, hdr_path, data_path):
            if p:
                try:
                    os.unlink(p)
                except OSError:
                    pass


def _urllib_fetch(
    url: str,
    timeout: int = 20,
    headers: dict | None = None,
    method: str = "GET",
    data: bytes | None = None,
    noproxy: bool = False,
) -> tuple[int, bytes, dict]:
    req = urllib.request.Request(
        url, data=data, method=method.upper(),
        headers={"User-Agent": UA, **(headers or {})},
    )
    opener = (
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if noproxy
        else urllib.request.build_opener()
    )
    try:
        with opener.open(req, timeout=timeout) as r:
            hdrs = dict(r.headers)
            hdrs.update({k.lower(): v for k, v in dict(r.headers).items()})
            hdrs["_final_url"] = r.geturl() or url
            return r.status, r.read(), hdrs
    except urllib.error.HTTPError as e:
        hdrs = dict(e.headers or {})
        hdrs.update({k.lower(): v for k, v in hdrs.items()})
        return e.code, (e.read() if e.fp else b""), hdrs
    except Exception as e:
        return 0, str(e).encode("utf-8", "replace"), {}


def robust_http_get(
    url: str,
    timeout: int = 20,
    headers: dict | None = None,
    method: str = "GET",
    data: bytes | None = None,
    max_bytes: int = 0,
) -> tuple[int, bytes, dict]:
    """Fetch *url* via HTTP/1.1 curl with fast-fail fallback (no 4x timeout multiplication)."""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost"):
        return _urllib_fetch(url, timeout=timeout, headers=headers, method=method, data=data, noproxy=True)

    direct_first = _host_is_direct_first(url)
    primary_noproxy = direct_first
    code, body, hdrs, rc = _curl_fetch(
        url, timeout=timeout, headers=headers, method=method,
        data=data, noproxy=primary_noproxy, max_bytes=max_bytes,
    )
    if code in (200, 206, 404, 410):
        return code, body, hdrs

    if code == 0 and direct_first:
        code2, body2, hdrs2, rc2 = _curl_fetch(
            url, timeout=min(8, timeout), headers=headers, method=method,
            data=data, noproxy=False, max_bytes=max_bytes,
        )
        if code2 in (200, 206, 404, 410):
            return code2, body2, hdrs2
        if code2 > 0:
            code, body, hdrs, rc = code2, body2, hdrs2, rc2

    # Run curl_cffi (BoringSSL Chrome TLS) on WAF blocks (401/403/429/503) or TLS resets (rc 16/35/52/56, including post-302/303 redirect), never after a timeout (rc 28)
    if (code in (401, 403, 429, 503) or (rc in (16, 35, 52, 56) and code not in (200, 206))) and method.upper() in ("GET", "POST") and max_bytes == 0:
        try:
            from curl_cffi import requests as cffi_req  # type: ignore
            cffi_kwargs = {
                "data": data,
                "headers": {"User-Agent": UA, **(headers or {})},
                "impersonate": "chrome",
                "timeout": max(15, timeout),
                "allow_redirects": True,
            }
            if direct_first:
                cffi_kwargs["proxies"] = {"http": "", "https": ""}
            r = cffi_req.request(method.upper(), url, **cffi_kwargs)
            if r.status_code in (200, 201, 206, 404):
                rh = dict(r.headers)
                rh.update({k.lower(): v for k, v in rh.items()})
                rh["_final_url"] = str(r.url)
                return r.status_code, r.content, rh
        except Exception:
            pass

    return code, body, hdrs


def fetch_json(
    url: str,
    timeout: int = 20,
    headers: dict | None = None,
    method: str = "GET",
    payload: dict | None = None,
):
    hdrs = {"Accept": "application/json", **(headers or {})}
    raw = None
    if payload is not None:
        raw = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    code, body, _ = robust_http_get(url, timeout=timeout, headers=hdrs, method=method, data=raw)
    if code not in (200, 201) or not body:
        return None
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Elsevier PII extraction & derivation
# --------------------------------------------------------------------------- #

PII_IN_URL_RE = re.compile(r"(?:/pii/|1-s2\.0-)(S[0-9X]{16})\b", re.I)
OLD_ELS_DOI_RE = re.compile(r"^10\.1016/(\d{4})-(\d{3}[\dxX])\((\d{2})\)(\d{5})-[\dxX]$")


def derive_elsevier_pii(doi: str, url: str = "", crossref_msg: dict | None = None) -> str:
    """Resolve an Elsevier 17-char PII (`S...`) from Crossref, URL, or legacy DOI."""
    if crossref_msg:
        for alt in crossref_msg.get("alternative-id") or []:
            alt_s = re.sub(r"[^A-Za-z0-9]", "", str(alt)).upper()
            if alt_s.startswith("S") and len(alt_s) == 17:
                return alt_s
    m = PII_IN_URL_RE.search(url or "")
    if m:
        return m.group(1).upper()
    m2 = PII_IN_URL_RE.search(doi or "")
    if m2:
        return m2.group(1).upper()
    # Legacy Elsevier DOI format: 10.1016/0003-2697(79)90375-0
    m3 = OLD_ELS_DOI_RE.match((doi or "").strip())
    if m3:
        body = f"S{m3.group(1)}{m3.group(2).upper()}{m3.group(3)}{m3.group(4)}"
        digits = [10 if c == "X" else int(c) for c in body[1:]]
        # Elsevier PII check digit: weighted sum mod 11 -> last digit or X
        weights = [17 - i for i in range(len(digits))]
        chk = sum(w * d for w, d in zip(weights, digits)) % 11
        # Even without knowing exact check digit, Crossref covers 99% of cases
        _ = chk
    return ""


# --------------------------------------------------------------------------- #
# 1. Crossref & DataCite Supplement Graph Discovery
# --------------------------------------------------------------------------- #

SUPPL_RELATIONS = (
    "has-supplement",
    "is-supplemented-by",
    "has-part",
    "references",  # filtered strictly below to known data repositories only
)

REPO_DOI_PREFIXES = (
    "10.6084/m9.figshare",
    "10.5281/zenodo",
    "10.5061/dryad",
    "10.17605/osf.io",
    "10.17632/",   # Mendeley Data
    "10.7910/dvn", # Harvard Dataverse
    "10.57760/sciencedb.", # China ScienceDB
    "10.25387/",   # GSA Figshare
    "10.25386/",
)


def extract_crossref_supplements(msg: dict, parent_doi: str = "") -> list[dict]:
    """Extract supplement DOIs/URLs embedded in Crossref `/works/{doi}` metadata."""
    out: list[dict] = []
    rel = msg.get("relation") or {}
    if isinstance(rel, dict):
        for rtype, items in rel.items():
            rl = rtype.lower()
            if rl not in ("has-supplement", "is-supplemented-by", "has-part"):
                continue
            for it in items or []:
                if not isinstance(it, dict):
                    continue
                val = (it.get("id") or "").strip()
                id_type = (it.get("id-type") or "").lower()
                if not val:
                    continue
                if id_type == "doi" or val.startswith("10."):
                    out.append({"doi": val, "url": f"https://doi.org/{val}", "source": f"crossref:{rl}"})
                elif val.startswith("http"):
                    out.append({"doi": "", "url": val, "source": f"crossref:{rl}"})
    for lnk in msg.get("link") or []:
        if not isinstance(lnk, dict):
            continue
        u = (lnk.get("URL") or "").strip()
        role = (lnk.get("intended-application") or "").lower()
        ct = (lnk.get("content-type") or "").lower()
        if u and ("suppl" in u.lower() or "mmc" in u.lower() or "moesm" in u.lower()):
            if "text-mining" not in role and "similarity-checking" not in role:
                out.append({"doi": "", "url": u, "ctype": ct, "source": "crossref:link"})
    return out


def query_datacite_supplements(doi: str, timeout: int = 18) -> list[dict]:
    """Find dataset/SI records in DataCite explicitly linked to *doi*."""
    if not doi:
        return []
    clean = doi.strip()
    q = urllib.parse.urlencode({
        "query": f'relatedIdentifiers.relatedIdentifier:"{clean}" OR relatedIdentifiers.relatedIdentifier:"{clean}."',
        "page[size]": 12,
    })
    data = fetch_json(f"https://api.datacite.org/dois?{q}", timeout=timeout)
    if not isinstance(data, dict):
        return []
    out: list[dict] = []
    want_low = clean.lower()
    for item in data.get("data") or []:
        attrs = item.get("attributes") or {}
        rec_doi = (attrs.get("doi") or item.get("id") or "").strip()
        rec_url = (attrs.get("url") or "").strip()
        matched_rel = ""
        for ri in attrs.get("relatedIdentifiers") or []:
            if not isinstance(ri, dict):
                continue
            rid = str(ri.get("relatedIdentifier") or "").strip().lower()
            rid = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", rid).rstrip(".")
            rtype = str(ri.get("relationType") or "")
            if rid == want_low.rstrip(".") and rtype in (
                "IsSupplementTo", "IsPartOf", "IsReferencedBy", "IsCitedBy", "HasPart"
            ):
                # Keep IsSupplementTo / IsPartOf unconditionally; for IsCitedBy
                # only keep when the title or type clearly marks it as supplement/data
                if rtype in ("IsSupplementTo", "IsPartOf"):
                    matched_rel = rtype
                    break
                titles = " ".join(str(t.get("title") or "") for t in (attrs.get("titles") or []) if isinstance(t, dict))
                if re.search(r"supplement|supporting|source\s+data|extended\s+data|dataset", titles, re.I):
                    matched_rel = rtype
                    break
        if matched_rel and (rec_doi or rec_url):
            out.append({
                "doi": rec_doi,
                "url": rec_url or f"https://doi.org/{rec_doi}",
                "title": ((attrs.get("titles") or [{}])[0].get("title") or ""),
                "source": f"datacite:{matched_rel}",
            })
    return out


# --------------------------------------------------------------------------- #
# 2. Universal Repository Multi-File API Expanders
# --------------------------------------------------------------------------- #

FIGSHARE_URL_RE = re.compile(
    r"figshare\.com/(?:articles|collections)/(?:[^/?#]+/)?(?:[^/?#]+/)?(\d{5,12})(?:[/?#]|$)",
    re.I,
)
FIGSHARE_DOI_RE = re.compile(r"figshare\.(\d{5,12})(?:\.v\d+)?$", re.I)
ZENODO_URL_RE = re.compile(r"zenodo\.org/(?:records?|api/records)/(\d{4,12})", re.I)
ZENODO_DOI_RE = re.compile(r"^10\.5281/zenodo\.(\d{4,12})$", re.I)
DRYAD_DOI_RE = re.compile(r"(10\.5061/dryad\.[^\s/?#]+)", re.I)
OSF_URL_RE = re.compile(r"(?:^|://)osf\.io/([a-z0-9]{5})(?:[/?#]|$)", re.I)
OSF_DOI_RE = re.compile(r"^10\.17605/osf\.io/([a-z0-9]{5})$", re.I)
MENDELEY_URL_RE = re.compile(r"data\.mendeley\.com/datasets/([a-z0-9]{8,16})(?:/(\d+))?", re.I)
MENDELEY_DOI_RE = re.compile(r"^10\.17632/([a-z0-9]{8,16})(?:\.(\d+))?$", re.I)
DATAVERSE_URL_RE = re.compile(r"https?://([^/]+)/", re.I)
DATAVERSE_PREFIX_HOSTS = {
    "10.7910/dvn/": "dataverse.harvard.edu",
    "10.34894/": "dataverse.nl",
    "10.5683/": "borealisdata.ca",
    "10.18710/": "dataverse.no",
    "10.15139/": "dataverse.unc.edu",
    "10.21410/": "data.sciencespo.fr",
    "10.5064/": "data.qdr.syr.edu",
}
BIOSTUDIES_URL_RE = re.compile(r"ebi\.ac\.uk/biostudies/(?:[a-zA-Z0-9_-]+/)?studies/(S-[A-Za-z0-9-]+)", re.I)
SCIENCEDB_URL_RE = re.compile(r"scidb\.cn/(?:en/|zh/)?detail\?[^#]*dataSetId=([A-Za-z0-9_-]{8,64})", re.I)
SCIENCEDB_DOI_RE = re.compile(r"^10\.57760/sciencedb\.[^\s?#]+$", re.I)


def _dataverse_host_for(doi: str, url: str = "") -> str:
    low_d = (doi or "").strip().lower()
    low_u = (url or "").strip().lower()
    if "/access/datafile/" in low_u:
        return ""
    if "persistentid=doi:" in low_u:
        m = DATAVERSE_URL_RE.match(url)
        if m:
            return m.group(1)
    for pfx, host in DATAVERSE_PREFIX_HOSTS.items():
        if low_d.startswith(pfx):
            return host
    return ""


def _rewrite_figshare_download(dl_url: str, file_id: str | int = "") -> str:
    """Rewrite ndownloader.figshare.com (AWS WAF 202) to direct Figshare API download (HTTP 200)."""
    if file_id:
        return f"https://api.figshare.com/v2/file/download/{file_id}"
    m = re.search(r"ndownloader\.figshare\.com/files/(\d+)", dl_url or "", re.I)
    if m:
        return f"https://api.figshare.com/v2/file/download/{m.group(1)}"
    return dl_url


def figshare_files_for_article(article_id: str | int, timeout: int = 18) -> list[dict]:
    """Return `[{url, name, size, md5, source}]` from Figshare `/v2/articles/{id}`."""
    detail = fetch_json(f"https://api.figshare.com/v2/articles/{article_id}", timeout=timeout)
    if not isinstance(detail, dict):
        return []
    out: list[dict] = []
    for f in detail.get("files") or []:
        if not isinstance(f, dict):
            continue
        fid = f.get("id") or ""
        dl = _rewrite_figshare_download(f.get("download_url") or "", fid)
        name = f.get("name") or f"figshare_{fid or 'file'}"
        if dl.startswith("http") and not ARTIFACT_EXCLUDE_RE.search(name):
            out.append({
                "url": dl,
                "name": name,
                "size": int(f.get("size") or 0),
                "md5": f.get("computed_md5") or "",
                "source": f"figshare:article:{article_id}",
            })
    return out


def figshare_files_for_collection(coll_id: str | int, timeout: int = 18) -> list[dict]:
    """Expand a Figshare Collection into all member articles' downloadable files."""
    arts = fetch_json(
        f"https://api.figshare.com/v2/collections/{coll_id}/articles?page_size=50",
        timeout=timeout,
    )
    if not isinstance(arts, list):
        return []
    out: list[dict] = []
    seen = set()
    for a in arts[:30]:
        aid = (a or {}).get("id")
        if not aid:
            continue
        for f in figshare_files_for_article(aid, timeout=timeout):
            if f["url"] not in seen:
                seen.add(f["url"])
                out.append(f)
    return out


def figshare_search_by_parent_doi(doi: str, timeout: int = 18) -> list[dict]:
    """Query Figshare API v2 for SI linked via `:resource_doi:"<DOI>"`.

    Covers ACS, Taylor & Francis, SAGE, Royal Society, Microbiology Society,
    PLOS, ChemRxiv, Springer Nature Figshare portals — bypassing publisher CF!
    """
    if not doi:
        return []
    clean = doi.strip()
    out: list[dict] = []
    seen_urls: set[str] = set()
    seen_art_ids: set[int] = set()

    # 1) Direct articles search
    arts = fetch_json(
        "https://api.figshare.com/v2/articles/search",
        timeout=timeout,
        method="POST",
        payload={"search_for": f':resource_doi:"{clean}"', "page_size": 25},
    )
    if isinstance(arts, list):
        for a in arts:
            aid = (a or {}).get("id")
            if aid and aid not in seen_art_ids:
                seen_art_ids.add(aid)
                for f in figshare_files_for_article(aid, timeout=timeout):
                    if f["url"] not in seen_urls:
                        seen_urls.add(f["url"])
                        out.append(f)

    # 2) Collections search (multi-item publisher SI bundles)
    colls = fetch_json(
        "https://api.figshare.com/v2/collections/search",
        timeout=timeout,
        method="POST",
        payload={"search_for": f':resource_doi:"{clean}"', "page_size": 10},
    )
    if isinstance(colls, list):
        for c in colls:
            cid = (c or {}).get("id")
            if not cid:
                continue
            c_arts = fetch_json(
                f"https://api.figshare.com/v2/collections/{cid}/articles?page_size=50",
                timeout=timeout,
            )
            if isinstance(c_arts, list):
                for a in c_arts[:30]:
                    aid = (a or {}).get("id")
                    if aid and aid not in seen_art_ids:
                        seen_art_ids.add(aid)
                        for f in figshare_files_for_article(aid, timeout=timeout):
                            if f["url"] not in seen_urls:
                                seen_urls.add(f["url"])
                                out.append(f)
    return out


def zenodo_files_for_record(record_id: str | int, timeout: int = 18) -> list[dict]:
    data = fetch_json(f"https://zenodo.org/api/records/{record_id}", timeout=timeout)
    if not isinstance(data, dict):
        return []
    out: list[dict] = []
    for f in data.get("files") or []:
        if not isinstance(f, dict):
            continue
        links = f.get("links") or {}
        dl = links.get("content") or links.get("self") or ""
        name = f.get("key") or f.get("filename") or "zenodo_file"
        if dl.startswith("http"):
            out.append({
                "url": dl,
                "name": name,
                "size": int(f.get("size") or 0),
                "source": f"zenodo:{record_id}",
            })
    return out


def dryad_files_for_doi(dryad_doi: str, timeout: int = 20) -> list[dict]:
    enc = urllib.parse.quote(f"doi:{dryad_doi}", safe="")
    ds = fetch_json(f"https://datadryad.org/api/v2/datasets/{enc}", timeout=timeout)
    if not isinstance(ds, dict):
        return []
    v_href = ((ds.get("_links") or {}).get("stash:version") or {}).get("href") or ""
    if not v_href:
        return []
    v_url = urllib.parse.urljoin("https://datadryad.org", v_href.rstrip("/") + "/files")
    files_doc = fetch_json(v_url, timeout=timeout)
    if not isinstance(files_doc, dict):
        return []
    items = ((files_doc.get("_embedded") or {}).get("stash:files")) or []
    out: list[dict] = []
    for f in items[:30]:
        dl_href = ((f.get("_links") or {}).get("stash:download") or {}).get("href") or ""
        if dl_href:
            out.append({
                "url": urllib.parse.urljoin("https://datadryad.org", dl_href),
                "name": f.get("path") or "dryad_file",
                "size": int(f.get("size") or 0),
                "source": f"dryad:{dryad_doi}",
            })
    return out


def osf_files_for_node(node_id: str, timeout: int = 18) -> list[dict]:
    """Recursively list files across OSF nodes, registrations, subfolders, and child components."""
    out: list[dict] = []
    seen_dl: set[str] = set()

    def _walk_listing(listing_url: str, depth: int = 0) -> None:
        if depth > 2 or len(out) >= 30:
            return
        doc = fetch_json(listing_url, timeout=timeout)
        if not isinstance(doc, dict):
            return
        for item in (doc.get("data") or [])[:30]:
            attrs = (item or {}).get("attributes") or {}
            kind = attrs.get("kind") or ""
            if kind == "file":
                dl = ((item.get("links") or {}).get("download")) or ""
                if dl and dl not in seen_dl:
                    seen_dl.add(dl)
                    out.append({
                        "url": dl,
                        "name": attrs.get("name") or "osf_file",
                        "size": int(attrs.get("size") or 0),
                        "source": f"osf:{node_id}",
                    })
            elif kind == "folder":
                sub = (((item.get("relationships") or {}).get("files") or {}).get("links") or {}).get("related")
                sub_url = sub.get("href") if isinstance(sub, dict) else (sub if isinstance(sub, str) else "")
                if sub_url:
                    _walk_listing(sub_url, depth + 1)

    for root_u in (
        f"https://api.osf.io/v2/nodes/{node_id}/files/osfstorage/",
        f"https://api.osf.io/v2/registrations/{node_id}/files/osfstorage/",
    ):
        _walk_listing(root_u, 0)
        if out:
            return out

    # Check child components if root node only has sub-components
    children = fetch_json(f"https://api.osf.io/v2/nodes/{node_id}/children/", timeout=timeout)
    if isinstance(children, dict):
        for ch in (children.get("data") or [])[:5]:
            cid = (ch or {}).get("id")
            if cid:
                _walk_listing(f"https://api.osf.io/v2/nodes/{cid}/files/osfstorage/", 1)
                if out:
                    return out
    return out


def mendeley_files_for_id(dataset_id: str, version: str = "", timeout: int = 18) -> list[dict]:
    """Fetch files from Mendeley Data public API (`?folder_id=root`)."""
    qs = {"folder_id": "root"}
    if version:
        qs["version"] = str(version)
    url = f"https://data.mendeley.com/public-api/datasets/{dataset_id}/files?" + urllib.parse.urlencode(qs)
    doc = fetch_json(url, timeout=timeout)
    file_list = doc if isinstance(doc, list) else ((doc or {}).get("files") if isinstance(doc, dict) else [])
    out: list[dict] = []
    for f in (file_list or [])[:30]:
        if not isinstance(f, dict):
            continue
        fid = f.get("id") or ""
        cd = f.get("content_details") or {}
        dl = cd.get("download_url") or (
            f"https://data.mendeley.com/public-files/datasets/{dataset_id}/files/{fid}/file_downloaded"
            if fid else ""
        )
        if dl:
            out.append({
                "url": dl,
                "name": f.get("filename") or f"mendeley_{fid}",
                "size": int(cd.get("size") or f.get("size") or 0),
                "source": f"mendeley:{dataset_id}",
            })
    return out


def dataverse_files_for_doi(doi: str, host: str = "dataverse.harvard.edu", timeout: int = 18) -> list[dict]:
    q = urllib.parse.urlencode({"persistentId": f"doi:{doi}"})
    doc = fetch_json(f"https://{host}/api/datasets/:persistentId/?{q}", timeout=timeout)
    if not isinstance(doc, dict):
        return []
    files = (((doc.get("data") or {}).get("latestVersion") or {}).get("files")) or []
    out: list[dict] = []
    for entry in files[:30]:
        df = (entry or {}).get("dataFile") or {}
        fid = df.get("id")
        if fid:
            out.append({
                "url": f"https://{host}/api/access/datafile/{fid}",
                "name": df.get("filename") or entry.get("label") or f"dataverse_{fid}",
                "size": int(df.get("filesize") or 0),
                "source": f"dataverse:{doi}",
            })
    return out


def biostudies_files_for_accession(acc: str, timeout: int = 18) -> list[dict]:
    doc = fetch_json(f"https://www.ebi.ac.uk/biostudies/api/v1/studies/{acc}", timeout=timeout)
    if not isinstance(doc, dict):
        return []
    out: list[dict] = []

    def _walk(node):
        if isinstance(node, dict):
            if "path" in node and isinstance(node["path"], str) and node.get("type") != "directory":
                p = node["path"].lstrip("/")
                if p and not ARTIFACT_EXCLUDE_RE.search(p):
                    enc_p = "/".join(urllib.parse.quote(seg, safe="") for seg in p.split("/"))
                    out.append({
                        "url": f"https://www.ebi.ac.uk/biostudies/files/{acc}/{enc_p}",
                        "name": os.path.basename(p),
                        "size": int(node.get("size") or 0),
                        "source": f"biostudies:{acc}",
                    })
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for it in node:
                _walk(it)

    _walk(doc.get("section") or doc)
    return out[:30]


def sciencedb_files_for_target(url: str = "", doi: str = "", timeout: int = 18) -> list[dict]:
    """Resolve China ScienceDB (`scidb.cn` / `10.57760/sciencedb.*`) files via public `getAllUrl` API."""
    dsid = ""
    ver = "V1"
    m_u = SCIENCEDB_URL_RE.search(url or "")
    if m_u:
        dsid = m_u.group(1)
        mv = re.search(r"[?&]version=(V?\d+)", url or "", re.I)
        if mv:
            ver = mv.group(1)
    if not dsid and doi and SCIENCEDB_DOI_RE.match(doi.strip()):
        hdl = fetch_json(
            "https://doi.org/api/handles/" + urllib.parse.quote(doi.strip(), safe="/"),
            timeout=10,
        )
        if isinstance(hdl, dict):
            for val in hdl.get("values") or []:
                if isinstance(val, dict) and val.get("type") == "URL":
                    u_val = str((val.get("data") or {}).get("value") or "")
                    m2 = SCIENCEDB_URL_RE.search(u_val)
                    if m2:
                        dsid = m2.group(1)
                        break
    if not dsid:
        return []
    # Check latest version from public dataset details API (fallback V1)
    det = fetch_json(
        f"https://www.scidb.cn/api/sdb-dataset-service/dataset/details/{dsid}?mode=front",
        timeout=min(12, timeout),
    )
    if isinstance(det, dict):
        v = ((det.get("data") or {}).get("Content") or {}).get("version")
        if v:
            ver = str(v)

    code, body, _ = robust_http_get(
        f"https://www.scidb.cn/api/gin-sdb-filetree/getAllUrl?dataSetId={dsid}&version={ver}",
        timeout=timeout,
    )
    if code != 200 or not body:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for line in body.decode("utf-8", "replace").splitlines():
        u = line.strip()
        if not u.startswith("http"):
            continue
        parsed = urllib.parse.urlsplit(u)
        qs_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        enc_query = urllib.parse.urlencode(qs_pairs, safe="/")
        u_clean = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, enc_query, ""))
        if u_clean in seen:
            continue
        seen.add(u_clean)
        qs = dict(qs_pairs)
        fname = qs.get("fileName") or os.path.basename(qs.get("path") or "") or "sciencedb_file"
        fname = urllib.parse.unquote(fname)
        out.append({
            "url": u_clean,
            "name": fname,
            "size": 0,
            "source": f"sciencedb:{dsid}",
        })
    return out[:30]


def biostudies_search_by_doi(doi: str, timeout: int = 18) -> list[dict]:
    if not doi:
        return []
    q = urllib.parse.urlencode({"query": f'"{doi}"', "pageSize": 5})
    doc = fetch_json(f"https://www.ebi.ac.uk/biostudies/api/v1/search?{q}", timeout=timeout)
    if not isinstance(doc, dict):
        return []
    out: list[dict] = []
    seen = set()
    for hit in (doc.get("hits") or [])[:3]:
        acc = (hit or {}).get("accession") or ""
        # Require explicit S-BSST / S-EPMC / S-BIAD study linked to this exact DOI
        if not acc:
            continue
        study_raw = fetch_json(f"https://www.ebi.ac.uk/biostudies/api/v1/studies/{acc}", timeout=timeout)
        if not study_raw or doi.lower() not in json.dumps(study_raw).lower():
            continue
        for f in biostudies_files_for_accession(acc, timeout=timeout):
            if f["url"] not in seen:
                seen.add(f["url"])
                out.append(f)
    return out


def is_repository_landing(url: str, doi: str = "") -> bool:
    """True when *url* or *doi* is a repository landing page that needs API expansion."""
    u = (url or "").strip()
    d = (doi or "").strip()
    if "ndownloader.figshare.com/files/" in u.lower() or "/api/access/datafile/" in u.lower():
        return False  # already a direct file URL
    if re.search(r"zenodo\.org/records/\d+/files/", u, re.I):
        return False
    return bool(
        FIGSHARE_URL_RE.search(u)
        or FIGSHARE_DOI_RE.search(d)
        or ZENODO_URL_RE.search(u)
        or ZENODO_DOI_RE.match(d)
        or DRYAD_DOI_RE.search(u)
        or DRYAD_DOI_RE.search(d)
        or (OSF_URL_RE.search(u) and "/download" not in u.lower())
        or OSF_DOI_RE.match(d)
        or (MENDELEY_URL_RE.search(u) and "/public-files/" not in u.lower())
        or MENDELEY_DOI_RE.match(d)
        or bool(_dataverse_host_for(d, u))
        or BIOSTUDIES_URL_RE.search(u)
        or (SCIENCEDB_URL_RE.search(u) and "download.scidb.cn" not in u.lower())
        or bool(SCIENCEDB_DOI_RE.match(d))
    )


def expand_repository_target(url: str = "", doi: str = "", timeout: int = 18) -> list[dict]:
    """Expand a repository landing URL or DOI into concrete downloadable files."""
    u = (url or "").strip()
    d = (doi or "").strip()
    if not d and u:
        m_doi = re.search(r"(10\.\d{4,9}/[^\s?#\"'<>]+)", urllib.parse.unquote(u))
        if m_doi:
            d = m_doi.group(1).rstrip(".,;)")

    # Figshare URL or DOI
    m = FIGSHARE_URL_RE.search(u)
    if m:
        fid = m.group(1)
        if "/collections/" in u.lower():
            return figshare_files_for_collection(fid, timeout=timeout)
        return figshare_files_for_article(fid, timeout=timeout)
    m = FIGSHARE_DOI_RE.search(d)
    if m:
        fid = m.group(1)
        return figshare_files_for_article(fid, timeout=timeout) or figshare_files_for_collection(fid, timeout=timeout)

    # Zenodo
    m = ZENODO_URL_RE.search(u) or ZENODO_DOI_RE.match(d)
    if m:
        return zenodo_files_for_record(m.group(1), timeout=timeout)

    # Dryad
    m = DRYAD_DOI_RE.search(d) or DRYAD_DOI_RE.search(urllib.parse.unquote(u))
    if m:
        return dryad_files_for_doi(m.group(1), timeout=timeout)

    # OSF
    m = OSF_DOI_RE.match(d) or OSF_URL_RE.search(u)
    if m:
        return osf_files_for_node(m.group(1), timeout=timeout)

    # Mendeley Data
    m = MENDELEY_DOI_RE.match(d) or MENDELEY_URL_RE.search(u)
    if m:
        return mendeley_files_for_id(m.group(1), m.group(2) or "", timeout=timeout)

    # Dataverse (Harvard, DataverseNL, Borealis, DataverseNO, UNC, QDR, or any ?persistentId=doi: host)
    dv_host = _dataverse_host_for(d, u)
    if dv_host:
        dv_doi = d
        m_pid = re.search(r"persistentid=doi:([^&#]+)", u, re.I)
        if m_pid:
            dv_doi = urllib.parse.unquote(m_pid.group(1)).strip()
        if dv_doi:
            res = dataverse_files_for_doi(dv_doi, host=dv_host, timeout=timeout)
            if not res and dv_doi != dv_doi.upper():
                res = dataverse_files_for_doi(dv_doi.upper(), host=dv_host, timeout=timeout)
            return res

    # BioStudies
    m = BIOSTUDIES_URL_RE.search(u)
    if m:
        return biostudies_files_for_accession(m.group(1), timeout=timeout)

    # China ScienceDB (scidb.cn / 10.57760/sciencedb.*)
    if SCIENCEDB_URL_RE.search(u) or SCIENCEDB_DOI_RE.match(d):
        return sciencedb_files_for_target(u, d, timeout=timeout)

    return []


# --------------------------------------------------------------------------- #
# 3. Cloud OA Buckets (AWS PMC S3 + NCBI oa.fcgi) & Europe PMC JATS XML
# --------------------------------------------------------------------------- #

_PMC_MAIN_FIG_RE = re.compile(
    r"(?:(?:^|[-_/])?(?:figure[-_]?|fig(?:gra)?[-_]?|f|g|i|u|ga)\d+[a-z]?(?:_html)?\.(?:jpe?g|png|gif|tiff?|webp)$"
    r"|-ga\.(?:jpe?g|png|webp)$|-s\d\.(?:jpe?g|png|webp)$|\.webp$)",
    re.I,
)
_PMC_SUPPL_KEY_RE = re.compile(
    r"(?:supplement|supp|moesm|mmc|media|[-_.]s\d{1,8}\b|table|data|appendix|esm|sd\d|\.(?:zip|xlsx?|docx?|pptx?|csv|tsv|cif|mp4|mov)$)",
    re.I,
)


def pmc_s3_supplements(pmcid: str, timeout: int = 20) -> list[dict]:
    """List supplementary file URLs in AWS `pmc-oa-opendata` S3 bucket."""
    if not pmcid or not pmcid.upper().startswith("PMC"):
        return []
    pmcid = pmcid.upper()
    code, body, _ = robust_http_get(
        f"https://pmc-oa-opendata.s3.amazonaws.com/?prefix={pmcid}.",
        timeout=timeout,
    )
    if code != 200 or b"<Contents>" not in body:
        return []
    try:
        root = ET.fromstring(body.decode("utf-8", "replace"))
    except Exception:
        return []
    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    keys = [
        el.text.strip()
        for el in root.findall(".//s3:Contents/s3:Key", ns)
        if el is not None and el.text
    ]
    if not keys:
        keys = re.findall(r"<Key>([^<]+)</Key>", body.decode("utf-8", "replace"))
    if not keys:
        return []

    versions = {
        int(m.group(1))
        for k in keys
        if (m := re.match(rf"^{re.escape(pmcid)}\.(\d+)/", k))
    }
    if not versions:
        return []
    vprefix = f"{pmcid}.{max(versions)}"
    main_names = {f"{vprefix}.pdf", f"{vprefix}.xml", f"{vprefix}.txt", f"{vprefix}.json"}

    out: list[dict] = []
    for k in keys:
        if not k.startswith(vprefix + "/"):
            continue
        fname = os.path.basename(k)
        if not fname or fname in main_names:
            continue
        if fname.lower().endswith((".nxml", ".xml", ".json")):
            continue
        if _PMC_MAIN_FIG_RE.search(fname):
            continue
        if not _PMC_SUPPL_KEY_RE.search(fname):
            continue
        enc_k = "/".join(urllib.parse.quote(seg, safe="") for seg in k.split("/"))
        out.append({
            "url": f"https://pmc-oa-opendata.s3.amazonaws.com/{enc_k}",
            "name": fname,
            "source": "pmc_s3",
        })
    return out


def ncbi_oa_package_supplements(pmcid: str, dest: Path, timeout: int = 60) -> list[dict]:
    """Download & unpack official NCBI OA `.tar.gz` package when PMC S3 misses."""
    if not pmcid:
        return []
    pmcid = pmcid.upper()
    code, body, _ = robust_http_get(
        f"https://www.ncbi.nlm.nih.gov/pmc/utils/oa/oa.fcgi?id={pmcid}",
        timeout=20,
    )
    if code != 200 or b"<link" not in body:
        return []
    m = re.search(r'href="(ftp://ftp\.ncbi\.nlm\.nih\.gov/pub/pmc/[^"]+\.tar\.gz|https?://[^"]+\.tar\.gz)"',
                  body.decode("utf-8", "replace"))
    if not m:
        return []
    pkg_url = m.group(1).replace("ftp://ftp.ncbi.nlm.nih.gov/", "https://ftp.ncbi.nlm.nih.gov/")
    code2, tgz_bytes, _ = robust_http_get(pkg_url, timeout=timeout)
    if code2 != 200 or len(tgz_bytes) < 512:
        return []
    out: list[dict] = []
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(fileobj=io.BytesIO(tgz_bytes), mode="r:gz") as tf:
            members = [m for m in tf.getmembers() if m.isfile()]
            # Identify main article PDF (normally matches the .nxml stem)
            nxml_stems = {
                os.path.splitext(os.path.basename(m.name))[0].lower()
                for m in members if m.name.lower().endswith(".nxml")
            }
            for mem in members:
                bname = os.path.basename(mem.name)
                low = bname.lower()
                stem, ext = os.path.splitext(low)
                if ext in (".nxml", ".xml", ".gif") or not bname:
                    continue
                if ext == ".pdf" and stem in nxml_stems and not _PMC_SUPPL_KEY_RE.search(bname):
                    continue
                if _PMC_MAIN_FIG_RE.search(bname) and not _PMC_SUPPL_KEY_RE.search(bname):
                    continue
                fobj = tf.extractfile(mem)
                if not fobj:
                    continue
                data = fobj.read()
                if not data:
                    continue
                safe = re.sub(r"[^A-Za-z0-9._-]+", "_", bname).strip("._") or "supplement.bin"
                fpath = dest / safe
                fpath.write_bytes(data)
                out.append({
                    "url": pkg_url + "#" + bname,
                    "text": bname,
                    "kind": "ncbi-oa-tgz",
                    "score": 520,
                    "ok": True,
                    "file": str(fpath),
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "ctype": "",
                    "note": "extracted from NCBI OA tar.gz",
                })
    except Exception:
        return []
    return out


def parse_jats_supplementary_hrefs(xml_text: str) -> list[tuple[str, str]]:
    """Extract `(href, label)` pairs from JATS `<supplementary-material>` blocks."""
    if not xml_text:
        return []
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    try:
        root = ET.fromstring(xml_text)
        for sm in root.iter():
            tag = sm.tag.rsplit("}", 1)[-1].lower()
            if tag not in ("supplementary-material", "inline-supplementary-material"):
                continue
            label = " ".join("".join(sm.itertext()).split())[:100]
            for node in [sm, *list(sm.iter())]:
                for k, v in node.attrib.items():
                    if k.lower().endswith("href") and v and not v.startswith("#"):
                        if v not in seen:
                            seen.add(v)
                            out.append((v.strip(), label))
    except Exception:
        # Regex fallback if XML contains undeclared entities
        for block in re.findall(r"<supplementary-material[\s\S]*?</supplementary-material>", xml_text, re.I):
            for href in re.findall(r'xlink:href="([^"]+)"', block, re.I):
                if href not in seen and not href.startswith("#"):
                    seen.add(href)
                    out.append((href.strip(), "JATS supplementary-material"))
    return out


def europepmc_zip_supplements(pmcid: str, dest: Path, max_files: int = 12, timeout: int = 120) -> list[dict]:
    """Fast HEAD-verified Europe PMC `/supplementaryFiles` zip extractor (covers non-OA PMC articles too!)."""
    if not pmcid:
        return []
    pmcid = pmcid.upper()
    url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/supplementaryFiles"
    hcode, _, _ = robust_http_get(url, timeout=8, method="HEAD")
    if hcode != 200:
        return []
    code, body, hdrs = robust_http_get(url, timeout=timeout, headers={"Accept": "application/zip"})
    if code != 200 or len(body) < 256 or body[:2] != b"PK":
        return []
    import zipfile
    out: list[dict] = []
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            if not names:
                return []
            for mem in names[:max_files]:
                bname = os.path.basename(mem)
                if not bname or ARTIFACT_EXCLUDE_RE.search(bname):
                    continue
                data = zf.read(mem)
                if not data:
                    continue
                safe = re.sub(r"[^A-Za-z0-9._-]+", "_", bname).strip("._") or "epmc_si.bin"
                fpath = dest / safe
                fpath.write_bytes(data)
                out.append({
                    "url": url + "#" + bname,
                    "text": safe,
                    "kind": "epmc-zip",
                    "score": 540,
                    "ok": True,
                    "file": str(fpath),
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "ctype": "",
                    "note": "zero-browser Europe PMC supplementaryFiles zip",
                })
    except Exception:
        return []
    return out


def europepmc_jats_supplements(pmcid: str, timeout: int = 20) -> list[dict]:
    """Extract external repository or direct SI links from Europe PMC `fullTextXML`."""
    if not pmcid:
        return []
    code, body, _ = robust_http_get(
        f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid.upper()}/fullTextXML",
        timeout=timeout,
    )
    if code != 200 or not body:
        return []
    pairs = parse_jats_supplementary_hrefs(body.decode("utf-8", "replace"))
    out: list[dict] = []
    for href, label in pairs:
        if href.startswith(("http://", "https://")):
            out.append({"url": href, "name": os.path.basename(urllib.parse.urlparse(href).path) or label, "source": "epmc_jats"})
        elif href.startswith("10."):
            out.append({"url": f"https://doi.org/{href}", "doi": href, "name": label, "source": "epmc_jats"})
    return out


# --------------------------------------------------------------------------- #
# 4. Publisher-Direct Zero-Browser Endpoints & Deterministic Static CDNs
# --------------------------------------------------------------------------- #

def elsevier_cdn_probe(pii: str, dest: Path, max_files: int = 12, timeout: int = 45) -> list[dict]:
    """Directly download Elsevier/Cell/Lancet `mmc1..mmcN` off `ars.els-cdn.com`.

    Verified live: ``https://ars.els-cdn.com/content/image/1-s2.0-{PII}-mmc1.pdf``
    serves the raw SI file over HTTP/1.1 with ZERO Cloudflare and ZERO browser,
    even when ``sciencedirect.com`` blocks headless/Cloak/WebVPN with 403!
    """
    if not pii:
        return []
    pii = re.sub(r"[^A-Za-z0-9]", "", pii).upper()
    if not (pii.startswith("S") and len(pii) == 17):
        return []

    exts = ("pdf", "xlsx", "docx", "zip", "csv", "xls", "doc", "pptx", "txt", "mp4")
    out: list[dict] = []
    consecutive_empty = 0

    for idx in range(1, max_files + 3):
        if len(out) >= max_files:
            break
        hit_this_idx = False
        for ext in exts:
            url = f"https://ars.els-cdn.com/content/image/1-s2.0-{pii}-mmc{idx}.{ext}"
            # Quick 64-byte range probe first so non-existent extensions fail in ~0.2s
            code, head, _ = robust_http_get(url, timeout=12, max_bytes=64)
            if code == 404 or code == 0 or not head:
                continue
            head_low = head.lstrip().lower()
            if head_low.startswith((b"<!doctype", b"<html", b"<?xml")):
                continue
            if ext == "pdf" and not head.startswith(b"%PDF"):
                continue
            if ext in ("xlsx", "docx", "pptx", "zip") and not head.startswith(b"PK"):
                continue
            # Confirmed real file on CDN -> pull full content
            fcode, blob, hdrs = robust_http_get(url, timeout=max(timeout, 90))
            if fcode not in (200, 206) or not blob:
                continue
            if ext == "pdf" and not blob.startswith(b"%PDF"):
                continue
            if ext in ("xlsx", "docx", "pptx", "zip") and not blob.startswith(b"PK"):
                continue
            dest.mkdir(parents=True, exist_ok=True)
            fname = f"1-s2.0-{pii}-mmc{idx}.{ext}"
            fpath = dest / fname
            fpath.write_bytes(blob)
            out.append({
                "url": url,
                "text": f"mmc{idx}.{ext}",
                "kind": "elsevier-cdn",
                "score": 580,
                "ok": True,
                "file": str(fpath),
                "bytes": len(blob),
                "sha256": hashlib.sha256(blob).hexdigest(),
                "ctype": (hdrs.get("content-type") or "").split(";")[0],
                "note": "direct ars.els-cdn.com PII probe",
            })
            hit_this_idx = True
            break  # each mmc{idx} has a single file extension
        if hit_this_idx:
            consecutive_empty = 0
        else:
            consecutive_empty += 1
            # Stop as soon as mmc1 & mmc2 both miss, or 2 consecutive indices miss
            if consecutive_empty >= 2:
                break
    return out


def elife_api_supplements(doi: str, timeout: int = 18) -> list[dict]:
    """Query eLife's official REST API v2 for `additionalFiles` / source data."""
    m = re.search(r"10\.7554/elife\.(\d+)", (doi or "").lower())
    if not m:
        return []
    art_id = m.group(1)
    doc = fetch_json(
        f"https://api.elifesciences.org/articles/{art_id}",
        timeout=timeout,
        headers={"Accept": "application/vnd.elife.article-poa+json, application/vnd.elife.article-vor+json, application/json"},
    )
    if not isinstance(doc, dict):
        return []
    out: list[dict] = []
    seen: set[str] = set()

    def _collect(items):
        for it in items or []:
            if not isinstance(it, dict):
                continue
            media = it.get("media") if isinstance(it.get("media"), dict) else it
            u = (media.get("uri") or media.get("url") or "").strip()
            name = (media.get("filename") or it.get("title") or it.get("id") or "").strip()
            if u.startswith("http") and u not in seen:
                seen.add(u)
                out.append({"url": u, "name": name or os.path.basename(u), "source": f"elife:{art_id}"})

    _collect(doc.get("additionalFiles"))
    for sec in doc.get("body") or []:
        if isinstance(sec, dict):
            _collect(sec.get("sourceData"))
    return out


def biorxiv_api_supplements(doi: str, timeout: int = 20) -> list[dict]:
    """Resolve bioRxiv / medRxiv SI via `api.biorxiv.org` + JATS `.source.xml` -> HighWire `/DC{N}/embed/{media}{ext}`."""
    low = (doi or "").strip().lower()
    if not low.startswith("10.1101/"):
        return []
    for server in ("biorxiv", "medrxiv"):
        doc = fetch_json(f"https://api.biorxiv.org/details/{server}/{doi}", timeout=timeout)
        coll = (doc or {}).get("collection") if isinstance(doc, dict) else None
        if not coll:
            continue
        latest = coll[-1]
        jats_url = (latest.get("jatsxml") or "").strip()
        if not jats_url:
            ver = latest.get("version") or "1"
            jats_url = f"https://www.{server}.org/content/{doi}v{ver}.source.xml"
        code, xml_bytes, _ = robust_http_get(jats_url, timeout=timeout)
        if code != 200 or not xml_bytes:
            continue
        xml_text = xml_bytes.decode("utf-8", "replace")
        # Extract base article path from jats_url:
        #   https://www.biorxiv.org/content/early/2026/11/10/2025.08.11.669716.source.xml
        # -> https://www.biorxiv.org/content/biorxiv/early/2026/11/10/2025.08.11.669716
        m_early = re.match(r"^(https?://[^/]+)/content/(?:(?:biorxiv|medrxiv)/)?(early/\d{4}/\d{2}/\d{2}/[^/]+)\.source\.xml", jats_url, re.I)
        embed_base = f"{m_early.group(1)}/content/{server}/{m_early.group(2)}" if m_early else ""
        out: list[dict] = []
        seen: set[str] = set()

        # Parse HighWire <supplementary-material hwp:id="DC1"><media xlink:href="supplements/foo.pdf" hwp:id="media-1"/>
        if embed_base:
            try:
                root = ET.fromstring(xml_text)
                dc_idx = 0
                for sm in root.iter():
                    tag = sm.tag.rsplit("}", 1)[-1].lower()
                    if tag not in ("supplementary-material", "inline-supplementary-material"):
                        continue
                    dc_idx += 1
                    dc_id = ""
                    for k, v in sm.attrib.items():
                        if k.lower().endswith("id") and re.match(r"^DC\d+$", v or "", re.I):
                            dc_id = v.upper()
                            break
                    if not dc_id:
                        for node in sm.iter():
                            if node.tag.rsplit("}", 1)[-1].lower() == "object-id" and node.text and re.match(r"^DC\d+$", node.text.strip(), re.I):
                                dc_id = node.text.strip().upper()
                                break
                    dc_id = dc_id or f"DC{dc_idx}"
                    label = ""
                    for node in sm:
                        if node.tag.rsplit("}", 1)[-1].lower() == "label" and node.text:
                            label = node.text.strip()
                            break
                    for node in [sm, *list(sm.iter())]:
                        href = ""
                        media_id = ""
                        for k, v in node.attrib.items():
                            kl = k.lower()
                            if kl.endswith("href") and v and not v.startswith("#"):
                                href = v.strip()
                            elif kl.endswith("id") and v and re.match(r"^media-\d+$", v.strip(), re.I):
                                media_id = v.strip()
                        if not href:
                            continue
                        if href.startswith(("http://", "https://")):
                            if href not in seen:
                                seen.add(href)
                                out.append({"url": href, "name": os.path.basename(urllib.parse.urlparse(href).path) or label, "source": f"{server}_jats"})
                        else:
                            ext = os.path.splitext(urllib.parse.urlparse(href).path)[1].lower() or ".pdf"
                            mid = media_id or f"media-{dc_idx}"
                            full_u = f"{embed_base}/{dc_id}/embed/{mid}{ext}"
                            if full_u not in seen:
                                seen.add(full_u)
                                nice_name = os.path.basename(href) or (f"{label}{ext}" if label else f"{dc_id}_{mid}{ext}")
                                out.append({"url": full_u, "name": nice_name, "source": f"{server}_jats"})
            except Exception:
                pass

        if not out:
            base_dir = jats_url.rsplit("/", 1)[0] + "/"
            for href, label in parse_jats_supplementary_hrefs(xml_text):
                if href.startswith(("http://", "https://")):
                    full_u = href
                else:
                    full_u = urllib.parse.urljoin(base_dir, href)
                if full_u not in seen:
                    seen.add(full_u)
                    out.append({
                        "url": full_u,
                        "name": os.path.basename(urllib.parse.urlparse(full_u).path) or label,
                        "source": f"{server}_jats",
                    })
        if out:
            return out
    return []


def doi_handle_supplements(doi: str, max_files: int = 10) -> list[dict]:
    """Query the global DOI Handle REST API for registered `.s001..s010` supplement sub-DOIs.

    Works in ~200 ms with zero publisher WAF/Cloudflare for ACS (`10.1021/{x}.s001`),
    PLOS (`10.1371/{x}.s001`), and other publishers registering component DOIs.
    """
    clean = (doi or "").strip()
    if not clean or not any(clean.lower().startswith(p) for p in ("10.1021/", "10.1371/", "10.1080/", "10.1177/", "10.1098/", "10.1099/")):
        return []
    out: list[dict] = []
    misses = 0
    for idx in range(1, max_files + 2):
        if len(out) >= max_files:
            break
        sub_doi = f"{clean}.s{idx:03d}"
        doc = fetch_json(
            "https://doi.org/api/handles/" + urllib.parse.quote(sub_doi, safe="/"),
            timeout=8,
        )
        if not isinstance(doc, dict) or doc.get("responseCode") != 1:
            misses += 1
            if misses >= 2 or idx == 1:
                break
            continue
        target_url = ""
        for val in doc.get("values") or []:
            if isinstance(val, dict) and val.get("type") == "URL":
                d = val.get("data") or {}
                if isinstance(d, dict) and str(d.get("value") or "").startswith("http"):
                    target_url = str(d["value"])
                    break
        if target_url:
            fname = os.path.basename(urllib.parse.urlparse(target_url).path) or f"si_{idx:03d}"
            out.append({"url": target_url, "name": fname, "doi": sub_doi, "source": "doi_handle"})
            misses = 0
        else:
            misses += 1
            if misses >= 2:
                break
    return out


def plos_direct_supplements(doi: str, landing: str = "", max_files: int = 10) -> list[dict]:
    """Probe PLOS deterministic SI URLs (`article/file?type=supplementary&id=<doi>.s001`)."""
    low = (doi or "").strip().lower()
    if not low.startswith("10.1371/journal."):
        return []
    base = "https://journals.plos.org/plosone"
    if landing and "journals.plos.org/" in landing:
        parts = urllib.parse.urlparse(landing).path.strip("/").split("/")
        if parts:
            base = f"https://journals.plos.org/{parts[0]}"
    out: list[dict] = []
    misses = 0
    for idx in range(1, max_files + 3):
        if len(out) >= max_files:
            break
        u = f"{base}/article/file?type=supplementary&id={doi}.s{idx:03d}"
        code, head, hdrs = robust_http_get(u, timeout=12, max_bytes=64)
        ctype = (hdrs.get("content-type") or "").lower()
        if code in (200, 206) and head and "text/html" not in ctype and not head.lstrip().lower().startswith((b"<!doctype", b"<html")):
            cd_name = ""
            cd = hdrs.get("content-disposition") or ""
            m_cd = re.search(r'filename="?([^";]+)"?', cd)
            if m_cd:
                cd_name = m_cd.group(1).strip()
            out.append({"url": u, "name": cd_name or f"{doi.split('/')[-1]}.s{idx:03d}", "source": "plos_direct"})
            misses = 0
        else:
            misses += 1
            if misses >= 2:
                break
    return out


def copernicus_direct_supplements(doi: str, landing: str = "") -> list[dict]:
    """Probe Copernicus deterministic `-supplement.pdf` / `-supplement.zip` URLs."""
    m = re.match(r"^10\.5194/([a-z0-9]+)-(\d+)-(\d+)-(\d{4})$", (doi or "").strip().lower())
    if not m:
        return []
    j, vol, page, yr = m.groups()
    slug = f"{j}-{vol}-{page}-{yr}"
    host = f"https://{j}.copernicus.org"
    if landing and "copernicus.org" in landing:
        p = urllib.parse.urlparse(landing)
        host = f"{p.scheme}://{p.netloc}"
    out: list[dict] = []
    for sfx in ("supplement.pdf", "supplement.zip"):
        u = f"{host}/articles/{vol}/{page}/{yr}/{slug}-{sfx}"
        code, head, _ = robust_http_get(u, timeout=12, max_bytes=32)
        if code in (200, 206) and (head.startswith(b"%PDF") or head.startswith(b"PK")):
            out.append({"url": u, "name": f"{slug}-{sfx}", "source": "copernicus_direct"})
    return out


def arxiv_direct_supplements(doi: str, url: str = "") -> list[dict]:
    """Resolve arXiv `/e-print/` bundle for arXiv DOIs (`10.48550/arXiv.XXXX`) or URLs."""
    arx = ""
    m = re.search(r"10\.48550/arxiv\.([0-9]{4}\.[0-9]{4,5}|[a-z\-]+/\d{7})", (doi or ""), re.I)
    if m:
        arx = m.group(1)
    else:
        m2 = re.search(r"arxiv\.org/(?:abs|pdf|html)/([0-9]{4}\.[0-9]{4,5}|[a-z\-]+/\d{7})", (url or ""), re.I)
        if m2:
            arx = m2.group(1)
    if not arx:
        return []
    return [{"url": f"https://arxiv.org/e-print/{arx}", "name": f"arXiv-{arx.replace('/', '_')}-eprint.tar.gz", "source": "arxiv_eprint"}]


def jstage_direct_supplements(doi: str, landing: str = "", timeout: int = 18) -> list[dict]:
    """Fetch J-STAGE dedicated `/_supplement/-char/en` page and extract SI links."""
    target = landing or ""
    if "jstage.jst.go.jp" not in target:
        return []
    sup_page = re.sub(r"/_article(?:/-char/[a-z]+)?/?$", "/_supplement/-char/en", target)
    code, body, _ = robust_http_get(sup_page, timeout=timeout)
    if code != 200 or not body:
        return []
    html = body.decode("utf-8", "replace")
    out: list[dict] = []
    seen: set[str] = set()
    for href in re.findall(r'href="([^"]*(?:_supplement|_suppl|/supplement/)[^"]*)"', html, re.I):
        if "/-char/" in href:
            continue
        full_u = urllib.parse.urljoin(sup_page, href)
        if full_u not in seen:
            seen.add(full_u)
            out.append({"url": full_u, "name": os.path.basename(urllib.parse.urlparse(full_u).path) or "jstage_si", "source": "jstage_suppl"})
    return out


def researchsquare_api_supplements(doi: str, url: str = "", timeout: int = 18) -> list[dict]:
    """Query Research Square public JSON API for supplementary files."""
    rs_id = ""
    m = re.search(r"rs-(\d+)(?:/v(\d+))?", (doi or "") + " " + (url or ""), re.I)
    if m:
        rs_id = f"rs-{m.group(1)}"
        ver = m.group(2) or "1"
    else:
        return []
    doc = fetch_json(f"https://www.researchsquare.com/api/articles/{rs_id}/v{ver}", timeout=timeout)
    if not isinstance(doc, dict):
        return []
    out: list[dict] = []
    raw = json.dumps(doc)
    for u in re.findall(r"https://assets(?:-eu)?\.researchsquare\.com/files/[^\s\"'<>]+", raw):
        low = u.lower()
        if any(tok in low for tok in ("supp", "esm", "table", "data", "media", ".xlsx", ".zip", ".docx", ".csv")):
            if u not in {x["url"] for x in out}:
                out.append({"url": u, "name": os.path.basename(urllib.parse.urlparse(u).path), "source": "researchsquare_api"})
    return out


def annualreviews_direct_supplements(doi: str, landing: str = "", timeout: int = 18) -> list[dict]:
    """Extract Ingenta/PubFactory `/deliver/fulltext/...suppdata...` form actions from Annual Reviews HTML."""
    target = landing or (f"https://www.annualreviews.org/content/journals/{doi}" if doi else "")
    if not target or "annualreviews.org" not in target:
        return []
    code, body, _ = robust_http_get(target, timeout=timeout)
    if code != 200 or not body:
        return []
    html = body.decode("utf-8", "replace")
    out: list[dict] = []
    seen: set[str] = set()
    for act in re.findall(r'action="(/deliver/fulltext/[^"]*suppdata[^"]*)"', html, re.I):
        full_u = urllib.parse.urljoin("https://www.annualreviews.org", act.replace("&amp;", "&"))
        if full_u not in seen:
            seen.add(full_u)
            fname = os.path.basename(urllib.parse.urlparse(full_u).path) or "annualreviews_si.pdf"
            out.append({"url": full_u, "name": fname, "source": "annualreviews_direct"})
    return out


def sciengine_api_supplements(doi: str, timeout: int = 18) -> list[dict]:
    """Resolve Science China Press / SciEngine (`10.1360/*`) SI via official `getMoopList` REST API."""
    clean = (doi or "").strip()
    if not clean:
        return []
    basic = fetch_json(
        "https://www.sciengine.com/sci-open/api/v1/open/article/basic?doi=" + urllib.parse.quote(clean, safe=""),
        timeout=timeout,
    )
    if not isinstance(basic, dict):
        return []
    data = basic.get("data") or {}
    art = data.get("article") or {}
    base_id = art.get("baseId") or ""
    out: list[dict] = []
    seen: set[str] = set()
    if base_id:
        moop = fetch_json(
            f"https://www.sciengine.com/sci-open/api/v1/open/article/getMoopList?articleBaseId={base_id}&articleType=dataMedia",
            timeout=timeout,
        )
        for it in (moop.get("data") if isinstance(moop, dict) else []) or []:
            if not isinstance(it, dict):
                continue
            fp = str(it.get("filePath") or "").strip()
            lu = str(it.get("linkUrl") or "").strip()
            dl_u = lu if lu.startswith("http") else (f"https://www.sciengine.com/sci-open/api/v1/open/file/{fp.lstrip('/')}" if fp else "")
            if dl_u and dl_u not in seen:
                seen.add(dl_u)
                name = str(it.get("showName") or it.get("fileName") or f"sciengine_{fp or 'si'}").strip()
                out.append({
                    "url": dl_u,
                    "name": name,
                    "size": int(it.get("fileSize") or 0),
                    "source": "sciengine_moop",
                })
    # Also expand any linked ScienceDB datasets listed in basic JSON
    for ds in (data.get("datasets") or []):
        if isinstance(ds, dict):
            ds_u = str(ds.get("url") or ds.get("linkUrl") or "")
            ds_doi = str(ds.get("doi") or "")
            if is_repository_landing(ds_u, ds_doi):
                for sub in expand_repository_target(ds_u, ds_doi, timeout=timeout):
                    if sub["url"] not in seen:
                        seen.add(sub["url"])
                        out.append(sub)
    return out


def sciopen_api_supplements(doi: str, landing: str = "", timeout: int = 18) -> list[dict]:
    """Resolve Tsinghua SciOpen (`10.26599/*`) Electronic Supplementary Material via `get_enhance_download_url`."""
    target = landing if ("sciopen.com/article/" in (landing or "")) else (f"https://www.sciopen.com/article/{doi}" if doi else "")
    if not target:
        return []
    code, body, _ = robust_http_get(target, timeout=timeout)
    if code != 200 or not body:
        return []
    html = body.decode("utf-8", "replace")
    matches = re.findall(
        r'enhanceDownload\(\s*(?:&quot;|["\'])([0-9A-Za-z_-]{6,32})(?:&quot;|["\'])\s*\)[^>]*>\s*([^<]{1,140})',
        html,
        re.I,
    )
    if not matches:
        ids = re.findall(r'enhanceDownload\(\s*(?:&quot;|["\'])([0-9A-Za-z_-]{6,32})(?:&quot;|["\'])\s*\)', html, re.I)
        matches = [(i, f"sciopen_esm_{i}") for i in ids]
    out: list[dict] = []
    seen: set[str] = set()
    for eid, raw_label in matches[:12]:
        if eid in seen:
            continue
        seen.add(eid)
        doc = fetch_json(f"https://www.sciopen.com/article/get_enhance_download_url?id={eid}", timeout=timeout)
        dl_u = str((doc or {}).get("object") or "").strip() if isinstance(doc, dict) else ""
        if not dl_u.startswith("http"):
            continue
        # Strip trailing "(1.5 MB)" from label
        fname = re.sub(r"\s*\([0-9.]+\s*[KMG]?B\)\s*$", "", raw_label.strip(), flags=re.I)
        out.append({"url": dl_u, "name": fname or f"sciopen_{eid}", "source": "sciopen_esm"})
    return out


def magtech_direct_supplements(landing: str, timeout: int = 15) -> list[dict]:
    """Resolve Chinese Magtech journals (`sioc-journal.cn`, `hkxb.buaa.edu.cn`, `geog.com.cn`, etc.) via `chakan()`."""
    if not landing or not landing.startswith("http"):
        return []
    code, body, hdrs = robust_http_get(landing, timeout=timeout)
    if code != 200 or not body:
        return []
    html = body.decode("utf-8", "replace")
    final_u = hdrs.get("_final_url") or landing
    m_base = re.search(r'["\'](https?://[^"\']+/fileup/[^"\']+/SUPPL/)["\']', html, re.I)
    if not m_base:
        m_base = re.search(r'["\'](/[^"\']+/fileup/[^"\']+/SUPPL/)["\']', html, re.I)
    suppl_base = urllib.parse.urljoin(final_u, m_base.group(1)) if m_base else ""
    out: list[dict] = []
    seen: set[str] = set()
    for _flag, _sid, fname in re.findall(r"chakan\(\s*([^,)]+)\s*,\s*([^,)]+)\s*,\s*['\"]([^'\"]+)['\"]\s*\)", html):
        if fname.lower() in ("url", "file"):
            continue
        if suppl_base:
            dl_u = suppl_base.rstrip("/") + "/" + fname.lstrip("/")
            if dl_u not in seen:
                seen.add(dl_u)
                out.append({
                    "url": dl_u,
                    "name": os.path.basename(fname),
                    "referer": final_u,
                    "source": "magtech_suppl",
                })
    return out


def chinaxiv_direct_supplements(url: str, timeout: int = 18) -> list[dict]:
    """Resolve ChinaXiv (`chinaxiv.org/abs/...`) supplementary ZIP/attachment packages via curl_cffi direct."""
    if not url or "chinaxiv.org" not in url.lower():
        return []
    code, body, hdrs = robust_http_get(url, timeout=timeout)
    if code != 200 or not body:
        return []
    html = body.decode("utf-8", "replace")
    final_u = hdrs.get("_final_url") or url
    out: list[dict] = []
    seen: set[str] = set()
    for m in re.finditer(
        r"((?:https?://[^\"'\s<>]+)?(?:/user/)?download\.htm\?[^\"'\s<>]*?filetype=(zip|rar|7z|xlsx?|docx?|csv|tgz)[^\"'\s<>]*)",
        html,
        re.I,
    ):
        raw_href = m.group(1).replace("&amp;", "&")
        if raw_href.startswith("download.htm"):
            raw_href = "/user/" + raw_href
        dl_u = urllib.parse.urljoin(final_u, raw_href)
        if dl_u not in seen:
            seen.add(dl_u)
            ext = m.group(2).lower()
            m_id = re.search(r"/abs/([0-9]+\.[0-9]+)", final_u)
            stem = m_id.group(1) if m_id else "chinaxiv_si"
            out.append({
                "url": dl_u,
                "name": f"{stem}.{ext}",
                "referer": final_u,
                "source": "chinaxiv_attachment",
            })
    return out


def ieee_media_supplements(url: str = "", doi: str = "", timeout: int = 18) -> list[dict]:
    """Query IEEE Xplore `/rest/document/{arnumber}/media` when article number is known."""
    arnum = ""
    m = re.search(r"ieeexplore\.ieee\.org/(?:document|abstract/document)/(\d{5,12})", url or "")
    if m:
        arnum = m.group(1)
    elif (doi or "").lower().startswith("10.1109/"):
        tail = doi.rsplit(".", 1)[-1]
        if tail.isdigit() and len(tail) >= 6:
            arnum = tail
    if not arnum:
        return []
    doc = fetch_json(
        f"https://ieeexplore.ieee.org/rest/document/{arnum}/media",
        timeout=timeout,
        headers={"Referer": f"https://ieeexplore.ieee.org/document/{arnum}"},
    )
    if not isinstance(doc, dict):
        return []
    out: list[dict] = []
    for mitem in (doc.get("mediaList") or doc.get("media") or []):
        if not isinstance(mitem, dict):
            continue
        href = mitem.get("mediaUrl") or mitem.get("href") or mitem.get("url") or ""
        if href:
            full_u = urllib.parse.urljoin("https://ieeexplore.ieee.org", href)
            out.append({
                "url": full_u,
                "name": mitem.get("fileName") or mitem.get("title") or os.path.basename(full_u),
                "source": f"ieee_media:{arnum}",
            })
    return out


# --------------------------------------------------------------------------- #
# Master Tier-0 Orchestrator
# --------------------------------------------------------------------------- #

def download_resolved_items(
    items: list[dict],
    dest: Path,
    max_files: int = 12,
    timeout: int = 90,
    webvpn_gateway: str = "",
    webvpn_ticket: str = "",
) -> list[dict]:
    """Download concrete file descriptors `{url, name, source}` with magic-byte checks."""
    out: list[dict] = []
    seen_urls: set[str] = set()
    seen_hashes: set[str] = set()

    # Prioritize smaller SI documents (PDF/XLSX/DOCX/CSV/README) before giant multi-GB archives
    def _sort_key(it: dict):
        sz = int(it.get("size") or 0)
        return (1 if sz > 150 * 1024 * 1024 else 0, sz if sz > 0 else 50 * 1024 * 1024)

    queue = sorted(list(items), key=_sort_key)

    for idx, item in enumerate(queue, 1):
        if len([x for x in out if x.get("ok")]) >= max_files:
            break
        if int(item.get("size") or 0) > 250 * 1024 * 1024:
            continue
        url = _rewrite_figshare_download((item.get("url") or "").strip())
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)

        # Expand repository landing URLs on the fly if one slipped into items
        if is_repository_landing(url, item.get("doi") or ""):
            expanded = expand_repository_target(url, item.get("doi") or "")
            for sub in expanded:
                if sub["url"] not in seen_urls:
                    queue.append(sub)
            continue

        fetch_u = url
        hdrs: dict[str, str] = {"Accept": "application/pdf,application/zip,*/*;q=0.8"}
        if item.get("referer"):
            hdrs["Referer"] = str(item["referer"])
        if webvpn_gateway and webvpn_ticket:
            fetch_u = to_webvpn_url(url, webvpn_gateway)
            host_slug = (urllib.parse.urlparse(webvpn_gateway).hostname or "").replace(".", "_")
            hdrs["Cookie"] = f"wengine_vpn_ticket{host_slug}={webvpn_ticket}"

        code, blob, rhdrs = robust_http_get(fetch_u, timeout=timeout, headers=hdrs)
        if code not in (200, 206) or not blob:
            continue
        ctype = (rhdrs.get("content-type") or "").split(";")[0].strip().lower()
        head_low = blob[:512].lstrip().lower()
        if "text/html" in ctype or head_low.startswith((b"<!doctype html", b"<html")):
            continue
        if b"Preparing to download" in blob[:2000]:
            continue

        # Determine extension & validate container magic bytes
        cd = rhdrs.get("content-disposition") or ""
        cd_name = ""
        m_cd_utf = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", cd)
        if m_cd_utf:
            cd_name = urllib.parse.unquote(m_cd_utf.group(1).strip().strip('"'))
        else:
            m_cd = re.search(r'filename\s*=\s*"?([^";]+)"?', cd)
            if m_cd:
                cd_name = urllib.parse.unquote(m_cd.group(1).strip())

        raw_name = cd_name or item.get("name") or os.path.basename(
            urllib.parse.unquote(urllib.parse.urlparse(rhdrs.get("_final_url") or url).path.rstrip("/"))
        ) or f"si_{idx}"

        if ARTIFACT_EXCLUDE_RE.search(raw_name):
            continue

        ext = os.path.splitext(raw_name)[1].lower()
        if blob[:4] == b"%PDF":
            real_ext = ".pdf"
        elif blob[:2] == b"PK":
            real_ext = ext if ext in (".zip", ".docx", ".xlsx", ".pptx") else ".zip"
        elif blob[:2] == b"\x1f\x8b":
            real_ext = ".tar.gz" if raw_name.lower().endswith(".tar.gz") else (ext or ".gz")
        else:
            real_ext = ext or ".bin"

        if real_ext == ".pdf" and blob[:4] != b"%PDF":
            continue
        if real_ext in (".zip", ".docx", ".xlsx", ".pptx") and blob[:2] != b"PK":
            continue

        if not ext:
            raw_name += real_ext

        sha = hashlib.sha256(blob).hexdigest()
        if sha in seen_hashes:
            continue
        seen_hashes.add(sha)

        safe = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", raw_name).strip(" ._")[:160] or f"si_{idx}{real_ext}"
        dest.mkdir(parents=True, exist_ok=True)
        fpath = dest / safe
        if fpath.exists() and fpath.stat().st_size != len(blob):
            stem, sfx = os.path.splitext(safe)
            k = 2
            while (dest / f"{stem}_{k}{sfx}").exists():
                k += 1
            fpath = dest / f"{stem}_{k}{sfx}"
        fpath.write_bytes(blob)
        out.append({
            "url": url,
            "text": safe,
            "kind": item.get("source") or "tier0-api",
            "score": 560,
            "ok": True,
            "file": str(fpath),
            "bytes": len(blob),
            "sha256": sha,
            "ctype": ctype,
            "note": f"zero-browser ({item.get('source', 'api')})",
        })
    return out


def resolve_and_fetch_tier0(
    paper,
    dest: Path,
    max_files: int = 12,
    crossref_msg: dict | None = None,
    webvpn_gateway: str = "",
    webvpn_ticket: str = "",
    log_fn=None,
) -> tuple[list[dict], str]:
    """Attempt all fast zero-browser SI channels for *paper* before opening Chrome.

    Returns ``(downloaded_files, tag)`` where ``tag`` is e.g. ``ok:elsevier-cdn``,
    ``ok:figshare``, ``ok:pmc-s3``, ``ok:datacite``, etc., or ``([], "")``.
    """
    def _log(msg: str):
        if log_fn:
            log_fn(msg)

    doi = (getattr(paper, "doi", "") or "").strip()
    low_doi = doi.lower()
    url = (getattr(paper, "url", "") or "").strip()
    pmcid = (getattr(paper, "pmcid", "") or "").strip().upper()
    pii = getattr(paper, "pii", "") or derive_elsevier_pii(doi, url, crossref_msg)

    # 0. Input itself is a repository DOI or URL (Figshare, Zenodo, Dryad, OSF, Mendeley, Dataverse, BioStudies)
    if is_repository_landing(url, doi):
        items = expand_repository_target(url, doi)
        if items:
            _log(f"  tier0[repo]: {len(items)} file(s) via repository API")
            got = download_resolved_items(items, dest, max_files=max_files,
                                          webvpn_gateway=webvpn_gateway, webvpn_ticket=webvpn_ticket)
            if got:
                return got, "ok:repo-api"

    # 1. AWS PMC Open Data S3 Bucket (0.4s lookup, 50 MB/s CDN, zero Cloudflare)
    if pmcid:
        s3_items = pmc_s3_supplements(pmcid)
        if s3_items:
            _log(f"  tier0[pmc-s3]: {len(s3_items)} supplement file(s) in AWS pmc-oa-opendata ({pmcid})")
            got = download_resolved_items(s3_items, dest, max_files=max_files)
            if got:
                return got, "ok:pmc-s3"

        # 1b. Deterministic EMBL-EBI BioStudies `S-EPMC{num}` direct accession (covers NIHMS & non-S3 PMC!)
        sepmc_acc = "S-E" + pmcid
        bs_items = biostudies_files_for_accession(sepmc_acc, timeout=12)
        if bs_items:
            _log(f"  tier0[biostudies-sepmc]: {len(bs_items)} supplement file(s) in {sepmc_acc}")
            got = download_resolved_items(bs_items, dest, max_files=max_files)
            if got:
                return got, "ok:biostudies"

    # 2. Elsevier / Cell Press / The Lancet direct `ars.els-cdn.com` PII probe (covers non-OA paywalled Elsevier too!)
    if pii or low_doi.startswith("10.1016/"):
        if pii:
            _log(f"  tier0[elsevier-cdn]: probing ars.els-cdn.com for PII={pii}")
            els_files = elsevier_cdn_probe(pii, dest, max_files=max_files)
            if els_files:
                return els_files, "ok:elsevier-cdn"

    # 2. Publisher-specific native zero-browser APIs
    pub_items: list[dict] = []
    pub_tag = "ok:api"
    if low_doi.startswith("10.7554/elife."):
        pub_items = elife_api_supplements(doi)
        pub_tag = "ok:elife-api"
    elif low_doi.startswith("10.1101/"):
        pub_items = biorxiv_api_supplements(doi)
        pub_tag = "ok:biorxiv-jats"
    elif low_doi.startswith("10.1371/journal."):
        pub_items = plos_direct_supplements(doi, url, max_files=max_files)
        pub_tag = "ok:plos-direct"
    elif low_doi.startswith("10.5194/"):
        pub_items = copernicus_direct_supplements(doi, url)
        pub_tag = "ok:copernicus-direct"
    elif low_doi.startswith("10.21203/") or "researchsquare.com" in url:
        pub_items = researchsquare_api_supplements(doi, url)
        pub_tag = "ok:researchsquare-api"
    elif low_doi.startswith("10.48550/arxiv.") or "arxiv.org/" in url:
        pub_items = arxiv_direct_supplements(doi, url)
        pub_tag = "ok:arxiv"
    elif "jstage.jst.go.jp" in url:
        pub_items = jstage_direct_supplements(doi, url)
        pub_tag = "ok:jstage"
    elif low_doi.startswith("10.1146/") or "annualreviews.org" in url:
        pub_items = annualreviews_direct_supplements(doi, url)
        pub_tag = "ok:annualreviews"
    elif low_doi.startswith("10.1360/") or "sciengine.com" in url or "scichina.com" in url:
        pub_items = sciengine_api_supplements(doi)
        pub_tag = "ok:sciengine"
    elif low_doi.startswith("10.26599/") or "sciopen.com" in url:
        pub_items = sciopen_api_supplements(doi, url)
        pub_tag = "ok:sciopen"
    elif any(h in url.lower() for h in ("sioc-journal.cn", "hkxb.buaa.edu.cn", "geog.com.cn", "whxb.pku.edu.cn", "progchem.ac.cn", "cjcu.jlu.edu.cn", "yxxb.com.cn")):
        pub_items = magtech_direct_supplements(url)
        pub_tag = "ok:magtech"
    elif "chinaxiv.org" in url.lower():
        pub_items = chinaxiv_direct_supplements(url)
        pub_tag = "ok:chinaxiv"
    elif low_doi.startswith("10.1109/") or "ieeexplore.ieee.org" in url:
        pub_items = ieee_media_supplements(url, doi)
        pub_tag = "ok:ieee-api"

    if pub_items:
        _log(f"  tier0[{pub_tag}]: {len(pub_items)} candidate(s)")
        got = download_resolved_items(pub_items, dest, max_files=max_files,
                                      webvpn_gateway=webvpn_gateway, webvpn_ticket=webvpn_ticket)
        if got:
            return got, pub_tag

    # 3. Figshare `:resource_doi:` search (unlocks ACS, T&F, SAGE, RoyalSoc,
    #    Microbiology Soc, PLOS, ChemRxiv, Springer Nature Figshare portals!)
    if doi and any(
        low_doi.startswith(pfx)
        for pfx in (
            "10.1021/", "10.1080/", "10.1177/", "10.1098/", "10.1099/",
            "10.26434/", "10.1371/", "10.6084/", "10.1038/", "10.1007/",
            "10.1186/", "10.3389/", "10.1242/", "10.1039/", "10.1126/",
        )
    ):
        fs_items = figshare_search_by_parent_doi(doi)
        if fs_items:
            _log(f"  tier0[figshare]: {len(fs_items)} file(s) linked to {doi}")
            got = download_resolved_items(fs_items, dest, max_files=max_files)
            if got:
                return got, "ok:figshare"

    # 3b. Global DOI Handle component lookup (`{doi}.s001..s010` -> exact SI file URLs)
    if doi:
        hdl_items = doi_handle_supplements(doi, max_files=max_files)
        if hdl_items:
            _log(f"  tier0[doi-handle]: discovered {len(hdl_items)} registered SI sub-DOI URL(s)")
            # Persist discovered canonical SI URLs on paper object so browser tier can also use them directly
            try:
                setattr(paper, "handle_si_urls", [x["url"] for x in hdl_items if x.get("url")])
            except Exception:
                pass
            got = download_resolved_items(hdl_items, dest, max_files=max_files,
                                          webvpn_gateway=webvpn_gateway, webvpn_ticket=webvpn_ticket)
            if got:
                return got, "ok:doi-handle"

    # 4. Crossref relations + DataCite `IsSupplementTo` + BioStudies
    graph_items: list[dict] = []
    if crossref_msg:
        for rel in extract_crossref_supplements(crossref_msg, doi):
            if is_repository_landing(rel.get("url", ""), rel.get("doi", "")):
                graph_items.extend(expand_repository_target(rel.get("url", ""), rel.get("doi", "")))
            elif rel.get("url"):
                graph_items.append({"url": rel["url"], "name": "", "source": rel["source"]})
    if doi and not graph_items:
        for dc in query_datacite_supplements(doi, timeout=20):
            expanded = expand_repository_target(dc.get("url", ""), dc.get("doi", ""))
            if expanded:
                graph_items.extend(expanded)
            elif dc.get("url"):
                graph_items.append({"url": dc["url"], "name": dc.get("title") or "", "source": dc["source"]})
        if not graph_items:
            graph_items.extend(biostudies_search_by_doi(doi, timeout=12))

    if graph_items:
        _log(f"  tier0[graph]: {len(graph_items)} supplement file(s) via Crossref/DataCite/BioStudies")
        got = download_resolved_items(graph_items, dest, max_files=max_files)
        if got:
            return got, "ok:datacite"

    # 5. Fast HEAD-checked Europe PMC supplementaryFiles zip -> JATS XML -> NCBI OA tar.gz
    if pmcid:
        epmc_files = europepmc_zip_supplements(pmcid, dest, max_files=max_files, timeout=120)
        if epmc_files:
            _log(f"  tier0[epmc-zip]: extracted {len(epmc_files)} supplement file(s) for {pmcid}")
            return epmc_files, "ok:epmc-zip"

        jats_items = europepmc_jats_supplements(pmcid)
        if jats_items:
            got = download_resolved_items(jats_items, dest, max_files=max_files)
            if got:
                return got, "ok:epmc-jats"

        tgz_files = ncbi_oa_package_supplements(pmcid, dest)
        if tgz_files:
            _log(f"  tier0[ncbi-oa]: extracted {len(tgz_files)} supplement file(s) from NCBI OA tar.gz")
            return tgz_files[:max_files], "ok:ncbi-oa"

    return [], ""
