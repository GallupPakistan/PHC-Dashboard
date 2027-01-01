"""
Peshawar High Court (paanchon benches) ki daily cause list PDF ka parser.

Cheezein page par position se pehchani jati hain: bayen serial aur case number, darmiyan petitioner V/S respondent,
dayen wakeel (lakeer "____" se oopar petitioner ke, neeche respondent ke). Mingora ka layout alag hai: wahan
petitioner aur respondent alag columns mein hain aur wakeel brackets mein.
Bench ka naam pehle page se liya jata hai: website ek hi jagah paanchon benches ki PDFs deti hai.
"""
import io
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pymupdf

from clean_peshawar import CANON, SYS_ID, full_year, kind, parse_advocates, ws
from peshawar_judges import one as match_judge

BENCHES = [("MINGORA", "Mingora"), ("SWAT", "Mingora"), ("ABBOTTABAD", "Abbottabad"), ("BANNU", "Bannu"),
           ("DERA ISMAIL", "D.I.Khan"), ("D.I.KHAN", "D.I.Khan"), ("PESHAWAR HIGH COURT, PESHAWAR", "Peshawar"),
           ("PESHAWAR HIGH COURT PESHAWAR", "Peshawar")]
DATE1 = re.compile(r"LIST FOR\s+\w+,?\s*(?:THE\s+)?(\d{1,2})\s*(?:ST|ND|RD|TH)?\s*,?\s+([A-Z]+)\s*,?\s*(\d{4})", re.I)
DATE2 = re.compile(r"Dated:\s*(\d\d-\d\d-\d{4})")
COURT = re.compile(r"Court\s*No\.?\s*:?\s*(\d+)", re.I)
SERIAL = re.compile(r"^(\d{1,3})\s*\.?$")
ROMAN = re.compile(r"^[ivxl]{1,7}$")                  # jurre hue cases par "i, ii, iii" likha hota hai
NOT_HC = re.compile(r"TENTATIVE LIST|SERVICE TRIBUNAL", re.I)
VS = re.compile(r"(?:^|\s)V\s*/?\s*S\.?(?:\s|$)", re.I)
BY_COURT = re.compile(r"\(\s*Date\s+By\s+Court\s*\)", re.I)
CASE = re.compile(r"^(.{1,28}?)\s*(\d{1,6})\s*(?:-\s*([A-Za-z]))?\s*/\s*(\d{4})(?!\d)")
SECTION = re.compile(r"^(?=[A-Z])[A-Z .()&/-]*(?:CASES?|NOTICE|ANNOUNCEMENTS?|MATTERS?|APPEALS?|PETITIONS?|ORDERS?)\b[A-Z .()&/-]*$")
SKIP = re.compile(r"IT BR|COMPUTER (?:BRANCH|SECTION)|REPORT GENERATED|^_+\s*\d+\s*_*$|^_$|^_{20,}$|VIDEO LINK|^https?:|^BEFORE:?-?$|^Page \d+ of \d+$", re.I)
ADJOURN = re.compile(r"Adjourn?\w*\s+(?:Application|by|of)\b", re.I)


class ParseError(Exception):
    pass


class Skip(Exception):
    """Aisi PDF jo daily cause list nahi: tentative list ya judicial service tribunal."""


def roman(t):
    v = [dict(i=1, v=5, x=10, l=50)[c] for c in t]
    return sum(-a if a < b else a for a, b in zip(v, v[1:] + [0]))


def page_lines(page):
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = ws("".join(s["text"] for s in line["spans"])) if "___" not in "".join(
                s["text"] for s in line["spans"]) else "".join(s["text"] for s in line["spans"]).strip()
            if text:
                x0, y0, x1, _ = line["bbox"]
                out.append((y0, x0, x1, max(s["size"] for s in line["spans"]), text))
    return sorted(out, key=lambda r: (round(r[0]), r[1]))


