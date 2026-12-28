# sifetch 实测结果（2026-10-30）

机器：本机 macOS，Chrome 156，网络当天有明显抖动（PubMed/PMC 可达，部分 CDN 间歇超时）。
命令：`python3 test_live.py`（每个平台一篇真实论文；`--only` 可只跑指定平台）。

| 平台 | 后端 | 结果 | 文件 | 大小 | 耗时 | 说明 |
|---|---|---|---|---|---|---|
| Nature | headless | ✅ ok | 2 | 6.8 MB | 38s | MOESM1/3 等 |
| SciRep | headless | ✅ ok | 1 | 1.2 MB | 27s | Nature 家族单文件 |
| BMC | headless | ✅ ok | 1 | 3.6 MB | 41s | doi.org → Springer |
| PLOS | headless | ✅ ok | 1–3 | 0.05–0.5 MB | 27–46s | 请求失败时点击下载兜底 |
| Copernicus | headless | ✅ ok | 2 | 10.7 MB | 88s | supplement.pdf |
| eLife | headless | ✅ ok | 2 | 183 KB | 115s | base64 下载包装已解 |
| Frontiers | headless | ✅ ok:frontiers | 1 | 534 KB | 11s | supplemental-data API |
| MDPI | kimi | ✅ ok | 1 | 98 KB | 18s | headless 会 403 |
| Wiley | kimi | ✅ ok | 1 | 12.5 MB | 31s | 导航下载 + 默认下载目录监听 |
| ACS | kimi | ✅ ok（网络稳定时） | 1 | 328 KB | 40–230s | 正文付费但 SI 免费；navigate 超时后接管已有标签页 |
| RSC | kimi | ✅ ok | 2 | 5.5 MB | 47s | suppdata |
| OUP | kimi | ✅ ok | 2 | 4.8 MB | 86s | data-supplementary |
| Elsevier | EPMC 整包 | ✅ ok:epmc | 1 包（解出 2 PDF） | 6.7 MB | 4–8 min | **网络已部分恢复**：ScienceDirect 仍 403、ars.els-cdn DNS 超时；EPMC 重试后拿到 mmc1.pdf 1.75 MB + mmc2.pdf 6.0 MB |
| PNAS | kimi | ❌ blocked | 0 | — | 53–142s | 同上；PMC `/bin/` 触发 reCAPTCHA |

## 结论

- **无 Cloudflare 的平台：7/7 稳定通过**，单篇通常 10–120 秒。
- **Cloudflare 平台**：MDPI / Wiley / ACS / RSC / OUP 可通过真实浏览器完成；ACS 需要
  “接管已打开标签页”逻辑，因为 `navigate` 经常 30 秒超时但页面其实已经打开。
- **Wiley 的下载**不能走 `fetch`（403），必须顶层导航；工具监听 `~/Downloads`
  等 `.crdownload` 改名完成后移入论文目录，并校验 PDF/ZIP/HTML。
- **Frontiers** 页面本身不生成下载链接，走官方 `supplemental-data` API，11 秒完成。
- **Elsevier**：2026-10-30 23:48 复测，Europe PMC 端点恢复；第一次 200 返回的是
  **截断 zip**（4.75 MB，无中央目录），加 Content-Length + ZIP 完整性校验后自动重试，
  第二次拿到 6.7 MB 完整包，解出 mmc1.pdf / mmc2.pdf。ScienceDirect 直连仍 403。
- **PNAS** 仍受 Cloudflare + PMC 人机验证影响；EPMC/PMC 四层兜底已就位。

## 复跑

```bash
cd ~/.agents/skills/sifetch/tool
python3 test_offline.py                       # 离线断言，全部通过
python3 test_live.py                          # 全平台（可能 10 分钟以上）
python3 test_live.py --only Wiley,ACS,RSC     # 只跑 Cloudflare 平台
```
