"""
Peshawar High Court ki roz ki cause lists: download -> parse -> data/peshawar/cases/YYYY-MM.parquet

    python scraper/update_peshawar.py                 website se nayi PDFs la kar
    python scraper/update_peshawar.py 2026-06 2026-07 purane mahine website se dobara (pehle se behtar saaf)
    python scraper/update_peshawar.py <folder> ...    pehle se mojood PDFs se

- Website ek hi page par paanchon benches ki PDFs deti hai: bench har PDF ke andar se parhi jati hai (City).
- Jo PDF pehle save ho chuki hai (pdf_log.csv) woh dobara nahi utarti.
- Kisi din ki nayi (revised) list aaye to purani ki jagah leti hai; supplementary list sath jurti hai.
- Jo PDF theek na parhi jaye woh save nahi hoti: rejected/ mein jati hai aur script fail (exit 1) hoti hai.
"""
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clean_peshawar import COLUMNS, OUT as DATA
from peshawar_parser import ParseError, Skip, parse_pdf

ROOT = Path(__file__).resolve().parent.parent
DOWNLOADS, REJECTED = ROOT / "downloads", ROOT / "rejected"
PDF_LOG, UPDATE_LOG = DATA.parent / "pdf_log.csv", DATA.parent / "update_log.csv"
LOG_COLUMNS = ["File", "Status", "City", "Date", "Cases", "Partial", "Note"]
BASE = "https://www.peshawarhighcourt.gov.pk"
PAGE = f"{BASE}/app/site/5/p/Full_Month_Causelist.html"
EXTRA = {"Abbottabad": "https://www.peshawarhcatd.gov.pk/APIS/get_datewise_causelists.php",
         "Bannu": "https://peshawarhcbannubench.gov.pk/APIS/get_datewise_causelists.php"}
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def uploaded(name):
    """File ke naam mein upload ka waqt hai: 2026_10_13_02_44_41_pm5708.pdf. Bench ki apni sites par nahi hota."""
    m = re.match(r"(\d{4}_\d\d_\d\d_\d\d_\d\d_\d\d_[ap]m)", name)
    return datetime.strptime(m.group(1), "%Y_%m_%d_%I_%M_%S_%p") if m else datetime.min


def read_log():
    return pd.read_csv(PDF_LOG, dtype=str).fillna("") if PDF_LOG.exists() else pd.DataFrame(columns=LOG_COLUMNS, dtype=str)


def download(known, months=None):
    import requests
    from bs4 import BeautifulSoup
    s = requests.Session()
    s.headers.update(HEADERS)
    now, links, problems = datetime.now(), {}, []
    near = {(now.year, now.month), ((now - timedelta(days=10)).year, (now - timedelta(days=10)).month),
            ((now + timedelta(days=5)).year, (now + timedelta(days=5)).month)}
    months = months or near
    found = 0
    for y, m in sorted(months):
        r = s.post(PAGE, data={"year": str(y), "month": f"{m:02d}", "btnSearch": "Search Causelist"}, timeout=60)
        r.raise_for_status()
        for a in BeautifulSoup(r.text, "html.parser").find_all("a", href=True):
            if ".pdf" in a["href"].lower():
                url = urljoin(BASE, a["href"])
                links[os.path.basename(url.split("?")[0])] = url
                found += 1
    if not found:
        raise SystemExit("[ALERT] Website ke page par ek bhi PDF nahi mili: shayad page badal gaya hai.")
    for bench, api in EXTRA.items():                        # yeh sirf madad ke liye hain: band hon to kaam nahi rukta
        try:
            for item in s.get(api, params={"page": 1, "limit": 10}, timeout=60).json().get("data", []):
                if item.get("path"):
                    url = urljoin(api, item["path"])
                    links.setdefault(f"{bench}_" + os.path.basename(url.split("?")[0]), url)
        except Exception as e:
            print(f"[NOTE] {bench} ki apni site se list nahi mili: {e}")
    DOWNLOADS.mkdir(exist_ok=True)
    new = []
    for name, url in links.items():
        if name in known:
            continue
        try:
            r = s.get(url, timeout=180)
            r.raise_for_status()
            if not r.content.startswith(b"%PDF"):
                raise ValueError("yeh PDF nahi")
            (DOWNLOADS / name).write_bytes(r.content)
            new.append(DOWNLOADS / name)
        except Exception as e:
            problems.append(name)
            print(f"[FAIL] {name}: {e}")
    print(f"Website par {len(links)} PDFs, nayi {len(new)}")
    return new, problems


def count_vs(path):
    """Alag program (pdftotext) se ginti, taa ke parser ki ghalti pakri jaye."""
    if not shutil.which("pdftotext"):
        return None
    t = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True).stdout.decode("utf8", "ignore")
    return len(re.findall(r"(?<![\w.])V\s?/?\s?[Ss]\.?(?![\w/])", t))


def read_one(path):
    try:
        r = parse_pdf(path)
        n = len(r["cases"])
        part = sum(c["Quality"] == "partial" for c in r["cases"])
        if not n:
            raise ParseError("koi case nahi mila")
        if part > max(3, n * 0.15):
            raise ParseError(f"{n} mein se {part} cases adhoore")
        vs = None if r["ocr"] else count_vs(path)
        if vs is not None and n < vs - max(3, vs * 0.03):
            raise ParseError(f"PDF mein {vs} cases hain, sirf {n} parhe gaye")
        return path, r, None
    except Skip as e:
        return path, None, ("skip", str(e))
    except Exception as e:
        return path, None, ("rejected", str(e)[:200])


