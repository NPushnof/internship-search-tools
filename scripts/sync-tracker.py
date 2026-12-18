#!/usr/bin/env python3
"""One-way sync: local submitted-log.csv -> a tracker spreadsheet (e.g. a Google Sheet).

Computes an idempotent append/update plan. Does not write to Google itself.

Usage:
  1. Export the tracker tab as CSV or JSON (or save a read_range dump)
     and save it as-is. Do not reformat, clear, rename, re-sort, or
     delete anything in the sheet.
  2. python3 scripts/sync-tracker.py \\
       --sheet data/tracker-sheet.csv \\
       --log data/submitted-log.csv \\
       --old-tracker data/old-tracker.csv \\
       --out-dir out/sync-plan
  3. Apply the plan to the sheet (range + values per block).
     values may be a 2D array or "$file:/path.json" pointing at a 2D array.
     Send appends in the plan's contiguous blocks (already <=100 rows).
     Send each update as its per-row range (Status/Notes use G/H only).
  4. Re-dump the sheet and re-run this script. A synced sheet yields an empty
     plan (0 appends, 0 updates).

  Optional: --update-log writes progressed Status/Stage from the old tracker
  into submitted-log.csv (backs up to submitted-log.csv.bak-YYYY-MM-DD-sync).

Key: a real http(s) Link, else a job id drawn from the Link/Role, else
Company+Role+Date Applied (normalized). A conservative company+date+role-overlap
fallback avoids appending a duplicate when the sheet title is abbreviated or
says "Role not named".

Column mapping is by header name. Only columns that already exist on the sheet
are filled. Source-only columns are reported, not created. Updates fill empty
sheet cells and replace placeholder Links ("Application Link").

Status (col G): map progressed values (Interview / Next Steps, Assessment,
Offer, Rejected, Closed, Withdrawn) from submitted-log Status/Stage/Reply and
from the old tracker sheet (read-only dump). Rank: Applied < Interview /
Next Steps / Assessment < Offer; terminal Rejected/Closed/Withdrawn override
Applied. Never downgrade a sheet status already beyond Applied (never write
Applied over Interview). Never blank a cell.

Notes (col H): never overwrite a note written by hand; append local progress
facts only if they are missing. When the sheet is already progressed and its
note already mentions the screen/interview/assessment/outcome, leave it.

If the dump has no header and no rows, the plan writes the source header in
row 1 and appends data from row 2.
"""
from __future__ import annotations

import argparse, csv, json, re, shutil, sys
from collections import Counter, defaultdict
from pathlib import Path
import datetime as dt
import zoneinfo

DEFAULT_LOG = "data/submitted-log.csv"
DEFAULT_SHEET = "data/tracker-sheet.csv"
DEFAULT_OLD = "data/old-tracker.csv"
DEFAULT_OUT = "out/sync-plan"
SHEET_TITLE = "Tracker"
APPEND_BLOCK = 100
PLACEHOLDER_LINKS = frozenset({
    "", "application link", "link", "n/a", "na", "none", "-", "tbd",
})
SOURCE_HEADER = [
    "Company", "Role", "Term", "Date Applied", "Last Update", "Link",
    "Status", "Notes", "Reply", "Stage", "Resume Version", "Source", "Posted",
]

