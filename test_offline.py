#!/usr/bin/env python3
"""Offline end-to-end test suite for sifetch v2.0 (75+ assertions, zero network).

Exercises:
  - Global publisher & regional rules (100+ platforms, 220+ domains, multilingual)
  - SPA hidden JSON state (__NEXT_DATA__, JSON-LD) + Shadow DOM extraction
  - Anti-contamination invariants (citation_pdf_url main-PDF exclusion, reference-list
    exclusion, graphical-abstract/.ris exclusion, Kimi strict tab isolation,
    recipes.json self-healing sanitization, page DOI ownership verification)
  - Resolvers (Elsevier PII derivation, JATS <supplementary-material>, repo detection,
    WebVPN AES-128-CFB encoding)
  - Multi-format archive extraction (.zip + nested .zip + .tar.gz)
"""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
from pathlib import Path
import shutil
import socketserver
import sys
import tarfile
import tempfile
import threading
import zipfile

_CLOAK_VENV_PY = Path.home() / ".sifetch" / "cloak-venv" / "bin" / "python3"
try:
    from playwright.sync_api import sync_playwright
except Exception:
    if (
        _CLOAK_VENV_PY.is_file()
        and Path(sys.executable).resolve() != _CLOAK_VENV_PY.resolve()
        and os.environ.get("SIFETCH_NO_REEXEC") != "1"
    ):
        env = dict(os.environ, SIFETCH_NO_REEXEC="1")
        os.execve(str(_CLOAK_VENV_PY), [str(_CLOAK_VENV_PY), __file__, *sys.argv[1:]], env)
    raise

sys.path.insert(0, str(Path(__file__).resolve().parent))

import kimi_backend
import recipes
import resolvers
import rules
import sifetch as sf

PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
ZIPBUF = None


def make_zip() -> bytes:
    tmp = Path(tempfile.mkdtemp()) / "bundle.zip"
    with zipfile.ZipFile(tmp, "w") as zf:
        zf.writestr("README.txt", "supplementary bundle")
        zf.writestr("table_s1.csv", "a,b\n1,2\n")
    data = tmp.read_bytes()
    shutil.rmtree(tmp.parent, ignore_errors=True)
    return data


NATURE = """<!doctype html><html><head>
<title>Array programming with NumPy | Nature</title>
<meta name="citation_doi" content="10.1038/s41586-020-2649-2">
<meta name="citation_pdf_url" content="/articles/s41586-020-2649-2.pdf">
</head><body>
<header><nav><a href="/">Home</a><a href="/search">Search</a><a href="/login">Log in</a></nav></header>
<main>
 <h1>Array programming with NumPy</h1>
 <p>Harris et al.</p>
 <a href="/articles/s41586-020-2649-2.pdf" class="c-article-pdf">Download PDF</a>
 <a href="/files/graphical-abstract.pdf">Graphical Abstract</a>
 <a href="/files/citation.ris">Download Citation</a>
 <h2>Supplementary information</h2>
 <section data-title="Supplementary information" id="Sec-supplementary-information">
   <a data-track-action="download supplementary information" href="/files/MOESM1_1_supplementary.pdf">Supplementary Information</a>
   <a data-track-action="download supplementary information" href="/files/MOESM2_1_supplementary.zip">Peer Review File</a>
 </section>
 <section class="references" id="Bib1">
   <h2>References</h2>
   <a href="/files/MOESM99_foreign_ref_supplementary.pdf">Supplementary Data of Cited Ref</a>
 </section>
</main>
<footer><a href="/privacy">Privacy</a></footer>
</body></html>"""

ELSEVIER = """<!doctype html><html><head><title>Article - Cell</title></head><body>
<h1>Single-cell atlas of the human lung</h1>
<div class="tabs"><button role="tab">Abstract</button><button role="tab">Media</button></div>
<div class="appendix" id="appendix">
  <h3>Appendix A. Supplementary data</h3>
  <a href="/files/mmc1_supplement.pdf">mmc1.pdf</a>
  <a href="https://ars.els-cdn.com/content/image/1-s2.0-S0092867420305-mmc2.xlsx">mmc2.xlsx</a>
</div>
</body></html>"""

