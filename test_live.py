#!/usr/bin/env python3
"""Live regression matrix for si-fetch: one real paper per publisher platform.

This is the "does it actually work today" check, not an offline unit test.

    python3 test_live.py                 # run everything
    python3 test_live.py --only Wiley,ACS
    python3 test_live.py --out /tmp/live

Backends:
  headless : plain Playwright (fast; only for publishers without Cloudflare)
  kimi     : the user's real browser via Kimi WebBridge (Cloudflare publishers)

Writes LIVE_RESULTS.md next to this script and exits non-zero if any case fails
to produce at least one SI file (use the table to see whether it was a backend
block or a rule gap).
"""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

CASES = [
    # platform, DOI, backend, why this sample
    ("Nature",      "10.1038/s41467-026-78639-x",      "headless", "Springer Nature MOESM"),
    ("SciRep",      "10.1038/s41598-026-68563-x",      "headless", "Nature-family, 1 SI file"),
    ("BMC",         "10.1186/s12915-026-02717-1",      "headless", "10.1186 -> doi.org -> Springer"),
    ("PLOS",        "10.1371/journal.pone.0361283",    "headless", ".s001/.s002/.s003 dedupe"),
    ("Copernicus",  "10.5194/acp-26-7261-2026",        "headless", "supplement.pdf"),
    ("eLife",       "10.7554/elife.99670.3",           "headless", "download/<base64> unwrap"),
    ("Frontiers",   "10.3389/fmicb.2025.1691537",      "headless", "supplemental-data API"),
    ("MDPI",        "10.3390/ijms27198934",            "kimi",     "headless is 403"),
    ("Wiley",       "10.1002/advs.202505058",          "kimi",     "downloadSupplement navigation"),
    ("ACS",         "10.1021/acs.chas.3c00089",        "kimi",     "paywalled but SI free"),
    ("RSC",         "10.1039/d5sc02523k",              "kimi",     "suppdata / Chem Sci"),
    ("Elsevier",    "10.1016/j.celrep.2026.117942",    "kimi",     "mmc + Cloudflare"),
    ("PNAS",        "10.1073/pnas.2515786122",         "kimi",     "DCSupplemental"),
    ("OUP",         "10.1093/nar/gkag566",             "kimi",     "data-supplementary"),
]


def run_case(name: str, doi: str, backend: str, out_root: Path) -> dict:
    out = out_root / name
    out.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, str(HERE / "sifetch.py"), doi,
        "--out", str(out),
        "--max-files", "2",
        "--delay", "0.2",
        "--epmc", "auto",
        "--epmc-timeout", "30",
        "--epmc-attempts", "1",
    ]
    if backend == "kimi":
        cmd += ["--kimi"]
    else:
        cmd += ["--no-auto-kimi", "--challenge-wait", "6"]

    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=480)
        tail = "\n".join((proc.stdout or "").strip().splitlines()[-6:])
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        rc, tail = 124, "TIMEOUT after 480s"
    elapsed = round(time.time() - t0, 1)

    status, files, total, notes = "missing report", 0, 0, tail[-300:]
    report = out / "report.csv"
    if report.exists():
        try:
            with open(report, newline="", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            if rows:
                r = rows[-1]
                status = r.get("status") or status
                files = int(r.get("files") or 0)
                total = int(r.get("total_bytes") or 0)
                notes = (r.get("notes") or "")[-300:]
        except Exception as e:
            notes = f"report parse: {e}"

    # do not trust the report's file count: verify the bytes on disk, because a
    # Cloudflare/HTML interstitial is not a supplementary file
    valid, vbytes = 0, 0
    for f in out.rglob("*"):
        if not f.is_file():
            continue
        if f.name in ("report.csv", "manifest.jsonl", "sifetch.log") or f.name.startswith("page."):
            continue
        try:
            head = f.read_bytes()[:8].lstrip().lower()
        except OSError:
            continue
        if head.startswith(b"<!doctype") or head.startswith(b"<html"):
            continue
        if f.suffix.lower() == ".pdf" and not head.startswith(b"%pdf"):
            continue
        if f.suffix.lower() in (".zip", ".docx", ".xlsx", ".pptx") and not head.startswith(b"pk"):
            continue
        valid += 1
        vbytes += f.stat().st_size
    files, total = valid, vbytes
    ok = files > 0
    print(f"{'PASS' if ok else 'FAIL'}  {name:11} {backend:8} {elapsed:6.1f}s "
          f"{files:2d} file(s) {total/1024:8.0f} KB  {status}", flush=True)
    return {
        "name": name, "doi": doi, "backend": backend, "elapsed": elapsed,
        "status": status, "files": files, "bytes": total, "ok": ok,
        "notes": notes.replace("\n", " ")[:300], "rc": rc,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma-separated platform names")
    ap.add_argument("--out", default="/tmp/sifetch-live")
    args = ap.parse_args()

    wanted = {s.strip().lower() for s in args.only.split(",") if s.strip()}
    cases = [c for c in CASES if not wanted or c[0].lower() in wanted]
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)

    results = []
    for name, doi, backend, why in cases:
        print(f"\n=== {name} ({why}) ===", flush=True)
        results.append(run_case(name, doi, backend, out_root))

    lines = [
        "# sifetch live regression",
        "",
        f"Run: {time.strftime('%Y-%m-%d %H:%M:%S')} · cases: {len(results)}",
        "",
        "| platform | backend | status | files | size | time | result |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['name']} | {r['backend']} | {r['status']} | {r['files']} | "
            f"{r['bytes']/1024:.0f} KB | {r['elapsed']:.0f}s | {'✅' if r['ok'] else '❌'} |"
        )
    lines += ["", "## notes", ""]
    for r in results:
        if not r["ok"]:
            lines.append(f"- **{r['name']}**: {r['notes']}")
    md = "\n".join(lines) + "\n"
    (HERE / "LIVE_RESULTS.md").write_text(md, encoding="utf-8")
    print("\n" + md)

    failed = [r["name"] for r in results if not r["ok"]]
    print(f"summary: {len(results)-len(failed)}/{len(results)} passed; failed={failed}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