STATUS_CANON = {
    "applied": "Applied",
    "queued": "Queued",
    "interview": "Interview / Next Steps",
    "interview / next steps": "Interview / Next Steps",
    "next steps": "Interview / Next Steps",
    "phone screen": "Interview / Next Steps",
    "screen": "Interview / Next Steps",
    "assessment": "Assessment",
    "asm": "Assessment",
    "offer": "Offer",
    "rejected": "Rejected",
    "rejection": "Rejected",
    "closed": "Closed",
    "withdrawn": "Withdrawn",
}
# Applied < Interview/Assessment < Offer; terminals override Applied (and later stages).
STATUS_RANK = {
    "Queued": -1,
    "Applied": 0,
    "Interview / Next Steps": 1,
    "Assessment": 1,
    "Offer": 2,
    "Rejected": 10,
    "Closed": 10,
    "Withdrawn": 10,
}
PROGRESSED = {"Interview / Next Steps", "Assessment", "Offer", "Rejected", "Closed", "Withdrawn"}
TERMINAL = {"Rejected", "Closed", "Withdrawn"}
STAGE_FROM_STATUS = {
    "Interview / Next Steps": "screen",
    "Assessment": "asm",
    "Offer": "offer",
    "Rejected": "rejected",
    "Closed": "rejected",
    "Withdrawn": "withdrawn",
}
STATUS_FROM_STAGE = {
    "screen": "Interview / Next Steps",
    "asm": "Assessment",
    "interview": "Interview / Next Steps",
    "offer": "Offer",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
}
PROGRESS_NOTE_RE = re.compile(
    r"interview|phone screen|next[- ]step|assessment|predictive index|"
    r"criteria online|asvab|\bdisc\b|rejected|rejection|role (?:already )?filled|"
    r"not considered|withdrawn|offer\b",
    re.I,
)


def norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def is_real_link(s: str) -> bool:
    s = (s or "").strip()
    if not s or s.lower() in PLACEHOLDER_LINKS:
        return False
    return s.lower().startswith(("http://", "https://", "www."))


def norm_link(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"[?&](embed|utm_[a-z]+|source|ref|src)=[^&]*", "", s, flags=re.I)
    s = re.sub(r"/application(?=$|\?)", "", s)
    return s.lower().rstrip("/?")


def norm_date(s: str) -> str:
    s = (s or "").strip()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m:
        return f"{int(m.group(3)):04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2})$", s)
    if m:
        y = int(m.group(3))
        y += 2000 if y < 70 else 1900
        return f"{y:04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return s


def norm_company(s: str) -> str:
    s = norm_ws(s).lower().replace("&", " and ")
    s = re.sub(r"[.,]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+(inc|llc|ltd|co|corp|corporation|company)\s*$", "", s)
    return s.strip()


