"""Kimi WebBridge backend: drive the user's real, already-logged-in browser.

v2.0 Anti-Contamination Architecture
------------------------------------
Earlier versions matched existing browser tabs whenever ``u.netloc == want.netloc``
(score 2 > -1) *before* calling ``navigate()``!  On batch runs across the same
publisher (e.g. ``pubs.acs.org``), ``sifetch`` hijacked an already-open tab for
Paper A when asked for Paper B, downloaded Paper A's SI into Paper B's folder,
and even recorded Paper A's selectors under Paper B's domain when ``doi.org``
timed out!

v2.0 fixes this completely with three invariants:
  1. ``attach_existing`` / ``attach_by_url`` NEVER adopt a tab on hostname
     alone: the tab URL/title must carry an explicit article-identity match
     (exact normalized article path, DOI suffix, Elsevier PII, or >=4 unique
     long title words with zero conflicting DOI in the URL).
  2. ``verify_tab_identity`` inspects ``<meta name="citation_doi">``,
     ``prism.doi``, ``dc.identifier``, JSON-LD, and ``location.href`` after
     navigation.  If the tab exposes a conflicting DOI/PII, extraction is
     aborted and a clean new tab is opened.
  3. Oversized files (>40 MB) automatically fall through to ``download_via_navigation``
     instead of failing on the JSON+base64 relay limit!
"""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_PORT = 10086
CHUNK_RAW = 1536 * 1024  # 1.5 MB, multiple of 3 -> btoa adds no padding
ANY_DOI_IN_URL_RE = re.compile(r"10\.\d{4,9}/[^\s?&#\"'<>]+", re.I)
PII_RE = re.compile(r"(?:/pii/|1-s2\.0-)(S[0-9X]{16})\b", re.I)


class WebBridgeError(RuntimeError):
    pass


def _norm_doi(d: str) -> str:
    d = urllib.parse.unquote((d or "").strip()).lower()
    d = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", d)
    d = re.sub(r"^(10\.\d{4,9})_", r"\1/", d)
    return d.rstrip(".,;/ ")


def _tab_conflicts_with_paper(tab_url: str, doi: str, pii: str = "") -> bool:
    """True when *tab_url* embeds a DOI or PII that contradicts the target paper."""
    u_dec = urllib.parse.unquote(tab_url or "")
    want_doi = _norm_doi(doi)
    if want_doi:
        for m in ANY_DOI_IN_URL_RE.finditer(u_dec):
            found = _norm_doi(m.group(0))
            if found and not (found.startswith(want_doi) or want_doi.startswith(found)):
                return True
    if pii:
        m_pii = PII_RE.search(u_dec)
        if m_pii and m_pii.group(1).upper() != pii.upper():
            return True
    return False


def _tab_matches_article(tab: dict, url: str, title_hint: str = "", doi: str = "", pii: str = "") -> int:
    """Return strict positive score ONLY when *tab* genuinely represents this paper."""
    t_url = tab.get("url") or ""
    if not t_url or t_url.startswith(("about:", "chrome", "devtools:")):
        return -1
    if _tab_conflicts_with_paper(t_url, doi, pii):
        return -1

    u = urllib.parse.urlparse(t_url)
    want = urllib.parse.urlparse(url)
    t_path = u.path.rstrip("/")
    w_path = want.path.rstrip("/")
    title = (tab.get("title") or "").lower()
    u_dec_low = urllib.parse.unquote(t_url).lower()
    want_doi = _norm_doi(doi)

    # 1) Exact DOI or DOI-tail match in tab URL
    if want_doi and want_doi in u_dec_low:
        return 20
    if want_doi:
        doi_tail = want_doi.split("/", 1)[-1]
        if len(doi_tail) >= 7 and doi_tail in u_dec_low:
            return 16

    # 2) Exact Elsevier PII match in tab URL
    if pii and pii.lower() in u_dec_low:
        return 18

    # 3) Exact non-root path match on the target publisher host (not doi.org)
    if want.netloc not in ("", "doi.org", "dx.doi.org") and u.netloc == want.netloc:
        if w_path and w_path not in ("", "/") and t_path == w_path:
            return 15

    # 4) Strong title match (>= 4 distinctive words >= 5 chars, >= 75% hit)
    hint_words = [w for w in re.split(r"\W+", (title_hint or "").lower()) if len(w) >= 5]
    if len(hint_words) >= 4 and title and "just a moment" not in title:
        sample = hint_words[:8]
        hits = sum(1 for w in sample if w in title)
        if hits >= max(4, int(len(sample) * 0.75)):
            return 12

    return -1


