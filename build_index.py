"""Build the Surplus Wire Closed-Lot Index (static) from the CC-BY GovAuctions GSA dataset.

Run:  python build_index.py            (uses gsa-surplus-snapshot.csv next to this file)
      python build_index.py --refresh  (re-download the CSV first, then build)

No scraping: the only network request is the published open dataset file.
"""
import csv, io, json, os, re, sys, collections, datetime, urllib.request, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
SNAP = os.path.join(HERE, "gsa-surplus-snapshot.csv")
OUT_DIR = os.path.join(HERE, "site")
DATA_URL = "https://raw.githubusercontent.com/benswork-space/us-government-surplus-dataset/main/us-gsa-surplus-auctions.csv"
ATTRIBUTION = "GovAuctions (https://govauctions.app), U.S. Government (GSA) Surplus Auction Dataset, CC-BY 4.0"

# Lot-type labels read from the lot title. Titles are short federal listings, so labels are coarse by design.
TYPES = [
    ("fiber optic / data cable", re.compile(r"\bfiber|cat ?[56]e?\b|ethernet|network cable|communication|panduit|trunk cable|interface cable|geophysical", re.I)),
    ("copper/aluminum reclaim", re.compile(r"\b(?:copper|aluminum)\b.*\b(?:wire|cable)|\b(?:wire|cable)\b.*\b(?:copper|aluminum)\b|scrap|residue", re.I)),
    ("building/power wire or cable", re.compile(r"\b(?:thhn|xhhw|thwn|mcm|kcmil|romex|tray cable|building wire|armored|power cable|control cable|bulk|conductors?)\b", re.I)),
    ("wire/cable, type unstated", re.compile(r"\b(?:wire|cables?|cabling)\b", re.I)),
]
EQUIPMENT = re.compile(
    r"\b(?:welder|welding|compressor|generator|furnace|machine|analyzer|dock(?:ing)?|thunderbolt|locks?|stripper|"
    r"smith|column|cybex|treadmill|exercise|printer|xerox|copier|copy|skid|trailer|crane|stays?|sheaves|"
    r"converter boxes?|laptop|converter|monitors?|cellphone|sensor|hdmi|steel cable|wire rop\w*|rack\w*)\b", re.I)


def classify(title):
    """Return a coarse lot-type label, or None when the title is not a wire/cable lot."""
    t = title or ""
    if EQUIPMENT.search(t) or not re.search(r"\b(?:wire|cables?|cabling|conductors?)\b", t, re.I):
        return None
    for label, rx in TYPES:
        if rx.search(t):
            return label
    return None


def refresh():
    req = urllib.request.Request(DATA_URL, headers={"User-Agent": "CincinnatusManagementLLC-index-build/1.0"})
    with urllib.request.urlopen(req, timeout=90) as r:
        b = r.read()
    with open(SNAP, "wb") as f:
        f.write(b)
    return b


def num(s):
    try:
        return float(re.sub(r"[^0-9.]", "", s or ""))
    except ValueError:
        return None


