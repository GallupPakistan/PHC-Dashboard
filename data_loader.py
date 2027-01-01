"""
Data loading for the PHC dashboard.

Saaf data data/peshawar/cases/*.parquet mein hai (roz scraper/update_peshawar.py isay barhata hai).
Streamlit Cloud ki 1 GB memory ki wajah se dashboard FIRST_YEAR se pehle ki files (2017-2023) nahi kholta.
Yahan sirf woh columns load hote hain jo app.py istemal karta hai, purane naamon ke sath.
"""
import re
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import streamlit as st

CASES = Path(__file__).resolve().parent / "data" / "peshawar" / "cases"


FIRST_YEAR = "2024"


def _split_names(raw, sep_pattern=r'&|,|/| and '):
    """Split a 'A & B & C' style string into a clean list of individual names."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    parts = re.split(sep_pattern, raw, flags=re.IGNORECASE)
    return [p.strip(' .,') for p in parts if p.strip(' .,')]


def data_version() -> tuple:
    """Kisi bhi mahine ki file badle to cache khud naya ban jata hai."""
    return tuple((p.name, p.stat().st_mtime) for p in sorted(CASES.glob("*.parquet")) if p.name >= FIRST_YEAR)


BENCHES = ["Peshawar", "Abbottabad", "Mingora", "Bannu", "D.I.Khan"]


@st.cache_resource(show_spinner="Loading case data...", max_entries=2)
def load_data(version: tuple, bench: str = "Peshawar") -> pd.DataFrame:
    """bench: BENCHES mein se ek, ya "All benches"."""
    keep = [("Listing", "=", "Hearing")] + ([("City", "=", bench)] if bench in BENCHES else [])
    # Arrow mein dictionary-encoded parhte hain: har naam memory mein ek hi dafa rehta hai
    text = ["Judges", "Case_Category", "Section", "Case_No", "Case_Title", "Petitioner_Advocates",
            "Respondent_Advocates", "Quality"]
    tables = []
    for name, _ in version:
        t = pq.read_table(CASES / name, columns=["Date", "City", "Court_No", "Judge_Count", "Sr_No", "Case_Text", "Listing"] + text,
                          filters=keep).drop_columns(["Listing"])
        case = pc.if_else(pc.equal(t["Case_No"], ""), t["Case_Text"], t["Case_No"])
        t = t.set_column(t.schema.get_field_index("Case_No"), "Case_No", case).drop_columns(["Case_Text"])
        # Mingora ki list par court number nahi hota, sirf D.B / S.B. Sab benches ikatthi hon to sheher ka naam sath.
        city, court = t["City"], pc.fill_null(pc.cast(t["Court_No"], pa.string()), "")
        court = pc.if_else(pc.and_(pc.equal(city, "Mingora"), pc.equal(court, "")),
                           pc.if_else(pc.greater(t["Judge_Count"], 1), "D.B", "S.B"), court)
        if bench not in BENCHES:
            court = pc.if_else(pc.or_(pc.equal(city, "Peshawar"), pc.equal(court, "")), court,
                               pc.binary_join_element_wise(pc.cast(city, pa.string()), court, " "))
        t = t.set_column(t.schema.get_field_index("Court_No"), "Court_No", pc.dictionary_encode(court))
        t = t.drop_columns(["City", "Judge_Count"])
        for c in text:
            col = pc.cast(t[c], pa.string())
            if c.endswith("Advocates"):
                col = pc.replace_substring(col, "; ", ", ")
            t = t.set_column(t.schema.get_field_index(c), c, pc.dictionary_encode(col))
        tables.append(t.replace_schema_metadata(None))
    df = pa.concat_tables(tables).unify_dictionaries().to_pandas()
    del tables
    pa.default_memory_pool().release_unused()
    df = df.rename(columns={"Date": "Hearing_Date", "Petitioner_Advocates": "Petitioner_Advocate"})
    for c in ("Sr_No",):
        df[c] = df[c].astype("Int64").astype("string").fillna("").astype(object).astype("category")
    df["Day"] = df["Hearing_Date"].dt.day_name().str.upper().astype(object).astype("category")
    df["Day_Norm"] = df["Day"]
    df["Year"] = df["Hearing_Date"].dt.year.astype(str).astype(object).astype("category")
    df["Needs_Review"] = (df.pop("Quality") == "partial").map({True: "Yes", False: "No"}).astype("category")
    return df


@st.cache_resource(show_spinner=False, max_entries=6)
def build_name_indexes(_df: pd.DataFrame, bench: str = "", version: tuple = ()) -> dict:
    """
    Precompute small, cheap-to-hold lookups derived from the raw Judges /
    Petitioner_Advocate / Respondent_Advocates string columns, once, without
    ever materializing a full per-row Python-list column across all 765K
    rows (see module docstring for why that mattered).

    The leading underscore on `_df` tells Streamlit not to hash the
    DataFrame itself when deciding whether to reuse the cache.

    Returns a dict with:
      - judge_names:     sorted list of unique judge names
      - judge_counts:    pd.Series, judge name -> case count (whole dataset)
      - advocate_names:  sorted list of unique advocate names (both sides)
      - advocate_counts: pd.Series, advocate name -> case count (whole dataset)
    """
    judge_counter: dict = {}
    advocate_counter: dict = {}

    for judges_raw, pet_raw, resp_raw in zip(
        _df["Judges"], _df["Petitioner_Advocate"], _df["Respondent_Advocates"]
    ):
        for j in _split_names(judges_raw, sep_pattern=r'&'):
            judge_counter[j] = judge_counter.get(j, 0) + 1
        for a in _split_names(pet_raw) + _split_names(resp_raw):
            advocate_counter[a] = advocate_counter.get(a, 0) + 1

    judge_counts = pd.Series(judge_counter, dtype="int64").sort_values(ascending=False)
    advocate_counts = pd.Series(advocate_counter, dtype="int64").sort_values(ascending=False)

    return {
        "judge_names": sorted(judge_counter.keys()),
        "judge_counts": judge_counts,
        "advocate_names": sorted(advocate_counter.keys()),
        "advocate_counts": advocate_counts,
    }


def judge_mask(judges_series: pd.Series, name: str) -> pd.Series:
    """Boolean mask over a Judges string column: True where `name` is one
    of the judges on the bench for that row. Computed on demand (no stored
    list column) - equivalent to the old `Judges_List.apply(lambda lst:
    name in lst)`, just without ever holding the split-out lists in memory
    beyond this one call."""
    return judges_series.apply(lambda x: name in _split_names(x, sep_pattern=r'&'))


@st.cache_data(show_spinner=False, max_entries=30, ttl=1800)
def filter_by_judge(_df: pd.DataFrame, name: str, bench: str = "", version: tuple = ()) -> pd.DataFrame:
    """Cached wrapper around judge_mask() for the full 765K-row df.

    Streamlit reruns the ENTIRE script top-to-bottom on every widget
    interaction anywhere in the app - st.tabs() does not lazily skip
    hidden tabs' code, so every tab's body runs on every rerun regardless
    of which tab is visible. Without caching, this row-wise regex-split
    .apply() over the full dataset was re-running on every single
    interaction anywhere in the app (not just when the judge picker
    itself changed), repeatedly allocating fresh temporary Python
    objects - the likely cause of the app getting OOM-killed a few
    minutes into a session. Cached on `name` so it only recomputes when
    the actual judge selection changes. Leading underscore on `_df`
    tells Streamlit not to hash the DataFrame itself (it's already
    stable/cached via load_data's cache_resource).

    max_entries=30 / ttl=1800 (30 min): st.cache_data has NO size limit or
    expiry by default, and this cache is process-wide - shared across every
    viewer's session, not per-user. With ~150+ distinct judges in the data,
    a session (or several concurrent viewers) clicking through many
    different judges would otherwise pile up that many full filtered
    DataFrame slices in memory with no eviction, which on its own is
    enough to exceed Streamlit Cloud's ~1GB cap after enough distinct
    judges get selected - this was the most likely cause of the app
    crashing after some minutes of active use rather than on cold start.
    max_entries makes Streamlit evict the least-recently-used entry once
    the 31st distinct judge is selected; ttl also expires any entry after
    30 minutes regardless, so idle/stale slices don't linger forever
    either. Tune max_entries up/down to trade off memory vs. how many
    distinct judges stay "hot" (instant, no recompute) at once."""
    return _df[judge_mask(_df["Judges"], name)]


def advocate_mask(pet_series: pd.Series, resp_series: pd.Series, name: str) -> pd.Series:
    """Boolean mask: True where `name` appears as a petitioner or
    respondent advocate on that row. Equivalent to the old
    `All_Advocates_List.apply(lambda lst: name in lst)`."""
    return pd.Series(
        [name in (_split_names(p) + _split_names(r)) for p, r in zip(pet_series, resp_series)],
        index=pet_series.index,
    )


def top_names(series_of_raw, sep_pattern=r'&|,|/| and ', top_n=10) -> pd.Series:
    """Value-counts of individual names extracted from a (typically already
    filtered, so small) Series of raw 'A & B & C' style strings. Intended
    for use on a filtered `fdf`, not the full 765K-row `df` - splitting on
    the fly is cheap at the size of a single court's or judge's cases."""
    counter: dict = {}
    for raw in series_of_raw:
        for name in _split_names(raw, sep_pattern=sep_pattern):
            counter[name] = counter.get(name, 0) + 1
    if not counter:
        return pd.Series(dtype="int64")
    return pd.Series(counter, dtype="int64").sort_values(ascending=False).head(top_n)


def unique_names(series_of_raw, sep_pattern=r'&|,|/| and ') -> set:
    """Flatten a (typically filtered/small) Series of raw 'A & B & C' style
    strings into a set of unique individual names."""
    out = set()
    for raw in series_of_raw:
        out.update(_split_names(raw, sep_pattern=sep_pattern))
    return out


def unique_flat(series_of_lists) -> set:
    """Flatten a pandas Series of lists into one set of unique values.
    Kept for backward compatibility with any lingering callers that still
    pass pre-split list columns."""
    out = set()
    for lst in series_of_lists:
        out.update(lst)
    return out