def ocr_lines(page, dpi=300):
    """Scan ki hui ya kharab font wali PDF: page ki tasveer bana kar tesseract se parhna."""
    if not shutil.which("tesseract"):
        raise ParseError("PDF scan hai aur tesseract install nahi")
    png = page.get_pixmap(dpi=dpi).tobytes("png")
    run = subprocess.run(["tesseract", "-", "-", "--psm", "11", "-l", "eng", "tsv"], input=png, capture_output=True, check=True)
    k, words = 72 / dpi, []
    for row in io.StringIO(run.stdout.decode("utf8", "ignore")):
        f = row.rstrip("\n").split("\t")
        if len(f) == 12 and f[0] == "5" and f[11].strip() and float(f[10]) > 25:
            x, y, w, h = (int(v) * k for v in f[6:10])
            words.append([y + h / 2, x, x + w, h, f[11].strip()])
    lines = []
    for w in sorted(words, key=lambda w: (w[1])):
        home = next((ln for ln in lines if abs(ln[0] - w[0]) < 4 and -3 < w[1] - ln[2] < 9), None)
        if home:
            home[2], home[3], home[4] = w[2], max(home[3], w[3]), home[4] + " " + w[4]
        else:
            lines.append(w)
    for ln in lines:
        ln[4] = re.sub(r"\bV(?:I|l|1|f|/)S\b", "V/S", ln[4])
    out = [(y - h / 2, x0, x1, h * 1.45, ws(t.replace("|", " "))) for y, x0, x1, h, t in lines]
    return sorted([r for r in out if r[4]], key=lambda r: (round(r[0]), r[1]))


def day_from_weekday(head, name):
    """OCR "2nd", "27th" nahi parh pata: din + mahina header se, aur upload ki tareekh file ke naam se."""
    up = re.match(r"(\d{4})_(\d\d)_(\d\d)_", name)
    m = re.search(r"([A-Z]+DAY)\W.*?\b([A-Z]{3})[A-Z]*\s*,?\s*(\d{4})", head)
    if not up or not m:
        return None
    for i in range(8):
        d = datetime(*map(int, up.groups())) + timedelta(days=i)
        if d.strftime("%A").upper() == m.group(1) and d.strftime("%b%Y").upper() == m.group(2) + m.group(3):
            return d
    return None


def split_serials(lines):
    """Kabhi serial aur case number ek hi line mein hote hain: "12. W.P 5/2026"."""
    out = []
    for y, x0, x1, s, t in lines:
        m = re.match(r"^(\d{1,3})\s*\.?\s+(?=[A-Z(].*\d+\s*(?:-\s*[A-Z])?\s*/\s*\d{4})", t)
        if m and x0 < 82:
            out += [(y, x0, x0 + 10, s, m.group(1)), (y, x0 + 25, x1, s, t[m.end():])]
        else:
            out.append((y, x0, x1, s, t))
    return out


def case_fields(text):
    """Case number hamesha left column ke shuru mein hota hai."""
    sid = SYS_ID.findall(text)
    t = ws(SYS_ID.sub(" ", text))
    t = re.sub(r"^(?:With\b|\W)+\s*", "", t, flags=re.I)
    m = CASE.match(t)
    if not m:
        return None
    k = kind(m.group(1).strip(" .") if m.group(1).strip().endswith("..") else m.group(1).strip())
    bench = f"-{m.group(3).upper()}" if m.group(3) else ""
    no, year = int(m.group(2)), full_year(m.group(4))
    own = f"{k} {no}{bench}/{year}"
    linked = []
    for z in re.finditer(r"([A-Za-z][A-Za-z.()\[\]/ ]{0,22}?)\s*(\d{1,6})\s*(?:-\s*([A-Z]))?\s*/\s*((?:19|20)\d\d)(?!\d)", t[m.end():]):
        kk = kind(re.sub(r"^.*\b(?:in|with|and)\b\s*\(?", "", z.group(1), flags=re.I).strip(" ("))
        if re.sub(r"[^a-z]", "", kk.lower()) in CANON:
            linked.append(f"{kk} {int(z.group(2))}{'-' + z.group(3) if z.group(3) else ''}/{z.group(4)}")
    det = [ws(d) for d in re.findall(r"\(([A-Z][A-Za-z/ .&:-]*-[^()]*(?:\([^()]*\)[^()]*)?)\)", t[m.end():])]
    return dict(Case_No=own, Case_Kind=k, Case_Number=no, Case_Year=year, Case_Details=det[-1] if det else "",
                System_ID=sid[-1] if sid else "", Linked_Cases="; ".join(x for x in dict.fromkeys(linked) if x != own))


