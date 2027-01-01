"""
Peshawar cause list ki purani combined file -> saaf Parquet (purane saal saalana, aakhri saal mahine-war).

    python scraper/clean_peshawar.py path/to/cause_lists_combined_....cache.parquet   (ya .xlsx)

Chalane par data/peshawar/cases/ ki woh files dobara likhe jate hain jo source mein hain.
"""
import os
import re
import sys
from pathlib import Path

import pandas as pd

from peshawar_judges import one as match_judge

OUT = Path(__file__).resolve().parent.parent / "data" / "peshawar" / "cases"
COLUMNS = ["Date", "City", "Court_No", "Judges", "Judge_Count", "Judge_Source", "Listing", "Case_Category", "Section",
           "Sr_No", "Case_No", "Case_Kind", "Case_Number", "Case_Year", "Case_Details", "System_ID", "Linked_Cases",
           "Petitioner", "Respondent", "Case_Title", "Petitioner_Advocates", "Respondent_Advocates",
           "Quality", "Case_Text",
           "Source_File"]

KIND = r"[A-Za-z][A-Za-z. ]{0,18}?(?:\s?\((?:BA|BCA|TA|TBA|BBA|BAN|BCAN|SB|M|N|Civil)\))?\.?(?:\s+No\.?)?"
CASE = re.compile(rf"(?<![A-Za-z/])({KIND})\s*(\d{{1,6}})\s*(?:-\s*([A-Za-z]))?\s*/\s*((?:19|20)\d\d|\d\d)(?!\d)")
LEAD = re.compile(r"^(?:IR|CMs?|with|IR\s*\(N\)|\W)+\s+(?=[A-Z])", re.I)
CANON = {"wp": "W.P", "cm": "CM", "cr": "C.R", "crma": "Cr.M", "crm": "Cr.M", "crmba": "Cr.M(BA)", "crmbca": "Cr.M(BCA)",
         "crmta": "Cr.M(TA)", "crmtba": "Cr.M(TBA)", "crmbba": "Cr.M(BBA)", "crmban": "Cr.M(BAN)", "cra": "Cr.A",
         "crr": "Cr.R", "coc": "COC", "rfa": "RFA", "fao": "FAO", "fab": "FAB", "cmisc": "C.Misc", "crmisc": "Cr.Misc",
         "custref": "Cust. Ref", "taxref": "Tax Ref", "salestaxref": "Sales Tax Ref.", "laba": "Lab. A", "labr": "Lab. R",
         "cocases": "Co. Cases", "revinwp": "Rev in WP", "revwp": "Rev in WP", "revincr": "Rev. in CR",
         "revinrfa": "Rev. in RFA", "cmrest": "CM Rest", "cmcorr": "CM Corr", "cmta": "CM(TA)", "ehcra": "Eh.Cr.A",
         "ea": "E.A", "ep": "E.P", "exp": "Ex.P", "ica": "ICA", "osuitbank": "O Suit Bank", "earlyhearing": "Early Hearing"}
SYS_ID = re.compile(r"\((\d{5,6})\)")
VS = re.compile(r"\s+(?:v/?s\.?|versus)\s+", re.I)


def ws(t):
    return re.sub(r"\s+", " ", re.sub(r"_{2,}", " ", str(t))).strip()


def kind(k):
    norm = lambda x: re.sub(r"[^a-z]", "", re.sub(r"\bNo\b\.?", "", x).lower())
    k = re.sub(r"^(?:i+|IR|with|and|alongwith)\b[\s.]*", "", k.strip(), flags=re.I)
    if norm(k) in CANON:                              # "Rev in WP" khud ek qisam hai
        return CANON[norm(k)]
    k = re.sub(r"^.*\b(?:with|in|and|alongwith)\s+", "", k, flags=re.I)
    return CANON.get(norm(k), k.strip())


def full_year(y):
    y = int(y)
    return y if y > 99 else (2000 if y <= 30 else 1900) + y


