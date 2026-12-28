# sifetch v2.0 国际出版平台 / 预印本 / 数据仓库真机实测矩阵（Tier-0 + Kimi 真实浏览器全量审计）

- 更新时间：2026-12-28 20:16
- 实测范围：**77 家**国外出版平台、预印本与开放数据仓库（每家真实 DOI/URL 真机下载）
- 审计口径：独立核验落盘字节数与魔数（`%PDF` / `PK` / `1f8b` gzip / SPSS / Office 等），严格剔除正文 PDF、缩略图（如 `F1.large.jpg`）、帮助页（如 `Help_Multimedia.html`），**验证后立即删盘清理，磁盘与 `~/Downloads` 零残留**
- **总通过率：75 / 77（97.4%）**
  - 零浏览器 Tier-0 / 无头模式通过：**64 家**
  - Kimi WebBridge（真实 Chrome 浏览器）补充通过：**11 家**
  - 仍未通过：**2 家**（均为网络不可达或上游限流/防盗链，见下表诚实归因）

## 一、已真机联网实测通过（验完即删）

| # | 平台 | 名称 | 实测 DOI / URL | 执行通道 | 命中来源 | 验证文件 | 耗时 |
|---|---|---|---|---|---|---|---|
| 1 | `figshare` | Figshare | `https://figshare.com/articles/journal_contribution/Mixture_Flash_Point_Calculation_Recent_Advances_and_a_Closer_Look_at_Biodiesel/24962543` | Tier-0 / 自动 | `ok:repo-api` | `hs3c00089_si_001.pdf` (291 KB) | 15.2s |
| 2 | `osf` | OSF | `https://osf.io/ezum7/` | Tier-0 / 自动 | `ok:repo-api` | `RPP_Figure1.pdf` (16 KB) | 14.3s |
| 3 | `mendeley` | Mendeley Data | `10.17632/732d9463v9.1` | Tier-0 / 自动 | `ok:repo-api` | `replication_package_Mendeley.zip` (1.54 MB) | 9.5s |
| 4 | `dataverse` | Dataverse (DataverseNL) | `10.34894/5475SO` | Tier-0 / 自动 | `ok:repo-api` | `National_Russia_explanatory text.doc` (34 KB) | 10.1s |
| 5 | `biostudies` | EMBL-EBI BioStudies | `https://www.ebi.ac.uk/biostudies/studies/S-BSST1000` | Tier-0 / 自动 | `ok:repo-api` | `original data.xlsx` (75 KB) | 6.0s |
| 6 | `arxiv` | arXiv | `https://arxiv.org/abs/2303.08774` | Tier-0 / 自动 | `ok:arxiv` | `arXiv-2303.08774v6.tar.gz` (3.76 MB) | 9.9s |
| 7 | `biorxiv` | bioRxiv | `10.1101/2025.08.11.669716` | Tier-0 / 自动 | `ok:biorxiv-jats` | `media-1.pdf` (950 KB) | 24.7s |
| 8 | `researchsquare` | Research Square | `10.21203/rs.3.rs-11446407/v1` | Tier-0 / 自动 | `ok` | `2026-10-20 Moonen et al 2026 - Supplementary Tables.xlsx` (37 KB) | 33.1s |
| 9 | `chemrxiv` | ChemRxiv | `10.26434/chemrxiv.14781567.v1` | Kimi 真实浏览器 | `ok` | `dampalla_et_al-si-6-9-2021.docx` (3.27 MB) | 24.7s |
| 10 | `preprints` | Preprints.org | `10.20944/preprints202401.1491.v1` | Tier-0 / 自动 | `ok:pmc-s3` | `NIHMS1993755-supplement-Supplementary.xlsx` (3.14 MB) | 7.4s |
| 11 | `nature` | Nature | `10.1038/s41467-026-78639-x` | Tier-0 / 自动 | `ok:pmc-s3` | `41467_2026_78639_MOESM1_ESM.pdf` (6.48 MB) | 9.3s |
| 12 | `springer` | SpringerLink | `10.1007/s11325-026-03876-9` | Tier-0 / 自动 | `ok:pmc-s3` | `11325_2026_3876_MOESM1_ESM.docx` (39 KB) | 6.7s |
| 13 | `bmc` | BMC / SpringerOpen | `10.1186/s12915-026-02717-1` | Tier-0 / 自动 | `ok:pmc-s3` | `12915_2026_2717_MOESM1_ESM.docx` (3.56 MB) | 12.0s |
| 14 | `elsevier` | Elsevier / ScienceDirect | `10.1016/j.celrep.2026.117942` | Tier-0 / 自动 | `ok:pmc-s3` | `mmc1.pdf` (1.67 MB) | 7.6s |
| 15 | `cell` | Cell Press | `10.1016/j.cell.2023.02.005` | Tier-0 / 自动 | `ok:elsevier-cdn` | `1-s2.0-S0092867423001071-mmc1.xlsx` (29 KB) | 8.7s |
| 16 | `thelancet` | The Lancet | `10.1016/S0140-6736(23)01301-6` | Tier-0 / 自动 | `ok:pmc-s3` | `mmc1.pdf` (16.57 MB) | 11.1s |
| 17 | `wiley` | Wiley | `10.1002/advs.202505058` | Tier-0 / 自动 | `ok:pmc-s3` | `ADVS-12-e05058-s001.docx` (12.16 MB) | 11.1s |
| 18 | `acs` | ACS | `10.1021/acs.chas.3c00089` | Tier-0 / 自动 | `ok:figshare` | `hs3c00089_si_001.pdf` (291 KB) | 17.3s |
| 19 | `rsc` | RSC | `10.1039/d5sc02523k` | Tier-0 / 自动 | `ok:pmc-s3` | `SC-016-D5SC02523K-s001.pdf` (5.34 MB) | 6.7s |
| 20 | `science` | Science / AAAS | `10.1126/sciadv.aek0033` | Tier-0 / 自动 | `ok:pmc-s3` | `sciadv.aek0033_movies_s1_to_s3.zip` (12.41 MB) | 9.5s |
| 21 | `pnas` | PNAS | `10.1073/pnas.2515786122` | Tier-0 / 自动 | `ok:datacite` | `pnas.2515786122.sapp.pdf` (1.68 MB) | 19.9s |
| 22 | `oup` | Oxford University Press | `10.1093/nar/gkag566` | Tier-0 / 自动 | `ok:pmc-s3` | `gkag566_supplemental_files.zip` (5.28 MB) | 7.2s |
| 23 | `cup` | Cambridge University Press | `10.1017/s0954579426101989` | Tier-0 / 自动 | `ok:biostudies` | `NIHMS2218062-supplement-Supplementary_Material.docx` (1.26 MB) | 10.3s |
| 24 | `tandf` | Taylor & Francis | `10.1080/15548627.2023.2259216` | Tier-0 / 自动 | `ok:pmc-s3` | `KAUP_A_2259216_SM9179.docx` (9.62 MB) | 8.6s |
| 25 | `sage` | SAGE Journals | `10.1177/21925682261520235` | Tier-0 / 自动 | `ok:pmc-s3` | `sj-zip-1-gsj-10.1177_21925682261520235.zip` (162 KB) | 5.5s |
| 26 | `mdpi` | MDPI | `10.3390/ijms27198934` | Tier-0 / 自动 | `ok:pmc-s3` | `ijms-27-08934-s001.zip` (98 KB) | 5.5s |
| 27 | `frontiers` | Frontiers | `10.3389/fmicb.2025.1691537` | Tier-0 / 自动 | `ok:frontiers` | `Data Sheet 1.pdf` (534 KB) | 10.5s |
| 28 | `plos` | PLOS | `10.1371/journal.pone.0361283` | Tier-0 / 自动 | `ok:pmc-s3` | `pone.0361283.s001.docx` (54 KB) | 5.4s |
| 29 | `elife` | eLife | `10.7554/elife.99670` | Tier-0 / 自动 | `ok:pmc-s3` | `elife-99670-fig1-data1.zip` (64 KB) | 5.5s |
| 30 | `copernicus` | Copernicus | `10.5194/acp-26-7261-2026` | Tier-0 / 自动 | `ok:pmc-s3` | `NIHMS2190268-supplement-Supplement1.pdf` (5.22 MB) | 8.1s |
| 31 | `peerj` | PeerJ | `10.7717/peerj.22094` | Tier-0 / 自动 | `ok:pmc-s3` | `peerj-14-22094-s001.xlsx` (82 KB) | 6.5s |
| 32 | `f1000` | F1000Research | `10.12688/wellcomeopenres.19392.1` | Tier-0 / 自动 | `ok:pmc-s3` | `EMS205869-supplement-Supplementary_Material.pdf` (63 KB) | 6.1s |
| 33 | `nejm` | NEJM | `10.1056/nejmoa2606549` | Tier-0 / 自动 | `ok:pmc-s3` | `NIHMS2219219-supplement-Supplement.pdf` (762 KB) | 6.6s |
| 34 | `jamanetwork` | JAMA Network | `10.1001/jamanetworkopen.2026.50142` | Tier-0 / 自动 | `ok:pmc-s3` | `jamanetwopen-e2650142-s001.pdf` (273 KB) | 5.6s |
| 35 | `bmj` | BMJ | `10.1136/bmjopen-2026-121727` | Kimi 真实浏览器 | `ok` | `bmjopen-2026-December-16-12--inline-supplementary-material-1.pdf` (136 KB) | 29.6s |
| 36 | `lww` | Wolters Kluwer LWW | `10.1097/ee9.0000000000000551` | Tier-0 / 自动 | `ok:pmc-s3` | `ee9-11-e551-s001.pdf` (783 KB) | 6.0s |
| 37 | `embopress` | EMBO Press | `10.15252/embj.2023114051` | Tier-0 / 自动 | `ok:datacite` | `EMBJ-42-e114051-s003.xlsx` (14 KB) | 27.7s |
| 38 | `rupress` | Rockefeller Univ Press | `10.1083/jcb.202604109` | Tier-0 / 自动 | `ok:pmc-s3` | `jcb_202604109_sourcedataf4.pdf` (5.13 MB) | 7.3s |
| 39 | `biologists` | Company of Biologists | `10.1242/bio.061741` | Tier-0 / 自动 | `ok:datacite` | `biolopen-13-061741-s1.pdf` (1.87 MB) | 22.3s |
| 40 | `jci` | JCI | `10.1172/jci203955` | Tier-0 / 自动 | `ok:pmc-s3` | `jci-136-203955-s249.pdf` (19.83 MB) | 18.5s |
| 41 | `asm` | ASM Journals | `10.1128/msystems.01428-26` | Tier-0 / 自动 | `ok:pmc-s3` | `msystems.01428-26-s0001.pdf` (3.68 MB) | 6.8s |
| 42 | `aacr` | AACR Journals | `10.1158/2767-9764.crc-26-0461` | Kimi 真实浏览器 | `ok` | `crc-26-0461_figure_s1_suppsf1.pptx` (49 KB) | 57.5s |
| 43 | `ascopubs` | ASCO Publications | `10.1200/jco-26-00698` | Kimi 真实浏览器 | `ok` | `ds_jco-26-00698.pdf` (610 KB) | 24.9s |
| 44 | `ahajournals` | AHA Journals | `10.1161/jaha.126.051751` | Kimi 真实浏览器 | `ok` | `jah371301-sup-0001-supinfo.pdf` (352 KB) | 21.3s |
| 45 | `acpjournals` | Annals of Internal Med | `10.7326/annals-25-05275` | Kimi 真实浏览器 | `ok` | `annals-25-05275_supplement-1.pdf` (751 KB) | 22.0s |
| 46 | `cshl` | Cold Spring Harbor Press | `10.1101/gr.281473.125` | Tier-0 / 自动 | `ok:pmc-s3` | `Supplemental_Code_1_samCRISPR.zip` (441 KB) | 7.8s |
| 47 | `jneurosci` | JNeurosci | `10.1523/jneurosci.0280-26.2026` | Kimi 真实浏览器 | `ok` | `JN-RM-0280-26-suppl.pdf` (2.04 MB) | 32.6s |
| 48 | `physiology` | Am Physiological Soc | `10.1152/function.90004.2026` | Tier-0 / 自动 | `ok:pmc-s3` | `function.90004.2026_ica_paper_supplement.pdf` (700 KB) | 6.1s |
| 49 | `microbiology` | Microbiology Society | `10.1099/acmi.0.001214.v3` | Tier-0 / 自动 | `ok:pmc-s3` | `acmi-8-01214-s001.pdf` (445 KB) | 5.9s |
| 50 | `royalsociety` | The Royal Society | `10.1098/rsos.261665` | Tier-0 / 自动 | `ok:pmc-s3` | `rsos.261665.zip` (50 KB) | 9.2s |
| 51 | `karger` | Karger | `10.1159/000543005` | Tier-0 / 自动 | `ok:pmc-s3` | `Supplementary_material-Suppl.1-s1.docx` (1.28 MB) | 6.5s |
| 52 | `thieme` | Thieme | `10.1055/s-0046-1830025` | Tier-0 / 自动 | `ok:pmc-s3` | `10-1055-s-0046-1830025-s260789.pdf` (321 KB) | 6.3s |
| 53 | `liebert` | Mary Ann Liebert | `10.1089/jayao.2025.0008` | Kimi 真实浏览器 | `ok` | `sj-docx-1-jay-10.1089_jayao.2025.0008.docx` (73 KB) | 46.7s |
| 54 | `iop` | IOP Publishing | `10.1088/1361-6560/aebd36` | Tier-0 / 自动 | `ok:biostudies` | `NIHMS2221183-supplement-Supplementary_Material.docx` (725 KB) | 11.9s |
| 55 | `aip` | AIP Publishing | `10.1063/5.0354796` | Tier-0 / 自动 | `ok:datacite` | `Nile_Blue_Aggregation_SI.pdf` (5.48 MB) | 24.0s |
| 56 | `aps` | American Physical Soc | `10.1103/physrevx.14.031050` | Tier-0 / 自动 | `ok:pmc-s3` | `EMS203091-supplement-Supplementary_Materials.pdf` (11.95 MB) | 9.8s |
| 57 | `ieee` | IEEE Xplore | `10.1109/ojuffc.2026.3749063` | Kimi 真实浏览器 | `ok` | `ojuffc-3749063-mm.zip` (1.46 MB) | 15.6s |
| 58 | `acm` | ACM Digital Library | `10.1145/3788689` | Tier-0 / 自动 | `ok:pmc-s3` | `NIHMS2219703-supplement-Supplementary_Material.pdf` (445 KB) | 6.1s |
| 59 | `optica` | Optica Publishing | `10.1364/boe.612014` | Tier-0 / 自动 | `ok:pmc-s3` | `boe-17-12-6155-s001.pdf` (2.19 MB) | 6.2s |
| 60 | `iucr` | IUCr Crystallography | `10.1107/s1600576726010265` | Tier-0 / 自动 | `ok:pmc-s3` | `j-59-01960-sup5.pptx` (20.09 MB) | 10.6s |
| 61 | `beilstein` | Beilstein Journals | `10.3762/bjnano.17.117` | Tier-0 / 自动 | `ok:pmc-s3` | `Beilstein_J_Nanotechnol-17-1699-s001.pdf` (4.01 MB) | 8.2s |
| 62 | `edpsciences` | EDP Sciences | `10.1051/ject/2026030` | Tier-0 / 自动 | `ok:pmc-s3` | `ject-58-335-s1.pdf` (28 KB) | 5.2s |
| 63 | `degruyter` | De Gruyter Brill | `10.1515/nipt-2026-0004` | Tier-0 / 自动 | `ok:pmc-s3` | `NIHMS2227928-supplement-NIPT_2026_0004_Supplementary.pdf` (408 KB) | 5.6s |
| 64 | `brill` | Brill | `10.1163/9789004777323` | Tier-0 / 自动 | `ok:datacite` | `Appendix_Volume_JF_base_V_12b.pdf` (3.53 MB) | 24.9s |
| 65 | `emerald` | Emerald Insight | `10.1108/jpbm-12-2022-4263` | Tier-0 / 自动 | `ok:datacite` | `5a Study 1 SPSS DATA - CBR.sav` (3 KB) | 20.7s |
| 66 | `iospress` | IOS Press | `10.3233/shti250263` | Tier-0 / 自动 | `ok:pmc-s3` | `NIHMS2084037-supplement-Analysis1.pdf` (167 KB) | 5.4s |
| 67 | `worldscientific` | World Scientific | `10.1142/9789819824755_0010` | Tier-0 / 自动 | `ok:pmc-s3` | `NIHMS2130981-supplement-suppl.pdf` (775 KB) | 5.9s |
| 68 | `annualreviews` | Annual Reviews | `10.1146/annurev-micro-053025-083338` | Tier-0 / 自动 | `ok:annualreviews` | `MI80_Blackwell_SupplementalMaterial.pdf` (796 KB) | 13.1s |
| 69 | `ametsoc` | Am Meteorological Soc | `10.1175/jas-d-25-0016.1` | Tier-0 / 自动 | `ok:datacite` | `lorenz-steady.zip` (110 KB) | 16.9s |
| 70 | `geoscienceworld` | GeoScienceWorld | `10.1130/g49303.1` | Tier-0 / 自动 | `ok:biostudies` | `NIHMS2035983-supplement-supplemet.pdf` (16.25 MB) | 26.2s |
| 71 | `siam` | SIAM | `10.1137/21M1406349` | Kimi 真实浏览器 | `ok` | `M140634_01.pdf` (534 KB) | 16.9s |
| 72 | `jstage` | J-STAGE (Japan) | `10.1248/bpb.b24-00189` | Tier-0 / 自动 | `ok:datacite` | `NIHMS2100763-supplement-Supplementary_Materials.docx` (401 KB) | 27.7s |
| 73 | `csiro` | CSIRO (Australia) | `10.1071/sh26002` | Kimi 真实浏览器 | `ok` | `sh26002_ac.pdf` (370 KB) | 24.1s |
| 74 | `scielo` | SciELO (LatAm) | `10.1590/2175-8239-jbn-2026-0068en` | Tier-0 / 自动 | `ok:pmc-s3` | `2175-8239-jbn-49-1-e20260068-suppl1.pdf` (124 KB) | 5.7s |
| 75 | `openedition` | OpenEdition (France) | `10.4000/cognitextes.2087` | Tier-0 / 自动 | `ok:datacite` | `00_Readme_looking_into_the_Russian_future.txt` (10 KB) | 13.0s |

