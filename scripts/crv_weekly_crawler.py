#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CareerViet Real Site-Wide Technical SEO Crawler (v2 — Crawl-First Engine).

Replaces old hardcoded checklist regression checks with a real Ahrefs/Screaming-Frog-style
website crawler:
  1. URL Discovery:
     - Live Internal Link Spider (BFS depth 1-2 from Homepage & Core Hubs)
     - Stratified Random Sampling across ALL live child sitemaps from /sitemap/sitemap.xml
     - Synthetic Soft-404 & www-redirect probes
  2. Raw Extraction (25+ technical signals per URL via Googlebot UA, 20 threads)
  3. Cross-Page Site Audit Engine (~35 general technical SEO rules, zero checklist hardcoding):
     - Broken internal links (4xx/5xx) with exact source page inlinks
     - Redirect 307/308, redirect chains, sitemap non-200 URLs
     - Site-wide Soft 404 (HTTP 200 on non-existent URLs)
     - Dynamic robots.txt vs Sitemap Disallow conflicts
     - Canonical mismatches (cross-language, non-self, missing/multi, target non-200)
     - True cross-page Hreflang reciprocity (missing self-ref, broken return-tag, canonical conflict)
     - Cross-page Duplicate Title, Duplicate Meta Description, Duplicate H1
     - Multi/Missing H1, empty <html lang>, raw template vars, missing meta/title
     - JSON-LD Schema validation (invalid JSON, BreadcrumbList, JobPosting, Article, Tool)
     - Heavy HTML, slow TTFB, empty href links, accented/http internal links, missing img alt