def norm_role(s: str) -> str:
    s = norm_ws(s)
    s = re.sub(
        r"\s*\((?:GH|Greenhouse|Ashby|Lever|Workable|Paylocity|JazzHR|"
        r"BambooHR|Rippling|Workday|iCIMS|SmartRecruiters|Breezy|Gem|"
        r"Teamtailor|Pinpoint|Greenhouse)?\s*[-#:]?\s*[A-Za-z0-9_-]+\)\s*$",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(r"\s*[-–—]?\s*(GH|REQ|Req|Job|#)\s*#?\s*[A-Za-z0-9_-]+\s*$", "", s)
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[.,/():;+\-–—]", " ", s)
    s = re.sub(r"\b(the|a|an|of|and|or|for|to|in|on|at)\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.replace("mechanical engineering", "me").replace("mechanical engineer", "me")
    s = s.replace("aerospace engineering", "ae").replace("aerospace engineer", "ae")
    return s


def job_ids(*texts: str) -> set[str]:
    ids: set[str] = set()
    for t in texts:
        t = t or ""
        for pat in (
            r"(?:GH|gh_jid|job_id)\s*[=:/\s-]*([0-9]{6,})",
            r"/jobs/([0-9]{6,})",
            r"Details/([0-9]{6,})",
            r"/jobs/([0-9]{5,}-[A-Za-z0-9-]+)",
            r"apply/([A-Za-z0-9]{8,})/",
            r"ashbyhq\.com/[^/]+/([0-9a-f-]{8,})",
        ):
            for mo in re.finditer(pat, t, re.I):
                ids.add(mo.group(1).lower())
    return ids


def col_letter(n: int) -> str:
    """1-based column index -> A, B, ... AA."""
    out = []
    while n:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


def a1(c1: int, r1: int, c2: int | None = None, r2: int | None = None) -> str:
    a = f"{col_letter(c1)}{r1}"
    if c2 is None or r2 is None or (c2, r2) == (c1, r1):
        return a
    return f"{a}:{col_letter(c2)}{r2}"


def pad(row: list, n: int) -> list[str]:
    row = list(row)
    if len(row) < n:
        row += [""] * (n - len(row))
    return ["" if c is None else str(c) for c in row[:n]]


def load_table(path: Path) -> list[list[str]]:
    """Load a 2D table from CSV, a JSON 2D array, or a read_range tool dump."""
    text = path.read_text(encoding="utf-8-sig")
    raw = text.lstrip("\ufeff").lstrip()
    if path.suffix.lower() == ".json" or raw.startswith("{") or raw.startswith("["):
        if raw.lstrip().startswith(("{", "[")):
            data = json.loads(raw, strict=False)
        else:
            i, j = text.find("{"), text.rfind("}")
            k, l = text.find("["), text.rfind("]")
            if i != -1 and (k == -1 or i < k):
                data = json.loads(text[i:j + 1], strict=False)
            elif k != -1:
                data = json.loads(text[k:l + 1], strict=False)
            else:
                raise ValueError(f"cannot parse JSON table: {path}")
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict) and "ranges" in data:
            rows = []
            for block in data["ranges"]:
                part = list(csv.reader((block.get("content") or "").splitlines()))
                rows.extend(part)
        elif isinstance(data, dict) and "values" in data:
            rows = data["values"]
        else:
            raise ValueError(f"unrecognized JSON table shape in {path}")
        width = max((len(x) for x in rows), default=0)
        return [pad(r, width) for r in rows]
    with path.open(newline="", encoding="utf-8-sig") as f:
        return [list(r) for r in csv.reader(f)]


def crd_key(row: list[str], ix: dict[str, int]) -> tuple:
    def g(name: str) -> str:
        i = ix.get(name)
        return row[i] if i is not None and i < len(row) else ""
    return (norm_company(g("Company")), norm_role(g("Role")), norm_date(g("Date Applied")))


def link_key(row: list[str], ix: dict[str, int]) -> str | None:
    i = ix.get("Link")
    val = row[i] if i is not None and i < len(row) else ""
    return norm_link(val) if is_real_link(val) else None


def role_named(s: str) -> bool:
    return "role not named" not in (s or "").lower()


def fuzzy_role_match(log_role: str, sheet_role: str) -> bool:
    if not role_named(sheet_role) or not role_named(log_role):
        return True
    a, b = set(norm_role(log_role).split()), set(norm_role(sheet_role).split())
    if not a or not b:
        return False
    if a <= b or b <= a:
        return True
    return (len(a & b) / len(a | b)) >= 0.6


def first_empty_row(rows: list[list[str]]) -> int:
    """1-based first spreadsheet row with no values. Header is row 1 if present."""
    last = 0
    for i, r in enumerate(rows, start=1):
        if any((c or "").strip() for c in r):
            last = i
    return last + 1 if last else 1


def canon_status(s: str) -> str:
    s = (s or "").strip()
    return STATUS_CANON.get(s.lower(), s)


def is_progressed(s: str) -> bool:
    return canon_status(s) in PROGRESSED


def status_rank(s: str) -> int:
    return STATUS_RANK.get(canon_status(s), 0)


def status_from_fields(status: str, stage: str = "", reply: str = "") -> str:
    """Best status implied by Status/Stage/Reply. Ignores Queued."""
    cands: list[str] = []
    cs = canon_status(status)
    if cs and cs != "Queued":
        cands.append(cs)
    stg = (stage or "").strip()
    mapped = STATUS_FROM_STAGE.get(stg.lower()) or (canon_status(stg) if is_progressed(stg) else "")
    if mapped:
        cands.append(mapped)
    rp = (reply or "").strip().lower()
    if rp and rp not in {"none", "n/a", "na", "-", "applied", ""}:
        if any(w in rp for w in ("reject", "not selected", "ineligible")):
            cands.append("Rejected")
        elif "offer" in rp:
            cands.append("Offer")
        elif any(w in rp for w in ("interview", "phone screen", "next step", "assessment", "screen")):
            cands.append("Interview / Next Steps")
    best, best_r = "Applied", -1
    for c in cands:
        r = status_rank(c)
        if r > best_r:
            best, best_r = c, r
    return best if best_r > 0 else "Applied"


def better_status(sheet: str, desired: str) -> str | None:
    """Value to write to Status, or None if the sheet cell must stay as-is."""
    desired = canon_status(desired)
    if not desired or desired == "Queued":
        return None
    if not (sheet or "").strip():
        return desired
    cur = canon_status(sheet)
    if cur == desired:
        return None
    # Never write Applied (or anything weaker) over a progressed sheet status.
    if is_progressed(cur) and status_rank(desired) <= status_rank(cur):
        return None
    if cur == "Applied" and is_progressed(desired):
        return desired
    if status_rank(desired) > status_rank(cur):
        return desired
    return None


def note_has_progress(note: str) -> bool:
    return bool(PROGRESS_NOTE_RE.search(note or ""))


def merge_notes(sheet_note: str, local_note: str, *, sheet_already_progressed: bool) -> str | None:
    """Append missing local facts. Never blank or replace a written note."""
    s, l = (sheet_note or "").strip(), (local_note or "").strip()
    if not l:
        return None
    if not s:
        return l
    if l in s:
        return None
    # Already progressed + the sheet note already describes the event:
    # treat as a hand-written rewrite; do not append the local form/confirm text.
    if sheet_already_progressed and note_has_progress(s):
        return None
    if s in l:
        # Local is a superset (typical: sheet has the apply note, old tracker
        # appended the next-step sentence). Add only the missing suffix.
        idx = l.find(s)
        suffix = (l[:idx] + l[idx + len(s):]).strip(" ;")
        # Prefer a clean trailing suffix when the sheet note is a prefix.
        if l.startswith(s):
            suffix = l[len(s):].strip(" ;")
        if not suffix or suffix in s:
            return None
        sep = "" if s.endswith((";", ".")) else ";"
        return f"{s}{sep} {suffix}"
    if not note_has_progress(l):
        return None
    # Distinct progress note (e.g. Aerotech: confirmation vs PI assessment).
    if note_has_progress(l) and not (sheet_already_progressed and note_has_progress(s)):
        sep = "" if s.endswith((";", ".")) else ";"
        merged = f"{s}{sep} {l}"
        return merged if merged != s else None
    return None


def getf(row: list[str], ix: dict[str, int], name: str) -> str:
    i = ix.get(name)
    return row[i] if i is not None and i < len(row) else ""


def row_keys(row: list[str], ix: dict[str, int]) -> list[tuple]:
    ks: list[tuple] = []
    lk = link_key(row, ix)
    if lk:
        ks.append(("link", lk))
    for jid in job_ids(getf(row, ix, "Link"), getf(row, ix, "Role"), getf(row, ix, "Notes")):
        ks.append(("jid", jid))
    ks.append(("crd", crd_key(row, ix)))
    ks.append(("cr", (norm_company(getf(row, ix, "Company")), norm_role(getf(row, ix, "Role")))))
    return ks


class RowIndex:
    def __init__(self, rows: list[list[str]], header: list[str]):
        self.rows = rows
        self.header = header
        self.ix = {h: i for i, h in enumerate(header)}
        self.by: dict[tuple, list[int]] = defaultdict(list)
        for i, r in enumerate(rows):
            for k in row_keys(pad(r, len(header)), self.ix):
                self.by[k].append(i)

    def find_all(self, row: list[str], ix: dict[str, int], used: set[int] | None = None) -> list[int]:
        hits: list[int] = []
        seen: set[int] = set()
        def add(i: int) -> None:
            if used is not None and i in used:
                return
            if i not in seen:
                seen.add(i)
                hits.append(i)
        for k in row_keys(row, ix):
            for i in self.by.get(k, []):
                add(i)
        if hits:
            return hits
        nc = norm_company(getf(row, ix, "Company"))
        nd = norm_date(getf(row, ix, "Date Applied"))
        lrole = getf(row, ix, "Role")
        for i, r in enumerate(self.rows):
            if used is not None and i in used:
                continue
            if norm_company(getf(r, self.ix, "Company")) != nc:
                continue
            if norm_date(getf(r, self.ix, "Date Applied")) != nd:
                continue
            if fuzzy_role_match(lrole, getf(r, self.ix, "Role")):
                add(i)
        return hits

    def find(self, row: list[str], ix: dict[str, int], used: set[int] | None = None) -> int | None:
        hits = self.find_all(row, ix, used)
        return hits[0] if hits else None

    def best_local(self, row: list[str], ix: dict[str, int]) -> tuple[str, str]:
        """Best status + note among every old-tracker match (skip Queued stubs)."""
        hits = self.find_all(row, ix)
        status, note = "Applied", ""
        for i in hits:
            o = self.rows[i]
            ost = status_from_fields(getf(o, self.ix, "Status"), getf(o, self.ix, "Stage"), getf(o, self.ix, "Reply"))
            onote = getf(o, self.ix, "Notes")
            if better_status(status, ost) or (not is_progressed(status) and is_progressed(ost)):
                status = ost
                if onote:
                    note = onote
            elif ost == status and onote and (not note or note in onote or (is_progressed(ost) and note_has_progress(onote) and not note_has_progress(note))):
                note = onote
        return status, note


def mapped_values(log_row: list[str], log_ix: dict[str, int], sheet_header: list[str],
                  status: str | None = None, notes: str | None = None) -> list[str]:
    out = []
    for h in sheet_header:
        if h == "Status" and status is not None:
            out.append(status)
            continue
        if h == "Notes" and notes is not None:
            out.append(notes)
            continue
        i = log_ix.get(h)
        out.append(log_row[i] if i is not None and i < len(log_row) else "")
    return out


def should_fill(sheet_val: str, log_val: str, header: str,
                sheet_already_progressed: bool = False) -> bool:
    if header == "Status":
        return better_status(sheet_val, log_val) is not None
    if header == "Notes":
        return merge_notes(sheet_val, log_val, sheet_already_progressed=sheet_already_progressed) is not None
    if (log_val or "") == (sheet_val or ""):
        return False
    if not (log_val or "").strip():
        return False
    if not (sheet_val or "").strip():
        return True
    if header == "Link" and not is_real_link(sheet_val) and is_real_link(log_val):
        return True
    return False


def fill_value(sheet_val: str, log_val: str, header: str,
               sheet_already_progressed: bool = False) -> str | None:
    if header == "Status":
        return better_status(sheet_val, log_val)
    if header == "Notes":
        return merge_notes(sheet_val, log_val, sheet_already_progressed=sheet_already_progressed)
    if should_fill(sheet_val, log_val, header, sheet_already_progressed):
        return log_val
    return None


def tight_update_range(sheet_header: list[str], changed: list[str], row_num: int, values: list) -> tuple[str, list]:
    """Prefer G/H-only (or a single cell) when only Status/Notes change."""
    idxs = [sheet_header.index(h) for h in changed]
    lo, hi = min(idxs), max(idxs)
    # If the span only covers Status/Notes (or a subset), write just that span.
    names = sheet_header[lo:hi + 1]
    if all(n in {"Status", "Notes"} for n in names):
        sliced = values[lo:hi + 1]
        return a1(lo + 1, row_num, hi + 1, row_num), sliced
    return a1(1, row_num, len(sheet_header), row_num), values


def plan(sheet_rows: list[list[str]], log_rows: list[list[str]],
         old_rows: list[list[str]] | None = None) -> dict:
    report = {
        "sheet_rows_before": 0,
        "sheet_header": [],
        "source_header": [],
        "columns_missing_from_sheet": [],
        "columns_missing_from_source": [],
        "appends": 0,
        "updates": 0,
        "update_cells": 0,
        "status_fixes": {},
        "first_empty_row": 1,
        "idempotent_empty": False,
        "unmatched_sheet_rows": 0,
        "notes": [],
    }

    log_header, log_data = (log_rows[0], log_rows[1:]) if log_rows else (SOURCE_HEADER, [])
    log_ix = {h: i for i, h in enumerate(log_header)}
    report["source_header"] = list(log_header)

    old_idx = None
    if old_rows:
        oh, od = old_rows[0], [pad(r, len(old_rows[0])) for r in old_rows[1:]]
        while od and not any((c or "").strip() for c in od[-1]):
            od.pop()
        old_idx = RowIndex(od, oh)
        report["notes"].append(f"old-tracker rows {len(od)}")

    empty_tab = not sheet_rows or not any((c or "").strip() for r in sheet_rows for c in r)
    if empty_tab:
        sheet_header = list(log_header)
        sheet_data: list[list[str]] = []
        header_write = True
        report["notes"].append("tab empty: plan writes source header in row 1")
    else:
        sheet_header = [h.strip() for h in sheet_rows[0]]
        while sheet_header and not sheet_header[-1]:
            sheet_header.pop()
        if not sheet_header:
            sheet_header = list(log_header)
        sheet_data = [pad(r, len(sheet_header)) for r in sheet_rows[1:]]
        while sheet_data and not any((c or "").strip() for c in sheet_data[-1]):
            sheet_data.pop()
        header_write = False

    report["sheet_header"] = list(sheet_header)
    report["sheet_rows_before"] = len(sheet_data)
    report["columns_missing_from_sheet"] = [h for h in log_header if h not in sheet_header]
    report["columns_missing_from_source"] = [h for h in sheet_header if h not in log_header]
    sheet_ix = {h: i for i, h in enumerate(sheet_header)}
    sheet_idx = RowIndex(sheet_data, sheet_header)

    def local_for(row: list[str], ix: dict[str, int]) -> tuple[str, str]:
        """Derived status + best local note (log/old-tracker)."""
        status = status_from_fields(getf(row, ix, "Status"), getf(row, ix, "Stage"), getf(row, ix, "Reply"))
        note = getf(row, ix, "Notes")
        if old_idx is not None:
            ost, onote = old_idx.best_local(row, ix)
            if better_status(status, ost) or (not is_progressed(status) and is_progressed(ost)):
                status = ost
            if onote and (not note or note in onote or (is_progressed(ost) and note_has_progress(onote) and not note_has_progress(note))):
                note = onote
        return status, note

    used: set[int] = set()

    def take_sheet(lr: list[str]) -> int | None:
        hit = sheet_idx.find(lr, log_ix, used)
        if hit is not None:
            used.add(hit)
        return hit

    append_values: list[list[str]] = []
    updates: list[dict] = []
    status_fixes: list[str] = []
    already_planned: set[int] = set()

    def add_update(si: int, sr: list[str], mapped: list[str], already_prog: bool) -> None:
        row_num = si + 2
        new_row: list = []
        changed: list[str] = []
        for h, sv, lv in zip(sheet_header, sr, mapped):
            fv = fill_value(sv, lv, h, already_prog)
            if fv is not None:
                new_row.append(fv)
                changed.append(h)
            else:
                new_row.append(None)
        if not changed:
            return
        cells, sliced = tight_update_range(sheet_header, changed, row_num, new_row)
        if "Status" in changed:
            status_fixes.append(fill_value(sr[sheet_ix["Status"]], mapped[sheet_ix["Status"]], "Status") or "")
        updates.append({
            "sheet": SHEET_TITLE,
            "row": row_num,
            "cells": cells,
            "values": [sliced],
            "fields": changed,
        })
        already_planned.add(si)

    for lr in log_data:
        lr = pad(lr, len(log_header))
        loc_status, loc_note = local_for(lr, log_ix)
        si = take_sheet(lr)
        if si is None:
            # On a new append, use promoted status + log notes, with old progress suffix merged in.
            append_note = getf(lr, log_ix, "Notes")
            if is_progressed(loc_status):
                append_note = merge_notes(append_note, loc_note, sheet_already_progressed=False) or loc_note or append_note
            mapped = mapped_values(lr, log_ix, sheet_header, status=loc_status, notes=append_note)
            append_values.append(mapped)
            continue
        sr = pad(sheet_data[si], len(sheet_header))
        already = is_progressed(getf(sr, sheet_ix, "Status"))
        # Notes merge only for progressed local status (never append apply-note suffixes onto Applied rows).
        note_for_update = loc_note if is_progressed(loc_status) else ""
        mapped = mapped_values(lr, log_ix, sheet_header, status=loc_status, notes=note_for_update)
        add_update(si, sr, mapped, already)

    # Audit every remaining sheet row against the old tracker (covers rows not in the log).
    if old_idx is not None:
        for si, sr in enumerate(sheet_data):
            if si in already_planned:
                continue
            loc_status, loc_note_all = old_idx.best_local(sr, sheet_ix)
            if loc_status == "Applied" and not old_idx.find_all(sr, sheet_ix):
                continue
            loc_note = loc_note_all if is_progressed(loc_status) else ""
            already = is_progressed(getf(sr, sheet_ix, "Status"))
            mapped = [""] * len(sheet_header)
            if "Status" in sheet_ix:
                mapped[sheet_ix["Status"]] = loc_status
            if "Notes" in sheet_ix:
                mapped[sheet_ix["Notes"]] = loc_note
            add_update(si, sr, mapped, already)

    start = 2 if header_write else first_empty_row([sheet_header] + sheet_data)
    report["first_empty_row"] = 1 if header_write else start
    report["appends"] = len(append_values)
    report["updates"] = len(updates)
    report["update_cells"] = sum(len(u["fields"]) for u in updates)
    report["status_fixes"] = dict(Counter(s for s in status_fixes if s))
    report["unmatched_sheet_rows"] = len(sheet_data) - len(used)
    report["idempotent_empty"] = report["appends"] == 0 and report["updates"] == 0 and not header_write

    blocks = []
    if header_write:
        blocks.append({
            "sheet": SHEET_TITLE,
            "cells": a1(1, 1, len(sheet_header), 1),
            "start_row": 1,
            "kind": "header",
            "values": [sheet_header],
        })
    for off in range(0, len(append_values), APPEND_BLOCK):
        chunk = append_values[off:off + APPEND_BLOCK]
        r1 = start + off
        r2 = r1 + len(chunk) - 1
        blocks.append({
            "sheet": SHEET_TITLE,
            "cells": a1(1, r1, len(sheet_header), r2),
            "start_row": r1,
            "kind": "append",
            "values": chunk,
        })

    return {
        "report": report,
        "appends": {"blocks": blocks, "rows": append_values, "start_row": start},
        "updates": {"updates": updates},
    }


def write_plan(result: dict, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    appends = result["appends"]
    updates = result["updates"]
    (out_dir / "report.json").write_text(json.dumps(result["report"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    append_plan = {"blocks": []}
    for i, b in enumerate(appends["blocks"], start=1):
        val_path = out_dir / f"append-block-{i:03d}-values.json"
        val_path.write_text(json.dumps(b["values"], ensure_ascii=False) + "\n", encoding="utf-8")
        rec = {k: v for k, v in b.items() if k != "values"}
        rec["values_file"] = str(val_path)
        rec["n_rows"] = len(b["values"])
        rec["n_cols"] = len(b["values"][0]) if b["values"] else 0
        append_plan["blocks"].append(rec)
    (out_dir / "appends.json").write_text(json.dumps(append_plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "appends-full.json").write_text(json.dumps(appends, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    upd_plan = {"updates": []}
    for i, u in enumerate(updates["updates"], start=1):
        val_path = out_dir / f"update-{i:03d}-values.json"
        val_path.write_text(json.dumps(u["values"], ensure_ascii=False) + "\n", encoding="utf-8")
        rec = {k: v for k, v in u.items() if k != "values"}
        rec["values_file"] = str(val_path)
        upd_plan["updates"].append(rec)
    (out_dir / "updates.json").write_text(json.dumps(upd_plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "updates-full.json").write_text(json.dumps(updates, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def promote_submitted_log(log_path: Path, old_rows: list[list[str]], backup_tag: str) -> dict:
    """Update submitted-log Status/Stage from progressed old-tracker rows. Backup first."""
    log_rows = load_table(log_path)
    if not log_rows:
        return {"updated": 0, "backup": None}
    header, data = log_rows[0], [pad(r, len(log_rows[0])) for r in log_rows[1:]]
    ix = {h: i for i, h in enumerate(header)}
    oh, od = old_rows[0], [pad(r, len(old_rows[0])) for r in old_rows[1:]]
    old_idx = RowIndex(od, oh)
    changed = []
    for i, r in enumerate(data):
        desired, _note = old_idx.best_local(r, ix)
        if not is_progressed(desired):
            continue
        cur = canon_status(getf(r, ix, "Status"))
        new_status = better_status(cur, desired) or (desired if cur == desired else None)
        # Always align Stage when Status is (or becomes) progressed.
        write_status = new_status or (desired if cur == desired else None)
        if write_status is None and is_progressed(cur):
            write_status = cur
        if not write_status:
            continue
        new_stage = STAGE_FROM_STATUS.get(write_status, getf(r, ix, "Stage"))
        status_same = getf(r, ix, "Status") == write_status
        stage_same = getf(r, ix, "Stage") == new_stage
        if status_same and stage_same:
            continue
        if "Status" in ix:
            r[ix["Status"]] = write_status
        if "Stage" in ix:
            r[ix["Stage"]] = new_stage
        # Bump Last Update only if it was empty; never blank.
        changed.append((i + 2, getf(r, ix, "Company"), write_status, new_stage))
        data[i] = r
    backup = None
    if changed:
        backup = log_path.with_name(log_path.name + f".bak-{backup_tag}")
        if not backup.exists():
            shutil.copy2(log_path, backup)
        with log_path.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([header] + data)
    return {"updated": len(changed), "backup": str(backup) if backup else None,
            "rows": [{"log_line": n, "company": c, "status": s, "stage": st} for n, c, s, st in changed]}


def summarize(report: dict) -> str:
    miss = report["columns_missing_from_sheet"]
    extra = report["columns_missing_from_source"]
    mismatch = []
    if miss:
        mismatch.append("source-only: " + ", ".join(miss))
    if extra:
        mismatch.append("sheet-only: " + ", ".join(extra))
    bits = [
        f"sheet_rows {report['sheet_rows_before']}",
        f"append {report['appends']}",
        f"update {report['updates']} cells {report['update_cells']}",
        f"status_fixes {report.get('status_fixes') or '{}'}",
        f"first_empty {report['first_empty_row']}",
        "plan empty ✓" if report["idempotent_empty"] else "plan nonempty",
    ]
    if mismatch:
        bits.append("col mismatch: " + "; ".join(mismatch))
    return " | ".join(bits)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="sync-tracker.py",
        description="Build an idempotent append/update plan from submitted-log.csv (and a read-only old-tracker dump) onto a dump of the Tracker Google Sheet. Does not write to the sheet itself; apply the plan with your spreadsheet tool.",
    )
    p.add_argument("--sheet", default=DEFAULT_SHEET, help="CSV or JSON dump of the current Tracker tab")
    p.add_argument("--log", default=DEFAULT_LOG, help="path to submitted-log.csv")
    p.add_argument("--old-tracker", default=DEFAULT_OLD,
                   help="read-only CSV/JSON dump of the old tracker sheet (Status/Notes source)")
    p.add_argument("--out-dir", default=DEFAULT_OUT, help="directory for plan JSON files")
    p.add_argument("--update-log", action="store_true",
                   help="promote submitted-log Status/Stage from the old tracker (backup first)")
    p.add_argument("--no-old-tracker", action="store_true", help="do not load --old-tracker")
    args = p.parse_args(argv)

    sheet_rows = load_table(Path(args.sheet))
    log_rows = load_table(Path(args.log))
    old_rows = None
    if not args.no_old_tracker and args.old_tracker and Path(args.old_tracker).exists():
        old_rows = load_table(Path(args.old_tracker))
    result = plan(sheet_rows, log_rows, old_rows)
    write_plan(result, Path(args.out_dir))
    print(summarize(result["report"]))
    if args.update_log:
        if old_rows is None:
            print("update-log skipped: no old-tracker dump")
        else:
            today = dt.datetime.now(zoneinfo.ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")
            info = promote_submitted_log(Path(args.log), old_rows, backup_tag=f"{today}-sync")
            print(f"log updated {info['updated']} backup {info['backup']}")
            for r in info["rows"]:
                print(f"  log line {r['log_line']}: {r['company']} -> {r['status']} / {r['stage']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
