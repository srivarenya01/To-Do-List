#!/usr/bin/env python3
"""Build a curated shortlist digest (HTML + text) from data/matches.csv.
Writes /tmp/digest.html and /tmp/digest.txt for the Gmail draft."""
import csv, html, os

HERE = os.path.dirname(os.path.abspath(__file__))
rows = list(csv.DictReader(open(os.path.join(HERE, "data/matches.csv"))))
for r in rows:
    r["score"] = int(r["score"])

seen, dedup = set(), []
for r in sorted(rows, key=lambda x: -x["score"]):
    k = (r["company"], r["title"])
    if k in seen:
        continue
    seen.add(k)
    dedup.append(r)

ENG = ("engineer", "developer", "software", "research", "ml ",
       "machine learning", "sde", "security", "crypto")
interns = [r for r in dedup if r["is_intern"] == "yes"
           and any(w in r["title"].lower() for w in ENG)][:12]
sec = [r for r in dedup if any(w in r["title"].lower()
       for w in ["security", "crypto", "threat", "malware"])
       and r["is_intern"] == "no"][:12]
picked = {id(r) for r in interns + sec}
swe = [r for r in dedup if id(r) not in picked][:12]


def h_section(title, items):
    out = f'<h3 style="margin:18px 0 6px">{title}</h3><ul style="margin:0;padding-left:18px">'
    for r in items:
        loc = html.escape(r["location"] or "n/a")
        out += (f'<li style="margin:4px 0"><a href="{html.escape(r["url"])}">'
                f'{html.escape(r["company"])} — {html.escape(r["title"])}</a> '
                f'<span style="color:#666">({loc}) · fit {r["score"]}</span></li>')
    return out + "</ul>"


body = ('<div style="font-family:system-ui,Arial,sans-serif;font-size:14px;line-height:1.5">'
        '<p>Auto-generated shortlist from your career-page tracker '
        '(32 companies polled via their ATS APIs, 5,478 open roles scanned, '
        '822 matched your portfolio). Top picks below — click to apply.</p>')
body += h_section(f"&#127891; Internships &amp; New-Grad — Engineering ({len(interns)})", interns)
body += h_section(f"&#128274; Security / Cryptography ({len(sec)})", sec)
body += h_section(f"&#128187; Software / ML Engineering ({len(swe)})", swe)
body += ('<p style="color:#888;margin-top:18px">Full lists live in the repo: '
         'data/matches.csv (822 rows) &amp; data/jobs.csv (5,478 rows). '
         'Next run flags only NEW postings.</p></div>')
open("/tmp/digest.html", "w").write(body)


def t_section(title, items):
    s = f"\n{title}\n"
    for r in items:
        loc = r["location"] or "n/a"
        s += f"  - {r['company']} — {r['title']} ({loc}) [fit {r['score']}]\n    {r['url']}\n"
    return s


pt = "Shortlist from your career-page tracker (5,478 roles scanned, 822 matched).\n"
pt += t_section("INTERNSHIPS / NEW-GRAD", interns)
pt += t_section("SECURITY / CRYPTO", sec)
pt += t_section("SOFTWARE / ML", swe)
open("/tmp/digest.txt", "w").write(pt)
print(f"interns={len(interns)} sec={len(sec)} swe={len(swe)} html={len(body)}b")
