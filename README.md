# sifetch v2.2 — 全球全期刊 Supplementary Information 多通道自动下载引擎

输入任意 **DOI / PMID / PMCID / arXiv ID / 文章页或数据仓库 URL**，通过 **四层瀑布流架构（零浏览器官方 API & 静态 CDN → 真实浏览器 DOM / Shadow DOM / SPA 隐藏状态 → 第三方数据仓库 API 自动展开 → 魔数校验与防串篇审计）** 下载论文补充材料（SI / Supporting Information / Source Data / Extended Data），输出按文章归档的真实附件 + `manifest.jsonl` + `report.csv`。

> **核心事实：正文付费 ≠ SI 付费。** ACS、Elsevier（ScienceDirect / Cell / Lancet）、Wiley、Springer Nature、Taylor & Francis、SAGE、RSC、OUP、CUP、LWW 等绝大多数商业期刊的 SI 均开放下载。

---

## 1. v2.0 核心升级亮点（Antigravity × GPT-6.3 Astra 联合架构）

1. **Tier-0 零浏览器秒级直取（绕开 80%+ 期刊 Cloudflare 等待）**：
   - **Elsevier / ScienceDirect / Cell Press / The Lancet**：从 Crossref `alternative-id` 自动提取 17 位 PII，直接通过 HTTP/1.1 访问静态资源 CDN `https://ars.els-cdn.com/content/image/1-s2.0-{PII}-mmc{1..N}.{ext}` 秒拉 `mmc1..N`，**无需打开 ScienceDirect，零 Cloudflare 拦截**。
   - **ACS / Taylor & Francis / SAGE / Royal Society / Microbiology Society / PLOS / ChemRxiv**：通过 Figshare 官方 API v2（`:resource_doi:"<DOI>"` 检索 `articles` 与 `collections`）直取 `ndownloader.figshare.com` 原始 SI 文件，**彻底告别 ACS/T&F 的 Cloudflare 403 空壳页**。
   - **Crossref `relation` + DataCite `IsSupplementTo` + EMBL-EBI BioStudies**：跨库图谱自动发现挂载在 Zenodo、Dryad、Figshare、Dataverse、Mendeley Data、OSF、BioStudies（含 EMBO Source Data）的补充数据集。
   - **AWS PMC Open Data S3 (`pmc-oa-opendata`) + NCBI OA `.tar.gz` + Europe PMC JATS XML**：替代缓慢且易 500/截断的旧版 Europe PMC zip 与带 JS PoW 验证的 PMC `/bin/` 页面。
   - **原生开放接口直连**：Frontiers v4 API、eLife v2 API、bioRxiv/medRxiv JATS `.source.xml`、PLOS 直链、Copernicus 直链、Research Square API、IEEE Xplore `/rest/document/{arnumber}/media`、J-STAGE `/_supplement/` 专页、arXiv `/e-print/`。

2. **全球 103+ 出版平台、186+ 域名与 9 语种 SI 识别（`rules.py`）**：
   - **中国与东亚期刊平台（全链路 Tier-0 零浏览器直通实测 16/16）**：中国科学杂志社 **SciEngine** (`www.sciengine.com` `getMoopList` API)、清华大学出版社 **SciOpen** (`www.sciopen.com` `get_enhance_download_url` API)、**科学数据银行 ScienceDB** (`scidb.cn` `getAllUrl` API，同步覆盖激光社 CLP / 仁和汇智《物理学报》/ 玛格泰克《地理学报》《航空学报》《物理化学学报》/ 《生态学报》/ 中华医学会 Yiigle)、**中科院预印本 ChinaXiv** (`chinaxiv.org` ZIP 直取)、**玛格泰克 Magtech 千刊引擎**（含中科院上海有机所 `sioc-journal.cn` `chakan()` 直链）、中华医学会英文刊 **MedNexus**、高教社 **HEP**、科爱 **KeAi**、日本 **J-STAGE** (`jstage.jst.go.jp`)、韩国 **KoreaScience / Synapse**、澳大利亚 **CSIRO**。实测报告见 [INTL_LIVE_MATRIX.md](INTL_LIVE_MATRIX.md) 与 [DOMESTIC_LIVE_MATRIX.md](DOMESTIC_LIVE_MATRIX.md)。
   - **欧美医学/学会/人文社科与预印本**：Wolters Kluwer **LWW** (`journals.lww.com` + `links.lww.com` 开放附件站)、**Cell Press** (`/cms/attachment/` + `mmc`)、**EMBO Press**、**Rockefeller Univ Press**、**Cold Spring Harbor**、**Company of Biologists**、**JCI**、**Mary Ann Liebert**、**Emerald**、**IOS Press**、**EDP Sciences**、**De Gruyter Brill**、**Thieme**、**Karger**、**IUCr**（晶体学 CIF/suppl）、**SciELO**、**Redalyc**、**OpenEdition**、**HAL**、**ChemRxiv**、**Research Square**、**Preprints.org**、**SSRN**。
   - **9 语种标签打分**：英、简/繁中（补充材料/附加材料/附件/附录）、日（補足資料/電子付録）、韩（보충 자료/부록）、法（Matériel supplémentaire/Annexes）、德（Zusatzmaterial）、西/葡（Material suplementario/suplementar）、俄（Дополнительные материалы）。

3. **现代 SPA 隐藏状态与 Shadow DOM 穿透（`EXTRACT_JS` v2）**：
   - 自动扫描 `<script id="__NEXT_DATA__">`、`__NUXT_DATA__`、`application/ld+json`、`window.__INITIAL_STATE__`、`window.__PRELOADED_STATE__`、`window.xplGlobal` 中的隐藏附件 URL，并递归穿透 Web Components `shadowRoot`。

4. **严苛防串篇（Zero Cross-Paper Contamination）**：
   - 修复了旧版 `kimi_backend.py` 仅凭同域名就误接管已打开旧标签页、导致批量抓错论文并污染 `~/.sifetch/recipes.json` 的严重缺陷。
   - 新增页面 `<meta name="citation_doi">` 归属校验、`<meta name="citation_pdf_url">` 正文 PDF 硬排除、参考文献区（`References` / `Related Articles`）SI 硬隔离、Graphical Abstract 与 `.ris`/`.bib` 引文排除，以及 `recipes.json` 启动自愈清洗。

---

## 2. 快速使用

无需手动切换虚拟环境（`sifetch.py` 在缺少 `playwright` 时会自动切入 `~/.sifetch/cloak-venv`）：

```bash
cd ~/.agents/skills/sifetch/tool

# 单篇下载（自动先跑 Tier-0 免浏览器直取，未命中再起浏览器）
python3 sifetch.py 10.1016/j.celrep.2026.117942 --out ./downloads --unzip

# 批量下载（支持 .zip / 嵌套 zip / .tar.gz / .tgz / .gz 自动递归解压）
python3 sifetch.py --list dois.txt --out ./downloads --unzip

# 纯零浏览器极速模式（仅走 API / CDN / S3 / 数据仓库，不启动 Chrome）
python3 sifetch.py --list dois.txt --out ./downloads --tier0 only --unzip

# 查看全球平台覆盖统计与已清洗的站点配方缓存
python3 sifetch.py --list-publishers
python3 sifetch.py --show-recipes

# 运行离线全链路回归测试（75+ 项断言，本地服务器 + 真实浏览器）
python3 test_offline.py
```