def main():
    src = refresh() if "--refresh" in sys.argv else open(SNAP, "rb").read()
    rows = list(csv.DictReader(io.StringIO(src.decode("utf-8", "replace"))))
    for r in rows:
        r["_bid"] = num(r.get("current_or_final_bid"))
        r["_bids"] = int(num(r.get("bid_count")) or 0)
        r["_sold"] = (r.get("sold") or "").strip().lower() == "true"
        r["_start"] = num(r.get("starting_bid"))
        r["_type"] = classify(r.get("title"))

    wire = [r for r in rows if r["_type"]]
    closed = sorted((r for r in wire if r["_sold"] and r["_bid"]), key=lambda r: -r["_bid"])
    # Headline statistics use only copper/aluminum reclaim and building/power lots: those are the lots
    # a Texas wire buyer actually bids on. Fiber/data and unstated lots stay in the table, labelled.
    CORE = {"copper/aluminum reclaim", "building/power wire or cable"}
    core = [r for r in closed if r["_type"] in CORE]
    bids_all = sorted(r["_bid"] for r in core)
    med = bids_all[len(bids_all) // 2] if bids_all else None
    p25 = bids_all[len(bids_all) // 4] if bids_all else None
    p75 = bids_all[(3 * len(bids_all)) // 4] if bids_all else None
    tx_core = sorted(r["_bid"] for r in core if (r.get("state") or "").strip().upper() == "TX")
    by_state = collections.Counter((r.get("state") or "?").strip().upper() for r in closed)
    by_month = collections.OrderedDict()
    for r in sorted(core, key=lambda r: r.get("ended_at") or ""):
        m = (r.get("ended_at") or "")[:7]
        by_month.setdefault(m, []).append(r["_bid"])
    by_type = collections.Counter(r["_type"] for r in closed)
    # Concentration: how much of the core sample is a single close date (it is, and the page must say so).
    by_day = collections.Counter((r.get("ended_at") or "")[:10] for r in core)
    top_days = by_day.most_common(3)
    top_day_share = (top_days[0][1] / len(core)) if core else 0
    # How lumpy the sample is: share of core lots that closed on the two busiest days, and how many
    # distinct months carry at least one core lot. The page must show both, because the flow is not monthly.
    two_day_share = (sum(n for _, n in top_days[:2]) / len(core)) if core else 0
    months_with_core = len(by_month)
    # Dataset date is read from the data, never typed in by hand.
    dataset_generated = max(((r.get("ended_at") or "")[:10] for r in rows), default="")

    lots = [{
        "t": r.get("title"), "st": (r.get("state") or "").strip().upper(), "city": r.get("city") or "",
        "bid": r["_bid"], "bids": r["_bids"], "start": r["_start"], "d": (r.get("ended_at") or "")[:10],
        "cond": r.get("condition") or "", "u": r.get("source_url"), "y": r["_type"],
    } for r in closed]

    meta = {
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "dataset_rows": len(rows), "dataset_generated": dataset_generated,
        "dataset_generated_basis": "latest ended_at in the source CSV (not a published file date)",
        "dataset_sha256_16": hashlib.sha256(src).hexdigest()[:16],
        "wire_lots_all": len(wire), "closed_with_bid": len(closed), "core_closed": len(core),
        "closed_tx": by_state.get("TX", 0), "core_closed_tx": len(tx_core),
        "median_bid": med, "p25": p25, "p75": p75, "median_tx": tx_core[len(tx_core) // 2] if tx_core else None,
        "with_starting_bid": sum(1 for r in core if r["_start"]),
        "date_min": min(((r.get("ended_at") or "")[:10] for r in core), default=""),
        "date_max": max(((r.get("ended_at") or "")[:10] for r in core), default=""),
        "by_state": by_state.most_common(12), "by_type": dict(by_type),
        "top_close_days": top_days, "top_day_share": round(top_day_share, 3),
        "top_two_day_share": round(two_day_share, 3), "months_with_core_lots": months_with_core,
        "by_month": {k: {"n": len(v), "median": sorted(v)[len(v) // 2]} for k, v in by_month.items()},
        "attribution": ATTRIBUTION, "source": DATA_URL,
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    js = "window.LOTS=" + json.dumps(lots, ensure_ascii=False, separators=(",", ":")) + ";\nwindow.META=" + json.dumps(meta, ensure_ascii=False) + ";\n"
    with open(os.path.join(OUT_DIR, "data.js"), "w", encoding="utf-8") as f:
        f.write(js)
    with open(os.path.join(OUT_DIR, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    print(json.dumps({k: meta[k] for k in ("dataset_rows", "wire_lots_all", "closed_with_bid", "core_closed", "core_closed_tx", "median_bid", "median_tx", "p25", "p75", "date_min", "date_max", "by_type")}))
    print("states:", by_state.most_common(6))
    return meta


if __name__ == "__main__":
    main()
