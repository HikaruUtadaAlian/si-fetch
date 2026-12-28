# Cloudflare 绕过方案调研与实测（2026-10-30）

目标：在 si-fetch 里减少对 Kimi 真实浏览器的依赖，并降低已成功平台（ACS/Wiley）的耗时。

## 1. GitHub 上找到的项目

| 项目 | Star/许可 | 路线 | 结论 |
|---|---|---|---|
| [CloakBrowser](https://github.com/CloakHQ/CloakBrowser) | 32.6k / MIT wrapper | 自带 stealth Chromium，Playwright 兼容；README 声称 headed macOS 过 Turnstile | **已实测**：Wiley ✅ 12.5 MB / 53s；PMC ✅；ACS ❌ 只有 403 空壳。见下 |
| [camofox-browser](https://github.com/jo-inc/camofox-browser) | 12.1k / MIT | Camoufox（Firefox 反检测）+ 服务化 | 指纹强，但换引擎，不能直接复用 Playwright 代码 |
| [patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) | 1.6k / Apache-2.0 | Playwright 去特征分支，drop-in | **已实测**：见下 |
| [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) | 16.1k / MIT | Docker + Selenium/UC，产出 HTML/Cookie | 成熟，但依赖的 UC 已老；适合 cookie/HTML，不适合直接拉 SI 文件 |
| [Turnstile-Solver](https://github.com/Theyka/Turnstile-Solver) | 957 / NOASSERTION | patchright 解 Turnstile，多线程 | 可借鉴 patchright 配置；作者自称 quick project |
| [turnstile-bypass](https://github.com/Sophomoresty/turnstile-bypass) | 510 / MIT | DrissionPage + patch，明确支持 macOS | 适合单机验证“点一下”场景 |
| [cf-clearance-scraper](https://github.com/ZFC-Digital/cf-clearance-scraper) | 742 / MIT | Node/Docker 服务，产出 cf_clearance | 可当外部 solver；cookie 绑定 IP/UA，后续下载要匹配 |
| [curl_cffi](https://github.com/lexiforest/curl_cffi) | 6.8k / MIT | 只做 TLS/JA3/JA4 伪装 | **已实测**：见下，过不了 Turnstile |
| [camoufox](https://github.com/daijro/camoufox) | 12.9k / MPL-2.0 | 反检测 Firefox | 潜力大，但要重写浏览器层 |
| [cloudscraper](https://github.com/VeNoMouS/cloudscraper) | 6.8k / MIT | 旧版 JS challenge | 对当前 Turnstile 基本无效 |
| [undetected-chromedriver](https://github.com/ultrafunkamsterdam/undetected-chromedriver) | 12.9k / GPL-3.0 | Selenium 反检测 | 2025-07 后停更，不建议 |

## 2. 本机实测

### curl_cffi 0.16.3（TLS 伪装）

```
ScienceDirect → 403, 1.2 MB challenge HTML
ACS           → 403, 6 KB challenge HTML
```

结论：TLS 指纹只解决第一层，**JS/Turnstile 仍然拦**。

### patchright（headless / headful）

| 站点 | headless | headful |
|---|---|---|
| ACS | ❌ Just a moment... 30s | ⚠️ 标题 12s 变文章标题，但正文 `textLen: 0`，提取不到 SI |
| Wiley | ❌ Just a moment... | ⚠️ 标题变 Loading，正文未完成 |

结论：patchright 能让**挑战标题消失**，但 ACS 返回的是 403 壳页，正文/侧栏没有渲染。**不能作为生产后端**。已在 si-fetch 中保留 `--patchright` 实验开关，默认不用。

### CloakBrowser 0.6.4（macOS arm64，Chromium 145）

本机安装方式（pip 的 SSL 栈坏了，所以手工下 wheel + GitHub Releases binary）：

```bash
python3 -m venv --system-site-packages ~/.sifetch/cloak-venv
~/.sifetch/cloak-venv/bin/pip install --no-deps cloakbrowser-0.6.4-py3-none-any.whl
# binary 解压到 ~/.cloakbrowser/chromium-145.0.7632.109.2/
export CLOAKBROWSER_BINARY_PATH=~/.cloakbrowser/chromium-145.0.7632.109.2/Chromium.app/Contents/MacOS/Chromium
```

**关键：必须加 `--no-proxy-server`。** 本机系统代理 `127.0.0.1:7897` 当天不可用，
Chrome 全部 `ERR_CONNECTION_CLOSED`；CloakBrowser 同样继承系统代理，加直连后恢复。

| 站点 | 结果 |
|---|---|
| example.com | ✅ 200，text=917 |
| PMC 文章页 | ✅ 203，text=66,857 |
| **Wiley** | ✅ 4 秒过挑战，text=62,990，SI 链接可见；导航下载 12.5 MB / 53s |
| **ACS** | ❌ 挑战标题消失，但正文 `text=0`、无 SI 链接（403 空壳） |

结论：CloakBrowser 是目前**唯一能在本机自动化过 Wiley** 的方案，且比 Kimi 快
（53s vs 68s）；但 ACS 仍不行，ACS 继续用 Kimi。

### 真实浏览器（Kimi）

ACS / Wiley / MDPI / RSC / OUP 都能拿到真实文件；ACS 的 SI 是免费 PDF（328 KB）。
**目前唯一稳定方案仍然是用户真实浏览器。**

## 3. 对 si-fetch 的落地改动

- `--cloak`：接入 CloakBrowser（headful；需 `CLOAKBROWSER_BINARY_PATH`）。Wiley 已实测成功。
- `--no-proxy`：给浏览器加 `--no-proxy-server`，修掉坏系统代理导致的 `ERR_CONNECTION_CLOSED`。
- `--patchright`：实验开关，仅用于验证，不设为默认（headless 无效，headful 可能只拿到壳页）。
- **配方直走 Kimi**：`recipes.json` 记录某 host 上次需要真实浏览器后，下次直接走 Kimi，不再先撞 Playwright。
  实测 Wiley 总耗时约 **68s**（之前 80–95s）。
- **已打开标签页接管**：ACS 的 `navigate` 经常 30s 超时但页面已开，直接 `attach_tab`，省掉超时。
- **学习选择器**：`--show-recipes` 可看到命中过的 CSS selector，下次优先使用。
- **Kimi 超时收紧**：evaluate 30–45s、导航下载 90s，避免单次卡 9 分钟。
- **HTML 拒绝**：`?goto=supporting-info`、challenge 页、chrome-error 页都不会被当成 SI 保存。
- **索引页过滤**：已有直链时丢弃 ACS 的 `?goto=supporting-info` 和 figshare 索引页。
- `--kimi-cache`：可选，直接复用上次成功的 SI URL；默认关闭，因为没有文章页上下文时可能等 90s 超时。

## 4. 结论与下一步

1. **不要指望纯开源库稳定过 Turnstile**：curl_cffi 只过 TLS；patchright 只过标题；cloudscraper/UC 已过时。
2. **最值得继续试的是 CloakBrowser**：它的定位就是 headed + humanize 过 Turnstile；需要先接受“binary 非 MIT、需 license”这个前提。
3. **FlareSolverr / cf-clearance-scraper** 适合“拿 cookie 再下载”的架构，但 cookie 与 IP/UA/TLS 强绑定，换代理就废，工程成本高。
4. **现实组合**：真实浏览器（Kimi/CDP）+ 住宅 IP + 人工兜底；批量场景再考虑付费 solver（2Captcha/CapSolver/YesCaptcha）。
5. **si-fetch 的默认策略保持不变**：CF 平台优先 Kimi；有 PMC/EPMC 的走官方包；其余标 `blocked` 并记录链接。
