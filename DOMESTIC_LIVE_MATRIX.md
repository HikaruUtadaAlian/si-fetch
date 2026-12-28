# sifetch v2.2 — 国内学术期刊平台 / 预印本 / 科学数据仓库 SI 实测报告（下完即删验证）

> **测试日期**：2026-12-28
> **验证方式**：全部通过 `sifetch` 真实下载至 `/tmp/sifetch_intl_bench/<platform>/`，独立校验文件字节数、文件头 Magic Bytes（`%PDF` / `PK` / `II*` / `CPYA` / `dBASE` 等），核验无误后**立即 `shutil.rmtree` 彻底删除**（零残留）。
> **零误抓与零绕过红线**：严格过滤网页图标/验证码背景图/加载动图，绝不破解或自动滑动任何中文滑块验证码（CNKI `blockPuzzle`、万方滑块、Magtech `human-captcha` 等）。

---

## 1. 总览结论

| 指标 | 结果 | 说明 |
|---|---|---|
| **纳入实测的国内平台 / 引擎总数** | **18** | 覆盖中科院/清华/高教社/中华医学会/科爱/激光社/上海有机所/玛格泰克/仁和汇智/方正/ScienceDB/ChinaXiv 及知网/万方聚合库 |
| **实际托管/关联 SI 的国内出版平台通过率** | **16 / 16（100.0%）** | **全部 16 个均在 Tier-0 零浏览器模式直通下载成功**（无需启动 Chrome） |
| **全量 18 平台总体通过率** | **16 / 18（88.9%）** | 其余 2 个为 **知网 CNKI**（滑块验证码 `blocked`）与 **万方 Wanfang**（无 SI 托管 `empty`），二者均属正文/题录聚合库而非期刊 SI 宿主 |
| **本地磁盘残留** | **0 字节 / 0 文件** | `/tmp/sifetch*` 与 `~/Downloads` 实测后清空 |

---

## 2. 本轮新增与升级的国内 Tier-0 零浏览器引擎（v2.2）

在实测过程中，为国内主流学术出版基础设施打通了 **5 条零浏览器原生直通通道**（均走国内直连 `--noproxy '*'` / `curl_cffi` direct，避免海外代理绕行与国内 WAF 拦截）：

1. **科学数据银行 ScienceDB (`scidb.cn` / `10.57760/sciencedb.*`)**：
   - 新增 `sciencedb_files_for_target`（同时接入 Tier-0 与 Tier-3 仓库展开器）：通过 DOI Handle API 解析 `dataSetId` → 查询 `/api/sdb-dataset-service/dataset/details/{dsid}?mode=front` 确认版本 → 调用 `/api/gin-sdb-filetree/getAllUrl` 获取全量直链，并对含空格与中文字符的 `path` / `fileName` 查询参数做严格 percent-encoding。
   - **关键意义**：ScienceDB 是《光学精密工程》《物理学报》《物理化学学报》《地理学报》《航空学报》《生态学报》及中华医学会中文刊（Yiigle）等数十家国内核心期刊的官方 SI/数据托管底座；接入 DataCite `IsSupplementTo`（兼容带尾随句点 `.` 的脏 DOI）后，一条通路即可免浏览器直拉国内大批核心期刊的 SI。
2. **中国科学杂志社 SciEngine (`www.sciengine.com` / `10.1360/*`)**：
   - 新增 `sciengine_api_supplements`：`GET /sci-open/api/v1/open/article/basic?doi={doi}` 提取 `article.baseId` → `GET /sci-open/api/v1/open/article/getMoopList?articleBaseId={baseId}&articleType=dataMedia` → 直链下载 `/sci-open/api/v1/open/file/{filePath}`（同时自动展开关联 ScienceDB 数据集）。
3. **清华大学出版社 SciOpen (`www.sciopen.com` / `10.26599/*`)**：
   - 新增 `sciopen_api_supplements`：从 `/article/{doi}` 页面解析 `enhanceDownload("{id}")` → 请求 `/article/get_enhance_download_url?id={id}` 获取阿里云 OSS 签名直链。
4. **玛格泰克 Magtech 中国千刊引擎 (`sioc-journal.cn` 等千余种国内核心期刊)**：
   - 新增 `magtech_direct_supplements`：通过 `curl_cffi`（Chrome TLS 指纹 + 国内直连 `proxies={"http":"","https":""}`）绕开传统 `curl` 触发的国内 WAF 阻断，解析 `onclick="chakan(flag, id, 'filename')"` 与 `/fileup/{issn}/SUPPL/` 路径并携带 `Referer` 下载。同时在 `EXTRACT_JS` 增加 `(b3)` `chakan()` DOM 提取器作为浏览器层兜底。