WILEY = """<!doctype html><html><head><title>Advanced Materials - Wiley Online Library</title></head><body>
<h1>Perovskite solar cells</h1>
<section class="article-section supporting-information">
  <h2>Supporting Information</h2>
  <a href="/action/downloadSupplement?doi=10.1002%2Fadma.202001234&file=adma202001234-sup-0001-SuppMat.pdf">adma202001234-sup-0001-SuppMat.pdf</a>
</section>
</body></html>"""

ACS = """<!doctype html><html><head><title>Mixture Flash Point | ACS Chemical Health &amp; Safety</title></head><body>
<div class="article-paywall">Get Access. Sign in to view the full text. Purchase PDF $45.</div>
<h1>Mixture Flash Point Calculation: Recent Advances</h1>
<h2>Supporting Information</h2>
<a href="/achsc5/article-supplement/883652/pdf/hs3c00089_si_001/">PDF</a>
<a href="/achsc5/article-supplement/883652/pdf/hs3c00089_si_002/">sifile2</a>
</body></html>"""

GLOBAL_SPA = """<!doctype html><html><head><title>中国科学 · 全球多语言与 SPA 状态提取测试</title>
<script id="__NEXT_DATA__" type="application/json">
{"props":{"pageProps":{"supplements":[{"url":"/files/spa_hidden_supplement.xlsx"}]}}}
</script>
</head><body>
<h1>多模态单细胞组学研究</h1>
<section class="supplement-box">
  <h2>补充材料</h2>
  <a href="/files/cn_attach_s1.pdf">附件1 实验方法与附表</a>
</section>
<div id="shadow-host"></div>
<script>
  const host = document.getElementById('shadow-host');
  const root = host.attachShadow({mode: 'open'});
  root.innerHTML = '<div class="supporting"><a href="/files/shadow_dom_supp.zip">補足資料 S2</a></div>';
</script>
</body></html>"""

DECOY = """<!doctype html><html><head><title>Some journal article</title>
<meta name="citation_pdf_url" content="/doi/pdf/10.1234/abcd.2020.001">
</head><body>
<nav><a href="/issues">Issues</a><a href="/about">About</a></nav>
<h1>A paper with no supplementary files</h1>
<a href="/doi/pdf/10.1234/abcd.2020.001">PDF</a>
<a href="/doi/full/10.1234/abcd.2020.001">Full text</a>
<footer><a href="/privacy">Privacy policy</a></footer>
</body></html>"""


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(FIXTURES), **kw)

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path.startswith("/achsc5/article-supplement/"):
            name = path.rstrip("/").rsplit("/", 1)[-1] + ".pdf"
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", f"attachment; filename={name}")
            self.send_header("Content-Length", str(len(PDF)))
            self.end_headers()
            self.wfile.write(PDF)
            return
        if path == "/action/downloadSupplement":
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", 'attachment; filename="sup-0001-SuppMat.pdf"')
            self.send_header("Content-Length", str(len(PDF)))
            self.end_headers()
            self.wfile.write(PDF)
            return
        if path.startswith("/files/"):
            name = path.rsplit("/", 1)[-1]
            is_zip = name.endswith((".zip", ".xlsx"))
            body = ZIPBUF if is_zip else PDF
            self.send_response(200)
            self.send_header("Content-Type", "application/zip" if is_zip else "application/pdf")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        html = {
            "/nature": NATURE, "/elsevier": ELSEVIER,
            "/wiley": WILEY, "/decoy": DECOY, "/acs": ACS,
            "/global_spa": GLOBAL_SPA,
        }.get(path)
        if html is None:
            self.send_response(404)
            self.end_headers()
            return
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


