"""Learned site recipes with anti-poisoning & self-healing sanitization.

Motivation
----------
Cloudflare-protected publishers often share deterministic SI selectors across
every journal on that domain.  Recording hit selectors and successful backends
makes repeat runs dramatically faster.

v2.0 Anti-Contamination Guarantees
----------------------------------
1. On load(), ``sanitize()`` purges cross-domain poisoned selectors and
   cross-paper ``by_doi`` URLs (for example when a browser tab was still on
   Domain A while the caller requested Domain B, or when a raw Figshare HTML
   landing URL was stored as a direct file link).
2. On ``record_success()``, every candidate selector and downloaded URL is
   checked for domain/CDN compatibility and DOI token consistency before being
   persisted.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from pathlib import Path

DEFAULT_PATH = Path(os.path.expanduser("~/.sifetch/recipes.json"))

# Platform-exclusive URL tokens that must never be learned onto unrelated hosts
_EXCLUSIVE_HOST_TOKENS = {
    "article-supplement": ("acs.org", "rsc.org", "oup.com", "silverchair"),
    "mmc": ("sciencedirect.com", "cell.com", "thelancet.com", "elsevier.com", "els-cdn.com"),
    "MOESM": ("nature.com", "springer.com", "biomedcentral.com", "springeropen.com"),
    "DCSupplemental": ("pnas.org", "cshlp.org", "jneurosci.org", "asm.org", "bmj.com"),
}

_ACS_CODE_RE = re.compile(r"/([a-z]{2}\d[a-z]\d{5})_si_\d+", re.I)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def host_key(url: str) -> str:
    """Normalized host used as the recipe key (drops www.)."""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _selector_compatible_with_host(sel: str, host: str) -> bool:
    h = (host or "").lower()
    for tok, allowed_hosts in _EXCLUSIVE_HOST_TOKENS.items():
        if tok.lower() in sel.lower():
            if not any(h == ah or h.endswith("." + ah) for ah in allowed_hosts):
                return False
    return True


def _url_compatible_with_doi_and_host(file_url: str, doi: str, host: str) -> bool:
    """Reject cross-paper or raw-HTML landing links from `by_doi` direct cache."""
    if not file_url or not file_url.startswith("http"):
        return False
    u_low = file_url.lower()
    fh = host_key(file_url)
    # Raw Figshare/journal HTML landing pages are NOT direct file URLs
    if "figshare.com/articles/" in u_low or "figshare.com/collections/" in u_low:
        return False
    if "?goto=supporting-info" in u_low or "/supporthub/" in u_low or "/journal/" in u_low:
        return False
    # Foreign publisher domain leak (e.g. pubs.acs.org link stored under sciencedirect.com)
    if host in ("sciencedirect.com", "cell.com", "thelancet.com") and "acs.org" in fh:
        return False
    if "acs.org" in host and ("sciencedirect.com" in fh or "elsevier.com" in fh):
        return False
    # ACS manuscript code consistency: 10.1021/acs.analchem.4c04827 -> 4c04827 must match ac4c04827_si_001
    m_acs = _ACS_CODE_RE.search(u_low)
    if m_acs and doi.lower().startswith("10.1021/"):
        ms_num = m_acs.group(1)[2:]  # strip 2-letter journal code, keep e.g. 4c04827
        if ms_num not in doi.lower():
            return False
    return True


class Recipes:
    def __init__(self, path: Path | str = DEFAULT_PATH):
        self.path = Path(os.path.expanduser(str(path)))
        self.data: dict[str, dict] = {}
        self.load()

    # ---- io & self-healing -------------------------------------------
    def load(self) -> None:
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                self.data = raw if isinstance(raw, dict) else {}
                if self.sanitize():
                    self.save()
        except Exception:
            self.data = {}

    def sanitize(self) -> bool:
        """Purge poisoned selectors/URLs from prior contaminated sessions."""
        dirty = False
        drop_hosts = []
        for host, rec in list(self.data.items()):
            if not isinstance(rec, dict):
                drop_hosts.append(host)
                dirty = True
                continue
            if host in ("doi.org", "dx.doi.org", "linkinghub.elsevier.com"):
                drop_hosts.append(host)
                dirty = True
                continue

            # Clean selectors incompatible with host
            sels = rec.get("selectors") or []
            clean_sels = [s for s in sels if _selector_compatible_with_host(s, host)]
            if len(clean_sels) != len(sels):
                rec["selectors"] = clean_sels
                shits = rec.get("selector_hits") or {}
                rec["selector_hits"] = {k: v for k, v in shits.items() if k in clean_sels}
                dirty = True

            # Clean cross-paper or landing-page URLs from by_doi
            by_doi = rec.get("by_doi")
            if isinstance(by_doi, dict):
                new_by_doi = {}
                for d, urls in by_doi.items():
                    if not isinstance(urls, list):
                        dirty = True
                        continue
                    kept = [u for u in urls if _url_compatible_with_doi_and_host(str(u), d, host)]
                    if len(kept) != len(urls):
                        dirty = True
                    if kept:
                        new_by_doi[d] = kept
                rec["by_doi"] = new_by_doi

        for h in drop_hosts:
            self.data.pop(h, None)
        return dirty

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    # ---- query -------------------------------------------------------
    def get(self, url_or_host: str) -> dict:
        key = host_key(url_or_host) if "://" in url_or_host else url_or_host
        return dict(self.data.get(key) or {})

    def selectors_for(self, url: str) -> list[str]:
        """Learned selectors compatible with *url*, most successful first."""
        key = host_key(url)
        rec = self.get(url)
        sels = [s for s in (rec.get("selectors") or []) if _selector_compatible_with_host(s, key)]
        return sorted(sels, key=lambda s: -(rec.get("selector_hits", {}) or {}).get(s, 0))

    def needs_real_browser(self, url: str, threshold: int = 2) -> bool:
        """True when this host repeatedly hit anti-bot challenges without the real browser."""
        rec = self.get(url)
        return int(rec.get("cf_blocks", 0)) >= threshold and rec.get("backend") in (None, "", "kimi")

    # ---- write -------------------------------------------------------
    def record_success(
        self,
        url: str,
        platform: str,
        candidates: list[dict],
        files: list[dict],
        backend: str,
        doi: str = "",
    ) -> dict:
        """Remember the shape of the SI we just verified and downloaded."""
        key = host_key(url)
        if not key or key in ("doi.org", "dx.doi.org", "linkinghub.elsevier.com"):
            return {}
        rec = self.data.setdefault(key, {})
        rec.setdefault("selectors", [])
        rec.setdefault("sections", [])
        rec.setdefault("url_tokens", [])
        rec.setdefault("by_doi", {})
        rec.setdefault("selector_hits", {})
        rec["platform"] = platform or rec.get("platform", "")
        rec["backend"] = backend
        rec["last_ok"] = _now()
        rec.setdefault("first_ok", rec["last_ok"])
        rec["hits"] = int(rec.get("hits", 0)) + 1
        rec["cf_blocks"] = 0

        for c in candidates[:12]:
            cu = c.get("url") or ""
            if cu and doi and not _url_compatible_with_doi_and_host(cu, doi, key):
                continue
            for why in c.get("why") or []:
                if why.startswith("selector:"):
                    sel = why.split("selector:", 1)[1]
                    if not _selector_compatible_with_host(sel, key):
                        continue
                    if sel not in rec["selectors"]:
                        rec["selectors"].append(sel)
                    rec["selector_hits"][sel] = int(rec["selector_hits"].get(sel, 0)) + 1
            sec = (c.get("section") or "").strip()
            if sec and sec not in rec["sections"] and len(rec["sections"]) < 8:
                rec["sections"].append(sec)
            if cu and host_key(cu) == key:
                tail = urllib.parse.urlparse(cu)
                frag = re.sub(r"[0-9a-f]{6,}", "<id>", tail.path)[:120]
                if frag and frag not in rec["url_tokens"] and len(rec["url_tokens"]) < 8:
                    rec["url_tokens"].append(frag)

        doi_key = (doi or "").strip().lower()
        if doi_key:
            good = [
                f.get("url")
                for f in files
                if f.get("ok") and f.get("url") and _url_compatible_with_doi_and_host(f["url"], doi_key, key)
            ]
            if good:
                prev = rec["by_doi"].get(doi_key, [])
                recap = []
                for u in good + prev:
                    if u and u not in recap and _url_compatible_with_doi_and_host(u, doi_key, key):
                        recap.append(u)
                rec["by_doi"][doi_key] = recap[:8]
        rec["files_seen"] = int(rec.get("files_seen", 0)) + len([f for f in files if f.get("ok")])
        self.save()
        return rec

    def urls_for(self, doi: str) -> list[str]:
        """Concrete validated SI URLs previously downloaded for this DOI."""
        if not doi:
            return []
        d = doi.strip().lower()
        for host, rec in self.data.items():
            urls = (rec.get("by_doi") or {}).get(d) or []
            valid = [u for u in urls if _url_compatible_with_doi_and_host(u, d, host)]
            if valid:
                return valid
        return []

    def record_miss(self, url: str, platform: str, backend: str, blocked: bool = False) -> None:
        key = host_key(url)
        if not key or key in ("doi.org", "dx.doi.org", "linkinghub.elsevier.com"):
            return
        rec = self.data.setdefault(key, {})
        rec["platform"] = platform or rec.get("platform", "")
        rec["last_miss"] = _now()
        rec["misses"] = int(rec.get("misses", 0)) + 1
        if blocked:
            rec["cf_blocks"] = int(rec.get("cf_blocks", 0)) + 1
            rec.setdefault("backend", "kimi")
        self.save()

    def summary(self, limit: int = 20) -> list[tuple[str, int, int, str, str]]:
        rows = []
        for host, r in self.data.items():
            rows.append((
                host,
                int(r.get("hits", 0)),
                int(r.get("misses", 0)),
                r.get("backend", ""),
                (r.get("last_ok") or r.get("last_miss") or "")[:16],
            ))
        rows.sort(key=lambda x: (-x[1], x[0]))
        return rows[:limit]