def build(rows, base, mingora):
    left = [r for r in rows if r[1] < 195]
    rest = [r for r in rows if r[1] >= 195]
    pet, res, pa, ra = [], [], [], []
    text = ws(" ".join(r[4] for r in left))
    details = ""
    if mingora:
        vs_x = next((r[1] for r in rest if r[1] > 340 and VS.match(f'{r[4]} ')), 385)
        for r in left:
            if re.match(r"^[A-Z][A-Za-z .()-]+/\s?[A-Z]", r[4]) and not re.search(r"\d/\d", r[4]):
                details = r[4]
                break
        for y, x0, _, _, t in rest:
            if abs(x0 - vs_x) < 12:
                t = VS.sub("", f"{t} ", count=1).strip()
            if not t or ADJOURN.search(t) or BY_COURT.fullmatch(t):
                continue
            side, adv = (pet, pa) if x0 < vs_x else (res, ra)
            open_bracket = adv and adv[-1].count("(") > adv[-1].count(")")
            if open_bracket:
                adv[-1] += " " + t
            elif t.startswith("(") and side:
                adv.append(t)
            else:
                side.append(BY_COURT.sub("", t))
        bare = lambda a: a[1:].strip()[:-1].strip() if re.fullmatch(r"\(.*\)", a.strip()) else a.strip("( ")
        pa, ra = [bare(a) for a in pa], [bare(a) for a in ra]
        seen_vs = bool(pet and res)
    else:
        # "V/S (AutoFixed)" jaisa note hatao; "A V/s B" ek hi line mein ho to teen lines bana do
        fixed = []
        for y, x0, x1, z, t in rest:
            m = re.match(r"^(.*?)\s*(?<![A-Za-z.]{1}[A-Z])V\s?/\s?[Ss]\.?(?=\s|$)(.*)$", t) if x0 < 415 else None
            if m:
                after = re.sub(r"^\s*[\[(].*[\])]\s*$", "", m.group(2)).strip()
                fixed += [(y - 1, x0, x1, z, m.group(1))] if m.group(1) else []
                fixed += [(y, x0, x1, z, "V/S")] + ([(y + 5, x0, x1, z, after)] if after else [])
            else:
                fixed.append((y, x0, x1, z, t))
        rest = fixed
        mid, right = [r for r in rest if r[1] < 415], [r for r in rest if r[1] >= 415]
        vs_y = next((r[0] for r in mid if VS.search(f" {BY_COURT.sub('', r[4])} ") and len(BY_COURT.sub("", r[4]).strip()) < 8), None)
        for y, _, _, _, t in mid:
            t = BY_COURT.sub("", t).strip()
            if not t or ADJOURN.search(t) or (y == vs_y):
                continue
            (pet if vs_y is not None and y < vs_y else res).append(t)
        if vs_y is None:
            pet, res = res, []
        line_y = next((r[0] for r in right if re.match(r"_{5,}", r[4])), None)
        res_y = next((r[0] for r in mid if vs_y is not None and r[0] > vs_y + 4 and not ADJOURN.search(r[4])
                      and not BY_COURT.fullmatch(r[4])), None)
        if line_y is None:                                  # D.I.Khan: lakeer nahi hoti, darmiyan mein khali jagah hoti hai
            for a, b in zip(right, right[1:]):
                if b[0] - a[0] > 18 and (res_y is None or b[0] < res_y):
                    res_y = b[0]
                    break
        for y, _, _, _, t in right:
            t = re.sub(r"_{3,}|\(?\b0?3\d{8,9}\b", "", t).strip(" .")
            if t:
                top = y < line_y if line_y is not None else (res_y is None or y < res_y - 4)
                (pa if top else ra).append(t)
        seen_vs = vs_y is not None
    f = case_fields(text)
    row = dict(base, Case_Text=text, **(f or dict(Case_No="", Case_Kind="", Case_Number=None, Case_Year=None,
                                                  Case_Details="", System_ID="", Linked_Cases="")))
    row["Case_Details"] = row["Case_Details"] or details
    row["Petitioner"], row["Respondent"] = ws(" ".join(pet)).strip(" ,"), ws(" ".join(res)).strip(" ,")
    row["Case_Title"] = f"{row['Petitioner']} Vs {row['Respondent']}" if row["Respondent"] else row["Petitioner"]
    row["Petitioner_Advocates"], row["Respondent_Advocates"] = parse_advocates(" ".join(pa) if not mingora else ",".join(pa)), \
        parse_advocates(" ".join(ra) if not mingora else ",".join(ra))
    row["Quality"] = "ok" if f and seen_vs and row["Petitioner"] and row["Respondent"] else "partial"
    return row


