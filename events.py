from __future__ import annotations

import json
from typing import Any

import streamlit as st

from expedition_tokens import current_token, load_tokens, rotate_url
from repo_json import read_repo_json


def _optional_str(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        if isinstance(raw, float) and raw.is_integer():
            raw = int(raw)
        s = str(raw).strip()
        return s if s else None
    s = str(raw).strip()
    return s if s else None


def _first_header_str(row: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    """First non-empty value among possible JSON / sheet key spellings."""
    for k in keys:
        v = _optional_str(row.get(k))
        if v:
            return v
    return None


def _norm_header(raw: Any) -> str:
    return " ".join(str(raw).replace("\u00a0", " ").split()).lower()


BADGE_NAME_HEADERS: tuple[str, ...] = (
    "Badge",
    "Badges",
    "Badge name",
    "Badge names",
    "Badge(s)",
    "Badge title",
    "Badge titles",
    "Badge earned",
    "Badges earned",
)


def _badge_names_str(row: dict[str, Any]) -> str | None:
    """Badge title cell, matching sheet headers case/space-insensitively.

    Exact-header matching keeps this from picking up ``Badges issued``.
    """
    wanted = {_norm_header(h): i for i, h in enumerate(BADGE_NAME_HEADERS)}
    best: tuple[int, str] | None = None
    for key, value in row.items():
        rank = wanted.get(_norm_header(key))
        if rank is None:
            continue
        text = _optional_str(value)
        if text and (best is None or rank < best[0]):
            best = (rank, text)
    return best[1] if best else None


def _parse_badges_issued(raw: Any) -> bool | None:
    """Normalize JSON / sheet values to True (issued), False (not yet), or None (unknown)."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        if raw == 1:
            return True
        if raw == 0:
            return False
        return None
    if isinstance(raw, str):
        s = raw.strip().lower()
        if s in ("yes", "true", "1", "y", "issued"):
            return True
        if s in ("no", "false", "0", "n", "not yet", "not_yet", "pending"):
            return False
        if s == "":
            return None
    return None


def _workshops_from_value(raw: Any) -> list[str]:
    """Parse workshop name(s) from a sheet cell.

    Workshop titles often contain commas, so use ``;`` to separate multiple labs
    in one cell (e.g. two parallel tracks on the same day).
    """
    text = _optional_str(raw)
    if not text:
        return []
    if ";" in text:
        return [part.strip() for part in text.split(";") if part.strip()]
    return [text]


def _event_record_from_row(r: dict[str, Any]) -> dict[str, Any]:
    archived_raw = r.get("Archived", False)
    archived = archived_raw is True or str(archived_raw).lower() in ("true", "1", "yes")
    return {
        "final_url": r.get("Final URL") or None,
        "workshops": _workshops_from_value(
            _first_header_str(
                r,
                (
                    "Workshop",
                    "Workshops",
                    "workshop",
                    "workshops",
                    "Workshop name",
                    "workshop name",
                    "Lab",
                    "Lab name",
                    "Labs",
                    "Course",
                    "Course name",
                ),
            )
        ),
        "badges": _workshops_from_value(_badge_names_str(r)),
        "badges_issued": _parse_badges_issued(r.get("Badges issued")),
        "archived": archived,
        "event_date": _first_header_str(
            r,
            ("Event Date", "event_date", "Event date"),
        ),
        "issued_date": _first_header_str(
            r,
            (
                "Issued Date",
                "Issued date",
                "issued_date",
                "Date Issued",
                "date_issued",
                "IssuedDate",
            ),
        ),
        "sheet_event_name": "",
    }


def _unique_event_key(name: str, rec: dict[str, Any], used: set[str], index: int) -> str:
    """Dropdown / lookup key when multiple sheet rows share the same Event Name."""
    workshops = rec.get("workshops")
    suffix = ""
    if isinstance(workshops, list) and workshops:
        suffix = str(workshops[0]).strip()
    candidate = f"{name} — {suffix}" if suffix else f"{name} ({index + 1})"
    if candidate not in used:
        return candidate
    extra = 2
    while f"{candidate} ({extra})" in used:
        extra += 1
    return f"{candidate} ({extra})"


def load_event_records() -> dict[str, dict[str, Any]]:
    """Read events from events.json.

    Each value includes:
      - ``final_url``: str | None (trial signup link)
      - ``workshops``: list[str] — from optional sheet **Workshop** column
      - ``badges``: list[str] — from optional sheet **Badge** / **Badges** column
        (header matched case-insensitively; never ``Badges issued``)
      - ``badges_issued``: bool | None — True if badges sent, False if not yet, None if unset
      - ``archived``: bool — True if row came from the archive tab only (see Apps Script merge)
      - ``event_date``: str | None — optional, from sheet "Event Date"
      - ``issued_date``: str | None — optional, from sheet "Issued Date"
      - ``sheet_event_name``: str — Events sheet **Event Name** (may be shared by parallel labs)

    Duplicate **Event Name** rows (two labs, same city/date) stay as separate entries.
    The dropdown key is ``Event Name — first workshop`` so both trial URLs remain selectable.
    """
    try:
        data = json.loads(read_repo_json("events.json"))
        expedition_token = current_token(load_tokens())
        parsed: list[tuple[str, dict[str, Any]]] = []
        for r in data:
            name = r.get("Event Name")
            if not name:
                continue
            name = str(name).strip()
            if not name:
                continue
            rec = _event_record_from_row(r)
            rec["final_url"] = rotate_url(rec["final_url"], expedition_token)
            rec["sheet_event_name"] = name
            parsed.append((name, rec))

        counts: dict[str, int] = {}
        for name, _rec in parsed:
            counts[name] = counts.get(name, 0) + 1

        out: dict[str, dict[str, Any]] = {}
        used: set[str] = set()
        dup_index: dict[str, int] = {}
        for name, rec in parsed:
            if counts[name] == 1:
                key = name
            else:
                dup_index[name] = dup_index.get(name, 0)
                key = _unique_event_key(name, rec, used, dup_index[name])
                dup_index[name] += 1
            if key in used:
                key = _unique_event_key(name, rec, used, dup_index.get(name, 0))
            used.add(key)
            out[key] = rec
        return out
    except (json.JSONDecodeError, KeyError, TypeError):
        st.warning("Could not load events — check events.json for formatting errors.", icon="⚠️")
        return {}
    except FileNotFoundError:
        return {}


def load_events() -> dict[str, str | None]:
    """Active roster events only (excludes archive-tab-only rows).

    Used for Event Page (and optional ``?event=`` URL preselection). Archive-only events
    stay in ``events.json`` for Badge status but are not selectable here.
    """
    return {
        name: rec["final_url"]
        for name, rec in load_event_records().items()
        if not rec.get("archived")
    }


def event_badge_names(rec: dict[str, Any] | None) -> list[str]:
    """Badge titles for an event record (explicit Badge column, else workshops)."""
    if not rec:
        return []
    for key in ("badges", "workshops"):
        names = rec.get(key)
        if isinstance(names, list):
            out = [str(n).strip() for n in names if str(n).strip()]
            if out:
                return out
    return []


def load_event_workshops(event_name: str | None) -> list[str]:
    """Workshop name(s) from the Events sheet for ``event_name`` (may be empty)."""
    if not event_name or event_name == "None":
        return []
    rec = load_event_records().get(str(event_name).strip())
    if not rec:
        return []
    workshops = rec.get("workshops")
    if isinstance(workshops, list):
        return [str(w).strip() for w in workshops if str(w).strip()]
    return []
