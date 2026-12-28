"""Human-verification (CAPTCHA / Turnstile / reCAPTCHA) detection & user handoff.

Strict Policy (v2.0):
---------------------
``sifetch`` NEVER programmatically clicks, computes, or bypasses CAPTCHAs,
"verify you are human" widgets, Turnstile checkboxes, or proof-of-work gates.
Instead:
  1. Tier 0 resolves SI through official public APIs, repositories (Figshare,
     Zenodo, Dryad, DataCite, BioStudies), open cloud buckets (AWS PMC S3,
     NCBI OA), and static CDNs so human-verification gates are rarely hit.
  2. If a browser session lands on a human-verification challenge:
     - In headless mode or when ``seconds <= 0`` (``--human-wait 0``), we
       immediately report ``cleared=False`` so the caller fails over to official
       archive APIs or marks the item ``blocked``.
     - In headful / user-browser mode with ``seconds > 0``, we print a clear
       prompt inviting the user to complete the check directly in the visible
       browser window, polling until cleared or timeout.
"""

from __future__ import annotations

import time

VERIFIER_IFRAMES = {
    "turnstile": ("challenges.cloudflare.com", "turnstile"),
    "recaptcha": ("recaptcha", "recaptcha"),
    "hcaptcha": ("hcaptcha.com", "hcaptcha"),
    "geetest": ("geetest", "geetest"),
    "arkose": ("arkoselabs", "arkose"),
    "funcaptcha": ("funcaptcha", "funcaptcha"),
    "awswaf": ("awswaf", "awswaf"),
}

VERIFIER_SELECTORS = [
    "#challenge-stage input[type='checkbox']",
    ".cf-turnstile",
    "#cf-turnstile",
    "[data-sitekey]",
]

HUMAN_TEXT_MARKERS = (
    "i'm not a robot", "i am not a robot", "verify you are human",
    "let's confirm you are human", "confirm you are human", "human verification",
    "are you a robot", "我不是机器人", "请验证", "人机验证",
    "安全验证", "请完成安全验证", "请按住滑块", "拖动到最右边", "向右滑动完成验证",
    "press & hold", "点击验证", "拖动滑块", "请完成验证",
)


def detect_playwright(page) -> dict:
    """Return `{'kind','selector','frame_url'}` if a verification gate is active."""
    for kind, (frag, _label) in VERIFIER_IFRAMES.items():
        try:
            frames = [f for f in page.frames if frag in (f.url or "")]
        except Exception:
            frames = []
        if frames:
            return {"kind": kind, "selector": None, "frame_url": frames[0].url, "frames": len(frames)}
    for sel in VERIFIER_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                return {"kind": "widget", "selector": sel, "frame_url": None, "frames": 0}
        except Exception:
            continue
    try:
        body = (page.inner_text("body") or "")[:4000].lower()
    except Exception:
        body = ""
    if any(m in body for m in HUMAN_TEXT_MARKERS):
        return {"kind": "text", "selector": None, "frame_url": None, "frames": 0}
    return {}


def cleared_playwright(page) -> bool:
    return not detect_playwright(page)


def handle_playwright(page, seconds: int = 120, allow_human: bool = True, headful: bool = False) -> dict:
    """Detect verification gate and hand off to user only in visible UI mode."""
    widget = detect_playwright(page)
    if not widget:
        return {"needed": False, "cleared": True, "kind": None}
    print(f"  [verify] {widget['kind']} verification gate detected", flush=True)

    if not allow_human or seconds <= 0 or not headful:
        return {"needed": True, "cleared": False, "kind": widget.get("kind"), "by": "blocked"}

    print("  " + "=" * 68)
    print("  [verify] 检测到站点人机验证：请直接在可见浏览器窗口中由本人完成验证")
    print(f"  [verify] 最多等待 {seconds}s（若无人工操作将自动切往官方 API/归档兜底）")
    print("  " + "=" * 68, flush=True)
    deadline = time.time() + seconds
    while time.time() < deadline:
        page.wait_for_timeout(2000)
        if cleared_playwright(page):
            print("  [verify] 验证已完成，继续提取 SI", flush=True)
            return {"needed": True, "cleared": True, "kind": widget.get("kind"), "by": "human"}
    return {"needed": True, "cleared": False, "kind": widget.get("kind"), "by": "timeout"}


DETECT_JS = r"""
(() => {
  const iframes = Array.from(document.querySelectorAll('iframe[src]')).map(f => f.src || '');
  const vendors = {
    turnstile: 'challenges.cloudflare.com',
    recaptcha: 'recaptcha',
    hcaptcha: 'hcaptcha.com',
    geetest: 'geetest',
    arkose: 'arkoselabs',
    awswaf: 'awswaf',
  };
  const found = [];
  for (const [k, frag] of Object.entries(vendors)) {
    if (iframes.some(s => s.includes(frag))) found.push(k);
  }
  const boxes = document.querySelectorAll(".cf-turnstile, [data-sitekey]").length;
  const body = (document.body ? document.body.innerText : '').slice(0, 4000).toLowerCase();
  const markers = ["i'm not a robot", "i am not a robot", "verify you are human",
                   "let's confirm you are human", "confirm you are human", "human verification",
                   "are you a robot", "请验证", "人机验证", "请完成验证", "拖动滑块",
                   "安全验证", "请完成安全验证", "请按住滑块", "拖动到最右边", "向右滑动完成验证"];
  const textHit = markers.some(m => body.includes(m));
  return {
    title: document.title,
    vendors: found,
    checkboxCount: boxes,
    textHit: textHit,
    needsHuman: found.length > 0 || textHit,
    url: location.href,
  };
})()
"""


def detect_kimi(sess) -> dict:
    try:
        val = sess.evaluate(DETECT_JS)
    except Exception:
        return {}
    if not isinstance(val, dict):
        return {}
    return val if val.get("needsHuman") else {}


def handle_kimi(sess, seconds: int = 180, allow_human: bool = True) -> dict:
    """Detect verification gate in user's browser tab and ask user to complete it."""
    info = detect_kimi(sess)
    if not info:
        return {"needed": False, "cleared": True, "kind": None}

    kind = ",".join(info.get("vendors") or []) or "challenge"
    print(f"  [verify] 检测到站点人机验证：{kind}  (url: {str(info.get('url'))[:80]})", flush=True)

    if not allow_human or seconds <= 0:
        return {"needed": True, "cleared": False, "kind": kind, "by": "blocked"}

    print("  " + "=" * 68)
    print("  [verify] 请在已打开的真实浏览器标签页中手动完成人机验证")
    print(f"  [verify] 最多等待 {seconds}s；完成后将自动继续")
    print("  " + "=" * 68, flush=True)
    deadline = time.time() + seconds
    while time.time() < deadline:
        time.sleep(3)
        if not detect_kimi(sess):
            print("  [verify] 验证已完成，继续提取 SI", flush=True)
            return {"needed": True, "cleared": True, "kind": kind, "by": "human"}
    return {"needed": True, "cleared": False, "kind": kind, "by": "timeout"}
