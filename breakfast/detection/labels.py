"""What the player said about the darts the detection reported (`labels.jsonl`, one row per correction), turned into numbers: how
often it was wrong, which mistakes it makes, how far off a corrected dart was and whether the wrong darts were flagged as uncertain.

Only corrected darts are in the file; a dart entered by hand that the detection never counted is a row with `unseen`. With
`darts.jsonl`, which has every counted dart, a dart that was not corrected counts as right and the shares are per counted dart.
Rows of an older version with `confirmed` (a tap on "this one is right") read as darts that were not corrected."""
import json
import math
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from breakfast.dartboard import SEGMENT_ORDER

R_OUT_MM = 170.0
MARGIN_BUCKETS = ((0.0, 1.0), (1.0, 2.0), (2.0, 4.0), (4.0, 1e9))      # mm to the nearest wire or ring


def read(path):
    """The rows of a labels file; a missing file or a damaged line gives fewer rows, never an error."""
    rows = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return [r for r in rows if isinstance(r, dict)]


def _split(field):
    """(number, multiplier) of a field name, (25, 1) and (25, 2) for the bulls, None for a miss or an unknown name."""
    field = (field or "").upper()
    if field == "25":
        return 25, 1
    if field == "50":
        return 25, 2
    if field[:1] in ("S", "D", "T") and field[1:].isdigit():
        return int(field[1:]), "SDT".index(field[0]) + 1
    return None


def mistake_kind(detected, corrected):
    """How a wrong field differs from the right one: the same number in another ring (`ring`), the next number on the board
    (`neighbour`), a bull against its surroundings (`bull`), a dart that was or was not on the board (`miss`), or `other`."""
    a, b = _split(detected), _split(corrected)
    if a is None or b is None:
        return "miss"
    if 25 in (a[0], b[0]):
        return "bull"
    if a[0] == b[0]:
        return "ring"
    i, j = SEGMENT_ORDER.index(a[0]), SEGMENT_ORDER.index(b[0])
    return "neighbour" if (i - j) % 20 in (1, 19) else "other"


def _mm(a, b):
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"]) * R_OUT_MM


def _spread(values):
    values = sorted(values)
    if not values:
        return None
    at = lambda q: values[min(len(values) - 1, int(q * len(values)))]
    return {"n": len(values), "mean": round(sum(values) / len(values), 2), "median": round(at(0.5), 2),
            "p90": round(at(0.9), 2), "max": round(values[-1], 2)}


def summarize(rows):
    """The numbers of a list of rows (see the module text). A row of a dart the detection never counted (`unseen`, entered by hand)
    is not a right or a wrong dart; it is only counted as `unseen`."""
    rows = [r for r in rows if not r.get("kind")]           # a bounce or a mark is a note, not a dart
    unseen = [r for r in rows if r.get("unseen")]
    rows = [r for r in rows if not r.get("unseen")]
    changed = [r for r in rows if r.get("corrected") != r.get("detected")]
    right = len(rows) - len(changed)
    wrong_ids = {id(r) for r in changed}

    def flagged(r):
        return bool((r.get("detection") or {}).get("uncertain"))

    offsets = [(_mm(r["detected_at"], r["corrected_at"]), r["corrected_at"]["x"] - r["detected_at"]["x"],
                r["corrected_at"]["y"] - r["detected_at"]["y"]) for r in rows
               if isinstance(r.get("detected_at"), dict) and isinstance(r.get("corrected_at"), dict)]
    margins = []
    for lo, hi in MARGIN_BUCKETS:
        inside = [r for r in rows if lo <= ((r.get("detection") or {}).get("margin", -1)) < hi]
        margins.append({"from_mm": lo, "to_mm": None if hi > 1e8 else hi, "looked_at": len(inside),
                        "wrong": sum(1 for r in inside if id(r) in wrong_ids)})
    cams = {}
    for r in rows:
        det = r.get("detection") or {}
        key = f"{det.get('agree', '?')}/{det.get('cams', '?')}"
        entry = cams.setdefault(key, {"looked_at": 0, "wrong": 0})
        entry["looked_at"] += 1
        entry["wrong"] += id(r) in wrong_ids
    return {
        "unseen": len(unseen), "looked_at": len(rows), "right": right, "wrong": len(changed),
        "wrong_share": round(len(changed) / len(rows), 3) if rows else None,
        "wrong_and_flagged": sum(1 for r in changed if flagged(r)),         # how many of the wrong darts the detection had flagged
        "mistakes": dict(Counter(mistake_kind(r["detected"], r["corrected"]) for r in changed)),
        "pairs": [{"detected": d, "corrected": c, "n": n} for (d, c), n in
                  Counter((r["detected"], r["corrected"]) for r in changed).most_common(10)],
        "offset_mm": _spread([o[0] for o in offsets]),
        "bias_mm": {"x": round(sum(o[1] for o in offsets) / len(offsets) * R_OUT_MM, 2),
                    "y": round(sum(o[2] for o in offsets) / len(offsets) * R_OUT_MM, 2)} if offsets else None,
        "by_margin": margins, "by_cameras": cams,
        "since": min((r["t"] for r in rows if r.get("t")), default=None),
    }


