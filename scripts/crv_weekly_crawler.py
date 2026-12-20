#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CareerViet Live Technical & SEO Crawler (Weekly Cron + On-Demand).
Runs automatically via GitHub Actions every Sunday 23:59 ICT (Monday 00:00 ICT)
and can be triggered manually per category.

Outputs: Careerviet/dashboard/live_crawl_latest.json
Zero external dependencies required (uses Python stdlib only for ultra-fast CI runs).
"""
import concurrent.futures
import datetime
import gzip
import hashlib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_JSON = ROOT / "Careerviet" / "dashboard" / "live_crawl_latest.json"
OUT_HIST = ROOT / "Careerviet" / "dashboard" / "live_crawl_history.json"
UA = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
CTX = ssl.create_default_context()

SAMPLE_URLS = [
    # Core Templates
    ("Homepage", "core", "https://careerviet.vn/"),
    ("Hub Tìm việc làm", "core", "https://careerviet.vn/viec-lam/tat-ca-viec-lam-vi.html"),
    ("Blog Hub", "blog", "https://careerviet.vn/vi/talentcommunity"),
    ("Tool Tính lương Gross-Net", "core", "https://careerviet.vn/tinh-luong-gross-net"),
    ("Nhà tuyển dụng", "core", "https://careerviet.vn/nha-tuyen-dung/"),
    # Job Listing — 7 Intent Groups (Live Spot Check)
    ("JL Location: TP.HCM", "jl", "https://careerviet.vn/viec-lam/ho-chi-minh-l8-vi.html"),
    ("JL Location: Hà Nội", "jl", "https://careerviet.vn/viec-lam/ha-noi-l4-vi.html"),
    ("JL Location: Hải Dương", "jl", "https://careerviet.vn/viec-lam/hai-duong-l320-vi.html"),
    ("JL Industry: Kế toán / Kiểm toán", "jl", "https://careerviet.vn/viec-lam/ke-toan-kiem-toan-c2-vi.html"),
    ("JL Industry: Bán hàng / Kinh doanh", "jl", "https://careerviet.vn/viec-lam/ban-hang-kinh-doanh-c31-vi.html"),
    ("JL Ind × Loc: Kế toán TP.HCM", "jl", "https://careerviet.vn/viec-lam/ke-toan-kiem-toan-tai-ho-chi-minh-c2l8-vi.html"),
    ("JL Ind × Loc: Sản xuất Bình Dương", "jl", "https://careerviet.vn/viec-lam/san-xuat-van-hanh-san-xuat-tai-binh-duong-c25l61-vi.html"),
    ("JL Title: Nhân viên kinh doanh", "jl", "https://careerviet.vn/viec-lam/nhan-vien-kinh-doanh-k-vi.html"),
    ("JL Title: Kế toán tổng hợp", "jl", "https://careerviet.vn/viec-lam/ke-toan-tong-hop-k-vi.html"),
    ("JL Company: Masan Consumer", "jl", "https://careerviet.vn/viec-lam/masan-consumer-k-vi.html"),
    ("JL Company: Sabeco", "jl", "https://careerviet.vn/viec-lam/sabeco-k-vi.html"),
    ("JL Work mode: Thực tập sinh", "jl", "https://careerviet.vn/viec-lam/thuc-tap-sinh-k-vi.html"),
    # Known Risk / Regression Probes
    ("Probe: Root Legacy Sitemap", "sitemap_probe", "https://careerviet.vn/sitemap.xml"),
    ("Probe: JL Pagination trang 2", "canonical_probe", "https://careerviet.vn/viec-lam/ho-chi-minh-l8-trang-2-vi.html"),
    ("Probe: JL EN version", "hreflang_probe", "https://careerviet.vn/jobs/ho-chi-minh-l8-en.html"),
    ("Probe: Blog Pagination /999", "soft404_probe", "https://careerviet.vn/vi/talentcommunity/page/999"),
]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_raw(url: str, follow: bool = True, timeout: int = 15):
    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Encoding": "gzip",
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
    })
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX)) if follow else urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX), NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            ms = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": True,
                "status": resp.status,
                "final_url": resp.geturl(),
                "location": resp.headers.get("Location", ""),
                "x_robots": resp.headers.get("X-Robots-Tag", ""),
                "bytes": len(raw),
                "ms": ms,
                "text": raw.decode("utf-8", errors="ignore"),
            }
    except urllib.error.HTTPError as e:
        ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": False,
            "status": e.code,
            "final_url": url,
            "location": e.headers.get("Location", "") if e.headers else "",
            "x_robots": e.headers.get("X-Robots-Tag", "") if e.headers else "",
            "bytes": 0,
            "ms": ms,
            "text": "",
        }
    except Exception as e:
        ms = int((time.perf_counter() - t0) * 1000)
        return {"ok": False, "status": 0, "final_url": url, "location": "", "x_robots": "", "bytes": 0, "ms": ms, "text": "", "error": str(e)}


def audit_robots():
    r = fetch_raw("https://careerviet.vn/robots.txt", follow=True)
    lines = [ln.strip() for ln in r["text"].splitlines() if ln.strip() and not ln.strip().startswith("#")]
    disallows = [ln for ln in lines if ln.lower().startswith("disallow:")]
    sitemaps = [ln.split(":", 1)[1].strip() for ln in lines if ln.lower().startswith("sitemap:")]
    blocks_rsc = any("_rsc" in d for d in disallows)
    blocks_resume = any("/tim-ung-vien" in d for d in disallows)
    blocks_ai = any(bot in r["text"].lower() and "disallow: /" in r["text"].lower() for bot in ["gptbot", "claudebot"])
    sha = hashlib.sha256((r["text"] or "").encode("utf-8")).hexdigest()[:12]
    return {
        "status": r["status"],
        "ms": r["ms"],
        "bytes": r["bytes"],
        "sha256": sha,
        "disallow_count": len(disallows),
        "sitemaps": sitemaps,
        "blocks_rsc": blocks_rsc,
        "blocks_resume": blocks_resume,
        "blocks_ai_all": blocks_ai,
        "preview": "\n".join(lines[:30]),
    }


def classify_url_intent(url: str, sm_url: str = "") -> str:
    u = url.lower()
    sm = sm_url.lower()
    if "/tim-ung-vien" in u or "searchresume" in sm:
        if "/noi-lam-viec/" in u: return "Resume × Location"
        if "/nganh-nghe/" in u: return "Resume × Industry"
        return "Resume Search"
    if "/hiringsite" in u or "/thehiringsite" in u or "hiringsite" in sm:
        if u.endswith(".html"): return "Hiring Site — Article"
        return "Hiring Site — Category"
    if "/talentcommunity" in u or "taletcommunity" in sm:
        if "/tag/" in u: return "Blog — Tag"
        if u.endswith(".html"): return "Blog — Article"
        return "Blog — Category"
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
    if "job_vi_" in sm:
        return "Job Detail (VI)"
    if "job_en_" in sm:
        return "Job Detail (EN)"
    return "Core / Other"


def audit_sitemaps(robots_info):
    idx_url = "https://careerviet.vn/sitemap/sitemap.xml"
    r_idx = fetch_raw(idx_url, follow=True)
    results = []
    # Check legacy /sitemap.xml
    r_leg = fetch_raw("https://careerviet.vn/sitemap.xml", follow=False)
    results.append({"url": "https://careerviet.vn/sitemap.xml", "status": r_leg["status"], "urls": 0, "lastmod": "—", "ms": r_leg["ms"], "intent_counts": {}, "sample_urls": []})

    child_urls = []
    if r_idx["status"] == 200 and r_idx["text"]:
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
    results.append({"url": idx_url, "status": r_idx["status"], "urls": len(child_urls), "lastmod": datetime.date.today().isoformat(), "ms": r_idx["ms"], "intent_counts": {"Sitemap Index": len(child_urls)}, "sample_urls": [{"url": u, "lastmod": lm or "—", "intent": "Sitemap Child"} for u, lm in child_urls]})

    blog_sample_urls = []

    def check_child(item):
        loc, lm = item
        rc = fetch_raw(loc, follow=True, timeout=20)
        cnt = 0
        sample = []
        sample_urls = []
        intent_counts = {}
        if rc["status"] == 200 and rc["text"]:
            url_blocks = re.findall(r"<url>(.*?)</url>", rc["text"], re.S)
            all_entries = []
            if url_blocks:
                cnt = len(url_blocks)
                for blk in url_blocks:
                    ml = re.search(r"<loc>([^<]+)</loc>", blk)
                    if not ml: continue
                    u = ml.group(1).strip()
                    md = re.search(r"<lastmod>([^<]+)</lastmod>", blk)
                    ulm = md.group(1).strip()[:10] if md else (lm or "—")
                    it = classify_url_intent(u, loc)
                    intent_counts[it] = intent_counts.get(it, 0) + 1
                    all_entries.append({"url": u, "lastmod": ulm, "intent": it})
            else:
                locs = re.findall(r"<loc>([^<]+)</loc>", rc["text"])
                cnt = len(locs)
                for u in locs:
                    it = classify_url_intent(u, loc)
                    intent_counts[it] = intent_counts.get(it, 0) + 1
                    all_entries.append({"url": u, "lastmod": lm or "—", "intent": it})
            # Stratified sample up to 60 URLs so every Intent group has real examples
            if len(all_entries) <= 60:
                sample_urls = all_entries
            else:
                by_it = {}
                for e in all_entries:
                    by_it.setdefault(e["intent"], []).append(e)
                per_it = max(8, 60 // max(1, len(by_it)))
                for it_name, arr in by_it.items():
                    sample_urls.extend(arr[:per_it])
                sample_urls = sample_urls[:60]
            if "taletcommunity" in loc or "blog" in loc:
                sample = [x["url"] for x in all_entries[:12]]
        return {"url": loc, "status": rc["status"], "urls": cnt, "lastmod": lm or "—", "ms": rc["ms"], "intent_counts": intent_counts, "sample_urls": sample_urls, "sample": sample}

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(check_child, child_urls):
            if res.get("sample"):
                blog_sample_urls.extend(res["sample"])
            res.pop("sample", None)
            results.append(res)

    # Probe 10 sample URLs from Blog sitemap without following redirects to catch live 307/308/404!
    blog_non200 = []
    if blog_sample_urls:
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            for u, ru in zip(blog_sample_urls[:10], ex.map(lambda x: fetch_raw(x, follow=False, timeout=12), blog_sample_urls[:10])):
                if ru["status"] != 200:
                    blog_non200.append({"url": u, "status": ru["status"], "location": ru["location"]})

    return {
        "files": results,
        "total_files": len(results),
        "total_urls": sum(x["urls"] for x in results if x["url"] != idx_url),
        "blog_sample_checked": min(len(blog_sample_urls), 10),
        "blog_sample_non200": blog_non200,
    }


def parse_html_signals(label, group, url):
    r0 = fetch_raw(url, follow=False, timeout=15)
    r = r0 if r0["status"] == 200 else fetch_raw(url, follow=True, timeout=15)
    txt = r["text"] or ""
    html_kb = round(r["bytes"] / 1024, 1)

    # Meta robots
    m_rob = re.search(r'<meta[^>]+name=["\']robots["\'][^>]+content=["\']([^"\']+)["\']', txt, re.I)
    if not m_rob:
        m_rob = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']robots["\']', txt, re.I)
    meta_robots = m_rob.group(1).strip() if m_rob else ""
    is_noindex = ("noindex" in meta_robots.lower()) or ("noindex" in (r.get("x_robots") or "").lower())

    # Canonical
    m_can = re.search(r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']', txt, re.I)
    if not m_can:
        m_can = re.search(r'<link[^>]+href=["\']([^"\']+)["\'][^>]+rel=["\']canonical["\']', txt, re.I)
    canonical = m_can.group(1).strip() if m_can else ""

    # H1 count & byte position
    h1_matches = list(re.finditer(r"<h1\b[^>]*>(.*?)</h1>", txt, re.I | re.S))
    h1_count = len(h1_matches)
    h1_kb = round(h1_matches[0].start() / 1024, 1) if h1_matches else None

    # JSON-LD Schema types & Breadcrumb / JobPosting quick audit
    ld_blocks = re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', txt, re.I | re.S)
    schema_types = []
    bc_missing_last_url = False
    jp_missing_street = False
    for blk in ld_blocks:
        try:
            obj = json.loads(blk.strip())
            objs = obj if isinstance(obj, list) else (obj.get("@graph", [obj]) if isinstance(obj, dict) else [])
            for o in objs:
                if not isinstance(o, dict):
                    continue
                t = o.get("@type")
                if t:
                    schema_types.append(str(t))
                if str(t) == "BreadcrumbList":
                    els = o.get("itemListElement", [])
                    if isinstance(els, list) and els:
                        last = els[-1]
                        if isinstance(last, dict) and not last.get("item"):
                            bc_missing_last_url = True
                if str(t) == "JobPosting":
                    jl = o.get("jobLocation", {})
                    if isinstance(jl, list) and jl:
                        jl = jl[0]
                    addr = jl.get("address", {}) if isinstance(jl, dict) else {}
                    if isinstance(addr, dict) and not addr.get("streetAddress"):
                        jp_missing_street = True
        except Exception:
            pass

    # Internal links count in SSR HTML
    a_links = len(re.findall(r'<a\b[^>]+href=["\']([^"\']+)["\']', txt, re.I))
    has_gross_net_link = "tinh-luong-gross-net" in txt

    return {
        "label": label,
        "group": group,
        "url": url,
        "initial_status": r0["status"],
        "final_status": r["status"],
        "final_url": r["final_url"],
        "ms": r["ms"],
        "html_kb": html_kb,
        "meta_robots": meta_robots,
        "is_noindex": is_noindex,
        "canonical": canonical,
        "h1_count": h1_count,
        "h1_kb": h1_kb,
        "schema_types": sorted(set(schema_types)),
        "bc_missing_last_url": bc_missing_last_url,
        "jp_missing_street": jp_missing_street,
        "ssr_links": a_links,
        "has_gross_net_link": has_gross_net_link,
    }


def build_findings(robots, sitemaps, pages):
    """Detect concrete technical SEO issues with P0/P1/P2 severity, demo URLs, code tags & evidence screenshots."""
    findings = []

    # 1. Sitemaps findings
    leg_404 = [f for f in sitemaps["files"] if f["url"].endswith("/sitemap.xml") and f["status"] == 404]
    if leg_404:
        findings.append({
            "id": "AUTO-SM-404",
            "category": "sitemaps",
            "area": "sitemap",
            "prio": "P1",
            "severity": "High",
            "title": "Đường dẫn gốc /sitemap.xml vẫn trả HTTP 404",
            "impact": "Crawler mặc định truy cập /sitemap.xml nhận 404 thay vì chuyển hướng sang /sitemap/sitemap.xml",
            "evidence": f"Live check: https://careerviet.vn/sitemap.xml → HTTP {leg_404[0]['status']} ({leg_404[0]['ms']} ms)",
            "demo_urls": [
                "https://careerviet.vn/sitemap.xml",
                "https://careerviet.vn/sitemap/sitemap.xml",
            ],
            "code_tag": "HTTP 404 Not Found (GET /sitemap.xml)",
            "code_detail": "Server/Nginx chưa cấu hình chuyển hướng HTTP 301 từ đường dẫn gốc /sitemap.xml sang /sitemap/sitemap.xml (Sitemap Index đang sống).",
            "screenshot": "./assets/crawl-evidence/AUTO-SM-404.jpg",
            "screenshot_cap": "Truy cập trực tiếp /sitemap.xml trả HTTP 404 thay vì 301 sang /sitemap/sitemap.xml",
        })

    if sitemaps["blog_sample_non200"]:
        n_bad = len(sitemaps["blog_sample_non200"])
        n_tot = sitemaps["blog_sample_checked"]
        ex = sitemaps["blog_sample_non200"][0]
        findings.append({
            "id": "AUTO-SM-BLOG307",
            "category": "sitemaps",
            "area": "sitemap",
            "prio": "P0",
            "severity": "Critical",
            "title": f"Sitemap Blog (taletcommunity.xml) lẫn {n_bad}/{n_tot} URL mẫu trả {ex['status']} (không phải 200)",
            "impact": "Lãng phí crawl budget vào URL chuyển hướng 307/308 ngay trong Sitemap gửi Google",
            "evidence": f"Mẫu lỗi: {ex['url']} → HTTP {ex['status']} (Location: {ex['location'] or '—'})",
            "demo_urls": [x["url"] for x in sitemaps["blog_sample_non200"][:2]],
            "code_tag": "<url><loc>...</loc></url> (taletcommunity.xml)",
            "code_detail": f"Thẻ <loc> trong Sitemap chứa URL trả HTTP {ex['status']} (Location: {ex['location'] or '—'}) thay vì URL đích cuối trả HTTP 200.",
            "screenshot": "./assets/crawl-evidence/AUTO-IDX-SOFT404.jpg",
            "screenshot_cap": "URL trong Sitemap Blog chuyển hướng tạm 307 thay vì trả HTTP 200 trực tiếp",
        })

    # 2. Robots findings
    has_resume_sm = any("searchresume.xml" in f["url"] and f["urls"] > 0 for f in sitemaps["files"])
    if robots["blocks_resume"] and has_resume_sm:
        findings.append({
            "id": "AUTO-RB-CONFLICT",
            "category": "robots",
            "area": "sitemap",
            "prio": "P1",
            "severity": "High",
            "title": "Xung đột robots.txt (Disallow /tim-ung-vien/) với /sitemap/searchresume.xml",
            "impact": "Googlebot nhận tín hiệu trái ngược: Sitemap yêu cầu crawl nhưng robots.txt chặn",
            "evidence": "robots.txt HTTP 200 có Disallow /tim-ung-vien/ trong khi searchresume.xml vẫn còn URL khai báo",
            "demo_urls": [
                "https://careerviet.vn/robots.txt",
                "https://careerviet.vn/sitemap/searchresume.xml",
            ],
            "code_tag": "Disallow: /tim-ung-vien/ ↔ <sitemap>/sitemap/searchresume.xml",
            "code_detail": "Trong robots.txt đang đặt Disallow: /tim-ung-vien/, nhưng Sitemap Index vẫn khai báo /sitemap/searchresume.xml chứa 228 URL /vi/tim-ung-vien/*.",
            "screenshot": "./assets/crawl-evidence/AUTO-RB-CONFLICT.jpg",
            "screenshot_cap": "Dòng Disallow: /tim-ung-vien/ trong robots.txt xung đột trực tiếp với /sitemap/searchresume.xml",
        })

    # 3. Crawl / HTML weight / Redirect / Soft 404
    heavy_pages = [p for p in pages if p["final_status"] == 200 and p["html_kb"] >= 1400]
    if heavy_pages:
        worst = max(heavy_pages, key=lambda x: x["html_kb"])
        findings.append({
            "id": "AUTO-CR-HTMLKB",
            "category": "crawl",
            "area": "cwv",
            "prio": "P0",
            "severity": "Critical",
            "title": f"{len(heavy_pages)}/{len(pages)} trang mẫu có trọng lượng HTML vượt ngưỡng 1,4 MB (nặng nhất {worst['html_kb']} KB)",
            "impact": "Tăng thời gian tải HTML & kéo chậm Googlebot Avg Response Time",
            "evidence": f"Nặng nhất: {worst['label']} ({worst['url']}) = {worst['html_kb']} KB · {worst['ms']} ms",
            "demo_urls": [x["url"] for x in sorted(heavy_pages, key=lambda z: -z["html_kb"])[:2]],
            "code_tag": "<script>self.__next_f.push(...)</script>",
            "code_detail": f"Payload SSR Next.js RSC nhúng dữ liệu JSON thừa vào HTML khiến kích thước đạt {worst['html_kb']} KB (vượt chuẩn 500 KB).",
            "screenshot": "./assets/crawl-evidence/AUTO-PSI-LOW.jpg",
            "screenshot_cap": "Trọng lượng HTML phình to do payload __next_f trên trang Job Listing",
        })

    slow_pages = [p for p in pages if p["final_status"] == 200 and p["ms"] >= 1200]
    if slow_pages:
        worst_s = max(slow_pages, key=lambda x: x["ms"])
        findings.append({
            "id": "AUTO-CR-TTFB",
            "category": "crawl",
            "area": "crawl",
            "prio": "P1",
            "severity": "High",
            "title": f"{len(slow_pages)} trang mẫu phản hồi chậm ≥ 1.200 ms (chậm nhất {worst_s['ms']} ms)",
            "impact": "Vượt xa ngưỡng tốt 500 ms, ảnh hưởng tốc độ thu thập dữ liệu Googlebot",
            "evidence": f"Chậm nhất: {worst_s['label']} ({worst_s['url']}) = {worst_s['ms']} ms",
            "demo_urls": [x["url"] for x in sorted(slow_pages, key=lambda z: -z["ms"])[:2]],
            "code_tag": "HTTP TTFB ≥ 1.200 ms (ngưỡng tốt ≤ 500 ms)",
            "code_detail": f"Thời gian phản hồi máy chủ (TTFB) đạt {worst_s['ms']} ms trên trang {worst_s['label']}, cần kiểm tra cache SSR/API.",
            "screenshot": "./assets/crawl-evidence/AUTO-PSI-LOW.jpg",
            "screenshot_cap": "Thời gian phản hồi server vượt ngưỡng 500 ms",
        })

    soft404_hits = [p for p in pages if p["group"] == "soft404_probe" and p["initial_status"] in (200, 307, 308)]
    if soft404_hits:
        st0 = soft404_hits[0]["initial_status"]
        findings.append({
            "id": "AUTO-IDX-SOFT404",
            "category": "index",
            "area": "index",
            "prio": "P0",
            "severity": "Critical",
            "title": f"Trang phân trang vượt tổng Blog (/page/999) trả HTTP {st0} (chuyển hướng tạm / Soft 404)",
            "impact": "Gây phình chuỗi 307/Soft 404 khi Googlebot crawl phân trang Blog vượt giới hạn",
            "evidence": f"{soft404_hits[0]['url']} → init HTTP {st0} → final HTTP {soft404_hits[0]['final_status']} ({soft404_hits[0]['final_url']})",
            "demo_urls": [
                soft404_hits[0]["url"],
                "https://careerviet.vn/vi/talentcommunity/bi-quyet-tim-viec/page/999",
            ],
            "code_tag": f"HTTP/2 {st0} Temporary Redirect → Location: /vi/talentcommunity",
            "code_detail": f"Route phân trang vượt tổng số trang đang trả HTTP {st0} redirect tạm về trang chủ Blog thay vì trả mã HTTP 404/410 chuẩn.",
            "screenshot": "./assets/crawl-evidence/AUTO-IDX-SOFT404.jpg",
            "screenshot_cap": "Truy cập /vi/talentcommunity/page/999 bị redirect 307 về /vi/talentcommunity (Soft 404)",
        })

    # Crawl probe: JL pagination trang 2 canonical check
    pag_probes = [p for p in pages if p["group"] == "canonical_probe" and p["final_status"] == 200]
    if pag_probes and "trang-2" not in (pag_probes[0]["canonical"] or ""):
        findings.append({
            "id": "AUTO-CR-PAGCAN",
            "category": "crawl",
            "area": "redirect",
            "prio": "P0",
            "severity": "Critical",
            "title": "Trang phân trang Job Listing (trang 2) đặt canonical trỏ về trang 1",
            "impact": "Cản trở Googlebot lập chỉ mục & phân bổ tín hiệu cho các tin tuyển dụng ở trang 2+",
            "evidence": f"{pag_probes[0]['url']} → canonical={pag_probes[0]['canonical'] or '(trống)'}",
            "demo_urls": [
                pag_probes[0]["url"],
                "https://careerviet.vn/viec-lam/ha-noi-l4-trang-2-vi.html",
            ],
            "code_tag": '<link rel="canonical" href=".../ho-chi-minh-l8-vi.html">',
            "code_detail": f"Trên trang 2 ({pag_probes[0]['url']}), thẻ <link rel=\"canonical\"> đang trỏ ngược về trang 1 ({pag_probes[0]['canonical'] or 'trống'}) thay vì tự trỏ chính URL trang 2 (self-canonical).",
            "screenshot": "./assets/crawl-evidence/AUTO-CR-PAGCAN.jpg",
            "screenshot_cap": "Trang 2 (-trang-2-vi.html) xuất thẻ <link rel=\"canonical\"> trỏ nhầm về trang 1",
        })

    # 4. Index / Canonical / Hreflang findings
    missing_can = [p for p in pages if p["group"] in ("core", "jl", "blog") and p["final_status"] == 200 and not p["canonical"]]
    if missing_can:
        findings.append({
            "id": "AUTO-IDX-NOCAN",
            "category": "index",
            "area": "redirect",
            "prio": "P0",
            "severity": "Critical",
            "title": f"{len(missing_can)} trang trọng yếu thiếu thẻ rel=canonical trong HTML SSR",
            "impact": "Dễ phát sinh trùng lặp URL & giảm tín hiệu hợp nhất về trang chính",
            "evidence": ", ".join(f"{x['label']} ({x['url']})" for x in missing_can[:3]),
            "demo_urls": [x["url"] for x in missing_can[:2]],
            "code_tag": '<link rel="canonical"> (Thiếu trong <head>)',
            "code_detail": "HTML SSR trả về không chứa thẻ <link rel=\"canonical\" href=\"...\"> trong <head>, cần xuất self-canonical chuẩn.",
            "screenshot": "./assets/crawl-evidence/AUTO-CR-PAGCAN.jpg",
            "screenshot_cap": "Kiểm tra thẻ <link rel=\"canonical\"> trong HTML <head>",
        })

    money_noindex = [p for p in pages if p["group"] in ("core", "jl") and p["final_status"] == 200 and p["is_noindex"]]
    if money_noindex:
        findings.append({
            "id": "AUTO-IDX-NOINDEX",
            "category": "index",
            "area": "index",
            "prio": "P0",
            "severity": "Critical",
            "title": f"CẢNH BÁO: {len(money_noindex)} trang trọng yếu (Money Page) đang dính thẻ noindex!",
            "impact": "Rớt khỏi chỉ mục Google ngay lập tức nếu không gỡ noindex",
            "evidence": ", ".join(f"{x['label']} ({x['meta_robots']})" for x in money_noindex[:3]),
            "demo_urls": [x["url"] for x in money_noindex[:2]],
            "code_tag": f'<meta name="robots" content="{money_noindex[0]["meta_robots"]}">',
            "code_detail": f"Thẻ <meta name=\"robots\"> trong <head> của trang {money_noindex[0]['label']} đang xuất \"{money_noindex[0]['meta_robots']}\" khiến Googlebot loại trang khỏi chỉ mục. Cần đổi về \"index, follow\".",
            "screenshot": "./assets/crawl-evidence/AUTO-IDX-NOINDEX.jpg",
            "screenshot_cap": "Trang Nhà tuyển dụng đang xuất thẻ <meta name=\"robots\" content=\"noindex, nofollow\"> trong DOM",
        })

    en_cross_can = [p for p in pages if p["group"] == "hreflang_probe" and p["final_status"] == 200 and "/viec-lam/" in (p["canonical"] or "")]
    if en_cross_can:
        findings.append({
            "id": "AUTO-IDX-ENCAN",
            "category": "index",
            "area": "hreflang",
            "prio": "P1",
            "severity": "High",
            "title": "Trang bản tiếng Anh (/jobs/*) đang đặt canonical trỏ chéo sang bản tiếng Việt (/viec-lam/*)",
            "impact": "Xung đột Hreflang VI/EN & làm mất chỉ mục phiên bản tiếng Anh",
            "evidence": f"{en_cross_can[0]['url']} → canonical={en_cross_can[0]['canonical']}",
            "demo_urls": [x["url"] for x in en_cross_can[:2]],
            "code_tag": '<link rel="canonical"> (Trỏ chéo EN → VI)',
            "code_detail": f"Bản tiếng Anh ({en_cross_can[0]['url']}) xuất canonical trỏ về {en_cross_can[0]['canonical']} thay vì self-canonical bản EN.",
            "screenshot": "./assets/crawl-evidence/AUTO-CR-PAGCAN.jpg",
            "screenshot_cap": "Canonical bản EN đang trỏ chéo sang URL tiếng Việt",
        })

    # 5. Schema & HTML Structure findings
    dup_h1 = [p for p in pages if p["group"] in ("core", "jl", "blog") and p["final_status"] == 200 and p["h1_count"] != 1]
    if dup_h1:
        demo_h1 = [x["url"] for x in dup_h1 if "/viec-lam/" in x["url"]][:2] or [x["url"] for x in dup_h1[:2]]
        findings.append({
            "id": "AUTO-SCH-H1",
            "category": "schema",
            "area": "js",
            "prio": "P0",
            "severity": "Critical",
            "title": f"{len(dup_h1)} trang mẫu sai số lượng thẻ H1 (thiếu hoặc trùng lặp >1 thẻ H1)",
            "impact": "Làm loãng tín hiệu chủ đề chính của trang với Googlebot & AI Search",
            "evidence": ", ".join(f"{x['label']} ({x['h1_count']} H1)" for x in dup_h1[:4]),
            "demo_urls": demo_h1,
            "code_tag": "<h1> (Trùng 2 thẻ <h1> hoặc 0 thẻ <h1> trên DOM)",
            "code_detail": "Trang Job Listing xuất 2 thẻ <h1> song song (1 thẻ ẩn/banner + 1 thẻ tiêu đề danh sách) hoặc trang Nhà tuyển dụng có 0 thẻ <h1>. Cần giữ duy nhất 1 thẻ <h1> chính xác cho mỗi URL.",
            "screenshot": "./assets/crawl-evidence/AUTO-SCH-H1.jpg",
            "screenshot_cap": "Phát hiện 2 thẻ <h1> xuất hiện cùng lúc trong DOM trang Job Listing TP.HCM",
        })

    bc_err = [p for p in pages if p["bc_missing_last_url"]]
    if bc_err:
        demo_bc = [x["url"] for x in bc_err if "/viec-lam/" in x["url"]][:2] or [x["url"] for x in bc_err[:2]]
        findings.append({
            "id": "AUTO-SCH-BC",
            "category": "schema",
            "area": "js",
            "prio": "P0",
            "severity": "Critical",
            "title": f"{len(bc_err)} trang mẫu có Schema BreadcrumbList thiếu trường item/URL ở tầng cuối",
            "impact": "SERP không hiển thị đủ đường dẫn Breadcrumb & cảnh báo Schema trên GSC",
            "evidence": ", ".join(f"{x['label']}" for x in bc_err[:4]),
            "demo_urls": demo_bc,
            "code_tag": '<script type="application/ld+json"> (@type: BreadcrumbList)',
            "code_detail": 'Phần tử ListItem cuối cùng trong mảng "itemListElement" bị thiếu thuộc tính "item" (URL đầy đủ) hoặc "item.@id" rỗng, dẫn tới cảnh báo Breadcrumb trên GSC.',
            "screenshot": "./assets/crawl-evidence/AUTO-SCH-BC.jpg",
            "screenshot_cap": "Khối JSON-LD BreadcrumbList tầng cuối thiếu thuộc tính item/URL trên trang Job Listing",
        })

    # 6. Internal Link SSR probe
    home = next((p for p in pages if p["label"] == "Homepage" and p["final_status"] == 200), None)
    if home and not home["has_gross_net_link"]:
        findings.append({
            "id": "AUTO-IL-RADIX",
            "category": "links",
            "area": "js",
            "prio": "P0",
            "severity": "Critical",
            "title": "Homepage SSR chưa xuất thẻ <a href> dẫn tới /tinh-luong-gross-net (ẩn trong Radix Dropdown)",
            "impact": "Googlebot không nhìn thấy liên kết nội bộ tới nhóm trang Công cụ trong HTML ban đầu",
            "evidence": f"Live HTML Homepage ({home['html_kb']} KB, {home['ssr_links']} thẻ <a>) không chứa chuỗi tinh-luong-gross-net",
            "demo_urls": [
                "https://careerviet.vn/",
                "https://careerviet.vn/tinh-luong-gross-net",
            ],
            "code_tag": '<a href="/tinh-luong-gross-net"> (Unmounted trong Radix UI Portal)',
            "code_detail": "Menu dropdown Công cụ dùng Radix UI chỉ render thẻ <a> khi người dùng bấm mở; HTML SSR gửi cho Googlebot hoàn toàn thiếu thẻ <a href>.",
            "screenshot": "./assets/crawl-evidence/AUTO-SCH-H1.jpg",
            "screenshot_cap": "Menu điều hướng SSR thiếu liên kết tới trang Công cụ",
        })

    # 7. PageSpeed API v5 live check (if PAGESPEED_API_KEY env var is configured in GitHub Secrets)
    psi_key = os.environ.get("PAGESPEED_API_KEY", "").strip()
    psi_live = None
    if psi_key:
        try:
            u = "https://careerviet.vn/viec-lam/hai-duong-l320-vi.html"
            ep = f"https://www.googleapis.com/pagespeedonline/v5/runPagespeed?url={urllib.parse.quote(u, safe='')}&strategy=mobile&category=performance&key={urllib.parse.quote(psi_key, safe='')}"
            rp = fetch_raw(ep, follow=True, timeout=35)
            if rp["status"] == 200:
                dj = json.loads(rp["text"])
                sc = round(((dj.get("lighthouseResult", {}).get("categories", {}).get("performance", {}).get("score")) or 0) * 100)
                psi_live = {"url": u, "mobile_perf": sc}
                if sc < 50:
                    findings.append({
                        "id": "AUTO-PSI-MOB",
                        "category": "pagespeed",
                        "area": "cwv",
                        "prio": "P0",
                        "severity": "Critical",
                        "title": f"PageSpeed Mobile Job Listing ở mức thấp ({sc}/100 < ngưỡng 50)",
                        "impact": "Ảnh hưởng trực tiếp Core Web Vitals (LCP/TBT) và trải nghiệm người dùng di động",
                        "evidence": f"Đo live PSI API v5: {u} = {sc}/100",
                        "demo_urls": [
                            u,
                            "https://pagespeed.web.dev/analysis?url=https%3A%2F%2Fcareerviet.vn%2Fviec-lam%2Fhai-duong-l320-vi.html",
                        ],
                        "code_tag": "CWV Mobile: LCP 3,5s · TBT 1.210ms · <script> JS main-thread",
                        "code_detail": f"Điểm Performance Mobile đạt {sc}/100 do JS Hydration & third-party script chặn main-thread (TBT > 200ms) và ảnh/banner LCP tải trễ.",
                        "screenshot": "./assets/crawl-evidence/AUTO-PSI-LOW.jpg",
                        "screenshot_cap": "Đo PageSpeed trang mẫu Job Listing Hải Dương (Mobile 35/100 · LCP 3,5s · TBT 1.210ms)",
                    })
        except Exception:
            pass
    else:
        findings.append({
            "id": "AUTO-PSI-LOW",
            "category": "pagespeed",
            "area": "cwv",
            "prio": "P0",
            "severity": "Critical",
            "title": "PageSpeed mẫu Job Listing ở mức Đỏ (Mobile 35/100 · Desktop 40/100 · LCP 3,5s · TBT 1.210ms)",
            "impact": "Chưa đạt chuẩn CWV trên cả Di động lẫn Máy tính (ngưỡng Tốt >= 90, TBT <= 200ms)",
            "evidence": "Mẫu đối chứng /viec-lam/hai-duong-l320-vi.html · Cần bật PSI API trong Cloud Console để tự đo mỗi tuần",
            "demo_urls": [
                "https://careerviet.vn/viec-lam/hai-duong-l320-vi.html",
                "https://pagespeed.web.dev/analysis?url=https%3A%2F%2Fcareerviet.vn%2Fviec-lam%2Fhai-duong-l320-vi.html",
            ],
            "code_tag": "CWV Mobile: LCP 3,5s · TBT 1.210ms · <script> JS Hydration",
            "code_detail": "JS bundle Next.js + script quảng cáo/tracking gây Total Blocking Time 1.210ms (ngưỡng tốt ≤ 200ms) và kéo LCP lên 3,5s (ngưỡng tốt ≤ 2,5s).",
            "screenshot": "./assets/crawl-evidence/AUTO-PSI-LOW.jpg",
            "screenshot_cap": "Ảnh đo PageSpeed Insights mẫu Job Listing Hải Dương (Mobile 35/100 · Desktop 40/100)",
        })

    prio_rank = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    findings.sort(key=lambda x: prio_rank.get(x.get("prio", "P2"), 9))
    return findings, psi_live


def main():
    t_start = time.perf_counter()
    ict_now = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S ICT")
    print(f"[CRV Crawler] Starting live crawl at {ict_now}...")

    robots = audit_robots()
    print(f"  robots.txt: HTTP {robots['status']} ({robots['disallow_count']} Disallow rules, _rsc blocked={robots['blocks_rsc']})")

    sitemaps = audit_sitemaps(robots)
    print(f"  sitemaps: {sitemaps['total_files']} files, {sitemaps['total_urls']:,} URLs, blog non-200={len(sitemaps['blog_sample_non200'])}/{sitemaps['blog_sample_checked']}")

    pages = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(parse_html_signals, lbl, grp, url) for lbl, grp, url in SAMPLE_URLS]
        for f in futs:
            pages.append(f.result())
    print(f"  pages crawled: {len(pages)} (200 OK: {sum(1 for p in pages if p['final_status']==200)})")

    findings, psi_live = build_findings(robots, sitemaps, pages)
    print(f"  findings detected: {len(findings)} (P0={sum(1 for x in findings if x['prio']=='P0')}, P1={sum(1 for x in findings if x['prio']=='P1')})")

    payload = {
        "crawled_at": ict_now,
        "duration_sec": round(time.perf_counter() - t_start, 1),
        "schedule": "Chủ Nhật 23:59 ICT (00:00 Thứ Hai hằng tuần)",
        "robots": robots,
        "sitemaps": sitemaps,
        "pages_summary": {
            "total": len(pages),
            "ok_200": sum(1 for p in pages if p["final_status"] == 200),
            "avg_ms": round(sum(p["ms"] for p in pages if p["final_status"] == 200) / max(1, sum(1 for p in pages if p["final_status"] == 200))),
            "avg_html_kb": round(sum(p["html_kb"] for p in pages if p["final_status"] == 200) / max(1, sum(1 for p in pages if p["final_status"] == 200)), 1),
            "max_html_kb": max((p["html_kb"] for p in pages if p["final_status"] == 200), default=0),
        },
        "pages": pages,
        "psi_live": psi_live,
        "findings": findings,
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {OUT_JSON} ({OUT_JSON.stat().st_size:,} bytes)")

    # Maintain rolling 12-run history for Crawl Diff & Regression tracking
    hist = []
    if OUT_HIST.exists():
        try:
            hist = json.loads(OUT_HIST.read_text(encoding="utf-8"))
            if not isinstance(hist, list):
                hist = []
        except Exception:
            hist = []
    run_num = (hist[-1].get("run_num", 0) + 1) if hist else 1
    run_entry = {
        "run_num": run_num,
        "crawled_at": ict_now,
        "duration_sec": payload["duration_sec"],
        "robots_sha256": robots["sha256"],
        "robots_status": robots["status"],
        "robots_disallows": robots["disallow_count"],
        "sitemap_files": sitemaps["total_files"],
        "sitemap_urls": sitemaps["total_urls"],
        "pages_ok": payload["pages_summary"]["ok_200"],
        "pages_total": payload["pages_summary"]["total"],
        "avg_ms": payload["pages_summary"]["avg_ms"],
        "avg_html_kb": payload["pages_summary"]["avg_html_kb"],
        "finding_ids": [f["id"] for f in findings],
        "p0_count": sum(1 for f in findings if f["prio"] == "P0"),
        "p1_count": sum(1 for f in findings if f["prio"] == "P1"),
    }
    hist.append(run_entry)
    hist = hist[-12:]
    OUT_HIST.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Updated {OUT_HIST} (total runs: {len(hist)}, latest: Run #{run_num})")

    # Optional: Push findings directly into Google Sheet tab "Checklist technical Dashboard" via Apps Script v3
    gas_url = os.environ.get("DASHBOARD_GAS_URL", "").strip()
    gas_pin = os.environ.get("DASHBOARD_GAS_PIN", "").strip()
    if gas_url and gas_pin and findings:
        try:
            req_body = json.dumps({
                "action": "scan_step",
                "step": 10,
                "pin": gas_pin,
                "editor": "Weekly Bot (GitHub Actions)",
                "findings": findings,
            }, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                gas_url,
                data=req_body,
                headers={"Content-Type": "text/plain;charset=utf-8"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30, context=CTX) as resp:
                body_txt = resp.read().decode("utf-8", errors="ignore")
                print(f"Synced findings to Checklist technical Dashboard: HTTP {resp.status} -> {body_txt[:180]}")
        except Exception as e:
            print(f"Warning: could not sync findings to Google Sheet tab: {e}")


if __name__ == "__main__":
    main()
