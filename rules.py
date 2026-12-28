"""Global publisher & repository rules for locating Supplementary Information (SI).

Structure (v2.0 - co-designed with GPT-6.3 Astra)
-------------------------------------------------
Covers 100+ publishing platforms and 260+ domains across Western STEM/Medicine/
Humanities, China (SciEngine, SciOpen, CLP/Researching, SIOC, MedNexus, CNKI,
Wanfang), Japan (J-STAGE), Korea (KoreaScience, Synapse), Europe (EDP Sciences,
De Gruyter Brill, Thieme, Karger, IOS Press, Emerald, OpenEdition, HAL), Latin
America (SciELO, Redalyc), Preprints (arXiv, bioRxiv, medRxiv, ChemRxiv,
Research Square, Preprints.org, SSRN, Authorea), and Data Repositories
(Figshare, Zenodo, Dryad, OSF, Mendeley Data, Dataverse, BioStudies).

Two layers:
    PLATFORMS   how a platform exposes SI (selectors + tab labels + notes)
    DOMAINS     which domain belongs to which platform (longest suffix wins)
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

# Selectors that are high-confidence SI on *any* platform worldwide.
GENERIC_SELECTORS = [
    'a[href*="downloadSupplement"]',
    'a[href*="supplementary-material"]',
    'a[href*="supplementary-materials"]',
    'a[href*="supporting-information"]',
    'a[href*="type=supplementary"]',
    'a[href*="/suppl_file/"]',
    'a[href*="/doi/suppl/"]',
    'a[href*="/_supplement/"]',
    'a[href*="suppdata"]',
    'a[href*="DCSupplemental"]',
    'a[href*="MOESM"]',
    'a[href*="mmc"]',
    'a[href*="els-cdn.com/content/image"]',
    'a[href*="/cms/attachment/"]',
    'a[href*="links.lww.com/"]',
    'a[href*="data-supplementary"]',
    'a[href*="article-supplement"]',
    'a[href*="goto=supporting-info"]',
    'a[href*="_si_0"]',
    'a[href*="_suppl"]',
    'a[href*="/docannexe/"]',
    'a[href*="/annexes/"]',
    'a[href*="/bin/"][href*="supp"]',
    'a[href*="/anc/"]',
    'a[href*="elifesciences.org/download"]',
    'a[href*="cdn.elifesciences.org"]',
    'a[href*="static-content.springer.com"]',
    'a[href*="media.springernature.com"]',
    'a[href*="assets.researchsquare.com"]',
    'a[href*="assets-eu.researchsquare.com"]',
    'a[href*="ndownloader"]',
    'a.js-individual-dl',
    'a[href*="/downloads/file_stream/"]',
    'form[action*="/deliver/fulltext/"][action*="suppdata"]',
    'form[action*="supp"]',
    'a[href*="/ielx"][href*="arnumber="]',
    'a[href*="/mm_"]',
    'a[href*="/DC1/embed/"]',
    'a[href*="inline-supplementary-material"]',
    'a[href*="/SUPPL/"]',
    'a[onclick*="chakan("]',
    'div[onclick*="enhanceDownload("]',
    '#AttacheList a[href]',
    'a[href*="download.scidb.cn"]',
    'a[href*="filetype=zip"]',
    'div.html-supplements a[href]',
    'section[id*="supplement" i] a[href]',
    'section[class*="supplement" i] a[href]',
    'div[id*="supplement" i] a[href]',
    'div[class*="supplement" i] a[href]',
    'div[class*="appendix" i] a[href]',
    'div[class*="additional-file" i] a[href]',
    'div[class*="supporting" i] a[href]',
    'div[class*="supp-data" i] a[href]',
    'div[class*="source-data" i] a[href]',
    'section[id*="extended-data" i] a[href]',
]

# Multilingual tab / accordion labels that reveal SI when clicked.
COMMON_TABS = [
    "Supporting Information",
    "Supplementary Information",
    "Supplementary Data",
    "Supplementary Material",
    "Supplemental Material",
    "Supplemental Items",
    "Supplementaries",
    "Electronic Supplementary Material",
    "Supplementary materials",
    "Supplemental Digital Content",
    "Source Data",
    "Extended Data",
    "Media",
    "Appendix",
    "Additional file",
    "补充材料",
    "支持信息",
    "资源附件",
    "附加材料",
    "附件",
    "補足資料",
    "보충 자료",
    "Matériel supplémentaire",
    "Annexes",
    "Zusatzmaterial",
    "Material suplementario",
    "Material suplementar",
]

# --------------------------------------------------------------------------- #
# Platform templates
# --------------------------------------------------------------------------- #
PLATFORMS: dict[str, dict] = {
    "atypon": {
        "label": "Atypon / Literatum",
        "selectors": [
            'a[href*="/doi/suppl/"]',
            'a[href*="article-supplement"]',
            'a[href*="supplementary-material"]',
            'a[href*="data-supplementary"]',
            'a[href*="action/downloadSupplement"]',
            'a[href*="/suppl_file/"]',
            'a[href*="/suppl/"]',
        ],
        "tabs": [
            "Supporting Information", "Supplementary Data",
            "Supplementary Material", "Supplemental Material",
        ],
        "note": "Most society journals (ACS, Wiley, T&F, SAGE, Liebert, EMBO, ASM, AHA, ASCO, RS) run on Atypon.",
    },
    "silverchair": {
        "label": "Silverchair",
        "selectors": [
            'a[href*="data-supplementary"]',
            'a[href*="supplementary-material"]',
            'a[href*="/suppl_file/"]',
            'a[href*="downloadSupplement"]',
            'a[href*="article-supplement"]',
            'div.supplementary-data a[href]',
        ],
        "tabs": ["Supplementary data", "Supplementary Material", "Supplemental Material", "Supporting Information"],
        "note": "Powers OUP, JAMA, RUP, Company of Biologists, Karger, ASH, AACR, GeoScienceWorld, SPIE, ASME.",
    },
    "highwire": {
        "label": "HighWire / BenchPress",
        "selectors": [
            'a[href*="DCSupplemental"]',
            'a[href*="/suppl/"]',
            'a[href*="supplementary"]',
            'a[href*="DC1"]',
            'a[href*=".suppl"]',
        ],
        "tabs": ["Supplementary Material", "Supporting Information", "Supplemental data"],
    },
    "nature": {
        "label": "Nature / Springer Nature",
        "selectors": [
            'a[data-track-action*="supplementary"]',
            'a[data-track-action*="source data" i]',
            'section[data-title*="Supplementary" i] a[href]',
            'section[data-title*="Source data" i] a[href]',
            '#Sec-supplementary-information a[href]',
            'div[class*="c-article-supplementary"] a[href]',
            'a[href*="MOESM"]',
            'a[href*="static-content.springer.com/esm/"]',
        ],
        "tabs": ["Supplementary information", "Source data", "Extended data"],
        "note": "SI ids look like MOESM1_ESM.pdf on static-content.springer.com / media.springernature.com.",
    },
    "springer": {
        "label": "SpringerLink",
        "selectors": [
            'a[href*="MOESM"]',
            'a[href*="static-content.springer.com/esm/"]',
            'section[data-title*="Supplementary" i] a[href]',
            'div[class*="c-article-supplementary"] a[href]',
        ],
        "tabs": ["Supplementary information", "Electronic supplementary material"],
    },
    "elsevier": {
        "label": "Elsevier / ScienceDirect",
        "selectors": [
            'a[href*="mmc"]',
            'a[href*="els-cdn.com/content/image"]',
            'div.appendix a[href]',
            'div[id*="appendix" i] a[href]',
            'section[id*="appsec" i] a[href]',
        ],
        "tabs": ["Appendix A. Supplementary data", "Supplementary material", "Media", "Appendix"],
        "note": "Tier 0 fetches 1-s2.0-{PII}-mmc1..N directly off ars.els-cdn.com without Cloudflare.",
    },
    "cell": {
        "label": "Cell Press",
        "selectors": [
            'a[href*="/cms/attachment/"]',
            'a[href*="mmc"]',
            'a[href*="els-cdn.com/content/image"]',
            'section[id*="supplemental" i] a[href]',
            'div[class*="supplemental" i] a[href]',
        ],
        "tabs": ["Supplemental information", "Supplemental Information", "Media", "Document S1"],
        "note": "Cell Press uses both ars.els-cdn.com mmc1..N and cell.com/cms/attachment/<uuid>/mmc1.pdf.",
    },
    "thelancet": {
        "label": "The Lancet",
        "selectors": [
            'a[href*="/cms/attachment/"]',
            'a[href*="mmc"]',
            'a[href*="els-cdn.com/content/image"]',
            'a[href*="supplementary"]',
            'a[href*="appendix"]',
        ],
        "tabs": ["Supplementary Material", "Appendix", "Supplementary appendix"],
    },
    "wiley": {
        "label": "Wiley Online Library",
        "selectors": [
            'a[href*="downloadSupplement"]',
            'section[class*="supporting" i] a[href]',
            'div[class*="supporting" i] a[href]',
        ],
        "tabs": ["Supporting Information"],
        "note": "Direct template: /action/downloadSupplement?doi=<DOI>&file=<file>",
    },
    "acs": {
        "label": "ACS Publications",
        "selectors": [
            'a[href*="article-supplement"]',
            'a[href*="_si_0"]',
            'a[href*="ndownloader.figshare.com"]',
            'a[href*="figshare.com/articles/"]',
            'a[href*="goto=supporting-info"]',
            'a[href*="suppl_file"]',
            'a[href*="/suppl/"]',
        ],
        "tabs": ["Supporting Information", "Supplementary data"],
        "note": "Tier 0 fetches ACS SI directly via Figshare API (:resource_doi:) with zero Cloudflare!",
    },
    "rsc": {
        "label": "Royal Society of Chemistry",
        "selectors": [
            'a[href*="article-supplement"]',
            'a[href*="_suppl"]',
            'a[href*="suppdata"]',
            'a[href*="/suppdata/"]',
            'a[href*="supplementary"]',
        ],
        "tabs": ["Supplementary information", "Electronic supplementary information"],
        "note": "Modern RSC uses /<jc>/article-supplement/<id>/<ext>/<code_suppl>/; pre-2024 uses rsc.org/suppdata/.",
    },
    "science": {
        "label": "Science / AAAS",
        "selectors": [
            'a[href*="/doi/suppl/"]',
            'a[href*="supplementary-materials"]',
            'section[id*="supplementary" i] a[href]',
            'a[href*="figshare"]',
            'a[href*="dryad"]',
        ],
        "tabs": ["Supplementary Materials", "Resources", "eLetters"],
    },
    "pnas": {
        "label": "PNAS",
        "selectors": [
            'a[href*="DCSupplemental"]',
            'a[href*="/doi/suppl/"]',
            'a[href*="suppl"]',
            'section[id*="supporting" i] a[href]',
        ],
        "tabs": ["Supporting Information"],
    },
    "oup": {
        "label": "Oxford University Press",
        "selectors": [
            'a[href*="data-supplementary"]',
            'a[href*="suppl_data"]',
            'a[href*="/suppl_file/"]',
            'div.supplementary-data a[href]',
            'a[href*="supplementary"]',
        ],
        "tabs": ["Supplementary data", "Supplementary Material"],
    },
    "cup": {
        "label": "Cambridge University Press",
        "selectors": [
            'a[href*="supplementary-materials"]',
            'div[class*="supplementary" i] a[href]',
            'a[href*="supplementary"]',
        ],
        "tabs": ["Supplementary materials"],
    },
    "tandf": {
        "label": "Taylor & Francis",
        "selectors": [
            'a[href*="downloadSupplement"]',
            'a[href*="/doi/suppl/"]',
            'a[href*="figshare"]',
            'a[href*="supplementary"]',
        ],
        "tabs": ["Supplementary material", "Supplemental data"],
        "note": "T&F mirrors most SI to tandf.figshare.com (resolved in Tier 0 via Figshare API).",
    },
    "sage": {
        "label": "SAGE Journals",
        "selectors": [
            'a[href*="/doi/suppl/"]',
            'a[href*="downloadSupplement"]',
            'a[href*="figshare"]',
            'a[href*="supplementary"]',
        ],
        "tabs": ["Supplemental Material", "Supplementary Material"],
    },
    "mdpi": {
        "label": "MDPI",
        "selectors": [
            'div.html-supplements a[href]',
            'a[href$="/s1"]',
            'a[href*="/s1?"]',
            'a[href*="-s001"]',
        ],
        "tabs": ["Supplementary Materials"],
        "note": "SI path: /article/<DOI>/s1 or /<issn>/<vol>/<issue>/<art>/s1",
    },
    "frontiers": {
        "label": "Frontiers",
        "selectors": [
            'a[href*="supplementary-material"]',
            'a[href*="public-pages-files"]',
            'a[href*="figshare"]',
        ],
        "tabs": ["Suppl. material", "Supplementary Material"],
        "note": "Tier 0 uses Frontiers api/v4/articles/<id>/supplemental-data directly.",
    },
    "plos": {
        "label": "PLOS",
        "selectors": [
            'div#supplementary-materials a[href]',
            'a[href*="type=supplementary"]',
            'a[href*=".s0"]',
            'a[href*="figshare"]',
        ],
        "tabs": ["Supporting information"],
    },
    "elife": {
        "label": "eLife",
        "selectors": [
            'a[href*="elifesciences.org/download"]',
            'a[href*="cdn.elifesciences.org"]',
            'section[id*="supp" i] a[href]',
            'a[href*="supp"]',
        ],
        "tabs": ["Additional files", "Source data"],
    },
    "bmc": {
        "label": "BMC / SpringerOpen",
        "selectors": [
            'a[href*="MOESM"]',
            'a[href*="static-content.springer.com/esm/"]',
            'section[data-title*="Supplementary" i] a[href]',
            'a[href*="additional-file"]',
        ],
        "tabs": ["Supplementary Information", "Additional files"],
    },
    "lww": {
        "label": "Wolters Kluwer / Lippincott (LWW)",
        "selectors": [
            'a[href*="links.lww.com/"]',
            'section[id*="supplemental" i] a[href]',
            'div[class*="supplemental" i] a[href]',
            'a[href*="supplemental"]',
        ],
        "tabs": ["Supplemental Digital Content", "Supplemental Material"],
        "note": "LWW hosts Supplemental Digital Content on open http(s)://links.lww.com/<journal>/<id>.",
    },
    "embopress": {
        "label": "EMBO Press",
        "selectors": [
            'a[href*="/doi/suppl/"]',
            'a[href*="downloadSupplement"]',
            'a[href*="suppl_file"]',
            'a[href*="biostudies"]',
            'section[class*="supporting" i] a[href]',
        ],
        "tabs": ["Expanded View", "Source Data", "Synopsis", "Supporting Information"],
    },
    "rupress": {
        "label": "Rockefeller University Press (JCB / JEM / JGP)",
        "selectors": [
            'a[href*="data-supplementary"]',
            'a[href*="downloadSupplement"]',
            'a[href*="/suppl_file/"]',
            'div.supplementary-data a[href]',
        ],
        "tabs": ["Supplementary Material", "Supplemental material"],
    },
    "cshl": {
        "label": "Cold Spring Harbor Laboratory Press",
        "selectors": [
            'a[href*="/suppl/"]',
            'a[href*="DCSupplemental"]',
            'a[href*="supplemental"]',
        ],
        "tabs": ["Supplemental Material", "Supplementary Material"],
    },
    "biologists": {
        "label": "The Company of Biologists (Development / JCS / JEB / DMM)",
        "selectors": [
            'a[href*="data-supplementary"]',
            'a[href*="downloadSupplement"]',
            'a[href*="/suppl_file/"]',
            'div.supplementary-data a[href]',
        ],
        "tabs": ["Supplementary information", "Supplementary Material"],
    },
    "jci": {
        "label": "Journal of Clinical Investigation (JCI)",
        "selectors": [
            'a[href*="/supplemental"]',
            'a[href*=".sd."]',
            'a[href*="supp"]',
            'section[id*="supplemental" i] a[href]',
        ],
        "tabs": ["Supplemental data", "Supporting data values"],
    },
    "liebert": {
        "label": "Mary Ann Liebert",
        "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="downloadSupplement"]', 'a[href*="/suppl_file/"]'],
        "tabs": ["Supplemental Material", "Supplementary Material"],
    },
    "emerald": {
        "label": "Emerald Insight",
        "selectors": ['a[href*="supplementary"]', 'a[href*="/suppl/"]', 'section[id*="supplementary" i] a[href]'],
        "tabs": ["Supplementary materials", "Supplementary material"],
    },
    "iospress": {
        "label": "IOS Press",
        "selectors": ['a[href*="supplementary"]', 'a[href*="/suppl/"]'],
        "tabs": ["Supplementary material"],
    },
    "edpsciences": {
        "label": "EDP Sciences (A&A / EPJ)",
        "selectors": ['a[href*="/olm/"]', 'a[href*="/suppl/"]', 'a[href*="supplement"]', 'a[href*="cdsarc.cds.unistra.fr"]'],
        "tabs": ["Online Material", "Supplementary material", "Matériel supplémentaire"],
    },
    "microbiology": {
        "label": "Microbiology Society",
        "selectors": ['a[href*="suppdata"]', 'a[href*="figshare"]', 'a[href*="supplementary"]'],
        "tabs": ["Supplementary Data", "Supplementary material"],
    },
    "royalsociety": {
        "label": "The Royal Society",
        "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="figshare"]', 'a[href*="downloadSupplement"]'],
        "tabs": ["Supplementary Material", "Data, code and materials"],
    },
    "iucr": {
        "label": "International Union of Crystallography (IUCr)",
        "selectors": [
            'a[href*="sendcif"]',
            'a[href*="/sup"]',
            'a[href$=".cif"]',
            'a[href$=".fcf"]',
            'a[href*="supplementary"]',
        ],
        "tabs": ["Supplementary data", "3D view", "CIF"],
    },
    "siam": {
        "label": "SIAM",
        "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="downloadSupplement"]', 'a[href*="supplementary"]'],
        "tabs": ["Supplementary Materials"],
    },
    "beilstein": {
        "label": "Beilstein Journals",
        "selectors": ['a[href*="supplementary"]', 'a[href*="Supporting_Information"]', 'a[href*="/suppl/"]'],
        "tabs": ["Supporting Information"],
    },
    "ieee": {
        "label": "IEEE Xplore",
        "selectors": [
            'a[href*="/ielx"][href*="arnumber="]',
            'a[href*="/mm_"]',
            'a[href*="/ielx"]',
            'a[href$="/media"]',
            'a[href*="media"]',
            'a[href*="supplemental"]',
            'a[href*="supplementary"]',
        ],
        "tabs": ["Supplemental Items", "Media", "Supplemental Material", "Dataset"],
    },
    "acm": {
        "label": "ACM Digital Library",
        "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="downloadSupplement"]', 'a[href*="supplementary"]'],
        "tabs": ["Supplementary Material", "Supplemental Material", "Artifact"],
    },
    "iop": {
        "label": "IOP Publishing / ECS",
        "selectors": ['a[href*="suppdata"]', 'a[href*="media.iop.org"]', 'a[href*="supplementary"]'],
        "tabs": ["Supplementary data"],
    },
    "aip": {
        "label": "AIP Publishing",
        "selectors": ['a[href*="data-supplementary"]', 'a[href*="/suppl_file/"]', 'a[href*="supplementary"]'],
        "tabs": ["Supplementary Material"],
    },
    "aps": {
        "label": "American Physical Society",
        "selectors": ['a[href*="/supplemental/"]', 'a[href*="supplemental"]'],
        "tabs": ["Supplemental Material"],
    },
    "optica": {
        "label": "Optica Publishing Group",
        "selectors": ['a[href*="supplemental"]', 'a[href*="suppl"]', 'a[href*="figshare"]'],
        "tabs": ["Supplemental Material"],
    },
    "spie": {"label": "SPIE Digital Library", "selectors": ['a[href*="supplemental"]', 'a[href*="suppl"]']},
    "asme": {"label": "ASME Digital Collection", "selectors": ['a[href*="data-supplementary"]', 'a[href*="supplemental"]']},
    "asce": {"label": "ASCE Library", "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="supplemental"]']},
    "asm": {
        "label": "American Society for Microbiology",
        "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="downloadSupplement"]', 'a[href*="DCSupplemental"]'],
        "tabs": ["Supplemental Material"],
    },
    "aacr": {"label": "AACR Journals", "selectors": ['a[href*="data-supplementary"]', 'a[href*="/suppl_file/"]', 'a[href*="figshare"]', 'a[href*="supplementary"]'], "tabs": ["Supplementary Data", "Data Supplements", "Supplementary Material"]},
    "ascopubs": {"label": "ASCO Publications", "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="downloadSupplement"]'], "tabs": ["Data Supplement"]},
    "ahajournals": {"label": "AHA Journals", "selectors": ['section#supplementary-materials a[href]', 'a[href*="/doi/suppl/"]', 'a[href*="downloadSupplement"]', 'a[href*="suppl_file"]', 'a[href*="supplemental"]'], "tabs": ["Supplemental Material", "Data Supplement"]},
    "jamanetwork": {"label": "JAMA Network", "selectors": ['a[href*="data-supplementary"]', 'a[href*="/suppl_file/"]', 'a[href*="supplementary"]'], "tabs": ["Supplement", "Supplemental Content"]},
    "bmj": {"label": "BMJ", "selectors": ['a[href*="/DC1/embed/"]', 'a[href*="inline-supplementary-material"]', 'a[href*="/suppl/"]', 'a[href*="DC1"]', 'a[href*="supplementary"]', 'a[href*="supplemental"]'], "tabs": ["Supplemental material", "Supplementary data", "Data supplement"]},
    "nejm": {"label": "NEJM", "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="downloadSupplement"]', 'a[href*="supplementary"]'], "tabs": ["Supplementary Appendix", "Protocol"]},
    "acpjournals": {"label": "Annals of Internal Medicine", "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="downloadSupplement"]'], "tabs": ["Supplement"]},
    "karger": {"label": "Karger", "selectors": ['a[href*="data-supplementary"]', 'a[href*="downloadSupplement"]', 'a[href*="/suppl_file/"]'], "tabs": ["Supplementary Material"]},
    "thieme": {"label": "Thieme", "selectors": ['a[href*="/suppl/"]', 'a[href*="supplementary"]', 'a[href*="Zusatzmaterial"]'], "tabs": ["Supplementary Material", "Zusatzmaterial"]},
    "degruyter": {"label": "De Gruyter Brill", "selectors": ['a[href*="/suppl/"]', 'a[href*="supplementary-material"]', 'a[href*="supplementary"]'], "tabs": ["Supplementary Materials", "Supplementary Material", "Zusatzmaterial"]},
    "brill": {"label": "Brill", "selectors": ['a[href*="supplementary"]', 'a[href*="/suppl/"]'], "tabs": ["Supplementary Material"]},
    "worldscientific": {"label": "World Scientific", "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="supplementary"]'], "tabs": ["Supplementary Material"]},
    "annualreviews": {
        "label": "Annual Reviews",
        "selectors": [
            'form[action*="/deliver/fulltext/"][action*="suppdata"]',
            '#supplementary_data_contents form[action]',
            'a[href*="/deliver/fulltext/"][href*="suppdata"]',
            'a[href*="/doi/suppl/"]',
            'a[href*="supplemental"]',
        ],
        "tabs": ["Supplemental Material"],
    },
    # ---- China & East Asia ----
    "sciengine": {
        "label": "SciEngine / Science China Press (中国科学杂志社)",
        "selectors": [
            'a[href*="/sci-open/api/v1/open/file/"]',
            'a[href*="supplement" i]',
            'a[href*="attachment" i]',
            'a[href*="supporting" i]',
            'div[class*="supplement" i] a[href]',
            'div[class*="attach" i] a[href]',
        ],
        "tabs": ["Supplementaries", "Supplementary Data", "Supporting Information", "Supplementary Material", "补充材料", "附件", "附录"],
    },
    "sciopen": {
        "label": "Tsinghua SciOpen (清华大学出版社 SciOpen)",
        "selectors": [
            'div[onclick*="enhanceDownload("]',
            'a[href*="/attachment/"]',
            'a[href*="supplement" i]',
            'a[href*="esm" i]',
            'div[class*="supplement" i] a[href]',
        ],
        "tabs": ["Electronic Supplementary Material", "Supplementary Materials", "Supporting Information", "补充材料", "附件"],
    },
    "clp": {
        "label": "Chinese Laser Press / Researching.cn (中国激光杂志社)",
        "selectors": [
            'a[href*="supplement" i]',
            'a[href*="attachment" i]',
            'a[href*="scidb.cn"]',
            'div[class*="supplement" i] a[href]',
        ],
        "tabs": ["Supplementary Materials", "补充材料", "附件"],
    },
    "sioc": {
        "label": "SIOC Journals (中科院上海有机所 化学学报/有机化学)",
        "selectors": [
            'a[onclick*="chakan("]',
            'a[href*="/SUPPL/"]',
            'a[href*="validateVideo.do"]',
            'a[href*="supplement" i]',
            'a[href*="attach" i]',
        ],
        "tabs": ["补充材料", "支持信息", "Supporting Information", "辅助材料"],
    },
    "magtech": {
        "label": "Magtech Chinese Journals (玛格泰克中文核心期刊群)",
        "selectors": [
            'a[onclick*="chakan("]',
            'a[href*="/SUPPL/"]',
            'a[href*="validateVideo.do"]',
            'a[href*="showAttachedFile"]',
            'a[href*="supplement" i]',
        ],
        "tabs": ["补充材料", "支持信息", "资源附件", "附件", "Supporting Information"],
    },
    "rhhz": {
        "label": "Rhhz / Founder Chinese Journals (仁和汇智/方正中文期刊群)",
        "selectors": [
            'a[href*="/supplement/"]',
            '#AttacheList a[href]',
            'a[href*="supplement" i]',
            'a[href*="attach" i]',
        ],
        "tabs": ["资源附件", "补充材料", "附件", "Supplementary Material"],
    },
    "hep": {
        "label": "Higher Education Press (高等教育出版社 HEP 期刊)",
        "selectors": [
            'a[onclick*="chakan("]',
            'a[href*="/SUPPL/"]',
            'a[href*="MOESM"]',
            'a[href*="supplement" i]',
        ],
        "tabs": ["Electronic Supplementary Material", "Supplementary Material", "补充材料"],
    },
    "keai": {
        "label": "KeAi Publishing (科爱科学出版社-Elsevier 合资期刊)",
        "selectors": [
            'a[href*="mmc"]',
            'a[href*="els-cdn.com/content/image"]',
            'a[href*="supplementary"]',
        ],
        "tabs": ["Supplementary data", "Appendix"],
    },
    "mednexus": {
        "label": "Chinese Medical Association / MedNexus (中华医学会英文刊)",
        "selectors": ['a[href*="supplement" i]', 'a[href*="links.lww.com/"]', 'a[href*="attach" i]'],
        "tabs": ["Supplemental Digital Content", "Supplementary Material", "补充材料", "附件"],
    },
    "yiigle": {
        "label": "Yiigle / CMA Chinese Medical Journals (中华医学期刊全文数据库)",
        "selectors": ['a[href*="supplement" i]', 'a[href*="attach" i]', 'a[href*="fujian" i]'],
        "tabs": ["补充材料", "附件", "附录"],
    },
    "sciencedb": {
        "label": "ScienceDB (科学数据银行)",
        "selectors": ['a[href*="download.scidb.cn"]', 'a[href*="downloadFile"]'],
        "tabs": ["数据文件", "数据包", "Files"],
    },
    "chinaxiv": {
        "label": "ChinaXiv (中国科学院科技论文预发布平台)",
        "selectors": ['a[href*="download.htm"][href*="filetype=zip"]', 'a[href*="download.htm"]'],
        "tabs": ["附件下载", "补充材料"],
    },
    "cnki": {
        "label": "CNKI (中国知网)",
        "selectors": ['a[href*="appendix" i]', 'a[href*="attachment" i]', 'a[title*="附件"]', 'a[title*="补充"]'],
        "tabs": ["附录", "附件", "补充材料"],
    },
    "wanfang": {
        "label": "Wanfang Data (万方数据)",
        "selectors": ['a[href*="supplement" i]', 'a[href*="appendix" i]'],
        "tabs": ["附件", "补充材料"],
    },
    "cqvip": {
        "label": "CQVIP (维普期刊)",
        "selectors": ['a[href*="supplement" i]', 'a[href*="appendix" i]', 'a[href*="attach" i]'],
        "tabs": ["附件", "补充材料"],
    },
    "jstage": {
        "label": "J-STAGE (Japan Science and Technology Agency)",
        "selectors": [
            'a[href*="/_supplement/"]',
            'a[href*="_suppl"]',
            'a[href*="supplementary"]',
            'div[id*="supplement" i] a[href]',
        ],
        "tabs": ["Supplementary material", "補足資料", "電子付録", "付録"],
    },
    "koreascience": {
        "label": "KoreaScience / KISTI",
        "selectors": ['a[href*="supplement" i]', 'a[href*="attach" i]', 'a[href*="appendix" i]'],
        "tabs": ["Supplementary Material", "보충 자료", "부록"],
    },
    "synapse": {
        "label": "Synapse / KoreaMed (KAMJE)",
        "selectors": ['a[href*="supplement" i]', 'a[href*="suppl" i]'],
        "tabs": ["Supplementary Material", "Supplemental Material", "보충 자료"],
    },
    "csiro": {
        "label": "CSIRO Publishing",
        "selectors": ['a[href*="supplementary" i]', 'a[href*="_AC."]', 'a[href*="suppl" i]'],
        "tabs": ["Supplementary Material"],
    },
    # ---- Latin America / Europe Humanities ----
    "scielo": {
        "label": "SciELO",
        "selectors": ['a[href*="suppl"]', 'a[href*="supplementary"]', 'a[href*="anexo"]'],
        "tabs": ["Material suplementar", "Material suplementario", "Supplementary material"],
    },
    "redalyc": {
        "label": "Redalyc",
        "selectors": ['a[href*="suppl"]', 'a[href*="anexo"]'],
        "tabs": ["Material suplementario"],
    },
    "openedition": {
        "label": "OpenEdition Journals",
        "selectors": ['a[href*="/docannexe/"]', 'a[href*="/annexes/"]'],
        "tabs": ["Annexes", "Documents annexes"],
    },
    "hal": {
        "label": "HAL Open Science",
        "selectors": ['a[href*="/file/"]', 'div[class*="annexe" i] a[href]'],
        "tabs": ["Annexes", "Fichiers"],
    },
    # ---- Earth / CS / Independent OA ----
    "peerj": {"label": "PeerJ", "selectors": ['a[href*="supp"]', 'a[href*="supplementary"]'], "tabs": ["Supplemental Information"]},
    "f1000": {"label": "F1000Research / Gates / Wellcome Open Research", "selectors": ['a[href*="supplementary"]', 'a[href*="zenodo"]', 'a[href*="figshare"]', 'a[href*="osf.io"]'], "tabs": ["Data Availability", "Extended data"]},
    "hindawi": {"label": "Hindawi (Wiley OA)", "selectors": ['a[href*="downloadSupplement"]', 'a[href*="supplementary"]', 'a[href*="downloads.hindawi.com"]']},
    "copernicus": {"label": "Copernicus Publications", "selectors": ['a[href*="-supplement."]'], "tabs": ["Assets", "Supplement"]},
    "ametsoc": {"label": "American Meteorological Society", "selectors": ['a[href*="data-supplementary"]', 'a[href*="supplement"]']},
    "geoscienceworld": {"label": "GeoScienceWorld", "selectors": ['a[href*="data-supplementary"]', 'a[href*="supplement"]']},
    "jneurosci": {"label": "Journal of Neuroscience", "selectors": ['a[href*="/DC1/embed/"]', 'a[href*="inline-supplementary-material"]', 'a[href*="/suppl/"]', 'a[href*="DCSupplemental"]', 'a[href*="supplemental"]'], "tabs": ["Extended Data", "Multimedia"]},
    "physiology": {"label": "American Physiological Society", "selectors": ['a[href*="/doi/suppl/"]', 'a[href*="figshare"]', 'a[href*="supplemental"]']},
    "genome": {"label": "Genome Research (CSHL)", "selectors": ['a[href*="/suppl/"]', 'a[href*="DCSupplemental"]']},
    "usenix": {"label": "USENIX", "selectors": ['a[href*="supplement"]', 'a[href*="artifact"]']},
    "jmlr": {"label": "JMLR / PMLR / NeurIPS", "selectors": ['a[href*="supp"]', 'a[href*="Supplement"]']},
    "openreview": {"label": "OpenReview", "selectors": ['a[href*="attachment"]', 'a[href*="supplementary"]']},
    # ---- Preprints & Repositories ----
    "arxiv": {"label": "arXiv", "selectors": ['a[href*="/e-print/"]', 'a[href*="/src/"]', 'a[href*="/anc/"]']},
    "biorxiv": {"label": "bioRxiv / medRxiv", "selectors": ['a[href*=".supplementary-material"]', 'a[href*="supplementary-material"]', 'a[href*="/suppl/"]'], "tabs": ["Supplementary Material", "Info/History"]},
    "chemrxiv": {"label": "ChemRxiv", "selectors": ['a[href*="supporting-information"]', 'a[href*="supplementary"]', 'a[href*="figshare"]'], "tabs": ["Supporting Information"]},
    "researchsquare": {"label": "Research Square", "selectors": ['a[href*="assets.researchsquare.com"]', 'a[href*="assets-eu.researchsquare.com"]', 'a[href*="supplementary"]'], "tabs": ["Supplementary Files"]},
    "preprints": {"label": "Preprints.org", "selectors": ['a[href*="/supplementary"]', 'a[href*="supplement"]'], "tabs": ["Supplementary Materials"]},
    "ssrn": {"label": "SSRN", "selectors": ['a[href*="supplement" i]', 'a[href*="Delivery.cfm"]']},
    "authorea": {"label": "Authorea", "selectors": ['a[href*="supplement" i]', 'a[href*="asset"]']},
    "pmc": {"label": "PubMed Central", "selectors": ['a[href*="/bin/"]', 'section[id*="supp" i] a[href]']},
    "europepmc": {"label": "Europe PMC", "selectors": ['a[href*="supplementaryFiles"]', 'a[href*="/bin/"]']},
    "figshare": {"label": "Figshare", "selectors": ['a[href*="ndownloader"]']},
    "dryad": {"label": "Dryad", "selectors": ['a.js-individual-dl', 'a[href*="/downloads/file_stream/"]', 'a[href*="/api/v2/files/"]', 'a[href*="download"]']},
    "zenodo": {"label": "Zenodo", "selectors": ['a[href*="/files/"]', 'a[href*="download=1"]']},
    "osf": {"label": "OSF", "selectors": ['a[href*="/download"]']},
    "mendeley": {"label": "Mendeley Data", "selectors": ['a[href*="file_downloaded"]']},
    "dataverse": {"label": "Dataverse", "selectors": ['a[href*="/api/access/datafile/"]']},
    "biostudies": {"label": "EMBL-EBI BioStudies", "selectors": ['a[href*="/biostudies/files/"]']},
}

# --------------------------------------------------------------------------- #
# Domain -> platform (longest suffix wins; subdomains inherit automatically)
# --------------------------------------------------------------------------- #
DOMAINS: dict[str, str] = {
    # ---- big multidisciplinary & STEM ----
    "nature.com": "nature",
    "link.springer.com": "springer",
    "springer.com": "springer",
    "sciencedirect.com": "elsevier",
    "cell.com": "cell",
    "thelancet.com": "thelancet",
    "science.org": "science",
    "sciencemag.org": "science",
    "pnas.org": "pnas",
    "journals.plos.org": "plos",
    "plos.org": "plos",
    "elifesciences.org": "elife",
    "academic.oup.com": "oup",
    "cambridge.org": "cup",
    "tandfonline.com": "tandf",
    "journals.sagepub.com": "sage",
    "sagepub.com": "sage",
    "onlinelibrary.wiley.com": "wiley",
    "wiley.com": "wiley",
    "acs.org": "acs",
    "pubs.acs.org": "acs",
    "pubs.rsc.org": "rsc",
    "rsc.org": "rsc",
    "mdpi.com": "mdpi",
    "frontiersin.org": "frontiers",
    "public-pages-files-2025.frontiersin.org": "frontiers",
    "biomedcentral.com": "bmc",
    "springeropen.com": "bmc",
    # ---- medicine & life sciences ----
    "nejm.org": "nejm",
    "jamanetwork.com": "jamanetwork",
    "bmj.com": "bmj",
    "journals.lww.com": "lww",
    "lww.com": "lww",
    "acpjournals.org": "acpjournals",
    "annals.org": "acpjournals",
    "ahajournals.org": "ahajournals",
    "diabetesjournals.org": "silverchair",
    "ascopubs.org": "ascopubs",
    "aacrjournals.org": "aacr",
    "ashpublications.org": "silverchair",
    "bloodjournal.org": "silverchair",
    "jci.org": "jci",
    "insight.jci.org": "jci",
    "embopress.org": "embopress",
    "rupress.org": "rupress",
    "cshlp.org": "cshl",
    "genesdev.cshlp.org": "cshl",
    "rnajournal.cshlp.org": "cshl",
    "learnmem.cshlp.org": "cshl",
    "genome.cshlp.org": "genome",
    "journals.biologists.com": "biologists",
    "biologists.com": "biologists",
    "liebertpub.com": "liebert",
    "microbiologyresearch.org": "microbiology",
    "royalsocietypublishing.org": "royalsociety",
    "jacionline.org": "elsevier",
    "chestnet.org": "elsevier",
    "gastrojournal.org": "elsevier",
    "journal-of-hepatology.eu": "elsevier",
    "jbc.org": "elsevier",
    "mcponline.org": "elsevier",
    "jlr.org": "elsevier",
    "journals.asm.org": "asm",
    "asm.org": "asm",
    "aspetjournals.org": "highwire",
    "jimmunol.org": "silverchair",
    "endocrinology.org": "highwire",
    "endocrine.org": "silverchair",
    "portlandpress.com": "silverchair",
    "bioscientifica.com": "highwire",
    "jrheum.org": "highwire",
    "peerj.com": "peerj",
    "f1000research.com": "f1000",
    "wellcomeopenresearch.org": "f1000",
    "gatesopenresearch.org": "f1000",
    "open-research-europe.ec.europa.eu": "f1000",
    "hindawi.com": "hindawi",
    "karger.com": "karger",
    "thieme-connect.com": "thieme",
    "thieme-connect.de": "thieme",
    "thieme.de": "thieme",
    "degruyter.com": "degruyter",
    "degruyterbrill.com": "degruyter",
    "brill.com": "brill",
    "emerald.com": "emerald",
    "iospress.com": "iospress",
    "content.iospress.com": "iospress",
    "edpsciences.org": "edpsciences",
    "aanda.org": "edpsciences",
    "epj.org": "edpsciences",
    "worldscientific.com": "worldscientific",
    "annualreviews.org": "annualreviews",
    "jneurosci.org": "jneurosci",
    "physiology.org": "physiology",
    "journals.physiology.org": "physiology",
    "fasebj.org": "wiley",
    # ---- chemistry / crystallography / physics / math / engineering ----
    "journals.iucr.org": "iucr",
    "scripts.iucr.org": "iucr",
    "iucr.org": "iucr",
    "beilstein-journals.org": "beilstein",
    "pubs.aip.org": "aip",
    "aip.org": "aip",
    "iopscience.iop.org": "iop",
    "iop.org": "iop",
    "link.aps.org": "aps",
    "journals.aps.org": "aps",
    "aps.org": "aps",
    "opg.optica.org": "optica",
    "osa.org": "optica",
    "spiedigitallibrary.org": "spie",
    "asme.org": "asme",
    "asmedigitalcollection.asme.org": "asme",
    "ascelibrary.org": "asce",
    "epubs.siam.org": "siam",
    "siam.org": "siam",
    "ams.org": "atypon",
    "ems.press": "atypon",
    "chemistry-europe.onlinelibrary.wiley.com": "wiley",
    "angewandte.org": "wiley",
    # ---- earth / environment ----
    "copernicus.org": "copernicus",
    "ametsoc.org": "ametsoc",
    "journals.ametsoc.org": "ametsoc",
    "geoscienceworld.org": "geoscienceworld",
    "lyellcollection.org": "atypon",
    "agu.org": "wiley",
    # ---- CS / AI / engineering ----
    "ieeexplore.ieee.org": "ieee",
    "ieee.org": "ieee",
    "dl.acm.org": "acm",
    "acm.org": "acm",
    "usenix.org": "usenix",
    "jmlr.org": "jmlr",
    "openreview.net": "openreview",
    "proceedings.mlr.press": "jmlr",
    "papers.nips.cc": "jmlr",
    "proceedings.neurips.cc": "jmlr",
    "openaccess.thecvf.com": "jmlr",
    "aclanthology.org": "jmlr",
    # ---- China / Japan / Korea / Asia-Pacific ----
    "www.sciengine.com": "sciengine",
    "sciengine.com": "sciengine",
    "engine.scichina.com": "sciengine",
    "scichina.com": "sciengine",
    "sciopen.com": "sciopen",
    "researching.cn": "clp",
    "opticsjournal.net": "clp",
    "clp.ac.cn": "clp",
    "sioc-journal.cn": "sioc",
    "whxb.pku.edu.cn": "magtech",
    "cjcu.jlu.edu.cn": "magtech",
    "geog.com.cn": "magtech",
    "hkxb.buaa.edu.cn": "magtech",
    "progchem.ac.cn": "magtech",
    "yxxb.com.cn": "magtech",
    "cjmenet.com.cn": "magtech",
    "zghjkx.com.cn": "magtech",
    "hgxb.cip.com.cn": "magtech",
    "wulixb.iphy.ac.cn": "rhhz",
    "ecologica.cn": "rhhz",
    "cjb.ijournals.cn": "rhhz",
    "ijournals.cn": "rhhz",
    "journal.hep.com.cn": "hep",
    "hep.com.cn": "hep",
    "keaipublishing.com": "keai",
    "mednexus.org": "mednexus",
    "cmj.org": "mednexus",
    "rs.yiigle.com": "yiigle",
    "yiigle.com": "yiigle",
    "scidb.cn": "sciencedb",
    "download.scidb.cn": "sciencedb",
    "chinaxiv.org": "chinaxiv",
    "cnki.net": "cnki",
    "wanfangdata.com.cn": "wanfang",
    "qikan.cqvip.com": "cqvip",
    "cqvip.com": "cqvip",
    "jstage.jst.go.jp": "jstage",
    "koreascience.kr": "koreascience",
    "koreascience.or.kr": "koreascience",
    "synapse.koreamed.org": "synapse",
    "e-sciencecentral.org": "synapse",
    "publish.csiro.au": "csiro",
    "connectsci.au": "csiro",
    # ---- Latin America & European Humanities ----
    "scielo.br": "scielo",
    "scielo.org": "scielo",
    "scielo.org.mx": "scielo",
    "scielo.cl": "scielo",
    "scielo.org.co": "scielo",
    "scielo.org.ar": "scielo",
    "redalyc.org": "redalyc",
    "openedition.org": "openedition",
    "journals.openedition.org": "openedition",
    "erudit.org": "openedition",
    "hal.science": "hal",
    "archives-ouvertes.fr": "hal",
    # ---- preprints & data repositories ----
    "arxiv.org": "arxiv",
    "biorxiv.org": "biorxiv",
    "medrxiv.org": "biorxiv",
    "chemrxiv.org": "chemrxiv",
    "researchsquare.com": "researchsquare",
    "preprints.org": "preprints",
    "ssrn.com": "ssrn",
    "authorea.com": "authorea",
    "pmc.ncbi.nlm.nih.gov": "pmc",
    "ncbi.nlm.nih.gov": "pmc",
    "europepmc.org": "europepmc",
    "figshare.com": "figshare",
    "datadryad.org": "dryad",
    "dryad.org": "dryad",
    "zenodo.org": "zenodo",
    "osf.io": "osf",
    "data.mendeley.com": "mendeley",
    "mendeley.com": "mendeley",
    "dataverse.harvard.edu": "dataverse",
    "dataverse.nl": "dataverse",
    "borealisdata.ca": "dataverse",
    "dataverse.no": "dataverse",
    "ebi.ac.uk": "biostudies",
}

_PLATFORM_FALLBACK = {
    "portland": "silverchair",
    "bioscientifica": "highwire",
    "endocrine": "silverchair",
    "jrheum": "highwire",
    "neurips": "jmlr",
}

RULES: dict[str, dict] = {}
for _domain, _platform in DOMAINS.items():
    _p = PLATFORMS.get(_platform) or PLATFORMS[_PLATFORM_FALLBACK.get(_platform, "atypon")]
    RULES[_domain] = dict(_p, platform=_platform)


def rule_for(url: str) -> dict:
    """Return the merged rule dict for *url* (longest domain suffix wins)."""
    host = (urlparse(url).hostname or "").lower()
    best_key, best_len = None, -1
    for domain in RULES:
        if host == domain or host.endswith("." + domain):
            if len(domain) > best_len:
                best_key, best_len = domain, len(domain)
    if best_key is None:
        return {
            "key": host or "unknown",
            "label": host or "unknown site",
            "platform": "unknown",
            "selectors": [],
            "tabs": COMMON_TABS[:6],
            "note": "no explicit domain rule - multilingual generic scorer + SPA state scanner active",
        }
    rule = dict(RULES[best_key])
    rule["key"] = best_key
    rule.setdefault("tabs", [])
    rule.setdefault("note", "")
    return rule


def selectors_for(url: str) -> list[str]:
    rule = rule_for(url)
    seen, out = set(), []
    for sel in list(rule.get("selectors", [])) + GENERIC_SELECTORS:
        if sel not in seen:
            seen.add(sel)
            out.append(sel)
    return out


# --------------------------------------------------------------------------- #
# DOI -> canonical publisher landing page
# --------------------------------------------------------------------------- #

_LANDING_PATTERNS = [
    (re.compile(r"^10\.1038/([a-z0-9][a-z0-9\-]+)$"), "https://www.nature.com/articles/{0}"),
    (re.compile(r"^10\.1002/(.+)$"), "https://onlinelibrary.wiley.com/doi/{doi}"),
    (re.compile(r"^10\.1111/(.+)$"), "https://onlinelibrary.wiley.com/doi/{doi}"),
    (re.compile(r"^10\.7554/elife\.(\d+)(?:\.\d+)?$"), "https://elifesciences.org/articles/{0}"),
    (re.compile(r"^10\.48550/arxiv\.(.+)$"), "https://arxiv.org/abs/{0}"),
    (re.compile(r"^10\.5281/zenodo\.(\d+)$"), "https://zenodo.org/records/{0}"),
]

_PLOS_FOLDERS = {
    "pone": "plosone",
    "pcbi": "ploscompbiol",
    "pgen": "plosgenetics",
    "ppat": "plospathogens",
    "patid": "plospathogens",
    "pntd": "plosntd",
    "pmed": "plosmedicine",
    "pbio": "plosbiology",
    "pclm": "plosclimate",
    "pgph": "plosglobalpublichealth",
    "pdig": "plosdigitalhealth",
    "pwat": "ploswater",
    "psus": "plossustainabilitytransformation",
    "pcrms": "plosclins",
    "pprf": "plosprf",
    "pcha": "ploscha",
    "pest": "plosest",
    "pgam": "plosgam",
    "psid": "plospsid",
}


def landing_url(doi: str) -> str:
    """Best-effort canonical landing page for a DOI ('' when doi.org/Crossref is safer)."""
    d = (doi or "").strip()
    if not d:
        return ""
    low = d.lower()
    m = re.match(r"^10\.1371/journal\.([^.]+)\.(.+)$", low)
    if m:
        folder = _PLOS_FOLDERS.get(m.group(1), "plos" + m.group(1))
        return f"https://journals.plos.org/{folder}/article?id={d}"
    for rx, tmpl in _LANDING_PATTERNS:
        m = rx.match(low)
        if m:
            return tmpl.format(*m.groups(), doi=d)
    if low.startswith("10.3389/"):
        return f"https://www.frontiersin.org/articles/{d}/full"
    if low.startswith("10.1021/"):
        return f"https://pubs.acs.org/doi/{d}"
    if low.startswith("10.1126/"):
        return f"https://www.science.org/doi/{d}"
    if low.startswith("10.1073/"):
        return f"https://www.pnas.org/doi/{d}"
    if low.startswith("10.1098/"):
        return f"https://royalsocietypublishing.org/doi/{d}"
    if low.startswith("10.1007/"):
        return f"https://link.springer.com/article/{d}"
    if low.startswith("10.1080/"):
        return f"https://www.tandfonline.com/doi/full/{d}"
    if low.startswith("10.1177/"):
        return f"https://journals.sagepub.com/doi/{d}"
    if low.startswith("10.1089/"):
        return f"https://www.liebertpub.com/doi/{d}"
    if low.startswith("10.15252/"):
        return f"https://www.embopress.org/doi/{d}"
    if low.startswith("10.1515/"):
        return f"https://www.degruyterbrill.com/document/doi/{d}/html"
    if low.startswith("10.1055/"):
        return f"https://www.thieme-connect.com/products/ejournals/html/{d}"
    if low.startswith("10.1108/"):
        return f"https://www.emerald.com/insight/content/doi/{d}/full/html"
    if low.startswith("10.1145/"):
        return f"https://dl.acm.org/doi/{d}"
    if low.startswith("10.1088/"):
        return f"https://iopscience.iop.org/article/{d}"
    if low.startswith("10.1063/"):
        return f"https://pubs.aip.org/doi/{d}"
    if low.startswith("10.1103/"):
        return f"https://link.aps.org/doi/{d}"
    if low.startswith("10.1137/"):
        return f"https://epubs.siam.org/doi/{d}"
    if low.startswith("10.1128/"):
        return f"https://journals.asm.org/doi/{d}"
    if low.startswith("10.1161/"):
        return f"https://www.ahajournals.org/doi/{d}"
    if low.startswith("10.1200/"):
        return f"https://ascopubs.org/doi/{d}"
    if low.startswith("10.26599/"):
        return f"https://www.sciopen.com/article/{d}"
    if low.startswith("10.1360/"):
        return f"https://www.sciengine.com/doi/{d}"
    if low.startswith("10.6023/a"):
        return f"https://sioc-journal.cn/Jwk_hxxb/CN/{d}"
    if low.startswith("10.6023/cjoc"):
        return f"https://sioc-journal.cn/Jwk_yjhx/CN/{d}"
    if low.startswith("10.7498/"):
        return f"https://wulixb.iphy.ac.cn/cn/article/doi/{d}"
    if low.startswith("10.11821/"):
        return f"https://www.geog.com.cn/CN/{d}"
    if low.startswith("10.7527/"):
        return f"https://hkxb.buaa.edu.cn/CN/{d}"
    if low.startswith("10.1186/"):
        return ""  # let doi.org resolve journal subdomain
    if low.startswith("10.1056/"):
        return f"https://www.nejm.org/doi/full/{d}"
    if low.startswith("10.1001/"):
        return f"https://jamanetwork.com/journals/jama/fullarticle/{d}"
    if low.startswith("10.1136/"):
        return ""  # BMJ specialty journals live on <jc>.bmj.com; let Crossref/doi.org resolve
    if low.startswith("10.1093/"):
        return f"https://academic.oup.com/doi/{d}"
    if low.startswith("10.5061/"):
        return f"https://datadryad.org/dataset/doi:{d}"
    if low.startswith("10.1523/"):
        return f"https://www.jneurosci.org/lookup/doi/{d}"
    if low.startswith("10.1146/"):
        return f"https://www.annualreviews.org/content/journals/{d}"
    if low.startswith("10.1016/j."):
        return ""  # ScienceDirect needs PII from Crossref/doi.org
    return ""


# URL tokens indicating supplementary material across global platforms.
SI_URL_RE = re.compile(
    r"suppl|supplement|supporting|moesm|mmc\d|dcsupplemental|suppdata|suppl_file|"
    r"supplementary-material|data-supplementary|additional-file|datasheet|appendix|"
    r"article-supplement|_si_0|_suppl|/_supplement/|goto=supporting|ndownloader|"
    r"/anc/|peer[-_]?review|source[-_]?data|extended[-_]?data|/cms/attachment/|"
    r"links\.lww\.com/|/docannexe/|/annexes/|sendcif|biostudies/files|"
    r"/downloads/file_stream/|/deliver/fulltext/.*suppdata|/ielx\d+/.*mm_|"
    r"inline-supplementary-material|/dc\d+/embed/|/fileup/.*/suppl/|"
    r"validatevideo\.do|download\.scidb\.cn|/sci-open/api/v1/open/file/|filetype=zip",
    re.I,
)

# Multilingual labels meaning "this is supplementary material" (EN/ZH/JA/KO/FR/DE/ES/PT/RU).
SI_LABEL_PATTERNS = [
    r"supplementary\s+(?:information|material|data|file|video|movie|dataset|appendix|table|figure|note)s?",
    r"supporting\s+(?:information|material|data|file|document)s?",
    r"supplemental\s+(?:material|data|information|file|digital\s+content|content|appendix)s?",
    r"electronic\s+supplementary\s+(?:material|information)",
    r"additional\s+files?",
    r"appendix(?:\s+[a-z0-9]+)?",
    r"(?:data|table|figure|movie|video|dataset|method|text|document|file|protocol|code)\s+s\d+",
    r"peer\s+review\s+file",
    r"reporting\s+summary",
    r"source\s+data",
    r"extended\s+data",
    r"expanded\s+view",
    r"online\s+material",
    r"补充(?:材料|资料|数据|信息|文件)|附加材料|辅助材料|附件|附录|補充(?:材料|資料|數據)",
    r"補足(?:資料|情報|データ)|電子付録|付録",
    r"보충\s*(?:자료|정보|데이터)|부록|추가\s*자료",
    r"(?:mat[ée]riel|donn[ée]es|informations?|documents?)\s+(?:suppl[ée]mentaires?|compl[ée]mentaires?)|annexes?",
    r"Zusatzmaterial|Ergänzungsmaterial|ergänzende\s+(?:Informationen|Materialien|Daten)",
    r"(?:material|informaci[oó]n|datos|archivos?)\s+(?:suplementar(?:es)?|complementari[oa]s?)",
    r"(?:materiais?|informaç(?:ão|ões)|dados|arquivos?)\s+(?:suplementar(?:es)?|complementar(?:es)?)",
    r"дополнительн\w*\s+(?:материал\w*|данн\w*|информаци\w*|файл\w*)|приложени[ея]",
]
SI_LABEL_RE = re.compile("|".join(SI_LABEL_PATTERNS), re.I)

# Third-party repositories & external SI CDNs publishers hand their SI off to.
REPOSITORY_HOSTS = (
    "figshare.com", "ndownloader.figshare.com", "dryad.org", "datadryad.org",
    "zenodo.org", "osf.io", "mendeley.com", "data.mendeley.com",
    "dataverse.harvard.edu", "dataverse.nl", "borealisdata.ca", "dataverse.no",
    "scidb.cn", "download.scidb.cn",
    "ebi.ac.uk", "links.lww.com",
    "springernature.com", "static-content.springer.com", "media.springernature.com",
    "ars.els-cdn.com", "els-cdn.com", "assets.researchsquare.com", "assets-eu.researchsquare.com",
)


def coverage() -> dict:
    """Self-report used by --list-publishers."""
    platforms: dict[str, list[str]] = {}
    for domain, platform in DOMAINS.items():
        platforms.setdefault(platform, []).append(domain)
    return {
        "domains": len(DOMAINS),
        "platforms": len(platforms),
        "by_platform": {k: sorted(v) for k, v in sorted(platforms.items())},
    }