def _between(rows, start=None, end=None):
    """The rows written from `start` on and before `end` (ISO times, compared as text). A row without a time is older than any reset:
    it counts only when there is no start."""
    if start is None and end is None:
        return rows
    return [r for r in rows if (start is None or (r.get("t") or "") >= start) and (end is None or (r.get("t") or "") < end)]


def summary_of(path, darts_path=None, start=None, end=None):
    """The numbers of a labels file; with the log of the counted darts they are per counted dart: a dart that was not corrected
    counts as right, and the rows by distance to the wire count every dart in that distance. With `start` and `end` only the rows of
    that period count; a correction belongs to the period of its own time, also for a dart counted before it."""
    s = summarize(_between(read(path), start, end))
    if darts_path is not None:
        logged = _between(read(darts_path), start, end)
        s["darts"] = len(logged)
        s["right"] = max(0, len(logged) - s["wrong"])
        s["wrong_share"] = round(s["wrong"] / len(logged), 3) if logged else None
        for m in s["by_margin"]:
            hi = 1e9 if m["to_mm"] is None else m["to_mm"]
            m["darts"] = sum(1 for r in logged if m["from_mm"] <= ((r.get("detection") or {}).get("margin", -1)) < hi)
        s["since"] = min([t for t in (s["since"], *(r.get("t") for r in logged)) if t], default=None)
    return s


def reset_point(base):
    """When the counter since the last reset started (the end of the last row of `resets.jsonl`), None before the first reset."""
    rows = [r for r in read(Path(base) / "resets.jsonl") if r.get("end")]
    return rows[-1]["end"] if rows else None


def counters(base):
    """The two counters of the Board page: `total` over every dart, and `since_reset` from the last reset on (`start`, None before
    the first reset, when it equals the total)."""
    base = Path(base)
    total = summary_of(base / "labels.jsonl", base / "darts.jsonl")
    start = reset_point(base)
    since = total if start is None else summary_of(base / "labels.jsonl", base / "darts.jsonl", start=start)
    return {"total": total, "since_reset": {**since, "start": start}}


def reset_counter(base, now=None):
    """Start the counter since reset again: a row in `resets.jsonl` keeps the closed period (start, end and its numbers). Nothing in
    `darts.jsonl` or `labels.jsonl` changes. Returns the row."""
    base = Path(base)
    end = now or datetime.now().isoformat(timespec="seconds")
    start = reset_point(base)
    row = {"start": start, "end": end, "summary": summary_of(base / "labels.jsonl", base / "darts.jsonl", start=start, end=end)}
    base.mkdir(parents=True, exist_ok=True)
    with open(base / "resets.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
    return row


if __name__ == "__main__":
    print(json.dumps(summary_of(Path(sys.argv[1]) if len(sys.argv) > 1 else "labels.jsonl"), indent=1))