PAGE_IDENTITY_JS = r"""
(() => {
  const metas = {};
  for (const m of document.querySelectorAll('meta[name], meta[property]')) {
    const k = (m.getAttribute('name') || m.getAttribute('property') || '').toLowerCase();
    const v = (m.getAttribute('content') || '').trim();
    if (k && v && !metas[k]) metas[k] = v;
  }
  let ldDoi = '';
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    const txt = s.textContent || '';
    const mm = txt.match(/10\.\d{4,9}\/[^\s"'<>\\]+/);
    if (mm) { ldDoi = mm[0]; break; }
  }
  return {
    href: location.href,
    title: document.title,
    doi: metas['citation_doi'] || metas['prism.doi'] || metas['dc.identifier'] || metas['bepress_citation_doi'] || ldDoi || '',
    pii: metas['citation_pii'] || '',
  };
})()
"""


class KimiSession:
    """Thin client for the Kimi WebBridge daemon with strict tab isolation."""

    def __init__(self, port: int = DEFAULT_PORT, session: str = "sifetch", verbose: bool = True):
        self.base = f"http://127.0.0.1:{port}/command"
        self.session = session
        self.verbose = verbose

    # ---- transport -----------------------------------------------------
    def call(self, action: str, args: dict, timeout: int = 180, retries: int = 3):
        body = json.dumps({"action": action, "args": args, "session": self.session}).encode()
        last_err: Exception | None = None
        for attempt in range(retries):
            req = urllib.request.Request(
                self.base, data=body, headers={"Content-Type": "application/json"}
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(req, timeout=timeout) as r:
                    payload = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code in (502, 503, 504) and attempt < retries - 1:
                    time.sleep(2 + attempt * 2)
                    continue
                raise WebBridgeError(f"daemon HTTP {e.code} on {action}: {e.reason}") from e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_err = e
                if attempt < retries - 1:
                    time.sleep(2)
                    continue
                raise WebBridgeError(
                    f"WebBridge daemon unreachable at {self.base} ({e}). "
                    "Start it: ~/.kimi-webbridge/bin/kimi-webbridge start"
                ) from e
        else:
            raise WebBridgeError(f"{action} failed after {retries} attempts: {last_err}")
        if not payload.get("ok"):
            err = payload.get("error") or {}
            raise WebBridgeError(f"{err.get('code')}: {err.get('message')}")
        return payload.get("data")

    def available(self) -> bool:
        try:
            self.call("list_tabs", {}, timeout=8, retries=1)
            return True
        except Exception:
            return False

    # ---- page ops ------------------------------------------------------
    def navigate(self, url: str, new_tab: bool = True) -> dict:
        return self.call(
            "navigate",
            {"url": url, "newTab": new_tab, "group_title": "si-fetch 补充材料下载"},
        )

    def verify_tab_identity(self, doi: str = "", pii: str = "") -> tuple[bool, str]:
        """Confirm the attached tab does NOT display a different paper's DOI/PII."""
        if not doi and not pii:
            return True, "no-id-to-check"
        ident = self.evaluate(PAGE_IDENTITY_JS, retries=2, timeout=20)
        if not isinstance(ident, dict):
            return True, "unreadable-dom"
        href = ident.get("href") or ""
        if _tab_conflicts_with_paper(href, doi, pii):
            return False, f"url-conflict:{href[:90]}"
        want_doi = _norm_doi(doi)
        raw_page_doi = _norm_doi(ident.get("doi") or "")
        if want_doi and raw_page_doi and raw_page_doi.startswith("10."):
            if not (raw_page_doi.startswith(want_doi) or want_doi.startswith(raw_page_doi)):
                return False, f"doi-mismatch:page={raw_page_doi}!=want={want_doi}"
        page_pii = re.sub(r"[^A-Za-z0-9]", "", (ident.get("pii") or "")).upper()
        if pii and page_pii and page_pii != pii.upper():
            return False, f"pii-mismatch:page={page_pii}!=want={pii}"
        return True, "verified"

    def open_url(
        self,
        url: str,
        wait: int = 75,
        title_hint: str = "",
        doi: str = "",
        pii: str = "",
    ) -> bool:
        """Open *url* in user's browser and verify the tab actually matches *doi*/*pii*."""
        # Only reuse an already-open tab if it strictly matches THIS exact paper!
        if self.attach_existing(url, title_hint=title_hint, doi=doi, pii=pii):
            if self.wait_clear(min(wait, 15)):
                ok_id, reason = self.verify_tab_identity(doi=doi, pii=pii)
                if ok_id:
                    if self.verbose:
                        print("  [kimi] reused verified tab for this article", flush=True)
                    return True
                if self.verbose:
                    print(f"  [kimi] rejected reused tab ({reason}); opening fresh tab", flush=True)

        # Snapshot existing browser tab IDs before navigating so we can identify
        # the newly created tab even if `doi.org` redirected to an unfamiliar host
        before_ids: set = set()
        try:
            btabs = (self.call("list_browser_tabs", {}, timeout=15, retries=1) or {}).get("tabs", [])
            before_ids = {t.get("tabId") for t in btabs if t.get("tabId") is not None}
        except Exception:
            pass

        nav_tab_id = None
        try:
            nav_res = self.navigate(url, new_tab=True)
            if isinstance(nav_res, dict):
                nav_tab_id = nav_res.get("tabId")
        except WebBridgeError as e:
            if "timeout" not in str(e).lower() and self.verbose:
                print(f"  [kimi] navigate error: {e}", flush=True)

        # Attach strictly to the new tab we just created (or strict article match)
        attached = False
        if nav_tab_id is not None:
            try:
                self.call("attach_tab", {"tabId": nav_tab_id}, timeout=15, retries=1)
                attached = True
            except Exception:
                pass
        if not attached and not self.attach_by_url(url, doi=doi, pii=pii):
            if not self.attach_existing(url, title_hint=title_hint, doi=doi, pii=pii):
                # Look for the newly spawned tab that wasn't in `before_ids`
                try:
                    btabs2 = (self.call("list_browser_tabs", {}, timeout=15, retries=1) or {}).get("tabs", [])
                    fresh = [
                        t for t in btabs2
                        if t.get("tabId") not in before_ids
                        and not _tab_conflicts_with_paper(t.get("url") or "", doi, pii)
                    ]
                    if fresh:
                        self.call("attach_tab", {"tabId": fresh[-1]["tabId"]}, timeout=15, retries=1)
                        attached = True
                except Exception:
                    pass

        deadline = time.time() + wait
        while time.time() < deadline:
            st = self.evaluate("(() => document.readyState)()", retries=1)
            cur = self.evaluate("(() => location.href)()", retries=1) or ""
            cur_l = str(cur).lower()
            redirecting = (
                "linkinghub.elsevier.com" in cur_l
                or "doi.org/" in cur_l
            )
            if str(cur).startswith("chrome-error://"):
                if self.verbose:
                    print("  [kimi] browser hit a network error page", flush=True)
                return False
            if st in ("interactive", "complete") and cur and not str(cur).startswith("about:") and not redirecting:
                ok_id, reason = self.verify_tab_identity(doi=doi, pii=pii)
                if not ok_id:
                    if self.verbose:
                        print(f"  [kimi] tab identity mismatch ({reason}); aborting polluted tab", flush=True)
                    return False
                if self.verbose:
                    print(f"  [kimi] opened & verified: {str(cur)[:95]}", flush=True)
                return True
            time.sleep(2)
        return False

    def navigate_tolerant(self, url: str, wait_dom: int = 90) -> dict:
        return {"success": self.open_url(url, wait=wait_dom)}

    def attach_by_url(self, url: str, doi: str = "", pii: str = "") -> bool:
        """Select a session-owned tab that strictly matches this article."""
        try:
            tabs = (self.call("list_tabs", {}) or {}).get("tabs", [])
        except Exception:
            return False
        best, best_score = None, 0
        for t in tabs:
            sc = _tab_matches_article(t, url, doi=doi, pii=pii)
            if sc > best_score:
                best, best_score = t, sc
        if not best:
            return False
        try:
            self.call("attach_tab", {"tabId": best["tabId"]})
            if self.verbose:
                print(f"  [kimi] attached session tab {best['tabId']}: {best.get('url','')[:90]}", flush=True)
            return True
        except Exception:
            return False

    def attach_existing(self, url: str, title_hint: str = "", doi: str = "", pii: str = "") -> bool:
        """Adopt an already-open browser tab ONLY if it strictly matches THIS article."""
        try:
            tabs = (self.call("list_browser_tabs", {}, timeout=20, retries=1) or {}).get("tabs", [])
        except Exception:
            return False
        best, best_score = None, 0
        for t in tabs:
            sc = _tab_matches_article(t, url, title_hint=title_hint, doi=doi, pii=pii)
            if sc > best_score:
                best, best_score = t, sc
        if not best:
            return False
        try:
            self.call("attach_tab", {"tabId": best["tabId"]}, timeout=20, retries=1)
            if self.verbose:
                print(f"  [kimi] adopted verified tab {best['tabId']}: {str(best.get('url'))[:90]}", flush=True)
            return True
        except Exception:
            return False

    def tab_state(self, url: str | None = None) -> dict:
        try:
            tabs = (self.call("list_tabs", {}, timeout=15, retries=1) or {}).get("tabs", [])
        except Exception:
            return {}
        if not tabs:
            return {}
        if url:
            cands = [(_tab_matches_article(t, url), t) for t in tabs]
            cands.sort(key=lambda x: -x[0])
            if cands and cands[0][0] > 0:
                return cands[0][1]
        return max(tabs, key=lambda t: 1 if t.get("active") else 0)

    def evaluate(self, code: str, retries: int = 4, timeout: int = 45):
        last = None
        for attempt in range(retries):
            try:
                data = self.call("evaluate", {"code": code}, timeout=timeout, retries=1)
                return data.get("value") if isinstance(data, dict) else data
            except WebBridgeError as e:
                last = e
                time.sleep(1.5 + attempt)
        if self.verbose:
            print(f"  [kimi] evaluate failed: {last}", flush=True)
        return None

    def title(self) -> str:
        try:
            return self.evaluate("(() => document.title)()") or ""
        except WebBridgeError:
            return ""

    def wait_clear(self, timeout: int = 45, challenge_markers=("just a moment", "请稍候", "attention required")) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            t = ""
            try:
                t = (self.title() or "").lower()
            except Exception:
                pass
            if not t:
                t = ((self.tab_state() or {}).get("title") or "").lower()
            if t and not any(m in t for m in challenge_markers):
                return True
            time.sleep(2)
        return False

    def ensure_ready(self, timeout: int = 45) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            st = self.evaluate("(() => document.readyState)()", retries=1)
            if st in ("interactive", "complete"):
                return True
            time.sleep(2)
        return False

    def extract(self, selectors: list[str], maxn: int = 40, learned: list[str] | None = None,
                lite: bool = True) -> dict:
        import sifetch

        payload = {"selectors": selectors, "learned": learned or [], "max": maxn, "lite": lite}
        code = "(" + sifetch.EXTRACT_JS + ")(" + json.dumps(payload) + ")"
        val = self.evaluate(code, retries=2, timeout=90)
        return val if isinstance(val, dict) else {"candidates": [], "signals": {}}

    # ---- download ------------------------------------------------------
    def stage_fetch(self, url: str, max_bytes: int = 45 * 1024 * 1024) -> dict:
        js_url = json.dumps(url)
        code = (
            "(async () => {"
            "try {"
            "const ctrl = new AbortController();"
            "const tid = setTimeout(() => ctrl.abort(), 16000);"
            f"const r = await fetch({js_url}, {{credentials:'include', redirect:'follow', signal:ctrl.signal}});"
            "clearTimeout(tid);"
            "if (!r.ok) return {ok:false, status:r.status};"
            "const cl = parseInt(r.headers.get('content-length') || '0', 10);"
            f"if (cl > {max_bytes}) return {{ok:true, tooBig:true, size:cl, status:r.status}};"
            "const b = await r.arrayBuffer();"
            f"if (b.byteLength > {max_bytes}) return {{ok:true, tooBig:true, size:b.byteLength, status:r.status}};"
            "window.__sifetchBuf = b;"
            "return {ok:true, status:r.status, size:b.byteLength,"
            " ctype:r.headers.get('content-type'),"
            " cd:r.headers.get('content-disposition'),"
            " finalUrl:r.url};"
            "} catch (e) { return {ok:false, status:0, err:String(e)}; }"
            "})()"
        )
        val = self.evaluate(code, retries=1, timeout=22)
        return val if isinstance(val, dict) else {"ok": False, "status": 0}

    def read_chunk(self, start: int, length: int) -> bytes:
        code = (
            "(() => {"
            "const b = window.__sifetchBuf;"
            f"const u = new Uint8Array(b, {start}, {length});"
            "let s = ''; const C = 0x8000;"
            "for (let i = 0; i < u.length; i += C) {"
            "  s += String.fromCharCode.apply(null, u.subarray(i, i + C));"
            "}"
            "return btoa(s);"
            "})()"
        )
        val = self.evaluate(code, retries=2, timeout=30)
        if not isinstance(val, str):
            raise WebBridgeError("chunk read failed")
        return base64.b64decode(val)

    def download(self, url: str, dest: Path, filename: str, timeout_note: str = "",
                 max_bytes: int = 45 * 1024 * 1024,
                 download_dir: str | Path | None = None) -> dict:
        """Fetch SI through user's browser; automatically switch to native nav download for huge files or 403s."""
        meta = self.stage_fetch(url, max_bytes=max_bytes)
        if not meta.get("ok") or meta.get("tooBig"):
            if self.verbose:
                why = f"size={meta.get('size')} > relay cap" if meta.get("tooBig") else f"status={meta.get('status')} {meta.get('err','')[:60]}"
                print(f"  [kimi] switching to native navigation download ({why})", flush=True)
            return self.download_via_navigation(url, dest, timeout=45, download_dir=download_dir)
        size = int(meta.get("size") or 0)
        if size <= 0 or (meta.get("ctype") or "").startswith("text/html"):
            return self.download_via_navigation(url, dest, timeout=45, download_dir=download_dir)
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / filename
        written = 0
        try:
            with open(path, "wb") as fh:
                offset = 0
                while offset < size:
                    n = min(CHUNK_RAW, size - offset)
                    chunk = None
                    for attempt in range(3):
                        try:
                            chunk = self.read_chunk(offset, n)
                            break
                        except Exception:
                            time.sleep(1 + attempt)
                    if chunk is None:
                        raise RuntimeError(f"chunk read failed at offset {offset}")
                    fh.write(chunk)
                    written += len(chunk)
                    offset += len(chunk)
        except Exception as e:
            return {"ok": False, "url": url, "note": f"chunked read failed at {written}: {e}"}
        return {
            "ok": True,
            "url": url,
            "file": str(path),
            "bytes": written,
            "ctype": meta.get("ctype") or "",
            "cd": meta.get("cd") or "",
            "final_url": meta.get("finalUrl") or url,
            "note": timeout_note,
        }

    def download_via_navigation(self, url: str, dest: Path, timeout: int = 120,
                                download_dir: str | Path | None = None,
                                expect_exts: tuple[str, ...] = ()) -> dict:
        import shutil

        ddir = Path(download_dir).expanduser() if download_dir else Path.home() / "Downloads"
        ddir.mkdir(parents=True, exist_ok=True)
        before = {p.name: (p.stat().st_size, p.stat().st_mtime) for p in ddir.iterdir() if p.is_file()}
        started = time.time()

        # First try clicking the actual matching <a href> element on the page (preserves JS click handlers like Dryad js-individual-dl),
        # or fall back to a same-origin synthetic <a download> click.
        clicked_anchor = False
        try:
            res = self.evaluate(
                f"(() => {{ try {{ const u = new URL({json.dumps(url)}, location.href);"
                " const real = Array.from(document.querySelectorAll('a[href]')).find(a => a.href === u.href);"
                " if (real) { real.click(); return 'clicked'; }"
                " if (u.origin === location.origin) {"
                "   const a = document.createElement('a'); a.href = u.href; a.download = '';"
                "   a.style.display = 'none'; document.body.appendChild(a); a.click(); a.remove();"
                "   return 'clicked';"
                " } } catch (e) {} return 'nav'; })()",
                retries=1,
                timeout=10,
            )
            clicked_anchor = (res == "clicked")
        except Exception:
            clicked_anchor = False

        if not clicked_anchor:
            try:
                self.navigate(url)
            except WebBridgeError as e:
                if "timeout" not in str(e).lower() and self.verbose:
                    print(f"  [kimi] download navigation: {e}", flush=True)

        deadline = time.time() + timeout
        last_size, stable = -1, 0
        candidate: Path | None = None
        while time.time() < deadline:
            time.sleep(2)
            fresh = [p for p in ddir.iterdir() if p.is_file() and p.name not in before]
            complete = [p for p in fresh if not p.name.endswith(".crdownload")]
            partial = [p for p in fresh if p.name.endswith(".crdownload")]
            if expect_exts:
                filtered = [p for p in complete if p.suffix.lower() in expect_exts]
                complete = filtered or complete
            if complete:
                p = max(complete, key=lambda x: x.stat().st_size)
                size = p.stat().st_size
                if size > 0 and size == last_size:
                    stable += 1
                else:
                    stable = 0
                last_size = size
                if stable >= 1:
                    candidate = p
                    break
            elif partial:
                p = max(partial, key=lambda x: x.stat().st_size)
                if p.stat().st_size == last_size:
                    stable += 1
                else:
                    stable = 0
                last_size = p.stat().st_size
                if stable >= 8 and last_size > 1024:
                    candidate = p
                    break

        if candidate is None:
            return {"ok": False, "url": url, "note": f"no finished download in {ddir} within {timeout}s"}

        name = candidate.name
        if name.endswith(".crdownload"):
            name = re.sub(r"^Unconfirmed[ _]?", "", name)
            name = name[: -len(".crdownload")] or "supplement"
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "supplement"
        dest.mkdir(parents=True, exist_ok=True)
        final = dest / safe
        if final.exists():
            stem, sfx = final.stem, final.suffix
            i = 2
            while (dest / f"{stem}_{i}{sfx}").exists():
                i += 1
            final = dest / f"{stem}_{i}{sfx}"
        try:
            shutil.move(str(candidate), str(final))
        except Exception as e:
            return {"ok": False, "url": url, "note": f"could not move download: {e}"}

        body = final.read_bytes()[:8]
        return {"ok": True, "url": url, "file": str(final), "bytes": final.stat().st_size,
                "ctype": "", "cd": "", "magic": body, "note": "navigation download",
                "via": "nav", "elapsed_s": round(time.time() - started, 1)}

    def close(self) -> None:
        try:
            self.call("close_session", {}, timeout=20)
        except Exception:
            pass