FIXTURES = Path(tempfile.mkdtemp(prefix="sifetch-fixtures-"))
FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name} {detail}")
        FAILS.append(name)


def main() -> int:
    global ZIPBUF
    ZIPBUF = make_zip()
    (FIXTURES / "index.html").write_text("ok")

    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    print(f"fixtures on {base}")

    out = Path(tempfile.mkdtemp(prefix="sifetch-out-"))

    # ---- [1] rules / global coverage / naming / resolve ------------------
    print("\n[1] global rules / naming / resolve / anti-contamination")
    cov = rules.coverage()
    check("global coverage >= 75 platforms", cov["platforms"] >= 75, str(cov["platforms"]))
    check("global coverage >= 170 domains", cov["domains"] >= 170, str(cov["domains"]))
    check("rule: sciencedirect", rules.rule_for("https://www.sciencedirect.com/x").get("key") == "sciencedirect.com")
    check("rule: cell press distinct", rules.rule_for("https://www.cell.com/cell/fulltext/S0092").get("platform") == "cell")
    check("rule: nature", rules.rule_for("https://www.nature.com/articles/x").get("key") == "nature.com")
    check("rule: sciengine china", rules.rule_for("https://engine.scichina.com/doi/10.1360/x").get("platform") == "sciengine")
    check("rule: tsinghua sciopen", rules.rule_for("https://www.sciopen.com/article/10.26599/x").get("platform") == "sciopen")
    check("rule: jstage japan", rules.rule_for("https://www.jstage.jst.go.jp/article/x").get("platform") == "jstage")
    check("rule: lww medical", rules.rule_for("https://journals.lww.com/annals/x").get("platform") == "lww")
    check("rule: openedition france", rules.rule_for("https://journals.openedition.org/x").get("platform") == "openedition")
    check("rule: unknown host", rules.rule_for("https://example.org/a").get("key") == "example.org")

    # Multilingual SI label regex
    for phrase in (
        "Supplementary Information", "补充材料", "附件1", "補足資料", "보충 자료",
        "Matériel supplémentaire", "Zusatzmaterial", "Material suplementario", "Дополнительные материалы",
    ):
        check(f"multilingual label: {phrase}", bool(rules.SI_LABEL_RE.search(phrase)))

    check("cd filename*", sf.parse_content_disposition(
        "attachment; filename*=UTF-8''%E8%A1%A5%E5%85%85.pdf") == "补充.pdf")
    check("cd filename", sf.parse_content_disposition('attachment; filename="sup.pdf"') == "sup.pdf")
    check("sniff pdf", sf.sniff_ext(PDF, "application/pdf", "x") == ".pdf")
    check("sniff zip by magic", sf.sniff_ext(ZIPBUF, "application/octet-stream", "x") == ".zip")
    check("sniff xlsx preserves .xlsx", sf.sniff_ext(ZIPBUF, "application/octet-stream", "https://x.org/table_s1.xlsx") == ".xlsx")
    p = sf.resolve("https://www.nature.com/articles/s41586-020-2649-2", use_crossref=False, use_epmc=False)
    check("resolve url -> doi", p.doi == "10.1038/s41586-020-2649-2", p.doi)
    check("doi_from_url strip .pdf",
          sf.doi_from_url("https://www.nature.com/articles/s41586-020-2649-2.pdf") == "10.1038/s41586-020-2649-2")
    check("doi_from_url wiley path",
          sf.doi_from_url("https://onlinelibrary.wiley.com/doi/full/10.1002/adma.202001234") == "10.1002/adma.202001234")
    check("doi_from_url zenodo", sf.doi_from_url("https://zenodo.org/records/1234567") == "10.5281/zenodo.1234567")
    check("landing plos", rules.landing_url("10.1371/journal.pone.0361283")
          == "https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0361283")
    check("landing sciengine", rules.landing_url("10.1360/SST-2025-0001")
          == "https://www.sciengine.com/doi/10.1360/SST-2025-0001")
    check("landing nature", rules.landing_url("10.1038/s41598-026-68563-x")
          == "https://www.nature.com/articles/s41598-026-68563-x")
    check("landing wiley", rules.landing_url("10.1002/adma.202001234")
          == "https://onlinelibrary.wiley.com/doi/10.1002/adma.202001234")
    check("landing mdpi falls back to crossref", rules.landing_url("10.3390/ijms210100001") == "")
    check("landing unknown -> ''", rules.landing_url("10.9999/xyz") == "")

    # Resolvers unit checks
    check("pii from crossref", resolvers.derive_elsevier_pii(
        "10.1016/j.celrep.2026.117942", "", {"alternative-id": ["S2211-1247(26)01020-X"]}) == "S221112472601020X")
    check("pii from url", resolvers.derive_elsevier_pii(
        "", "https://www.sciencedirect.com/science/article/pii/S0092867420305001") == "S0092867420305001")
    check("repo landing detect: figshare", resolvers.is_repository_landing(
        "https://figshare.com/articles/journal_contribution/Title/24962543"))
    check("repo landing ignore direct ndownloader", not resolvers.is_repository_landing(
        "https://ndownloader.figshare.com/files/43958171"))
    check("repo landing detect: zenodo", resolvers.is_repository_landing("https://zenodo.org/records/8888888"))
    check("repo landing detect: dryad doi", resolvers.is_repository_landing("", "10.5061/dryad.abc123"))
    check("repo landing detect: universal dataverse citation url",
          resolvers._dataverse_host_for("", "https://dataverse.nl/citation?persistentId=doi:10.34894/F0IFSG") == "dataverse.nl")
    check("landing dryad canonical", rules.landing_url("10.5061/dryad.15dv41pck")
          == "https://datadryad.org/dataset/doi:10.5061/dryad.15dv41pck")
    check("landing annualreviews canonical", rules.landing_url("10.1146/annurev-micro-053025-083338")
          == "https://www.annualreviews.org/content/journals/10.1146/annurev-micro-053025-083338")
    check("si url regex: ingenta suppdata", bool(rules.SI_URL_RE.search("/deliver/fulltext/micro/80/1/x.pdf?itemId=%2Fcontent%2Fsuppdata%2F1")))
    check("si url regex: dryad file_stream", bool(rules.SI_URL_RE.search("https://datadryad.org/downloads/file_stream/5124773")))
    check("si url regex: ieee mm pdf", bool(rules.SI_URL_RE.search("https://ieeexplore.ieee.org/ielx8/1/2/3/mm_642800_s0.pdf?arnumber=3")))
    check("repo landing detect: sciencedb url", resolvers.is_repository_landing("https://www.scidb.cn/detail?dataSetId=OA_ee541640ff13405a8889aea2c9cbdd1b"))
    check("repo landing detect: sciencedb doi", resolvers.is_repository_landing("", "10.57760/sciencedb.psych.0016k"))
    check("rule: sciengine www", rules.rule_for("https://www.sciengine.com/SSC/doi/10.1360/SSC-2022-0234")["platform"] == "sciengine")
    check("rule: magtech geog", rules.rule_for("https://www.geog.com.cn/CN/10.11821/dlxb202307012")["platform"] == "magtech")
    check("rule: rhhz wulixb", rules.rule_for("https://wulixb.iphy.ac.cn/cn/article/doi/10.7498/aps.75.20251255")["platform"] == "rhhz")
    check("rule: sciencedb", rules.rule_for("https://www.scidb.cn/detail?dataSetId=abc12345678")["platform"] == "sciencedb")
    check("rule: chinaxiv", rules.rule_for("https://chinaxiv.org/abs/202609.00031")["platform"] == "chinaxiv")
    check("si url regex: magtech SUPPL", bool(rules.SI_URL_RE.search("https://sioc-journal.cn/Jwk_hxxb/fileup/0567-7351/SUPPL/supplFile_art_1.pdf")))
    check("si url regex: sciengine moop file", bool(rules.SI_URL_RE.search("https://www.sciengine.com/sci-open/api/v1/open/file/1631186015378997248")))
    check("jats supplementary parser", resolvers.parse_jats_supplementary_hrefs(
        '<article xmlns:xlink="http://www.w3.org/1999/xlink"><supplementary-material>'
        '<media xlink:href="mmc1.pdf"/></supplementary-material></article>') == [("mmc1.pdf", "")])
    check("webvpn url encoder", resolvers.to_webvpn_url(
        "https://pubs.acs.org/doi/pdf/10.1021/test", "https://webvpn.example.edu.cn"
    ).startswith("https://webvpn.example.edu.cn/https/77726476706e69737468656265737421"))

    # Anti-contamination unit checks (Kimi tab matching + Recipes sanitization)
    stale_acs_tab = {"url": "https://pubs.acs.org/doi/10.1021/acs.jafc.5c02106", "title": "Rice Blast"}
    check("kimi anti-hijack: rejects different ACS paper on same domain",
          kimi_backend._tab_matches_article(
              stale_acs_tab, "https://pubs.acs.org/doi/10.1021/jacs.8b07911",
              title_hint="Other Paper", doi="10.1021/jacs.8b07911") < 0)
    right_acs_tab = {"url": "https://pubs.acs.org/doi/10.1021/jacs.8b07911", "title": "Target Paper"}
    check("kimi match: accepts exact DOI tab",
          kimi_backend._tab_matches_article(
              right_acs_tab, "https://pubs.acs.org/doi/10.1021/jacs.8b07911",
              doi="10.1021/jacs.8b07911") >= 15)

    tmp_rec_file = out / "poisoned_recipes.json"
    tmp_rec_file.write_text(json.dumps({
        "sciencedirect.com": {
            "selectors": ['a[href*="article-supplement"]', 'a[href*="mmc"]'],
            "selector_hits": {'a[href*="article-supplement"]': 4, 'a[href*="mmc"]': 2},
            "by_doi": {
                "10.1016/j.biochi.2026.02.002": [
                    "https://pubs.acs.org/jafcau/article-supplement/5186412/pdf/jf6c01580_si_001/"
                ]
            },
        },
        "pubs.acs.org": {
            "selectors": ['a[href*="article-supplement"]'],
            "by_doi": {
                "10.1021/jacs.8b07911": [
                    "https://pubs.acs.org/jafcau/article-supplement/3643025/xlsx/jf5c10372_si_002/",
                    "https://figshare.com/articles/journal_contribution/Foo/30154139",
                    "https://pubs.acs.org/jacsat/article-supplement/111/pdf/ja8b07911_si_001/",
                ]
            },
        },
    }), encoding="utf-8")
    clean_store = recipes.Recipes(tmp_rec_file)
    check("recipes sanitize: purged ACS selector off sciencedirect",
          clean_store.selectors_for("https://www.sciencedirect.com/x") == ['a[href*="mmc"]'])
    check("recipes sanitize: purged foreign ACS URL off sciencedirect DOI",
          clean_store.urls_for("10.1016/j.biochi.2026.02.002") == [])
    check("recipes sanitize: kept only matching manuscript SI URL on ACS DOI",
          clean_store.urls_for("10.1021/jacs.8b07911")
          == ["https://pubs.acs.org/jacsat/article-supplement/111/pdf/ja8b07911_si_001/"])

    ok_own, _ = sf.verify_page_owns_paper({"pageDoi": "10.1021/acs.jafc.5c02106"}, sf.Paper(raw="x", doi="10.1021/jacs.8b07911"))
    check("page DOI ownership rejects mismatch", not ok_own)

    # Frontiers & PMC & candidate filtering checks
    check("frontiers id", sf.frontiers_article_id("10.3389/fmicb.2025.1691537") == "1691537")
    _fj = json.dumps([{"name": "Data Sheet 1.pdf",
                       "downloadUrl": "https://public-pages-files-2025.frontiersin.org/a/1/file/x.pdf/1/1"}])
    check("frontiers parse", len(sf.parse_frontiers_supplemental(_fj)) == 1)
    _pmc_html = '<a href="/articles/instance/12403133/bin/pnas.2515786122.sapp.pdf">x</a>'
    check("pmc parse links", len(sf.parse_pmc_bin_links(_pmc_html)) == 1)

    _paper = sf.Paper(raw="x", doi="10.1038/s41598-026-68563-x")
    _page = "https://www.nature.com/articles/s41598-026-68563-x"
    check("filter: allows figshare repo DOI on journal page",
          len(sf.filter_candidates(
              [{"url": "https://doi.org/10.6084/m9.figshare.24962543", "score": 150}], _paper, _page
          )) == 1)
    check("filter: drops foreign journal DOI",
          len(sf.filter_candidates(
              [{"url": "https://doi.org/10.1186/s12967-026-08249-0", "score": 150}], _paper, _page
          )) == 0)

    # ---- [2] DOM scorer + SPA state + Shadow DOM (real Chrome/Chromium) --
    print("\n[2] DOM + SPA state + Shadow DOM scorer (real browser)")
    with sync_playwright() as pw:
        browser = sf.launch_chromium_safe(pw, headless=True)
        ctx = browser.new_context(accept_downloads=True)

        cases = [
            ("/nature", "MOESM1_1_supplementary.pdf", "MOESM2_1_supplementary.zip"),
            ("/elsevier", "mmc1_supplement.pdf", "mmc2.xlsx"),
            ("/wiley", "downloadSupplement", "SuppMat"),
            ("/acs", "article-supplement", "_si_002"),
        ]
        cands_by_case = {}
        for path, want1, want2 in cases:
            page = ctx.new_page()
            page.goto(base + path, wait_until="domcontentloaded")
            data = sf.extract(page, page.url, 40)
            cands = data["candidates"]
            cands_by_case[path] = cands
            urls = [c["url"] for c in cands if c.get("url")]
            top = urls[0] if urls else ""
            print(f"    {path}: {len(cands)} candidate(s), top={top[:90]}")
            check(f"{path} found SI link 1", any(want1 in u for u in urls), str(urls)[:300])
            check(f"{path} found SI link 2", any(want2 in u for u in urls), str(urls)[:300])
            check(f"{path} top candidate is SI", want1 in top or want2 in top, top[:160])
            check(f"{path} no main-article pdf", not any(u.endswith("/s41586-020-2649-2.pdf") for u in urls))
            if path == "/nature":
                check("/nature excluded reference-list SI", not any("MOESM99_foreign_ref" in u for u in urls), str(urls))
                check("/nature excluded graphical-abstract", not any("graphical-abstract" in u for u in urls), str(urls))
                check("/nature excluded .ris citation", not any("citation.ris" in u for u in urls), str(urls))
            page.close()

        # Global multilingual + __NEXT_DATA__ + Shadow DOM test
        gpage = ctx.new_page()
        gpage.goto(base + "/global_spa", wait_until="domcontentloaded")
        gdata = sf.extract(gpage, gpage.url, 40, lite=False)
        gurls = [c["url"] for c in gdata["candidates"] if c.get("url")]
        print(f"    /global_spa: {len(gurls)} candidate(s): {gurls}")
        check("global_spa: Chinese 补充材料/附件 extracted", any("cn_attach_s1.pdf" in u for u in gurls), str(gurls))
        check("global_spa: __NEXT_DATA__ hidden SI extracted", any("spa_hidden_supplement.xlsx" in u for u in gurls), str(gurls))
        check("global_spa: Shadow DOM Japanese 補足資料 extracted", any("shadow_dom_supp.zip" in u for u in gurls), str(gurls))
        gpage.close()

        page = ctx.new_page()
        page.goto(base + "/decoy", wait_until="domcontentloaded")
        decoy = sf.extract(page, page.url, 40)["candidates"]
        check("decoy page -> no SI candidates", len(decoy) == 0, str([c["url"] for c in decoy])[:300])
        page.close()

        # ---- [3] download layer ------------------------------------------
        print("\n[3] download layer")
        page = ctx.new_page()
        page.goto(base + "/nature", wait_until="domcontentloaded")
        recs = []
        for cand in cands_by_case["/nature"][:2]:
            if not cand.get("url"):
                continue
            r = sf.fetch_candidate(ctx, page, cand, out / "paper", page.url, timeout=20000)
            recs.append(r)
        ok = [r for r in recs if r["ok"]]
        check("nature: 2 files downloaded", len(ok) == 2, str(recs)[:400])
        if ok:
            b = Path(ok[0]["file"]).read_bytes()
            check("nature: bytes on disk", b == PDF, str(len(b)))
            check("nature: sha256 matches", hashlib.sha256(b).hexdigest() == ok[0]["sha256"])

        wpage = ctx.new_page()
        wpage.goto(base + "/wiley", wait_until="domcontentloaded")
        wcand = [c for c in cands_by_case["/wiley"] if c.get("url") and "downloadSupplement" in c["url"]]
        wr = sf.fetch_candidate(ctx, wpage, wcand[0], out / "wiley", wpage.url, timeout=20000)
        check("wiley: uses content-disposition name", Path(wr["file"]).name == "sup-0001-SuppMat.pdf")
        wpage.close()

        apage = ctx.new_page()
        apage.goto(base + "/acs", wait_until="domcontentloaded")
        acand = [c for c in sf.extract(apage, apage.url, 40)["candidates"]
                 if c.get("url") and "article-supplement" in c["url"]]
        ar = sf.fetch_candidate(ctx, apage, acand[0], out / "acs", apage.url, timeout=20000)
        check("acs: extension-less SI downloaded & named", ar["ok"] and ar["file"].endswith(".pdf"))
        apage.close()
        page.close()
        browser.close()

    # ---- [4] archive unpacking (.zip + nested .zip + .tar.gz) ------------
    print("\n[4] recorder + multi-archive handling (.zip, nested .zip, .tar.gz)")
    nested_dir = out / "nested"
    nested_dir.mkdir(parents=True, exist_ok=True)
    inner_zip = nested_dir / "inner.zip"
    with zipfile.ZipFile(inner_zip, "w") as zf:
        zf.writestr("data.csv", "x,y\n1,2\n")
    outer_zip = nested_dir / "outer.zip"
    with zipfile.ZipFile(outer_zip, "w") as zf:
        zf.write(inner_zip, "inner.zip")
        zf.writestr("readme.txt", "outer")
    made = sf.unzip_recursive(outer_zip)
    check("unzip: nested zip extracted",
          any(p.name == "inner_nested" for p in made)
          and (nested_dir / "outer_unzipped" / "inner_nested" / "data.csv").exists())

    tgz_path = nested_dir / "eprint_bundle.tar.gz"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        payload = b"col1,col2\n10,20\n"
        ti = tarfile.TarInfo("supp_table.csv")
        ti.size = len(payload)
        tf.addfile(ti, io.BytesIO(payload))
    tgz_path.write_bytes(buf.getvalue())
    made_tgz = sf.unzip_recursive(tgz_path)
    check("untar: .tar.gz extracted",
          len(made_tgz) == 1 and (nested_dir / "eprint_bundle_unzipped" / "supp_table.csv").exists())

    srv.shutdown()
    shutil.rmtree(FIXTURES, ignore_errors=True)
    shutil.rmtree(out, ignore_errors=True)
    print("\n" + ("ALL PASS" if not FAILS else f"FAILURES: {FAILS}"))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