def parse_pdf(path):
    """-> dict(city, cases, pages, warnings)"""
    path = Path(path)
    warnings, cases, city, day = [], [], None, None
    court, judges, section, listing = None, [], "", "Hearing"
    try:
        doc = pymupdf.open(path)
    except Exception as e:
        raise ParseError(f"PDF khul nahi saki: {e}")
    with doc:
        pages = len(doc)
        ocr = not re.search(r"LIST", " ".join(doc[i].get_text() for i in range(min(2, pages))), re.I)
        for pno, page in enumerate(doc, 1):
            lines = split_serials(ocr_lines(page) if ocr else page_lines(page))
            head = " ".join(r[4] for r in lines if r[0] < 130)
            for key, name in BENCHES:
                if city is None and key in head.upper():
                    city = name
            flat = re.sub(r"\b(TH|ST|ND|RD)\b", "", head, flags=re.I)
            m, m2 = DATE2.search(head), DATE1.search(head) or DATE1.search(flat)
            try:
                d = datetime.strptime(m.group(1), "%d-%m-%Y") if m else \
                    datetime.strptime(f"{m2.group(1)} {m2.group(2)[:3]} {m2.group(3)}", "%d %b %Y") if m2 else None
            except ValueError:
                d = None
            if ocr and city is None and re.search(r"\b[SD]\.?\s?B\.? CAUSE LIST", head):
                city = "Mingora"                            # sirf Mingora "S.B / D.B CAUSE LIST" likhta hai
            if ocr and d is None and day is None:
                d = day_from_weekday(head, path.name)
            day = d or day
            if pno == 1 and NOT_HC.search(head):
                raise Skip(NOT_HC.search(head).group(0).title())
            if city is None or day is None:
                raise ParseError(f"p{pno}: bench ya date nahi mili: {head[:90]}")
            # Mingora ki tarah ka layout: "Vs" ek alag column mein, respondent us ke dayen
            mingora = city == "Mingora" or any(r[1] > 365 and VS.match(f"{r[4]} ") for r in lines)

            new_judges, body, header_end = [], [], 0
            for r in lines:
                y, x0, x1, size, t = r
                jm = re.search(r"\b(?:MR|MRS|MS)\.?\s*JUSTICE\b", t)
                if jm and y < 300 and size >= 9 and x0 > 100 and t.upper() == t or (jm and x0 > 100 and size >= 12):
                    new_judges += [p for p in re.split(r"\s*&\s*(?=M)|(?<=\w)\s+(?=MRS?\.\s*JUSTICE)", t[jm.start():]) if p.strip(" &")]
                    header_end = max(header_end, y)
                    continue
                c = COURT.search(t)
                if c and x0 > 400 and y < 300:
                    court = int(c.group(1))
                    header_end = max(header_end, y)
                    continue
                if SKIP.search(t) or (y < 30 and t.isdigit()) or (y > 870 and re.fullmatch(r'\d{1,3}/\d{1,3}', t)) or (y < 90 and re.search(r"HIGH COURT|LIST FOR|CAUSE ?LIST|^th$|^\d\d?/\d\d?/\d\d,", t, re.I)):
                    continue
                body.append(r)
            if new_judges:
                names = [match_judge(j) for j in new_judges]
                for (n, how), raw in zip(names, new_judges):
                    if how != "exact":
                        warnings.append(f"p{pno}: naya judge: {raw}")
                judges = [n if how == "exact" else re.sub(r"^.*?JUSTICE\s*", "", raw).strip(" ,&") for (n, how), raw in zip(names, new_judges)]
            if re.search(r"DELETED", head, re.I):
                listing, judges, court = "Deleted", [], None
            elif new_judges:
                listing = "Hearing"
            elif re.search(r"ADDITIONAL REGISTRAR", " ".join(r[4] for r in lines if r[0] < 200)):
                listing, judges, court = "Registrar", [], None

            if ocr and not judges and city != "Mingora":
                listing = "Deleted"                         # kaali patti par safed "DELETED CASES" OCR nahi parh pata
            # har serial apne neeche ki lines ka malik hai
            marks = [(r[0], r) for r in body if (SERIAL.match(r[4]) or ROMAN.match(r[4]))
                     and r[1] < (82 if mingora else 62) and r[2] - r[1] < 30]
            # kabhi court ki PDF mein serial chhapa hi nahi hota: aise case V/S se pakre jate hain
            ys, prev = [y for y, _ in marks], 0
            for v in [r for r in body if 180 < r[1] < 400 and len(r[4]) < 30 and VS.search(f" {BY_COURT.sub('', r[4])} ")]:
                if not any(prev < y <= v[0] + 12 for y in ys):
                    start = [r for r in body if r[1] < 130 and max(prev, v[0] - 60) < r[0] <= v[0] + 4 and CASE.match(r[4])]
                    if start:
                        marks.append((start[0][0], None))
                prev = v[0] + 12
            heads = [r for r in body if r[1] > 120 and r[3] >= 12.5 and SECTION.match(r[4]) and abs((r[1] + r[2]) / 2 - 306) < 70]
            used = {id(r) for _, r in marks if r} | {id(r) for r in heads}
            content = [r for r in body if id(r) not in used]
            events = sorted([(y - (10 if r else 4), 1, r) for y, r in marks] + [(r[0] - 1, 0, r) for r in heads], key=lambda e: (e[0], e[1]))
            for i, (y, what, r) in enumerate(events):
                end = events[i + 1][0] if i + 1 < len(events) else 1e9
                if what == 0:
                    section = r[4]
                    if "DELETED" in section:
                        listing, judges, court = "Deleted", [], None
                    continue
                rows = [c for c in content if y <= c[0] < end]
                left0 = min((c[1] for c in rows if c[1] < 195), default=0)
                connected = not mingora and city != "D.I.Khan" and left0 > 74
                base = dict(Date=day, City=city, Court_No=court, Judges=" & ".join(dict.fromkeys(judges)),
                            Judge_Source="pdf" if judges else "deleted list" if listing == "Deleted" else "",
                            Listing=listing, Section=section, Sr_No=None if r is None else roman(r[4]) if ROMAN.match(r[4]) else int(SERIAL.match(r[4]).group(1)),
                            Is_Connected=connected or bool(r and ROMAN.match(r[4])), Source_File=path.name, Page=pno)
                if rows:
                    cases.append(build(rows, base, mingora))
            first = events[0][0] if events else 1e9
            lost = [c for c in content if header_end < c[0] < first and c[0] < 850]
            if lost and not (events and cases):
                warnings.append(f"p{pno}: serial ke baghair: {' '.join(c[4] for c in lost)[:80]}")
            elif lost and cases and cases[-1]["Page"] == pno - 1 or lost and events and lost[0][0] > 130:
                txt = " ".join(c[4] for c in lost)
                if re.search(r"[A-Za-z]{3}", txt) and not ADJOURN.search(txt):
                    warnings.append(f"p{pno}: serial se pehle: {txt[:80]}")
    for c in cases:
        c["Case_Category"] = "Motion Case" if "MOTION" in c["Section"] else "Notice Case"
        c["Judge_Count"] = c["Judges"].count(" & ") + 1 if c["Judges"] else 0
    if ocr:
        last = {}
        for c in cases:
            key = (c["Judges"], c["Section"], c["Listing"])
            if c["Sr_No"] is None and city == "Mingora":    # OCR chhote hindse chhor deta hai, tarteeb se bhar do
                c["Sr_No"] = last.get(key, 0) + 1
            last[key] = c["Sr_No"] or last.get(key, 0)
            c["Quality"] = "ocr" if c["Quality"] == "ok" else "partial"
    return dict(city=city, date=day, ocr=ocr, cases=cases, pages=pages, warnings=warnings)
