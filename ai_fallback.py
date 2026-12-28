"""Optional LLM fallback: let a model decide what to click when heuristics fail.

Why this is a *fallback* and not the main path: a DOM scorer is deterministic,
free, and auditable.  An agent is for the pages that break the rules - a weird
JS "Media" widget, an Atypon page that hides SI behind an accordion, a figshare
redirect chain.

Protocol (deliberately tiny, so any model works - GPT, Claude, Qwen, local
llama.cpp):

    observation  = {url, title, headings[], elements[{id, role, text, href}]}
    response     = {"action": "click"|"goto"|"wait"|"done",
                    "id": "sifetch-12", "url": "...", "why": "...",
                    "files": [{"url": "...", "label": "..."}]}

Every element carries a stable ``data-sifetch-id`` attribute, so the model never
has to invent selectors - the same trick agent-browser/browser-use use with
@eN refs.

Endpoint config (any OpenAI-compatible server):

    export SIFETCH_LLM_BASE=https://api.openai.com/v1
    export SIFETCH_LLM_KEY=sk-...
    export SIFETCH_LLM_MODEL=gpt-4o-mini
    # or a local model:
    export SIFETCH_LLM_BASE=http://127.0.0.1:11434/v1
    export SIFETCH_LLM_MODEL=qwen2.5:14b
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

OBSERVE_JS = r"""
(args) => {
  const MAX = args.limit || 120;
  let n = 0;
  const els = [];
  const seen = new Set();
  const isVisible = (el) => {
    if (!el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none';
  };
  const nodes = document.querySelectorAll(
    'a[href], button, [role="tab"], [role="button"], summary, [onclick], input[type="submit"]'
  );
  for (const el of nodes) {
    if (n >= MAX) break;
    if (!isVisible(el)) continue;
    const text = (el.innerText || el.value || el.getAttribute('aria-label') ||
                  el.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 90);
    const href = el.getAttribute('href') || '';
    const sig = text + '|' + href;
    if (seen.has(sig)) continue;
    seen.add(sig);
    let id = el.getAttribute('data-sifetch-ai-id');
    if (!id) { n += 1; id = 'sifetch-' + n; el.setAttribute('data-sifetch-ai-id', id); }
    els.push({
      id: id,
      role: (el.getAttribute('role') || el.tagName || '').toLowerCase(),
      text: text,
      href: href ? (new URL(href, location.href).href) : '',
    });
  }
  return {
    url: location.href,
    title: document.title,
    headings: Array.from(document.querySelectorAll('h1,h2,h3,h4')).slice(0, 30)
      .map((h) => (h.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 90)).filter(Boolean),
    elements: els,
    textSnippet: (document.body ? document.body.innerText : '').slice(0, 1500),
  };
}
"""

SYSTEM_PROMPT = """You are a browser operator downloading Supplementary Information (SI)
for a literature review. SI means: supplementary/supporting information, supplemental
materials, additional files, appendix, media files (mmc1, MOESM1), data sheets, source data,
or the SI archive (.pdf/.zip/.docx/.xlsx/.csv). The article's own full-text PDF is NOT SI.

You get a JSON observation of the current page: url, title, headings, and interactive
elements with stable ids. Reply with ONE JSON object and nothing else:

{"action":"click","id":"sifetch-12","why":"..."}
{"action":"goto","url":"https://...","why":"..."}
{"action":"wait","why":"page still rendering"}
{"action":"done","files":[{"url":"https://...","label":"mmc1.pdf"}],"why":"..."}

Rules:
- Prefer "done" with direct file URLs when the observation already shows them (href ends in
  .pdf/.zip/.docx/.xlsx/.csv or contains suppl/moesm/mmc/downloadSupplement).
- Use "click" to open SI tabs/accordions ("Media", "Supporting Information", "Supplementary").
  Only click ids that exist in the observation.
- Never click paywall, login, purchase, cookie or subscribe controls.
- If the page shows a bot challenge/paywall with no SI, reply {"action":"done","files":[],"why":"blocked"}.
- Maximum 8 steps. Do not repeat an action you already tried."""


def endpoint() -> tuple[str, str, str]:
    base = os.environ.get("SIFETCH_LLM_BASE", "").rstrip("/")
    key = os.environ.get("SIFETCH_LLM_KEY", "")
    model = os.environ.get("SIFETCH_LLM_MODEL", "")
    return base, key, model


def chat(messages: list[dict], timeout: int = 90) -> str:
    base, key, model = endpoint()
    if not base or not model:
        raise RuntimeError("LLM not configured (SIFETCH_LLM_BASE / SIFETCH_LLM_MODEL)")
    payload = json.dumps(
        {"model": model, "messages": messages, "temperature": 0, "max_tokens": 400}
    ).encode()
    req = urllib.request.Request(
        base + "/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key or 'local'}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read())
    return data["choices"][0]["message"]["content"]


def parse_action(text: str) -> dict:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return {"action": "done", "files": [], "why": "unparseable model output"}
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return {"action": "done", "files": [], "why": "invalid JSON"}
    if obj.get("action") not in ("click", "goto", "wait", "done"):
        obj["action"] = "done"
    return obj


def explore(ctx, page, paper, args) -> list[dict]:
    """Run the agent loop; return SI candidates in sifetch's candidate schema."""
    limit = getattr(args, "ai_steps", 8) or 8
    base, _key, model = endpoint()
    if not base or not model:
        print("  [ai] SIFETCH_LLM_BASE / SIFETCH_LLM_MODEL unset - skipping agent", flush=True)
        return []

    task = (
        f"Article: {paper.title or paper.doi or paper.url}\n"
        f"Landing page: {paper.url}\n"
        "Find and open the Supplementary Information, then report the downloadable file URLs."
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": task}]
    found: list[dict] = []
    history: list[str] = []

    for step in range(limit):
        try:
            obs = page.evaluate(OBSERVE_JS, {"limit": 120})
        except Exception as e:
            print(f"  [ai] observe failed: {e}", flush=True)
            break
        obs["step"] = step + 1
        obs["already_tried"] = history[-6:]
        messages.append({"role": "user",
                         "content": "Observation:\n" + json.dumps(obs, ensure_ascii=False)[:14000]})
        try:
            raw = chat(messages)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, Exception) as e:
            print(f"  [ai] endpoint error: {type(e).__name__}: {e}", flush=True)
            break
        messages.append({"role": "assistant", "content": raw})
        act = parse_action(raw)
        print(f"  [ai] step {step+1}: {act.get('action')} {act.get('id') or act.get('url') or ''} "
              f"- {str(act.get('why'))[:80]}", flush=True)
        history.append(f"{act.get('action')}:{act.get('id') or act.get('url') or ''}")

        for f in act.get("files") or []:
            u = (f or {}).get("url") if isinstance(f, dict) else f
            if u:
                found.append({"url": u, "text": (f.get("label") if isinstance(f, dict) else "") or "",
                              "score": 500, "kind": "ai", "id": None})

        if act["action"] == "done":
            break
        if act["action"] == "wait":
            page.wait_for_timeout(2000)
            continue
        if act["action"] == "goto" and act.get("url"):
            try:
                page.goto(act["url"], wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(1500)
            except Exception as e:
                print(f"  [ai] goto failed: {e}", flush=True)
            continue
        if act["action"] == "click" and act.get("id"):
            sel = f'[data-sifetch-ai-id="{act["id"]}"]'
            try:
                page.click(sel, timeout=8000)
            except Exception:
                try:
                    page.locator(sel).first.click(timeout=5000, force=True)
                except Exception as e:
                    print(f"  [ai] click failed: {e}", flush=True)
            page.wait_for_timeout(1800)
            # a click may itself start a download
            try:
                for p in ctx.pages:
                    pass
            except Exception:
                pass

    # harvest whatever the DOM exposes after the agent moved around
    try:
        import sifetch as _sf

        data = _sf.extract(page, page.url, getattr(args, "max_candidates", 40))
        for c in data.get("candidates", []):
            if c.get("url"):
                c["kind"] = "ai+" + (c.get("kind") or "")
                found.append(c)
    except Exception:
        pass

    # dedupe
    seen, out = set(), []
    for c in found:
        if c["url"] in seen:
            continue
        seen.add(c["url"])
        out.append(c)
    print(f"  [ai] agent found {len(out)} candidate(s) using {model}", flush=True)
    return out