def parse_case(raw):
    """-> (case_no, kind, number, year, details, system_id, linked_cases)"""
    t = ws(raw)
    sid = SYS_ID.findall(t)
    t2 = SYS_ID.sub(" ", t)
    main, linked = None, []
    for m in CASE.finditer(t2):
        k = kind(m.group(1))
        if re.sub(r"[^a-z]", "", k.lower()) not in CANON:
            continue
        if main:
            linked.append(f"{k} {int(m.group(2))}{'-' + m.group(3).upper() if m.group(3) else ''}/{full_year(m.group(4))}")
            continue
        inner = t2[:m.start()].count("(") > t2[:m.start()].count(")")      # bracket ke andar wala case asal nahi hota
        if not inner:
            main = (k, m)
    det = [d.strip() for d in re.findall(r"\(([A-Z][A-Za-z/ .&:-]*-[^()]*(?:\([^()]*\)[^()]*)?)\)", t2)]
    details = det[-1] if det else ""
    if not main:
        return "", "", None, None, details, sid[-1] if sid else "", ""
    k, m = main
    year = full_year(m.group(4))
    bench = f"-{m.group(3).upper()}" if m.group(3) else ""
    return f"{k} {int(m.group(2))}{bench}/{year}", k, int(m.group(2)), year, details, sid[-1] if sid else "", \
        "; ".join(x for x in dict.fromkeys(linked) if x != f"{k} {int(m.group(2))}{bench}/{year}")


def parse_title(raw):
    t = ws(SYS_ID.sub(" ", str(raw)))
    parts = VS.split(t)
    if len(parts) == 2 and all(re.search(r"[A-Za-z]{2}", p) for p in parts):
        return t, parts[0].strip(" ,."), parts[1].strip(" ,."), True
    return t, t if len(parts) == 1 else parts[0].strip(" ,."), " vs ".join(parts[1:]).strip(" ,."), False


OFFICES = [(r"\bW(?:rit)? ?Petition Branch\s*(?:AG\s*Office)?", "Writ Petition Branch AG Office"),
           (r"\bCr(?:iminal)?\.? ?Appeal Branch\s*(?:AG\s*Office)?", "Cr Appeal Branch AG Office"),
           (r"\bCivi?l? ?Appeal Branch\s*(?:AG\s*Office)?", "Civil Appeal Branch AG Office")]


def parse_advocates(raw):
    t = ws(raw)
    for rx, name in OFFICES:
        t = re.sub(rx, f",{name},", t, flags=re.I)
    t = re.sub(r"\s+(?=(?:Mr|Ms|Mrs|Miss)\b\.?\s+[A-Z])", ",", t)
    out = []
    for p in re.split(r"[,&/]| and ", t):
        p = re.sub(r"^(?:Mr|Ms|Mrs|Miss)\b\.?\s*", "", p.strip(" ,._")).strip(" ,._")
        if len(p) > 2 and not re.fullmatch(r"(?:Office|Branch|AG)", p, re.I):
            out.append(p)
    return "; ".join(dict.fromkeys(out))


def clean_section(s, category):
    """Section ke 44 naam zyada tar OCR jaisi ghaltiyan hain; qisam Case_Category se milti hai."""
    u = ws(s).upper()
    base = "MOTION CASES" if str(category).startswith("Motion") else "NOTICE CASES"
    for p in ("DEPUTY REGISTRAR", "URGENT", "SINE DIE", "OLD"):
        if p in u:
            return "DEPUTY REGISTRAR CASES" if p == "DEPUTY REGISTRAR" else f"{p} {base}"
    return base


def mapped(series, fn):
    return series.map({v: fn(v) for v in series.unique()})


def judges_for(d):
    def bench(v):
        if v.startswith("N/A"):
            return "", "deleted list"
        parts = [match_judge(p) for p in v.split("&")] if v else []
        if parts and all(s == "exact" for _, s in parts):
            return " & ".join(dict.fromkeys(n for n, _ in parts)), "pdf"
        return "", ""
    b = mapped(d["Judges_Raw"], bench)
    names, source = b.str[0], b.str[1].copy()
    known = names.where(source == "pdf")
    g = [d["Date"], d["Court_No"]]
    before, after = known.groupby(g).ffill(), known.groupby(g).bfill()
    fill = (source == "") & before.notna() & (before == after)
    return names.mask(fill, before).fillna(""), source.mask(fill, "neighbour")


