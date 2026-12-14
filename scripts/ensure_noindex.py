#!/usr/bin/env python3
"""Ensure robots.txt blocks crawling and every .html file in the repo has noindex, nofollow."""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
META_TAG = '<meta name="robots" content="noindex, nofollow">'
ROBOTS_CONTENT = "User-agent: *\nDisallow: /\n"

def ensure_robots():
    p = os.path.join(ROOT, "robots.txt")
    cur = open(p, "r", encoding="utf-8").read() if os.path.exists(p) else ""
    if cur.replace("\r\n", "\n").strip() != ROBOTS_CONTENT.strip():
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(ROBOTS_CONTENT)
        print("UPDATED robots.txt")
        return True
    return False

def ensure_html_file(path):
    txt = open(path, "r", encoding="utf-8", errors="replace").read()
    # Check if already has meta robots containing both noindex and nofollow
    existing = re.findall(r'<meta\s+[^>]*name=["\']robots["\'][^>]*>', txt, re.I)
    if any("noindex" in m.lower() and "nofollow" in m.lower() for m in existing):
        return False
    # If meta robots exists without noindex,nofollow -> replace it
    if existing:
        new_txt = re.sub(r'<meta\s+[^>]*name=["\']robots["\'][^>]*>', META_TAG, txt, count=1, flags=re.I)
    else:
        m = re.search(r"<head\b[^>]*>", txt, re.I)
        if m:
            pos = m.end()
            new_txt = txt[:pos] + "\n" + META_TAG + txt[pos:]
        else:
            new_txt = META_TAG + "\n" + txt
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(new_txt)
    print(f"INJECTED noindex, nofollow -> {os.path.relpath(path, ROOT)}")
    return True

def main():
    changed = 0
    if ensure_robots():
        changed += 1
    total_html = 0
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in sorted(filenames):
            if fn.lower().endswith(".html"):
                total_html += 1
                if ensure_html_file(os.path.join(dirpath, fn)):
                    changed += 1
    print(f"Checked {total_html} HTML files + robots.txt | Modified: {changed}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