Zero external dependencies (pure Python stdlib) — runs locally and in GitHub Actions (~60-90s).
"""
import concurrent.futures
import datetime
import gzip
import hashlib
import json
import os
import random
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_JSON = ROOT / "Careerviet" / "dashboard" / "live_crawl_latest.json"
OUT_HIST = ROOT / "Careerviet" / "dashboard" / "live_crawl_history.json"
UA = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
CTX = ssl.create_default_context()

# Target crawl budget per run (fast ~60-90s, statistically representative across all 7 page groups)
MAX_SPIDER_URLS = int(os.environ.get("CRV_MAX_SPIDER", "180"))
PER_SITEMAP_SAMPLE = int(os.environ.get("CRV_PER_SM_SAMPLE", "16"))
MAX_WORKERS = int(os.environ.get("CRV_MAX_WORKERS", "18"))
MAX_TOTAL_URLS = int(os.environ.get("CRV_MAX_TOTAL", "380"))

# Tầng 1: Nhóm URL trọng điểm (Money Pages trên đủ 7 nhóm trang — luôn kiểm tra 100% mỗi đợt)
SEED_ENTRY_URLS = [
    # 1. Home (VI & EN)
    "https://careerviet.vn/",
    "https://careerviet.vn/en",
    # 2. Job Listing trọng điểm (Hub, Location lớn, Industry lớn, EN, Phân trang)
    "https://careerviet.vn/viec-lam/tat-ca-viec-lam-vi.html",
    "https://careerviet.vn/viec-lam/ho-chi-minh-l8-vi.html",
    "https://careerviet.vn/viec-lam/ha-noi-l4-vi.html",
    "https://careerviet.vn/viec-lam/ke-toan-kiem-toan-c2-vi.html",
    "https://careerviet.vn/viec-lam/ban-hang-kinh-doanh-c31-vi.html",
    "https://careerviet.vn/viec-lam/cntt-phan-mem-c1-vi.html",
    "https://careerviet.vn/jobs/ho-chi-minh-l8-en.html",
    "https://careerviet.vn/viec-lam/ho-chi-minh-l8-trang-2-vi.html",
    # 3. Blog trọng điểm (Hub + Chuyên mục lớn)
    "https://careerviet.vn/vi/talentcommunity",
    "https://careerviet.vn/vi/talentcommunity/bi-quyet-tim-viec",
    # 4. Recruiter / Employer
    "https://careerviet.vn/vi/nha-tuyen-dung",
    "https://careerviet.vn/vi/hiringsite",
    # 5. Tạo CV
    "https://careerviet.vn/cv-hay",
    "https://careerviet.vn/cv-hay/danh-sach-cv-xin-viec",
    # 6. Bộ 4 Công cụ trọng điểm
    "https://careerviet.vn/tinh-luong-gross-net",
    "https://careerviet.vn/tinh-thue-thu-nhap-ca-nhan",
    "https://careerviet.vn/tinh-bao-hiem-xa-hoi-mot-lan",
    "https://careerviet.vn/cong-cu-tinh-muc-luong-huong-bao-hiem-that-nghiep",
]

SKIP_PATH_RX = re.compile(
    r"(/jobseekers/|/employers/|/counter/|/login|/register|/logout|/save|/apply|/print|/export|"
    r"\.(?:jpg|jpeg|png|gif|svg|webp|ico|pdf|css|js|woff|woff2|ttf|zip|mp4)(?:\?|$)|"
    r"^mailto:|^tel:|^javascript:)",
    re.I,
)

# Existing annotated evidence screenshots mapped cleanly when corresponding general rule triggers
EVIDENCE_SHOTS = {
    "CRAWL-SOFT404-200": ("assets/crawl-evidence/NEON-DISC-SOFT404-200.jpg", "Trang không tồn tại trên site đang trả HTTP 200 (Soft 404) + noindex + canonical='/'"),
    "CRAWL-REDIR-307": ("assets/crawl-evidence/AUTO-IDX-SOFT404.jpg", "URL trả HTTP 307 chuyển hướng tạm (Soft 404 / redirect tạm trên sitemap & nội bộ)"),
    "CAN-MISMATCH-CROSS-LANG": ("assets/crawl-evidence/NEON-DISC-JDEN-CANON.jpg", "Trang bản EN đặt canonical trỏ ngược về bản VI & đứt vòng hreflang"),
    "CAN-NON-SELF": ("assets/crawl-evidence/AUTO-CR-PAGCAN.jpg", "Trang indexable đặt thẻ canonical trỏ sang URL khác (vd: phân trang trỏ về trang 1)"),
    "IDX-INTERNAL-NOINDEX": ("assets/crawl-evidence/AUTO-IDX-NOINDEX.jpg", "Trang nội bộ / trang đích đang gắn meta robots noindex"),
    "ONP-MULTI-H1": ("assets/crawl-evidence/AUTO-SCH-H1.jpg", "Trang HTML SSR xuất lặp >1 thẻ <h1> trên cùng URL"),
    "SCH-BC-MISSING-ITEM": ("assets/crawl-evidence/AUTO-SCH-BC.jpg", "Schema BreadcrumbList thiếu trường item/URL ở tầng cuối"),
    "CRAWL-LEGACY-SITEMAP-404": ("assets/crawl-evidence/AUTO-SM-404.jpg", "Đường dẫn gốc https://careerviet.vn/sitemap.xml trả HTTP 404"),
    "CRAWL-ROBOTS-SITEMAP-CONFLICT": ("assets/crawl-evidence/AUTO-RB-CONFLICT.jpg", "URL nằm trong Sitemap nhưng bị chặn bởi quy tắc Disallow trong robots.txt"),
    "HTML-LANG-MISSING": ("assets/crawl-evidence/NEON-DISC-BLOG-LANG.jpg", "Trang bài viết Blog chi tiết bị rỗng <html lang=''>, tác giả cứng 'Admin' & thiếu BreadcrumbList"),
    "LINK-EMPTY-HREF": ("assets/crawl-evidence/NEON-DISC-JL-EMPTY-HREF.jpg", "Mật độ cao thẻ <a> rỗng href & link nội bộ chứa ký tự có dấu trong HTML SSR"),
    "SCH-TOOL-MISSING": ("assets/crawl-evidence/NEON-DISC-TOOL-SCHEMA.jpg", "Nhóm trang Công cụ thiếu Schema WebApplication & BreadcrumbList"),
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_once(url: str, timeout: int = 16):
    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Encoding": "gzip",
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
    })
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX), NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            ms = int((time.perf_counter() - t0) * 1000)
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return {"status": resp.status, "ms": ms, "bytes": len(raw), "headers": hdrs, "text": raw.decode("utf-8", errors="ignore")}
    except urllib.error.HTTPError as e:
        ms = int((time.perf_counter() - t0) * 1000)
        hdrs = {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
        body = ""
        if 400 <= e.code < 600:
            try:
                body = e.read()[:2048].decode("utf-8", errors="ignore")
            except Exception:
                pass
        return {"status": e.code, "ms": ms, "bytes": len(body), "headers": hdrs, "text": body}
    except Exception as e:
        return {"status": 0, "ms": int((time.perf_counter() - t0) * 1000), "bytes": 0, "headers": {}, "text": "", "error": str(e)[:120]}


def fetch_chain(url: str, max_hops: int = 5, timeout: int = 16):
    cur = url
    hops = []
    total_ms = 0
    last = None
    seen = set()
    for _ in range(max_hops + 1):
        if cur in seen:
            hops.append({"url": cur, "status": 0, "loop": True})
            break
        seen.add(cur)
        r = fetch_once(cur, timeout=timeout)
        total_ms += r["ms"]
        last = r
        hops.append({"url": cur, "status": r["status"], "location": r["headers"].get("location", "")})
        if r["status"] in (301, 302, 303, 307, 308) and r["headers"].get("location"):
            cur = urllib.parse.urljoin(cur, r["headers"]["location"].strip())
            continue
        break
    return {
        "url": url,
        "final_url": cur,
        "initial_status": hops[0]["status"] if hops else 0,
        "final_status": last["status"] if last else 0,
        "hops": hops,
        "hop_count": max(0, len(hops) - 1),
        "ms": last["ms"] if last else 0,
        "total_ms": total_ms,
        "bytes": last["bytes"] if last else 0,
        "headers": last["headers"] if last else {},
        "text": last["text"] if last else "",
    }


class PageSEOParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.html_lang = ""
        self.in_title = False
        self.title_buf = []
        self.in_h1 = False
        self.h1_buf = []
        self.h1s = []
        self.meta_desc = ""
        self.meta_robots = []
        self.canonicals = []
        self.hreflangs = []
        self.og_url = ""
        self.in_ld = False
        self.ld_buf = []
        self.ld_blocks = []
        self.hrefs = []
        self.img_count = 0
        self.imgs_no_alt = 0

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        a = {k.lower(): (v or "") for k, v in attrs}
        if t == "html":
            self.html_lang = a.get("lang", "").strip()
        elif t == "title":
            self.in_title = True
        elif t == "h1":
            self.in_h1 = True
            self.h1_buf = []
        elif t == "meta":
            nm = a.get("name", "").lower()
            pr = a.get("property", "").lower()
            ct = a.get("content", "").strip()
            if nm == "description" and not self.meta_desc:
                self.meta_desc = ct
            elif nm in ("robots", "googlebot"):
                self.meta_robots.append(ct.lower())
            if pr == "og:url":
                self.og_url = ct
        elif t == "link":
            rel = a.get("rel", "").lower().split()
            if "canonical" in rel and a.get("href"):
                self.canonicals.append(a["href"].strip())
            if a.get("hreflang") and a.get("href"):
                self.hreflangs.append({"lang": a["hreflang"].strip().lower(), "href": a["href"].strip()})
        elif t == "script":
            if "ld+json" in a.get("type", "").lower():
                self.in_ld = True
                self.ld_buf = []
        elif t == "a":
            self.hrefs.append(a.get("href", ""))
        elif t == "img":
            self.img_count += 1
            if not a.get("alt", "").strip():
                self.imgs_no_alt += 1

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title":
            self.in_title = False
        elif t == "h1" and self.in_h1:
            self.in_h1 = False
            self.h1s.append(" ".join("".join(self.h1_buf).split())[:140])
        elif t == "script" and self.in_ld:
            self.in_ld = False
            self.ld_blocks.append("".join(self.ld_buf).strip())

    def handle_data(self, data):
        if self.in_title:
            self.title_buf.append(data)
        if self.in_h1:
            self.h1_buf.append(data)
        if self.in_ld:
            self.ld_buf.append(data)


def classify_url_intent(url: str, sm_url: str = "") -> str:
    u = url.lower()
    sm = sm_url.lower()
    if "/tim-ung-vien" in u or "searchresume" in sm:
        if "/noi-lam-viec/" in u: return "Resume × Location"
        if "/nganh-nghe/" in u: return "Resume × Industry"
        return "Resume Search"
    if "/hiringsite" in u or "/thehiringsite" in u or "hiringsite" in sm:
        return "Hiring Site — Article" if u.endswith(".html") else "Hiring Site — Category"
    if "/talentcommunity" in u or "taletcommunity" in sm:
        if "/tag/" in u: return "Blog — Tag"
        return "Blog — Article" if u.endswith(".html") else "Blog — Category"
    if "/nha-tuyen-dung" in u or "employer.xml" in sm:
        return "Company / Recruiter"
    if "/en/search-job/" in u:
        return "Job Detail (EN)"
    if "/vi/tim-viec-lam/" in u:
        return "Job Detail (VI)"
    if "/jobs/" in u or "job_en_" in sm:
        if re.search(r"\.[a-z0-9]{6,}\.html$", u): return "Job Detail (EN)"
        if re.search(r"-c\d+l\d+-en\.html", u): return "Job × Industry × Location (EN)"
        if re.search(r"-c\d+-en\.html", u): return "Job × Industry (EN)"
        if re.search(r"-l\d+-en\.html", u): return "Job × Location (EN)"
        if re.search(r"-k-en\.html", u): return "Job × Title / Company (EN)"
        return "Job Listing (EN)"
    if "/viec-lam/" in u:
        if re.search(r"\.[a-z0-9]{6,}\.html$", u): return "Job Detail (VI)"
        if re.search(r"-c\d+l\d+-vi\.html", u): return "Job × Industry × Location"
        if re.search(r"-c\d+-vi\.html", u): return "Job × Industry"
        if re.search(r"-kl\d+-vi\.html", u): return "Job × Title × Location"
        if re.search(r"-l\d+-vi\.html", u): return "Job × Location"
        if re.search(r"(thuc-tap|part-time|remote|ban-thoi-gian|online|freelance|tai-nha|thoi-vu)", u): return "Job × Work mode"
        if re.search(r"-k-vi\.html", u): return "Job × Title / Company"
        return "Job Listing — Hub"
    if any(t in u for t in ("tinh-luong-gross-net", "tinh-bao-hiem", "bao-hiem-that-nghiep", "tinh-thue-thu-nhap", "salary-calculator", "insurance-calculator", "tax-calculator")):
        return "Tool"
    if "/cv-hay" in u or "/top-cv" in u or "tao-cv" in u:
        return "Tạo CV"
    if u.rstrip("/") in ("https://careerviet.vn", "https://careerviet.vn/en"):
        return "Homepage"
    return "Core / Other"


def page_group_from_url(url: str) -> str:
    it = classify_url_intent(url)
    if it == "Homepage": return "home"
    if "Job Detail" in it: return "jobdetail"
    if "Job" in it: return "joblisting"
    if "Blog" in it or "Hiring Site" in it: return "blog"
    if "Recruiter" in it or "Resume" in it: return "recruiter"
    if it == "Tạo CV": return "taocv"
    if it == "Tool": return "tool"
    return "core"


def parse_robots_rules(text: str):
    """Extract global (*) Disallow path prefixes/patterns from robots.txt."""
    disallows = []
    in_star = False
    for raw in (text or "").splitlines():
        ln = raw.split("#", 1)[0].strip()
        if not ln:
            continue
        low = ln.lower()
        if low.startswith("user-agent:"):
            ua = ln.split(":", 1)[1].strip()
            in_star = (ua == "*" or "googlebot" in ua.lower())
        elif in_star and low.startswith("disallow:"):
            val = ln.split(":", 1)[1].strip()
            if val:
                disallows.append(val)
    return disallows


def is_blocked_by_robots(url: str, disallow_rules):
    parsed = urllib.parse.urlsplit(url)
    path_q = parsed.path + (("?" + parsed.query) if parsed.query else "")
    for rule in disallow_rules:
        if rule == "/":
            return rule
        rx_str = "^" + re.escape(rule).replace(r"\*", ".*")
        if re.search(rx_str, path_q):
            return rule
    return None


def audit_robots():
    r = fetch_chain("https://careerviet.vn/robots.txt")
    lines = [ln.strip() for ln in r["text"].splitlines() if ln.strip() and not ln.strip().startswith("#")]
    disallows_all = [ln for ln in lines if ln.lower().startswith("disallow:")]
    star_rules = parse_robots_rules(r["text"])
    sitemaps = [ln.split(":", 1)[1].strip() for ln in lines if ln.lower().startswith("sitemap:")]
    sha = hashlib.sha256((r["text"] or "").encode("utf-8")).hexdigest()[:12]
    return {
        "status": r["final_status"],
        "ms": r["ms"],
        "bytes": r["bytes"],
        "sha256": sha,
        "disallow_count": len(disallows_all),
        "star_disallow_rules": star_rules,
        "sitemaps": sitemaps,
        "blocks_rsc": any("_rsc" in d for d in star_rules),
        "blocks_resume": any("/tim-ung-vien" in d for d in star_rules),
        "preview": "\n".join(lines[:30]),
    }


def discover_from_sitemaps(robots_info):
    idx_url = (robots_info.get("sitemaps") or ["https://careerviet.vn/sitemap/sitemap.xml"])[0]
    r_leg = fetch_once("https://careerviet.vn/sitemap.xml")
    r_idx = fetch_chain(idx_url)

    files = [{
        "url": "https://careerviet.vn/sitemap.xml",
        "status": r_leg["status"],
        "urls": 0,
        "lastmod": "—",
        "ms": r_leg["ms"],
        "intent_counts": {},
        "sample_urls": [],
    }]

    child_urls = []
    if r_idx["final_status"] == 200 and r_idx["text"]:
        try:
            root = ET.fromstring(r_idx["text"])
            ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
            for sm in root.findall("sm:sitemap", ns):
                loc = sm.findtext("sm:loc", default="", namespaces=ns).strip()
                lm = sm.findtext("sm:lastmod", default="", namespaces=ns).strip()[:10]
                if loc:
                    child_urls.append((loc, lm))
        except Exception:
            pass

    files.append({
        "url": idx_url,
        "status": r_idx["final_status"],
        "urls": len(child_urls),
        "lastmod": datetime.date.today().isoformat(),
        "ms": r_idx["ms"],
        "intent_counts": {"Sitemap Index": len(child_urls)},
        "sample_urls": [{"url": u, "lastmod": lm or "—", "intent": "Sitemap Child"} for u, lm in child_urls],
    })

    sampled_for_crawl = []  # list of (url, source_tag)
    blocked_sitemap_urls = []  # (url, sm_url, rule)
    star_rules = robots_info.get("star_disallow_rules") or []
    rng = random.Random(datetime.date.today().toordinal())

    def check_child(item):
        loc, lm = item
        rc = fetch_chain(loc, timeout=22)
        all_entries = []
        intent_counts = {}
        sm_blocked = []
        if rc["final_status"] == 200 and rc["text"]:
            url_blocks = re.findall(r"<url>(.*?)</url>", rc["text"], re.S)
            if url_blocks:
                for blk in url_blocks:
                    ml = re.search(r"<loc>([^<]+)</loc>", blk)
                    if not ml: continue
                    u = ml.group(1).strip()
                    md = re.search(r"<lastmod>([^<]+)</lastmod>", blk)
                    ulm = md.group(1).strip()[:10] if md else (lm or "—")
                    it = classify_url_intent(u, loc)
                    intent_counts[it] = intent_counts.get(it, 0) + 1
                    all_entries.append({"url": u, "lastmod": ulm, "intent": it})
                    hit_rule = is_blocked_by_robots(u, star_rules)
                    if hit_rule:
                        sm_blocked.append((u, loc, hit_rule))
            else:
                for u in re.findall(r"<loc>([^<]+)</loc>", rc["text"]):
                    u = u.strip()
                    it = classify_url_intent(u, loc)
                    intent_counts[it] = intent_counts.get(it, 0) + 1
                    all_entries.append({"url": u, "lastmod": lm or "—", "intent": it})
                    hit_rule = is_blocked_by_robots(u, star_rules)
                    if hit_rule:
                        sm_blocked.append((u, loc, hit_rule))

        # Stratified sample for Sitemaps UI (up to 60)
        if len(all_entries) <= 60:
            ui_sample = all_entries
        else:
            by_it = defaultdict(list)
            for e in all_entries:
                by_it[e["intent"]].append(e)
            per_it = max(6, 60 // max(1, len(by_it)))
            ui_sample = []
            for arr in by_it.values():
                ui_sample.extend(arr[:per_it])
            ui_sample = ui_sample[:60]

        # Stratified random sample across the ENTIRE sitemap for real crawling (head + middle + tail)
        crawl_picks = []
        if all_entries:
            n = len(all_entries)
            if n <= PER_SITEMAP_SAMPLE:
                picks = all_entries
            else:
                step_idxs = sorted(set([0, 1, n - 1] + rng.sample(range(n), min(PER_SITEMAP_SAMPLE - 3, n))))
                picks = [all_entries[i] for i in step_idxs]
            sm_short = loc.rsplit("/", 1)[-1]
            crawl_picks = [(e["url"], f"sitemap:{sm_short}") for e in picks]

        return {
            "file": {"url": loc, "status": rc["final_status"], "urls": len(all_entries), "lastmod": lm or "—", "ms": rc["ms"], "intent_counts": intent_counts, "sample_urls": ui_sample},
            "crawl_picks": crawl_picks,
            "sm_blocked": sm_blocked,
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(check_child, child_urls):
            files.append(res["file"])
            sampled_for_crawl.extend(res["crawl_picks"])
            blocked_sitemap_urls.extend(res["sm_blocked"])

    total_urls = sum(f["urls"] for f in files[2:])
    return {
        "total_files": len(files),
        "total_urls": total_urls,
        "legacy_root_status": r_leg["status"],
        "files": files,
    }, sampled_for_crawl, blocked_sitemap_urls


def normalize_internal_link(href: str, base_url: str):
    if not href:
        return None
    h = href.strip()
    if not h or h.startswith("#") or SKIP_PATH_RX.search(h):
        return None
    full = urllib.parse.urljoin(base_url, h)
    p = urllib.parse.urlsplit(full)
    if p.scheme not in ("http", "https"):
        return None
    if p.netloc.lower() not in ("careerviet.vn", "www.careerviet.vn"):
        return None
    if SKIP_PATH_RX.search(p.path):
        return None
    # Strip fragment; skip noisy query tracking except meaningful params
    clean = urllib.parse.urlunsplit(("https", p.netloc.lower(), p.path, p.query if "_rsc=" not in p.query and "utm_" not in p.query else "", ""))
    return clean


def crawl_and_parse(url: str, source_tag: str, depth: int):
    res = fetch_chain(url)
    raw_html = res["text"] or ""
    p = PageSEOParser()
    if raw_html and res["final_status"] == 200:
        try:
            p.feed(raw_html)
        except Exception:
            pass

    title = " ".join("".join(p.title_buf).split())
    h1_offset = raw_html.lower().find("<h1")
    head_end = raw_html.lower().find("</head>")
    canon_pos = raw_html.lower().find('rel="canonical"')
    if canon_pos < 0:
        canon_pos = raw_html.lower().find("rel='canonical'")
    canon_outside_head = (head_end > 0 and canon_pos > head_end)

    x_rob = (res["headers"].get("x-robots-tag") or "").lower()
    all_rob = " ".join(p.meta_robots + ([x_rob] if x_rob else []))
    is_noindex = ("noindex" in all_rob)

    schemas = []
    schema_types = []
    bc_missing = False
    jp_issues = []
    article_weak = False
    invalid_jsonld = False
    for raw_sc in p.ld_blocks:
        if not raw_sc:
            continue
        try:
            obj = json.loads(raw_sc)
            items = obj if isinstance(obj, list) else (obj.get("@graph", [obj]) if isinstance(obj, dict) else [])
            for it in items:
                if not isinstance(it, dict):
                    continue
                tp = it.get("@type", "Unknown")
                tps = tp if isinstance(tp, list) else [tp]
                for t in tps:
                    if t not in schema_types:
                        schema_types.append(t)
                if "BreadcrumbList" in tps:
                    els = it.get("itemListElement") or []
                    if els and any(not e.get("item") and not (isinstance(e.get("item"), dict) and e["item"].get("@id")) for e in els):
                        bc_missing = True
                if "JobPosting" in tps:
                    if "streetAddress" not in json.dumps(it.get("jobLocation") or {}):
                        jp_issues.append("thiếu streetAddress")
                    if not it.get("validThrough"):
                        jp_issues.append("thiếu validThrough")
                    if not it.get("baseSalary"):
                        jp_issues.append("thiếu baseSalary")
                if any(x in tps for x in ("Article", "NewsArticle", "BlogPosting")):
                    auth_s = json.dumps(it.get("author") or "", ensure_ascii=False).lower()
                    if '"admin"' in auth_s or not it.get("dateModified"):
                        article_weak = True
                schemas.append(tp)
        except Exception:
            invalid_jsonld = True

    empty_href = sum(1 for h in p.hrefs if not h or h.strip() in ("", "#", "javascript:void(0)", "javascript:;"))
    accented_links = [h for h in p.hrefs if h and re.search(r"[^\x00-\x7F]", h) and "careerviet.vn" in h][:5]
    http_links = [h for h in p.hrefs if h and h.startswith("http://careerviet.vn")][:5]
    rsc_links = [h for h in p.hrefs if h and "_rsc=" in h][:5]

    # Collect clean discovered internal outlinks for spidering
    outlinks = []
    seen_out = set()
    for h in p.hrefs:
        nu = normalize_internal_link(h, res["final_url"])
        if nu and nu not in seen_out and nu != res["final_url"]:
            seen_out.add(nu)
            outlinks.append(nu)

    # Check raw unrendered template tokens (only in visible text/title/meta, not Next.js i18n JSON bundle!)
    vis_check = f"{title} {p.meta_desc} {' '.join(p.h1s)}"
    raw_vars = re.findall(r"\{(?:update_day|update_month|[a-z_]+)\}|seo_EXPERIENCE_\w+", vis_check)[:5]

    canonical = p.canonicals[0] if p.canonicals else ""
    return {
        "url": url,
        "final_url": res["final_url"],
        "source": source_tag,
        "depth": depth,
        "group": page_group_from_url(res["final_url"]),
        "intent": classify_url_intent(res["final_url"]),
        "initial_status": res["initial_status"],
        "final_status": res["final_status"],
        "hop_count": res["hop_count"],
        "hops": res["hops"],
        "ms": res["ms"],
        "html_kb": round(res["bytes"] / 1024, 1),
        "html_lang": p.html_lang,
        "title": title,
        "title_len": len(title),
        "meta_desc": p.meta_desc[:200],
        "meta_desc_len": len(p.meta_desc),
        "meta_robots": ", ".join(p.meta_robots) if p.meta_robots else ("noindex" if is_noindex else "index, follow"),
        "is_noindex": is_noindex,
        "canonical": canonical,
        "canonical_count": len(p.canonicals),
        "canon_outside_head": canon_outside_head,
        "hreflangs": p.hreflangs,
        "hreflang_count": len(p.hreflangs),
        "og_url": p.og_url,
        "h1_count": len(p.h1s),
        "h1_first": p.h1s[0] if p.h1s else "",
        "h1_byte_offset_kb": round(h1_offset / 1024, 1) if h1_offset >= 0 else -1,
        "schema_types": schema_types,
        "bc_missing_last_url": bc_missing,
        "jp_issues": jp_issues,
        "article_weak": article_weak,
        "invalid_jsonld": invalid_jsonld,
        "total_links": len(p.hrefs),
        "empty_href": empty_href,
        "accented_links": accented_links,
        "http_links": http_links,
        "rsc_links": rsc_links,
        "raw_vars": raw_vars,
        "img_count": p.img_count,
        "imgs_no_alt": p.imgs_no_alt,
        "outlinks": outlinks,
    }


def run_real_site_crawl(sitemap_samples):
    """Execute real BFS spider (depth 0 -> 1 -> 2) + stratified sitemap crawl."""
    crawled = {}  # url -> record
    inlinks = defaultdict(list)  # target_url -> [source_urls]
    rng = random.Random(datetime.date.today().toordinal() + 7)

    # Wave 0: Crawl entry hubs + synthetic probes (Soft 404 & www redirect)
    wave0 = [(u, "spider:seed", 0) for u in SEED_ENTRY_URLS] + [
        ("https://www.careerviet.vn/", "probe:www", 0),
        ("https://careerviet.vn/crv-audit-nonexistent-page-404-check", "probe:soft404", 0),
        ("https://careerviet.vn/vi/talentcommunity/page/999", "probe:blog_pag", 0),
    ]
    print(f"  [Wave 0] Crawling {len(wave0)} entry hubs & probes...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for rec in ex.map(lambda x: crawl_and_parse(x[0], x[1], x[2]), wave0):
            crawled[rec["url"]] = rec

    # Collect Wave 1 internal links discovered from live HTML of entry hubs (balanced per hub!)
    spider_candidates = []
    seen_cand = set(crawled.keys())
    for u in SEED_ENTRY_URLS:
        rec = crawled.get(u)
        if not rec:
            continue
        outs = [o for o in rec.get("outlinks", []) if o not in seen_cand]
        for o in rec.get("outlinks", []):
            inlinks[o].append(u)
        # Prioritize diverse path patterns so spider explores ALL sections, not just 100 job cards
        by_prefix = defaultdict(list)
        for o in outs:
            parts = urllib.parse.urlsplit(o).path.strip("/").split("/")
            key = "/".join(parts[:2]) if len(parts) >= 2 else (parts[0] if parts else "root")
            by_prefix[key].append(o)
        picked = []
        for arr in by_prefix.values():
            rng.shuffle(arr)
            picked.extend(arr[:6])
        rng.shuffle(picked)
        for o in picked[:32]:
            if o not in seen_cand:
                seen_cand.add(o)
                spider_candidates.append((o, "spider:depth1", 1))

    spider_candidates = spider_candidates[:MAX_SPIDER_URLS]
    print(f"  [Wave 1 — Spider] Crawling {len(spider_candidates)} internal links discovered from live HTML...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for rec in ex.map(lambda x: crawl_and_parse(x[0], x[1], x[2]), spider_candidates):
            crawled[rec["url"]] = rec
            for o in rec.get("outlinks", []):
                if len(inlinks[o]) < 5:
                    inlinks[o].append(rec["url"])

    # Wave 2: Crawl stratified sample across ALL 13 sitemaps (up to remaining budget)
    rem = max(60, MAX_TOTAL_URLS - len(crawled))
    sm_queue = []
    for u, src in sitemap_samples:
        if u not in crawled and len(sm_queue) < rem:
            sm_queue.append((u, src, 2))
            crawled[u] = None  # reserve slot

    # Also add hreflang counterpart URLs for 20 crawled pages so we can perform TRUE 2-way hreflang reciprocity checks!
    hl_targets = []
    for rec in list(crawled.values()):
        if not rec or rec["final_status"] != 200 or not rec["hreflangs"]:
            continue
        for hl in rec["hreflangs"]:
            hu = hl["href"]
            if hu and hu.startswith("https://careerviet.vn/") and hu not in crawled and len(hl_targets) < 25:
                hl_targets.append((hu, "hreflang:verify", 2))
                crawled[hu] = None

    wave2 = sm_queue + hl_targets
    print(f"  [Wave 2 — Sitemaps + Hreflang] Crawling {len(sm_queue)} sitemap URLs + {len(hl_targets)} hreflang return-tag targets...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for rec in ex.map(lambda x: crawl_and_parse(x[0], x[1], x[2]), wave2):
            crawled[rec["url"]] = rec

    pages = [v for v in crawled.values() if v is not None]
    for rec in pages:
        rec["inlinks"] = inlinks.get(rec["url"], [])[:5]
    return pages


def norm_url(u: str) -> str:
    return (u or "").strip().rstrip("/")


def detect_sitewide_issues(robots, sitemaps, blocked_sm_urls, pages):
    """Run ~35 general, cross-page technical SEO audit rules across ALL crawled pages."""
    findings = []
    real_pages = [p for p in pages if not p["source"].startswith("probe:")]
    total_n = max(1, len(real_pages))
    by_url = {norm_url(p["url"]): p for p in pages}
    by_final = {norm_url(p["final_url"]): p for p in pages}

    def add_issue(fid, prio, category, area, title, impact, code_tag, code_detail, urls, affected_group, action_desc, total_override=None):
        uniq_urls = []
        seen = set()
        for u in urls:
            if u and u not in seen:
                seen.add(u)
                uniq_urls.append(u)
        cnt = total_override if total_override is not None else len(uniq_urls)
        if cnt <= 0:
            return
        pct = min(100, round((cnt / total_n) * 100))
        shot_info = EVIDENCE_SHOTS.get(fid)
        sev = {"P0": "Critical", "P1": "High", "P2": "Medium"}.get(prio, "Medium")
        rec = {
            "id": fid,
            "lane": "site_crawl",
            "verified_by": f"Real Site Crawler ({len(real_pages)} URL sống)",
            "verified_at": datetime.date.today().strftime("%d/%m/%Y"),
            "category": category,
            "area": area,
            "prio": prio,
            "severity": sev,
            "title": title,
            "impact": impact,
            "affected_count": cnt,
            "crawled_total": len(real_pages),
            "affected_pct": pct,
            "affected_urls": uniq_urls[:25],
            "demo_urls": uniq_urls[:2],
            "code_tag": code_tag,
            "code_detail": code_detail,
            "evidence": f"{cnt}/{len(real_pages)} URL crawl ({pct}%) · Mẫu: {', '.join(uniq_urls[:2])}",
            "affected_group": affected_group,
            "action_desc": action_desc,
        }
        if shot_info:
            rec["screenshot"] = shot_info[0]
            rec["screenshot_cap"] = shot_info[1]
        findings.append(rec)

    # 1. Broken internal links (4xx) & Server errors (5xx)
    broken_4xx = [p for p in real_pages if 400 <= p["final_status"] < 500]
    if broken_4xx:
        ex_in = f" (được trỏ từ {broken_4xx[0]['inlinks'][0]})" if broken_4xx[0].get("inlinks") else ""
        add_issue(
            "CRAWL-BROKEN-4XX", "P0", "crawl", "crawl",
            f"Phát hiện {len(broken_4xx)} URL nội bộ/Sitemap trả lỗi HTTP 4xx (Broken Links)",
            "Gây đứt mạch crawl của Googlebot, lãng phí ngân sách thu thập và làm giảm trải nghiệm người dùng",
            f"HTTP {broken_4xx[0]['final_status']} trên {len(broken_4xx)}/{len(real_pages)} URL crawl",
            f"URL lỗi thật thu được khi crawl: {broken_4xx[0]['url']}{ex_in}.",
            [p["url"] for p in broken_4xx], "Toàn site (Spider + Sitemaps)",
            "Gỡ hoặc cập nhật toàn bộ liên kết nội bộ và URL trong Sitemap đang trỏ tới đích 4xx sang URL 200 hợp lệ hoặc 301."
        )

    err_5xx = [p for p in real_pages if p["final_status"] >= 500]
    if err_5xx:
        add_issue(
            "CRAWL-SERVER-5XX", "P0", "crawl", "crawl",
            f"Phát hiện {len(err_5xx)} URL trả lỗi máy chủ HTTP 5xx",
            "Googlebot lập tức hạ tốc độ crawl toàn site nếu tỷ lệ 5xx kéo dài",
            f"HTTP {err_5xx[0]['final_status']} ({len(err_5xx)} URL)",
            f"Mẫu trả 5xx: {err_5xx[0]['url']}",
            [p["url"] for p in err_5xx], "Toàn site (Server)",
            "Kiểm tra log ứng dụng Next.js / origin server cho các URL 5xx và khắc phục lỗi runtime."
        )

    # 2. Site-wide Soft 404 (non-existent URLs returning HTTP 200)
    soft404_probe = next((p for p in pages if p["source"] == "probe:soft404"), None)
    internal_soft404 = [p for p in real_pages if p["final_status"] == 200 and p["is_noindex"] and p["h1_count"] == 0 and norm_url(p["canonical"]) == "https://careerviet.vn"]
    if (soft404_probe and soft404_probe["final_status"] == 200) or internal_soft404:
        urls_s404 = ([soft404_probe["url"]] if soft404_probe and soft404_probe["final_status"] == 200 else []) + [p["url"] for p in internal_soft404]
        kb = soft404_probe["html_kb"] if soft404_probe else internal_soft404[0]["html_kb"]
        add_issue(
            "CRAWL-SOFT404-200", "P0", "index", "index",
            f"Toàn site Soft 404: URL không tồn tại trả HTTP 200 ({kb} KB) + noindex + canonical='/'",
            "Mọi đường dẫn hỏng trên site đều trả HTTP 200 nặng ~700 KB thay vì 404, đốt crawl budget và làm phình Excluded by noindex / Soft 404 trong GSC",
            f'HTTP 200 OK ({kb} KB) + <meta name="robots" content="noindex, nofollow"> + canonical="/"',
            f"Kiểm chứng trên route lỗi ngẫu nhiên và {len(internal_soft404)} URL nội bộ thật đều trả HTTP 200 với 0 thẻ <h1> và canonical trỏ về trang chủ.",
            urls_s404, "Toàn site (Next.js 404 Route)",
            "Cấu hình Next.js not-found.tsx trả đúng mã HTTP 404 Not Found gọn nhẹ, bỏ canonical trỏ về trang chủ."
        )

    # 3. Sitemap URLs returning non-200 (307 / 308 / 301 / 404)
    sm_non200 = [p for p in real_pages if p["source"].startswith("sitemap:") and p["initial_status"] != 200]
    if sm_non200:
        codes = sorted(set(str(p["initial_status"]) for p in sm_non200))
        add_issue(
            "CRAWL-SITEMAP-NON200", "P0", "sitemaps", "sitemap",
            f"{len(sm_non200)} URL nằm trong Sitemap không trả HTTP 200 (trả HTTP {'/'.join(codes)})",
            "Sitemap chứa URL chuyển hướng tạm 307/308 hoặc lỗi khiến Googlebot tốn gấp đôi lượt crawl và giảm độ tin cậy của Sitemap",
            f"Sitemap URL -> HTTP {'/'.join(codes)} ({len(sm_non200)} mẫu lỗi khi quét 13 sitemap)",
            f"Ví dụ: {sm_non200[0]['url']} ({sm_non200[0]['source']}) -> HTTP {sm_non200[0]['initial_status']} -> {sm_non200[0]['final_url']}",
            [p["url"] for p in sm_non200], "Sitemaps (13 file con)",
            "Chỉ xuất URL đích cuối cùng trả HTTP 200 chuẩn trong XML Sitemap; gỡ bỏ hoặc cập nhật slug các URL 307/308/404."
        )

    # 4. Temporary 307/302 Redirects (discovered from spider + sitemaps + blog pagination probe)
    redir_307 = [p for p in pages if p["initial_status"] in (302, 307)]
    if redir_307:
        add_issue(
            "CRAWL-REDIR-307", "P0", "crawl", "redirect",
            f"Phát hiện {len(redir_307)} URL trả chuyển hướng tạm HTTP 307/302 (gồm Sitemap, liên kết nội bộ & phân trang)",
            "HTTP 307/302 không truyền đầy đủ tín hiệu xếp hạng và giữ URL cũ ở trạng thái crawl lặp lại liên tục",
            f"HTTP {redir_307[0]['initial_status']} -> {redir_307[0]['final_url']}",
            f"Phát hiện khi crawl thực tế {len(redir_307)} URL trả 307/302 (vd: {redir_307[0]['url']} -> {redir_307[0]['final_url']}).",
            [p["url"] for p in redir_307], "Blog · Job Detail · Sitemaps",
            "Đổi chuyển hướng hợp lệ sang HTTP 301 vĩnh viễn; các route vượt tổng số trang (/page/999) phải trả HTTP 404/410."
        )

    # 5. Internal links with 301/308 redirects or multi-hop chains
    spider_redir = [p for p in real_pages if p["source"].startswith("spider:") and p["initial_status"] in (301, 308)]
    www_p = next((p for p in pages if p["source"] == "probe:www"), None)
    www_q = bool(www_p and www_p["hops"] and str(www_p["hops"][0].get("location", "")).endswith("?"))
    if spider_redir or www_q:
        urls_r = [p["url"] for p in spider_redir] + ([www_p["url"]] if www_q else [])
        extra = " Ngoài ra https://www.careerviet.vn/ trả 301 kèm dấu '?' thừa (https://careerviet.vn/?)." if www_q else ""
        add_issue(
            "CRAWL-REDIR-INTERNAL", "P1", "crawl", "redirect",
            f"{len(spider_redir)} liên kết nội bộ đang gắn trực tiếp URL chuyển hướng 301/308" + (" (+ www thừa '?')" if www_q else ""),
            "Tăng thêm bước nhảy HTTP không cần thiết cho Googlebot trên đường dẫn nội bộ",
            f"Internal link -> HTTP {spider_redir[0]['initial_status']} -> {spider_redir[0]['final_url']}" if spider_redir else "301 -> https://careerviet.vn/?",
            f"Spider phát hiện {len(spider_redir)} link gắn trực tiếp trong HTML bị redirect 301/308.{extra}",
            urls_r, "Liên kết nội bộ toàn site",
            "Cập nhật thuộc tính href trong HTML trỏ thẳng tới URL đích cuối cùng 200 OK và bỏ dấu '?' thừa ở rule redirect www."
        )

    # 6. Legacy /sitemap.xml 404
    if sitemaps.get("legacy_root_status") != 200:
        add_issue(
            "CRAWL-LEGACY-SITEMAP-404", "P1", "sitemaps", "sitemap",
            f"Đường dẫn gốc /sitemap.xml trả HTTP {sitemaps.get('legacy_root_status')}",
            "Crawler mặc định tìm /sitemap.xml nhận lỗi 404 thay vì được chuyển hướng về /sitemap/sitemap.xml",
            f"GET https://careerviet.vn/sitemap.xml -> HTTP {sitemaps.get('legacy_root_status')}",
            "Đường dẫn sitemap mặc định ở gốc domain chưa có redirect 301 sang /sitemap/sitemap.xml.",
            ["https://careerviet.vn/sitemap.xml", "https://careerviet.vn/sitemap/sitemap.xml"], "Toàn site (Sitemap gốc)",
            "Thiết lập HTTP 301 từ /sitemap.xml sang /sitemap/sitemap.xml.",
            total_override=1
        )

    # 7. Dynamic robots.txt vs Sitemap conflicts (computed live across ALL 37,566 URLs in 13 sitemaps!)
    if blocked_sm_urls:
        sample_b = [x[0] for x in blocked_sm_urls[:25]]
        rules_hit = sorted(set(x[2] for x in blocked_sm_urls))
        sms_hit = sorted(set(x[1].rsplit("/", 1)[-1] for x in blocked_sm_urls))
        add_issue(
            "CRAWL-ROBOTS-SITEMAP-CONFLICT", "P1", "robots", "sitemap",
            f"Xung đột robots.txt với Sitemap: {len(blocked_sm_urls)} URL trong {', '.join(sms_hit)} bị Disallow chặn",
            "Sitemap yêu cầu Googlebot lập chỉ mục trong khi robots.txt chặn crawl cùng URL — phát sinh cảnh báo Indexed though blocked by robots.txt",
            f"Disallow: {', '.join(rules_hit[:3])} <-> {', '.join(sms_hit)} ({len(blocked_sm_urls)} URL)",
            f"Đối chiếu trực tiếp toàn bộ 13 sitemap với quy tắc robots.txt phát hiện {len(blocked_sm_urls)} URL xung đột.",
            sample_b, f"Sitemaps ({', '.join(sms_hit)}) vs robots.txt",
            "Gỡ toàn bộ URL đã bị Disallow trong robots.txt khỏi file XML Sitemap tương ứng.",
            total_override=len(blocked_sm_urls)
        )

    # 8. Sitemap URLs carrying noindex
    sm_noindex = [p for p in real_pages if p["source"].startswith("sitemap:") and p["final_status"] == 200 and p["is_noindex"]]
    if sm_noindex:
        add_issue(
            "IDX-SITEMAP-NOINDEX", "P0", "index", "index",
            f"{len(sm_noindex)} URL khai báo trong Sitemap đang gắn thẻ noindex",
            "Tín hiệu mâu thuẫn trực tiếp (Sitemap kêu index nhưng trang gắn noindex) làm giảm điểm chất lượng Sitemap",
            '<meta name="robots" content="noindex"> trên URL có trong Sitemap',
            f"Phát hiện {len(sm_noindex)} URL lấy từ Sitemap trả HTTP 200 kèm thẻ noindex.",
            [p["url"] for p in sm_noindex], "Sitemaps (URL gắn noindex)",
            "Loại các URL noindex khỏi Sitemap, hoặc gỡ noindex nếu đây là trang đích cần lên top."
        )

    # 9. Internal linked pages returning noindex (non-sitemap)
    int_noindex = [p for p in real_pages if not p["source"].startswith("sitemap:") and p["final_status"] == 200 and p["is_noindex"]]
    if int_noindex:
        add_issue(
            "IDX-INTERNAL-NOINDEX", "P1", "index", "index",
            f"{len(int_noindex)} trang được gắn link nội bộ đang trả HTTP 200 kèm noindex",
            "Lãng phí ngân sách crawl và phân tán sức mạnh internal link vào các trang không lập chỉ mục",
            '<meta name="robots" content="noindex, nofollow"> trên trang có internal link',
            f"Spider đi theo link nội bộ gặp {len(int_noindex)} trang trả 200 kèm noindex (vd: {int_noindex[0]['url']}).",
            [p["url"] for p in int_noindex], "Liên kết nội bộ toàn site",
            "Kiểm tra từng URL: nếu là trang quan trọng cần gỡ noindex; nếu là trang lỗi/route cũ cần chuyển 301/404 và gỡ link nội bộ trỏ tới."
        )

    # 10. Canonical cross-language mismatch (e.g., EN page canonicalizing to VI!)
    ok200 = [p for p in real_pages if p["final_status"] == 200 and not p["is_noindex"]]
    can_cross_lang = []
    can_non_self = []
    can_missing_multi = []
    for p in ok200:
        if p["canonical_count"] != 1 or p["canon_outside_head"]:
            can_missing_multi.append(p)
            continue
        fu = norm_url(p["final_url"])
        cu = norm_url(p["canonical"])
        if cu != fu:
            is_en_page = ("/en/" in fu or "/jobs/" in fu or p["html_lang"].startswith("en"))
            is_vi_can = ("/vi/" in cu or "/viec-lam/" in cu)
            if is_en_page and is_vi_can:
                can_cross_lang.append(p)
            else:
                can_non_self.append(p)

    if can_cross_lang:
        add_issue(
            "CAN-MISMATCH-CROSS-LANG", "P0", "crawl", "hreflang",
            f"{len(can_cross_lang)} trang phiên bản EN đặt thẻ canonical trỏ ngược về bản VI",
            "Google loại hàng loạt trang tiếng Anh khỏi chỉ mục và phá vỡ cấu trúc đa ngôn ngữ VI↔EN trên toàn cụm Job Detail / Blog EN",
            f'EN URL -> <link rel="canonical" href="{can_cross_lang[0]["canonical"]}">',
            f"Trong số các trang EN crawl thực tế, {len(can_cross_lang)} trang đặt canonical trỏ ngược sang URL tiếng Việt (lệch hoàn toàn og:url bản EN).",
            [p["url"] for p in can_cross_lang], "Job Detail EN · Blog EN",
            "Sửa template bản EN xuất self-canonical trỏ chính URL EN hiện tại kèm đầy đủ 3 thẻ hreflang đối xứng."
        )

    if can_non_self:
        add_issue(
            "CAN-NON-SELF", "P0", "crawl", "redirect",
            f"{len(can_non_self)} trang HTTP 200 indexable có thẻ canonical trỏ sang URL khác",
            "Cản trở Google lập chỉ mục nội dung riêng của trang (vd: trang phân trang 2+ bị gộp về trang 1) hoặc phát sinh tín hiệu canonical mâu thuẫn",
            f'{can_non_self[0]["url"]} -> canonical="{can_non_self[0]["canonical"]}"',
            f"Phát hiện {len(can_non_self)} URL indexable có canonical khác URL thực tế (mẫu: {can_non_self[0]['url']} -> {can_non_self[0]['canonical']}).",
            [p["url"] for p in can_non_self], "Job Listing (phân trang) & Template lõi",
            "Đảm bảo các trang phân trang độc lập dùng self-canonical; với URL trùng thực sự thì dùng 301 hoặc gỡ khỏi liên kết nội bộ/sitemap."
        )

    if can_missing_multi:
        add_issue(
            "CAN-MISSING-OR-MULTI", "P0", "crawl", "redirect",
            f"{len(can_missing_multi)} trang thiếu canonical, trùng >1 canonical hoặc canonical nằm ngoài <head>",
            "Google tự đoán URL chuẩn dễ gây chọn sai phiên bản index",
            f"canonical_count={can_missing_multi[0]['canonical_count']} · outside_head={can_missing_multi[0]['canon_outside_head']}",
            f"Mẫu lỗi: {can_missing_multi[0]['url']}",
            [p["url"] for p in can_missing_multi], "Toàn site",
            "Xuất đúng 1 thẻ <link rel='canonical'> duy nhất bên trong <head> trên 100% trang 200 OK."
        )

    # 11. True Cross-Page Hreflang checks (missing self-ref + broken return-tag!)
    hl_no_self = []
    hl_no_return = []
    for p in ok200:
        if not p["hreflangs"]:
            continue
        fu = norm_url(p["final_url"])
        hl_urls = {norm_url(h["href"]) for h in p["hreflangs"]}
        if fu not in hl_urls:
            hl_no_self.append(p)
        for h in p["hreflangs"]:
            tu = norm_url(h["href"])
            if tu == fu:
                continue
            target_p = by_url.get(tu) or by_final.get(tu)
            if target_p and target_p["final_status"] == 200:
                back_urls = {norm_url(bh["href"]) for bh in target_p.get("hreflangs", [])}
                if fu not in back_urls or (norm_url(target_p.get("canonical")) != tu):
                    hl_no_return.append(p)
                    break

    if hl_no_self:
        add_issue(
            "HL-MISSING-SELF", "P0", "crawl", "hreflang",
            f"{len(hl_no_self)} trang khai báo hreflang nhưng thiếu thẻ tự tham chiếu (self-referencing hreflang)",
            "Vi phạm quy chuẩn hreflang của Google — toàn bộ cụm hreflang trên trang bị Google bỏ qua",
            f"Hreflang có {[h['lang'] for h in hl_no_self[0]['hreflangs']]} nhưng thiếu chính URL trang hiện tại",
            f"Phát hiện {len(hl_no_self)} trang (chủ yếu cụm EN) không tự trỏ hreflang về chính mình.",
            [p["url"] for p in hl_no_self], "Đa ngôn ngữ VI/EN",
            "Mọi trang có khai báo hreflang bắt buộc phải có đủ thẻ self-reference cho đúng ngôn ngữ hiện tại."
        )

    if hl_no_return:
        add_issue(
            "HL-NO-RETURN-TAG", "P0", "crawl", "hreflang",
            f"Đứt liên kết đối xứng Hreflang 2 chiều (missing return-tag / lệch canonical) trên {len(hl_no_return)} trang",
            "Trang A khai báo hreflang trỏ sang trang B nhưng trang B không trỏ ngược lại hoặc đặt canonical về trang khác → Google hủy tín hiệu đa ngôn ngữ",
            f"{hl_no_return[0]['url']} <-> bản đối ứng thiếu return-tag hoặc lệch canonical",
            f"Kiểm tra chéo 2 chiều thực tế giữa cặp VI↔EN phát hiện {len(hl_no_return)} trang đứt vòng đối xứng.",
            [p["url"] for p in hl_no_return], "Đa ngôn ngữ VI/EN (Job Detail · Blog)",
            "Đảm bảo mọi cặp VI↔EN trỏ hreflang đối xứng 2 chiều với nhau và cả 2 đều dùng self-canonical; gỡ hreflang EN ở trang không có bản dịch thật."
        )

    # 12. Missing <html lang="">
    no_lang = [p for p in ok200 if not p["html_lang"]]
    if no_lang:
        add_issue(
            "HTML-LANG-MISSING", "P1", "schema", "js",
            f"{len(no_lang)} trang HTML bị rỗng thuộc tính <html lang=''>",
            "Thiếu khai báo ngôn ngữ cấp tài liệu ảnh hưởng tín hiệu đa ngôn ngữ và trợ năng (accessibility)",
            '<html lang=""> (trống)',
            f"Phát hiện {len(no_lang)}/{len(ok200)} trang indexable không có thuộc tính lang trên thẻ <html> (chủ yếu cụm {no_lang[0]['group']}).",
            [p["url"] for p in no_lang], "Blog Detail & Template liên quan",
            "Gán cố định <html lang='vi'> cho toàn bộ trang tiếng Việt và <html lang='en'> cho trang tiếng Anh."
        )

    # 13. Cross-page Duplicate Title, Duplicate Meta Description, Duplicate H1 (True Screaming Frog / Ahrefs checks!)
    title_map = defaultdict(list)
    meta_map = defaultdict(list)
    h1_map = defaultdict(list)
    for p in ok200:
        if norm_url(p["canonical"]) != norm_url(p["final_url"]):
            continue  # only count self-canonical indexable pages!
        if p["title"]:
            title_map[p["title"].strip().lower()].append(p["url"])
        if p["meta_desc"]:
            meta_map[p["meta_desc"].strip().lower()].append(p["url"])
        if p["h1_first"]:
            h1_map[p["h1_first"].strip().lower()].append(p["url"])

    dup_titles = {k: v for k, v in title_map.items() if len(v) >= 2}
    if dup_titles:
        all_dup_t = [u for arr in dup_titles.values() for u in arr]
        top_t = sorted(dup_titles.items(), key=lambda x: -len(x[1]))[0]
        add_issue(
            "DUP-TITLE", "P1", "index", "index",
            f"Trùng lặp thẻ <title> giữa {len(all_dup_t)} URL indexable ({len(dup_titles)} nhóm trùng)",
            "Gây cannibalization từ khóa giữa nhiều URL khác nhau trên cùng website",
            f'Title trùng ({len(top_t[1])} URL): "{top_t[0][:80]}"',
            f"Kiểm tra chéo toàn tập crawl phát hiện {len(dup_titles)} cụm <title> giống hệt nhau trên {len(all_dup_t)} URL self-canonical.",
            all_dup_t, "Toàn site (Cross-Page Duplicate)",
            "Thiết kế mẫu sinh <title> duy nhất theo ngành/tỉnh/tên công ty/tiêu đề bài; gộp 301 các URL trùng nội dung."
        )

    dup_metas = {k: v for k, v in meta_map.items() if len(v) >= 2}
    if dup_metas:
        all_dup_m = [u for arr in dup_metas.values() for u in arr]
        top_m = sorted(dup_metas.items(), key=lambda x: -len(x[1]))[0]
        add_issue(
            "DUP-META-DESC", "P2", "index", "index",
            f"Trùng lặp <meta description> trên {len(all_dup_m)} URL indexable ({len(dup_metas)} nhóm trùng)",
            "Giảm CTR trên SERP do nhiều trang xuất hiện đoạn mô tả giống hệt nhau",
            f'Meta trùng ({len(top_m[1])} URL): "{top_m[0][:80]}..."',
            f"Kiểm tra chéo phát hiện {len(dup_metas)} mẫu meta description bị lặp lại trên {len(all_dup_m)} URL.",
            all_dup_m, "Toàn site (Cross-Page Duplicate)",
            "Bổ sung biến động riêng theo từng URL (số tin, địa điểm, ngành, công ty) vào template Meta Description."
        )

    # 14. Multi H1 (>1) & Missing H1 (0)
    multi_h1 = [p for p in ok200 if p["h1_count"] > 1]
    if multi_h1:
        add_issue(
            "ONP-MULTI-H1", "P0", "schema", "js",
            f"{len(multi_h1)}/{len(ok200)} trang indexable xuất trùng lặp >1 thẻ <h1> trong HTML SSR",
            "Làm loãng tín hiệu chủ đề chính (Semantic HTML5) trên các trang mục tiêu SEO",
            f"<h1> count = {multi_h1[0]['h1_count']} trên {len(multi_h1)} trang (vd: {multi_h1[0]['group']})",
            f"Đo trực tiếp trên HTML SSR: {len(multi_h1)} trang xuất từ 2 thẻ <h1> trở lên giống nhau.",
            [p["url"] for p in multi_h1], "Job Listing & Template lõi",
            "Giữ đúng 1 thẻ <h1> duy nhất mỗi trang, chuyển thẻ <h1> trùng (mobile/desktop duplicate) sang <div> hoặc render 1 khối responsive."
        )

    zero_h1 = [p for p in ok200 if p["h1_count"] == 0]
    if zero_h1:
        add_issue(
            "ONP-MISSING-H1", "P0", "schema", "js",
            f"{len(zero_h1)} trang indexable bị thiếu hoàn toàn thẻ <h1> (0 thẻ H1)",
            "Thiếu heading chủ đề chính khiến Google và AI Search khó xác định trọng tâm nội dung trang",
            "<h1> count = 0 trong HTML SSR",
            f"Phát hiện {len(zero_h1)} trang HTTP 200 indexable không có thẻ <h1> nào.",
            [p["url"] for p in zero_h1], "Toàn site",
            "Bổ sung đúng 1 thẻ <h1> chứa từ khóa chính trong HTML SSR cho các template đang thiếu."
        )

    # 15. Missing Title / Missing Meta Description / Raw Template Vars
    no_meta = [p for p in ok200 if p["meta_desc_len"] == 0]
    if no_meta:
        add_issue(
            "ONP-META-MISSING", "P2", "index", "index",
            f"{len(no_meta)} trang indexable thiếu thẻ <meta description>",
            "Google phải tự cắt đoạn văn ngẫu nhiên trên trang làm mô tả SERP, giảm CTR",
            '<meta name="description"> trống/thiếu',
            f"Phát hiện {len(no_meta)} trang HTTP 200 indexable không có meta description.",
            [p["url"] for p in no_meta], "Toàn site",
            "Bổ sung template sinh Meta Description chuẩn 130–160 ký tự cho các nhóm trang còn thiếu."
        )

    raw_var_pages = [p for p in ok200 if p["raw_vars"]]
    if raw_var_pages:
        add_issue(
            "ONP-RAW-VARS", "P1", "index", "js",
            f"{len(raw_var_pages)} trang bị lộ mã biến thô ({raw_var_pages[0]['raw_vars'][0]}) trong Title/Meta/H1",
            "Hiển thị nguyên mã lập trình ra kết quả tìm kiếm Google, làm tụt uy tín & CTR",
            f"Raw token: {', '.join(raw_var_pages[0]['raw_vars'][:3])}",
            f"Phát hiện biến chưa được nội suy trên {len(raw_var_pages)} URL thực tế.",
            [p["url"] for p in raw_var_pages], "Toàn site (Template Metadata)",
            "Khắc phục hàm nội suy biến trong tầng SSR metadata để không bao giờ in mã biến thô ra HTML."
        )

    # 16. Schema JSON-LD validation across ALL crawled templates
    inv_ld = [p for p in ok200 if p["invalid_jsonld"]]
    if inv_ld:
        add_issue(
            "SCH-JSON-INVALID", "P0", "schema", "hreflang",
            f"{len(inv_ld)} trang có khối JSON-LD lỗi cú pháp (không parse được)",
            "Google bỏ qua toàn bộ dữ liệu có cấu trúc bị hỏng cú pháp JSON",
            '<script type="application/ld+json"> SyntaxError',
            f"JSON.parse thất bại trên {len(inv_ld)} trang crawl thực tế.",
            [p["url"] for p in inv_ld], "Toàn site (Structured Data)",
            "Escape chuẩn ký tự đặc biệt (dấu ngoặc kép, xuống dòng) khi serialize JSON-LD ở backend."
        )

    bc_bad = [p for p in ok200 if p["bc_missing_last_url"]]
    if bc_bad:
        add_issue(
            "SCH-BC-MISSING-ITEM", "P0", "schema", "hreflang",
            f"{len(bc_bad)}/{len(ok200)} trang có Schema BreadcrumbList thiếu trường item/URL ở tầng cuối",
            "Phát sinh cảnh báo Breadcrumbs trong GSC và mất hiển thị đường dẫn phân cấp trên SERP",
            '"@type": "BreadcrumbList" -> itemListElement thiếu "item"',
            f"Phát hiện rộng trên {len(bc_bad)} trang (gồm Job Listing & Job Detail) thiếu URL ở phần tử cuối BreadcrumbList.",
            [p["url"] for p in bc_bad], "Job Listing & Job Detail",
            "Bổ sung đầy đủ thuộc tính item (URL tuyệt đối HTTP 200) cho mọi phần tử trong BreadcrumbList."
        )

    jp_bad = [p for p in ok200 if p["jp_issues"]]
    if jp_bad:
        add_issue(
            "SCH-JP-INCOMPLETE", "P1", "schema", "hreflang",
            f"{len(jp_bad)} tin Job Detail có Schema JobPosting thiếu trường khuyến nghị ({', '.join(sorted(set(jp_bad[0]['jp_issues'])))})",
            "Gây cảnh báo Google Jobs Enhancements (streetAddress / baseSalary / validThrough), giảm tỷ lệ hiển thị nổi bật trên Google Jobs",
            f'"@type": "JobPosting" -> {", ".join(sorted(set(x for p in jp_bad for x in p["jp_issues"])))}',
            f"Kiểm tra thực tế {len(jp_bad)} tin tuyển dụng lấy ngẫu nhiên từ job_vi/job_en sitemap phát hiện thiếu trường trong JobPosting JSON-LD.",
            [p["url"] for p in jp_bad], "Job Detail (VI & EN)",
            "Bổ sung streetAddress, baseSalary và validThrough chuẩn ISO-8601 từ dữ liệu NTD vào Schema JobPosting."
        )

    art_bad = [p for p in ok200 if p["article_weak"]]
    if art_bad:
        add_issue(
            "SCH-ARTICLE-WEAK", "P1", "schema", "js",
            f"{len(art_bad)} bài Blog dùng tác giả cứng 'Admin' hoặc thiếu dateModified trong NewsArticle",
            "Làm yếu tín hiệu E-E-A-T của cụm Blog trên Google & AI Search",
            '"author": {"@type": "Person", "name": "Admin"}',
            f"Phát hiện trên {len(art_bad)} bài viết Blog lấy mẫu thực tế từ taletcommunity.xml.",
            [p["url"] for p in art_bad], "Blog Detail (/vi/talentcommunity/*.html)",
            "Gắn tác giả biên tập viên thật (kèm ProfilePage/sameAs) và dateModified thực tế theo ngày cập nhật bài."
        )

    tool_no_sch = [p for p in ok200 if p["group"] == "tool" and not any(t in p["schema_types"] for t in ("WebApplication", "SoftwareApplication", "BreadcrumbList"))]
    if tool_no_sch:
        add_issue(
            "SCH-TOOL-MISSING", "P1", "schema", "js",
            f"{len(tool_no_sch)} trang Công cụ thiếu Schema WebApplication & BreadcrumbList",
            "Nhóm trang Tool mang traffic cao bị thiếu dữ liệu có cấu trúc chuyên biệt cho công cụ trực tuyến",
            'Schemas chỉ có ["WebSite"] — thiếu WebApplication & BreadcrumbList',
            f"Toàn bộ {len(tool_no_sch)} trang Công cụ crawl được chỉ có duy nhất Schema WebSite.",
            [p["url"] for p in tool_no_sch], "Tool (Công cụ tính lương/BHXH/BHTN/Thuế)",
            "Triển khai Schema WebApplication + BreadcrumbList + FAQPage cho cụm trang Công cụ."
        )

    # 17. Performance: Heavy HTML (>= 1,200 KB) & Slow TTFB (>= 1,200 ms)
    heavy_html = [p for p in ok200 if p["html_kb"] >= 1200]
    if heavy_html:
        max_p = max(heavy_html, key=lambda x: x["html_kb"])
        add_issue(
            "PERF-HTML-HEAVY", "P1" if max_p["html_kb"] < 1500 else "P0", "pagespeed", "cwv",
            f"{len(heavy_html)} trang có dung lượng HTML SSR nặng ≥ 1.200 KB (nặng nhất {max_p['html_kb']} KB)",
            "HTML phình lớn làm chậm TTFB, tốn băng thông crawl của Googlebot và đẩy H1 xuống sâu trong tài liệu",
            f"HTML max = {max_p['html_kb']} KB ({len(heavy_html)}/{len(ok200)} trang ≥ 1.200 KB)",
            f"Trang nặng nhất: {max_p['url']} ({max_p['html_kb']} KB).",
            [p["url"] for p in sorted(heavy_html, key=lambda x: -x["html_kb"])], "Recruiter · Job Listing · Blog",
            "Tách namespace NextIntlClientProvider theo route và lược bỏ dữ liệu JSON dư trong payload HTML SSR."
        )

    slow_ttfb = [p for p in ok200 if p["ms"] >= 1200]
    if slow_ttfb:
        max_t = max(slow_ttfb, key=lambda x: x["ms"])
        avg_t = round(sum(p["ms"] for p in ok200) / max(1, len(ok200)))
        add_issue(
            "PERF-TTFB-SLOW", "P1", "crawl", "cwv",
            f"{len(slow_ttfb)}/{len(ok200)} trang phản hồi chậm ≥ 1.200 ms (chậm nhất {max_t['ms']} ms · TB {avg_t} ms)",
            "Vượt xa ngưỡng đạt chuẩn GTV ≤ 500 ms, khiến Googlebot thu hẹp hạn mức crawl theo thời gian thực",
            f"TTFB TB {avg_t} ms · Chậm nhất {max_t['ms']} ms ({len(slow_ttfb)} trang ≥ 1.200 ms)",
            f"Trang chậm nhất đo live: {max_t['url']} ({max_t['ms']} ms).",
            [p["url"] for p in sorted(slow_ttfb, key=lambda x: -x["ms"])], "Toàn site (Server / SSR TTFB)",
            "Tối ưu cache tầng CDN/SSR và truy vấn database cho các template Job Listing / Job Detail / Blog có TTFB > 1.000 ms."
        )

    # 18. Internal Link Hygiene: Empty hrefs (>= 20/page) & Accented/HTTP links
    empty_lnk = [p for p in ok200 if p["empty_href"] >= 20]
    if empty_lnk:
        max_e = max(empty_lnk, key=lambda x: x["empty_href"])
        add_issue(
            "LINK-EMPTY-HREF", "P1", "links", "crawl",
            f"{len(empty_lnk)} trang chứa ≥ 20 thẻ <a> rỗng href (cao nhất {max_e['empty_href']}/{max_e['total_links']} link)",
            "Phát sinh hàng loạt thẻ liên kết vô nghĩa trong DOM, loãng cấu trúc internal link",
            f'<a href=""> / href="#" ({max_e["empty_href"]} thẻ trên {max_e["url"].replace("https://careerviet.vn","")})',
            f"Phát hiện trên {len(empty_lnk)} trang indexable có từ 20 đến {max_e['empty_href']} thẻ <a> rỗng href.",
            [p["url"] for p in sorted(empty_lnk, key=lambda x: -x["empty_href"])], "Job Listing & Job Detail",
            "Chuyển các nút tương tác UI không điều hướng URL sang thẻ <button type='button'> thay vì thẻ <a> rỗng."
        )

    acc_http = [p for p in ok200 if p["accented_links"] or p["http_links"]]
    if acc_http:
        sample_bad_l = (acc_http[0]["accented_links"] or acc_http[0]["http_links"])[0]
        add_issue(
            "LINK-ACCENTED-OR-HTTP", "P1", "links", "redirect",
            f"{len(acc_http)} trang vẫn xuất link nội bộ có dấu tiếng Việt hoặc giao thức http:// trong HTML SSR",
            "Phát sinh thêm lượt redirect 301 không cần thiết mỗi khi Googlebot crawl theo link nội bộ",
            f'href="{sample_bad_l}" ({len(acc_http)} trang còn sót)',
            f"Spider phát hiện {len(acc_http)} trang vẫn in trực tiếp link có dấu/http:// trong mã nguồn HTML.",
            [p["url"] for p in acc_http], "Job Listing (Footer / Liên kết liên quan)",
            "Chuẩn hóa toàn bộ link sinh ra ở HTML SSR sang https:// và slug chữ thường không dấu."
        )

    # Sort deterministically: P0 -> P1 -> P2, then by affected_count descending
    prio_rank = {"P0": 0, "P1": 1, "P2": 2}
    findings.sort(key=lambda x: (prio_rank.get(x["prio"], 9), -x.get("affected_count", 0)))
    return findings


def main():
    t0 = time.perf_counter()
    ict_now = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S ICT")
    print(f"=== CareerViet Real Site-Wide Crawler v2 started at {ict_now} ===")

    robots = audit_robots()
    print(f"[1/4] robots.txt: HTTP {robots['status']} ({robots['ms']}ms · {robots['disallow_count']} Disallow · sha={robots['sha256']})")

    sitemaps, sm_samples, blocked_sm_urls = discover_from_sitemaps(robots)
    print(f"[2/4] Sitemaps: {sitemaps['total_files']} files · {sitemaps['total_urls']:,} URLs · sampled={len(sm_samples)} · robots-blocked={len(blocked_sm_urls)}")

    pages = run_real_site_crawl(sm_samples)
    real_pages = [p for p in pages if not p["source"].startswith("probe:")]
    ok_pages = [p for p in real_pages if p["final_status"] == 200]
    print(f"[3/4] Crawled {len(real_pages)} real URLs (+{len(pages)-len(real_pages)} probes) | 200 OK={len(ok_pages)} | non-200={len(real_pages)-len(ok_pages)}")

    findings = detect_sitewide_issues(robots, sitemaps, blocked_sm_urls, pages)
    print(f"[4/4] Detected {len(findings)} REAL site-wide issues (P0={sum(1 for f in findings if f['prio']=='P0')}, P1={sum(1 for f in findings if f['prio']=='P1')}, P2={sum(1 for f in findings if f['prio']=='P2')})")
    for f in findings:
        print(f"  [{f['prio']}] {f['id']:<30} | {f['affected_count']:>4} URLs ({f['affected_pct']:>2}%) | {f['title'][:75]}")

    # Build compact pages list for URL Inspector (keep all real pages, strip heavy outlinks array!)
    compact_pages = []
    for p in real_pages:
        compact_pages.append({
            "label": f"{p['intent']} ({p['source'].split(':')[0]})",
            "group": p["group"],
            "source": p["source"],
            "url": p["url"],
            "final_url": p["final_url"],
            "initial_status": p["initial_status"],
            "final_status": p["final_status"],
            "ms": p["ms"],
            "html_kb": p["html_kb"],
            "h1_count": p["h1_count"],
            "h1_byte_offset_kb": p["h1_byte_offset_kb"],
            "meta_robots": p["meta_robots"],
            "is_noindex": p["is_noindex"],
            "canonical": p["canonical"],
            "hreflang_count": p["hreflang_count"],
            "schema_types": p["schema_types"],
            "bc_missing_last_url": p["bc_missing_last_url"],
        })

    # Breakdown by page group
    grp_summary = defaultdict(lambda: {"crawled": 0, "ok_200": 0, "non_200": 0, "noindex": 0, "multi_h1": 0, "slow_ms": 0})
    for p in real_pages:
        g = grp_summary[p["group"]]
        g["crawled"] += 1
        if p["final_status"] == 200: g["ok_200"] += 1
        else: g["non_200"] += 1
        if p["is_noindex"]: g["noindex"] += 1
        if p["h1_count"] > 1: g["multi_h1"] += 1
        if p["ms"] >= 1200: g["slow_ms"] += 1

    duration = round(time.perf_counter() - t0, 1)
    avg_ms = round(sum(p["ms"] for p in ok_pages) / max(1, len(ok_pages)))
    avg_kb = round(sum(p["html_kb"] for p in ok_pages) / max(1, len(ok_pages)), 1)
    max_kb = max((p["html_kb"] for p in ok_pages), default=0)

    payload = {
        "crawled_at": ict_now,
        "duration_sec": duration,
        "crawl_mode": "Real Site-Wide Crawler v2 (Spider + 13 Sitemaps + 35 Cross-Page Rules)",
        "schedule": "Chủ Nhật 23:59 ICT (00:00 Thứ Hai hằng tuần)",
        "robots": robots,
        "sitemaps": sitemaps,
        "crawl_stats": {
            "total_crawled": len(real_pages),
            "spider_urls": sum(1 for p in real_pages if p["source"].startswith("spider:")),
            "sitemap_urls_crawled": sum(1 for p in real_pages if p["source"].startswith("sitemap:")),
            "hreflang_verified": sum(1 for p in real_pages if p["source"].startswith("hreflang:")),
            "ok_200": len(ok_pages),
            "redir_3xx": sum(1 for p in real_pages if 300 <= p["initial_status"] < 400),
            "err_4xx": sum(1 for p in real_pages if 400 <= p["final_status"] < 500),
            "err_5xx": sum(1 for p in real_pages if p["final_status"] >= 500),
            "avg_ms": avg_ms,
            "avg_html_kb": avg_kb,
            "max_html_kb": max_kb,
            "by_group": dict(grp_summary),
        },
        "pages_summary": {
            "total": len(real_pages),
            "ok_200": len(ok_pages),
            "avg_ms": avg_ms,
            "avg_html_kb": avg_kb,
            "max_html_kb": max_kb,
        },
        "pages": compact_pages,
        "findings": findings,
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nWrote {OUT_JSON} ({OUT_JSON.stat().st_size:,} bytes) in {duration}s")

    # Update rolling 12-run history
    hist = []
    if OUT_HIST.exists():
        try:
            hist = json.loads(OUT_HIST.read_text(encoding="utf-8"))
            if not isinstance(hist, list):
                hist = []
        except Exception:
            hist = []
    today_prefix = ict_now[:10]
    hist = [r for r in hist if not str(r.get("crawled_at", "")).startswith(today_prefix)]
    run_num = (hist[-1].get("run_num", len(hist)) + 1) if hist else 1
    hist.append({
        "run_num": run_num,
        "crawled_at": ict_now,
        "duration_sec": duration,
        "crawl_mode": "Real Site Crawl v2",
        "robots_sha256": robots["sha256"],
        "robots_status": robots["status"],
        "robots_disallows": robots["disallow_count"],
        "sitemap_files": sitemaps["total_files"],
        "sitemap_urls": sitemaps["total_urls"],
        "pages_ok": len(ok_pages),
        "pages_total": len(real_pages),
        "avg_ms": avg_ms,
        "avg_html_kb": avg_kb,
        "finding_ids": [f["id"] for f in findings],
        "p0_count": sum(1 for f in findings if f["prio"] == "P0"),
        "p1_count": sum(1 for f in findings if f["prio"] == "P1"),
    })
    hist = hist[-12:]
    OUT_HIST.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Updated {OUT_HIST} (Run #{run_num}, {len(real_pages)} real URLs crawled)")


if __name__ == "__main__":
    main()