def clean(src):
    d = src.copy()
    for c in d.columns:
        if str(d[c].dtype) == "category" or d[c].dtype == object or str(d[c].dtype) == "str":
            d[c] = d[c].astype(object).where(d[c].notna(), "").astype(str)
    d = d.rename(columns={"Judges": "Judges_Raw", "Hearing_Date": "Date_", "Case_No": "Case_Text_Raw",
                          "Case_Title": "Title_Raw"})
    if "Date_" not in d.columns:
        raise SystemExit("Pehle build_cache.py se .cache.parquet banayein, phir wahi file dein.")
    d = d.drop(columns=["Date"], errors="ignore").rename(columns={"Date_": "Date"})
    d["Date"] = pd.to_datetime(d["Date"]).astype("datetime64[us]")
    d = d[d["Date"].notna()].drop_duplicates().reset_index(drop=True)
    d["Court_No"] = pd.to_numeric(d["Court_No"], errors="coerce").astype("Int64")
    d["Judges"], d["Judge_Source"] = judges_for(d)
    d["Judge_Count"] = mapped(d["Judges"], lambda v: v.count(" & ") + 1 if v else 0).astype("int64")
    d["Listing"] = d["Judge_Source"].eq("deleted list").map({True: "Deleted", False: "Hearing"})
    d["Section"] = [clean_section(s, c) for s, c in zip(d["Section"], d["Case_Category"])]
    d["Sr_No"] = pd.to_numeric(d["Sr_No"], errors="coerce").round().astype("Int64")
    c = mapped(d["Case_Text_Raw"], parse_case)
    for i, name in enumerate(["Case_No", "Case_Kind", "Case_Number", "Case_Year", "Case_Details", "System_ID", "Linked_Cases"]):
        d[name] = c.str[i]
    for name in ("Case_Number", "Case_Year"):
        d[name] = pd.to_numeric(d[name], errors="coerce").astype("Int64")
    t = mapped(d["Title_Raw"], parse_title)
    d["Case_Title"], d["Petitioner"], d["Respondent"], ok_title = t.str[0], t.str[1], t.str[2], t.str[3].astype(bool)
    d["Petitioner_Advocates"] = mapped(d["Petitioner_Advocate"], parse_advocates)
    d["Respondent_Advocates"] = mapped(d["Respondent_Advocates"], parse_advocates)
    good = d["Case_No"].ne("") & ok_title
    d["Quality"] = good.map({True: "ok", False: "partial"})
    # Wohi System ID doosre din saaf chhapa ho to wahan se khali/bikhri hui cheezein bharte hain
    ref = d[good & d["System_ID"].ne("")]
    cols = ["Case_No", "Case_Kind", "Case_Number", "Case_Year", "Petitioner", "Respondent", "Case_Title"]
    share = ref.groupby("System_ID")["Case_No"].agg(lambda x: x.value_counts(normalize=True).iloc[0])
    sure = ref[ref["System_ID"].isin(share[share >= 0.9].index)]
    top = sure.groupby("System_ID")["Case_No"].agg(lambda x: x.value_counts().index[0])
    sure = sure[sure["Case_No"].eq(sure["System_ID"].map(top))].drop_duplicates("System_ID", keep="last").set_index("System_ID")
    fix = d["Quality"].eq("partial") & d["System_ID"].isin(sure.index) & \
        (d["Case_No"].eq("") | d["Case_No"].eq(d["System_ID"].map(top)))
    for col in cols:
        d.loc[fix, col] = d.loc[fix, "System_ID"].map(sure[col])
    d.loc[fix, "Quality"] = "repaired"
    d["Case_Text"] = d["Case_Text_Raw"].map(ws)
    d["City"], d["Source_File"] = "Peshawar", ""            # purani combined file sirf Peshawar ki principal seat ki hai
    return d[COLUMNS]


def main():
    src = pd.read_parquet(sys.argv[1])
    out = clean(src)
    OUT.mkdir(parents=True, exist_ok=True)
    # Guzre hue saal ab nahi badalte: har saal ki ek file. Aakhri saal mahine-war.
    last = out["Date"].dt.year.max()
    part = out["Date"].dt.strftime("%Y-%m").where(out["Date"].dt.year == last, out["Date"].dt.strftime("%Y"))
    for name, g in out.groupby(part):
        p = OUT / f"{name}.parquet"
        g.sort_values(["Date", "Court_No"], kind="stable").reset_index(drop=True).to_parquet(
            p.with_suffix(".tmp"), compression="zstd", index=False)
        os.replace(p.with_suffix(".tmp"), p)
    print(f"{len(src):,} -> {len(out):,} rows, {out['Date'].min():%d %b %Y} se {out['Date'].max():%d %b %Y}")


if __name__ == "__main__":
    main()