def frame(cases, like=None):
    d = pd.DataFrame(cases).reindex(columns=COLUMNS)
    d["Date"] = pd.to_datetime(d["Date"]).astype("datetime64[us]")
    for c in ("Court_No", "Sr_No", "Case_Number", "Case_Year"):
        d[c] = pd.to_numeric(d[c], errors="coerce").astype("Int64")
    d["Judge_Count"] = d["Judge_Count"].astype("int64")
    for c in d.columns:
        if d[c].dtype == object or str(d[c].dtype) == "str":
            d[c] = d[c].fillna("").astype(str)
    return d.drop_duplicates()                              # kabhi PDF mein wohi page do dafa hota hai


def keys(d):
    return pd.MultiIndex.from_arrays([d["Listing"], d["Case_No"].where(d["Case_No"] != "", d["Case_Text"]), d["System_ID"]])


def merge(old, new):
    """Aik hi bench aur din: nayi list purani list ke aadhe se zyada cases rakhti ho to us ki jagah le legi."""
    stay = []
    for _, g in old.groupby("Source_File", sort=False):
        if g["Source_File"].iloc[0] == new["Source_File"].iloc[0]:
            continue
        if g["Source_File"].iloc[0] == "" and len(new) >= 0.8 * len(g):
            continue                                        # purani combined file ki rows ki jagah asal PDF
        cases = lambda d: d["Case_No"].where(d["Case_No"] != "", d["Case_Text"])
        if cases(g).isin(set(cases(new))).mean() < 0.5:
            stay.append(g)
    if not stay:
        return new
    stay = pd.concat(stay)
    return pd.concat([stay, new[~keys(new).isin(keys(stay))]])


def save(results):
    parts = {}
    for path, r, _ in sorted(results, key=lambda x: (uploaded(x[0].name), x[0].name)):
        d = frame(r["cases"])
        month = f"{r['date']:%Y-%m}"
        if month not in parts:
            p = DATA / f"{month}.parquet"
            old = pd.read_parquet(p) if p.exists() else d.iloc[0:0]
            parts[month] = {k: g for k, g in old.groupby(["City", "Date"], sort=False)}
        k = (r["city"], pd.Timestamp(r["date"]))
        have = parts[month].get(k)
        parts[month][k] = d if have is None else merge(have, d)
    for month, groups in parts.items():
        p = DATA / f"{month}.parquet"
        out = pd.concat(groups.values()).sort_values(["Date", "City", "Court_No"], kind="stable").reset_index(drop=True)
        out.to_parquet(p.with_suffix(".tmp"), compression="zstd", index=False)
        os.replace(p.with_suffix(".tmp"), p)
        print(f"[SAVE] {p.name}: {len(out):,} rows")


def write_update_log():
    """Har din har bench ke kitne cases: khali din foran nazar aate hain."""
    files = [p for p in sorted(DATA.glob("20??-??.parquet"))]
    d = pd.concat(pd.read_parquet(p, columns=["City", "Date"]) for p in files)
    t = d.groupby(["Date", "City"]).size().unstack(fill_value=0)
    t = t.reindex(pd.bdate_range(t.index.min(), t.index.max()).union(t.index), fill_value=0)
    t.index.name = "Date"
    t["Total"] = t.sum(axis=1)
    t.to_csv(UPDATE_LOG, date_format="%Y-%m-%d")


def main(args):
    months = {tuple(map(int, a.split("-"))) for a in args if re.fullmatch(r"20\d\d-\d\d", a)}
    folders = [a for a in args if not re.fullmatch(r"20\d\d-\d\d", a)]
    log, problems = read_log(), []
    known = set(log.loc[log["Status"] != "rejected", "File"])
    if folders:
        pdfs = [p for f in folders for p in sorted(Path(f).glob("*.pdf")) if p.name not in known]
    else:
        pdfs, problems = download(known, months)
    with ProcessPoolExecutor() as pool:
        done = list(pool.map(read_one, pdfs))
    good, rows = [x for x in done if x[1]], []
    for path, r, bad in done:
        if r:
            part = sum(c["Quality"] == "partial" for c in r["cases"])
            rows.append([path.name, "ok", r["city"], f"{r['date']:%Y-%m-%d}", str(len(r["cases"])), str(part), "ocr" if r["ocr"] else ""])
            print(f"[OK]   {path.name}: {r['city']} {r['date']:%d %b %Y}, {len(r['cases'])} cases")
        else:
            rows.append([path.name, bad[0], "", "", "", "", bad[1]])
            print(f"[{'CHHORI' if bad[0] == 'skip' else 'ROKA'}] {path.name}: {bad[1]}")
            if bad[0] == "rejected":
                REJECTED.mkdir(exist_ok=True)
                shutil.copy2(path, REJECTED / path.name)
    if good:
        save(good)
        write_update_log()
    if rows:
        new = pd.DataFrame(rows, columns=LOG_COLUMNS)
        log = pd.concat([log[~log["File"].isin(new["File"])], new]).sort_values("File")
        log.to_csv(PDF_LOG, index=False)
    roki = sum(1 for x in done if x[2] and x[2][0] == "rejected")
    print(f"\nPDFs: {len(pdfs)} | save: {len(good)} | roki gayin: {roki} | download fail: {len(problems)}")
    return 1 if roki or problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