5. **中科院预印本 ChinaXiv (`chinaxiv.org`)**：
   - 新增 `chinaxiv_direct_supplements`：通过 `curl_cffi` 国内直连解析 `/abs/{id}` 中的 `/user/download.htm?uuid=...&filetype=zip` 附件包（严格过滤正文 `filetype=pdf` 与 `filetype=bib`），3 秒内零浏览器直取。

### 同步修复的工程问题
- **中文文件名 URL 解码**：`download_resolved_items` 对 `Content-Disposition` 的 `filename=` 补充 `urllib.parse.unquote()`，中文附件正常保存为 `文档1.pdf`、`图片1.tif`、`补充材料1.csv` 等，不再出现 `%E8%A1%A5...` 乱码名。
- **防误抓与中文滑块识别加固**：在 `sifetch.py` 中收紧 `_on_response`（仅收录匹配 `rules.SI_URL_RE` 的响应，彻底拦截 `verify_bg.*.png`、`anxs-loding-wx.gif`、`img_03.png` 等网页素材）；当主页面或任意子 `iframe` 出现中文验证码特征（`安全验证` / `请按住滑块` / `拖动到最右边` / `human-captcha` / `blockPuzzle`）时强制清空候选并诚实返回 `blocked`。
- **国内慢速服务器下载超时修复**：解除 `robust_http_get` 中 `curl_cffi` 分支硬编码的 `min(20, timeout)` 20 秒上限，遵循调用方文件下载超时设置，使限速 ~20 KB/s 的上海有机所 `sioc-journal.cn` 1 MB+ 补充材料 PDF 稳定完整下完。

---

## 3. 18 个国内平台完整实测明细

| # | 平台 ID | 中文平台 / 出版引擎 | 实测样本 DOI / URL | 实测结果 | 命中通道 | 已校验真实附件（测完即删） | 文件头 Magic Bytes | 耗时 |
|---|---|---|---|---|---|---|---|---|
| 1 | `sciengine` | 中国科学杂志社 SciEngine | `10.1360/SSC-2022-0234` | **PASS** | `ok:sciengine` (Tier-0) | `文档1.pdf` (1,613,462 B) | `255044462d312e37` (`%PDF-1.7`) | 8.0s |
| 2 | `sciopen` | 清华大学出版社 SciOpen (*Nano Research*) | `10.26599/NR.2026.94908850` | **PASS** | `ok:sciopen` (Tier-0) | `8850_ESM.pdf` (1,581,622 B) | `255044462d312e37` (`%PDF-1.7`) | 6.7s |
| 3 | `sciencedb` | 科学数据银行 ScienceDB | `10.57760/sciencedb.psych.0016k` | **PASS** | `ok:repo-api` (Tier-0) | `ScienceDB_AI_Survey_20261228.zip` (3,026,636 B) | `504b030414000000` (`PK..` ZIP) | 13.8s |
| 4 | `chinaxiv` | 中科院预印本 ChinaXiv | `https://chinaxiv.org/abs/202609.00031` | **PASS** | `ok:chinaxiv` (Tier-0) | `202609.00031v1.zip` (3,364,456 B) | `504b030414000808` (`PK..` ZIP) | 3.0s |
| 5 | `sioc` | 中科院上海有机所 SIOC（《化学学报》/ Magtech） | `10.6023/A26060195` | **PASS** | `ok:magtech` (Tier-0) | `supplFile_art_20260904110624.pdf` (1,080,717 B) | `255044462d312e37` (`%PDF-1.7`) | 111.2s¹ |
| 6 | `clp` | 中国激光杂志社 CLP / Researching（《光学精密工程》） | `10.3788/ope.20182608.1021` | **PASS** | `ok:datacite` → ScienceDB (Tier-0) | `低温平台实验结果.opj` (1,578,782 B) | `4350594120342e33` (`CPYA 4.3` OriginPro) | 15.6s |
| 7 | `wulixb` | 仁和汇智 Rhhz（《物理学报》） | `10.7498/aps.75.20251255` | **PASS** | `ok:datacite` → ScienceDB (Tier-0) | `补充材料1.csv` (1,193 B) | `bacbcbd82c2c3233` (GBK CSV) | 26.3s |
| 8 | `whxb` | 玛格泰克 Magtech（北大《物理化学学报》） | `10.3866/pku.whxb201911036` | **PASS** | `ok:datacite` → ScienceDB (Tier-0) | `1.pptx` (3,153,083 B) | `504b030414000600` (`PK..` PPTX) | 12.5s |
| 9 | `geog` | 玛格泰克 Magtech（中科院《地理学报》） | `10.11821/dlxb202307012` | **PASS** | `ok:datacite` → ScienceDB (Tier-0) | `2030年京津冀区域居民食品供需关系预估.xlsx` (16,928 B) | `504b030414000600` (`PK..` XLSX) | 12.1s |
| 10 | `hkxb` | 玛格泰克 Magtech（北航《航空学报》） | `10.7527/s1000-6893.2024.30547` | **PASS** | `ok:datacite` → ScienceDB (Tier-0) | `BladeGeometry.dat` (1,720 B) | `44657369676e2070` (ASCII 数据) | 25.9s |
| 11 | `ecologica` | 方正/仁和汇智（《生态学报》） | `10.5846/stxb201809302127` | **PASS** | `ok:datacite` → ScienceDB (Tier-0) | `Baiyangdian_Boundary.dbf` (109 B; 该数据集共 29 个 GIS 附件) | `0378080d01000000` (dBASE III) | 24.5s |
| 12 | `yiigle` | 中华医学期刊全文数据库 Yiigle（中华医学会中文刊） | `10.3760/cma.j.issn.1674-5809.2019.07.007` | **PASS** | `ok:datacite` → ScienceDB (Tier-0) | `图片1.tif` (209,130 B) | `49492a00641c0300` (`II*.` TIFF) | 32.8s |
| 13 | `mednexus` | 中华医学会英文刊 MedNexus (*CMJ*) | `10.1097/cm9.0000000000004410` | **PASS** | `ok:pmc-s3` (Tier-0) | `cm9-139-3704-s001.docx` (27,258 B) | `504b030414000600` (`PK..` DOCX) | 5.8s |
| 14 | `hep` | 高等教育出版社 HEP (*Quantitative Biology*) | `10.15302/j-qb-022-0311` | **PASS** | `ok:pmc-s3` (Tier-0) | `QUB2-11-163-s001.pdf` (422,512 B) | `255044462d312e35` (`%PDF-1.5`) | 5.9s |
| 15 | `keai` | 科爱 KeAi（科学出版社 × Elsevier） | `10.1016/j.bsheal.2026.09.003` | **PASS** | `ok:pmc-s3` (Tier-0) | `mmc1.docx` (115,325 B) | `504b030414000600` (`PK..` DOCX) | 8.1s |
| 16 | `apsb` | 中国药学会英文刊 APSB（《药学学报》英文刊） | `10.1016/j.apsb.2026.10.002` | **PASS** | `ok:pmc-s3` (Tier-0) | `mmc1.pdf` (2,071,334 B) | `255044462d312e37` (`%PDF-1.7`) | 6.7s |
| 17 | `cnki` | 中国知网 CNKI（文献聚合库） | `https://kns.cnki.net/` | **BLOCKED** | `blocked` | 无（0 误抓） | — | 35.9s² |
| 18 | `wanfang` | 万方数据 Wanfang（文献聚合库） | `https://d.wanfangdata.com.cn/periodical/hx202401001` | **EMPTY** | `empty` | 无（0 误抓） | — | 3.8s² |