## 二、未通过平台（诚实归因与对策）

| # | 平台 | 名称 | 实测 DOI / URL | 实测状态 | 归因与说明 |
|---|---|---|---|---|---|
| 1 | `zenodo` | Zenodo | `10.5281/zenodo.3509134` | `blocked` | 本机直连与代理出口连接 `zenodo.org` 均 0 字节超时（`curl rc=28`）；Zenodo API v1 解析逻辑已就绪，切换可通 CERN/Zenodo 出口即可 `ok:repo-api` 下载 |
| 2 | `dryad` | Dryad | `10.5061/dryad.15dv41pck` | `discovered (HTTP 429)` | Dryad API v2 成功列出全部文件，但匿名 `/api/v2/files/{id}/download` 返回 `HTTP 429` 限流；真实浏览器打开数据集页成功发现全部 3 条 `/downloads/file_stream/{id}` 下载链接（`discovered`），但直下仍受 Dryad 出口限流限制 |

## 三、补充说明（站点临时维护与权限边界）

- **Dataverse 网络**：实测期间 Harvard Dataverse（`dataverse.harvard.edu`）官网处于 `Service Temporarily Unavailable` 维护状态；`sifetch v2.0` 已升级为通用 Dataverse 引擎（自动识别全球 120+ Dataverse 节点的 `?persistentId=doi:`），并在 **DataverseNL（`dataverse.nl`）**、**DataverseNO（`dataverse.no`）** 实测下载通过。
- **AWS WAF 人机验证门禁（Brill / AMS）**：Brill 与 American Meteorological Society 主站存在 AWS WAF `Let's confirm you are human` 人工验证门禁；`sifetch v2.0` 严格遵循合规原则**绝不自动绕过验证码**，而是通过官方公开的 **DataCite `IsSupplementTo` / Brill Figshare** 通道零浏览器获取对应论文的真实附件，同时对主站人机门禁准确识别并返回 `blocked`。
- **订阅付费墙（Paywalled SI）**：部分非开放获取期刊（如部分 *Circulation* / *Physical Review E* / *BMJ SPCare* / *Cancer Discovery* 订阅论文）在未登录机构订阅时，页面 SI 按钮明确标注 `aria-disabled="true"` / `#inline-unauthorized-page`；`sifetch v2.0` 现可准确识别为 `paywalled`，并在对应平台的开放获取论文或已登录机构订阅浏览器中正常下载。