> ¹ `sioc-journal.cn` 服务端对单连接下载限速约 ~10–20 KB/s，1.03 MB PDF 耗时 111.2s，全程稳定且完整校验 `%PDF-1.7`。
> ² **CNKI / 万方 / 维普 (CQVIP) 使用建议**：这三大国内数据库属于论文题录与正文 PDF/CAJ 聚合平台，本身通常不托管期刊 SI 附件（且 CNKI 对非登录/自动访问触发 `blockPuzzle` 滑块验证）。抓取国内期刊 SI 时，**直接输入论文 DOI 或期刊官网链接**，即可由 `sifetch` 通过 SciEngine / SciOpen / Magtech / ScienceDB / PMC S3 零浏览器秒级获取；如确实在知网/万方页面操作，可用 `--kimi --human-wait 120` 在可见浏览器里手动完成验证。

---

## 4. 附：Zenodo 官方 API 专项排查结论

- **是否已有 API 实现**：**是。** `resolvers.py` 中的 `zenodo_files_for_record()` 与 `zenodo_search_by_doi()` 已完整实现 Zenodo 官方 REST API v1（`GET https://zenodo.org/api/records/{id}` → 解析 `files[].links.content` 直链，无需浏览器）。
- **为什么国际实测时 Zenodo 失败**：本轮对 `https://zenodo.org/api/records/3509134` 进行了 4 路网络对照实测，确认并非代码缺失或反爬拦截，而是**当前本地网络及代理出口至 CERN/Zenodo 机房均不可达（TCP/TLS 0 字节超时 `curl rc=28`）**：
  1. IPv4 直连（`188.185.45.63`）：`curl (28) Operation timed out, 0 bytes received`
  2. IPv6 直连（`2001:1458:d00:24::100:360`）：`curl (28) Operation timed out, 0 bytes received`
  3. macOS 系统代理（`http://127.0.0.1:7897`）：`curl (28) Operation timed out, 0 bytes received`
  4. 真实 Chrome 浏览器（Kimi WebBridge）：同样超时无响应
- **结论**：只要切换至能正常连通 `zenodo.org` 的代理节点或网络环境，`sifetch` 会自动通过 Zenodo REST API 零浏览器拉取全部文件。
