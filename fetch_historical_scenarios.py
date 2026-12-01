#!/usr/bin/env python3
"""One-off fetcher for real historical BOM KISTERS snapshots:
- wet_spring: 2022-10-14 (October 2022 flood peak)
- dry_summer: 2020-02-15 (Summer 2019-20 drought / irrigation draw)
Saves to murray_ovens_scenarios.json (committed once; not run hourly).
"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
import requests

from fetch_murray_ovens_data import BOM_URL, STORAGES, FLOW_GAUGES, HEIGHT_GAUGES

OUT_FILE = Path(__file__).parent / "murray_ovens_scenarios.json"

SCENARIOS = {
    "wet_spring": {"label": "Wet Spring · Oct 2022", "date": "2022-10-14"},
    "dry_summer": {"label": "Dry Summer · Feb 2020", "date": "2020-02-15"},
}


def bom_ts_list(station_no, param_name):
    try:
        rows = requests.get(
            BOM_URL,
            params={
                "service": "kisters", "type": "queryServices",
                "request": "getTimeseriesList", "datasource": "0", "format": "json",
                "station_no": station_no, "parametertype_name": param_name,
                "returnfields": "ts_id,ts_name",
            },
            timeout=25,
        ).json()
        return rows[1:] if len(rows) >= 2 else []
    except Exception:
        return []


def bom_ts_values(ts_id, start_date, end_date):
    try:
        vals = requests.get(
            BOM_URL,
            params={
                "service": "kisters", "type": "queryServices",
                "request": "getTimeseriesValues", "datasource": "0", "format": "json",
                "ts_id": ts_id, "from": start_date, "to": end_date,
            },
            timeout=30,
        ).json()
        pts = vals[0].get("data", []) if vals else []
        return [(p[0], float(p[1])) for p in pts if len(p) >= 2 and p[1] is not None]
    except Exception:
        return []


def fetch_storage_at(s_cfg, target_date):
    dt = datetime.fromisoformat(target_date)
    start = (dt - timedelta(days=730)).strftime("%Y-%m-%d")
    end = (dt + timedelta(days=1)).strftime("%Y-%m-%d")
    candidates = [r for r in bom_ts_list(s_cfg["station_no"], "Storage Volume") if "Yearly" not in r[1] and "Monthly" not in r[1]]
    best = None
    for ts_id, ts_name in candidates[:6]:
        valid = bom_ts_values(ts_id, start, end)
        if valid and (best is None or valid[-1][0] > best[0][-1][0]):
            best = (valid, ts_name)
    if not best:
        return None
    valid, ts_name = best
    latest_ts, latest_ml = valid[-1]
    cap = s_cfg["capacity_ml"]
    pct = round(latest_ml / cap * 100, 1) if cap else 0.0

    # 7-day delta
    target_7d = (dt - timedelta(days=7)).strftime("%Y-%m-%d")
    prior_7d = [v for ts_str, v in valid if ts_str[:10] <= target_7d]
    delta_7d = round((latest_ml - prior_7d[-1]) / cap * 100, 1) if (prior_7d and cap) else None
    net_7d = round((latest_ml - prior_7d[-1]) / 7.0, 1) if prior_7d else None

    # 12-month rolling monthly trend vs prior year
    monthly = {}
    for ts_str, v in valid:
        monthly.setdefault(ts_str[:7], []).append(v)
    monthly_pct = {ym: round((sum(vs) / len(vs)) / cap * 100, 1) for ym, vs in monthly.items()}
    trend_12m = []
    for offset in range(11, -1, -1):
        m = dt.month - offset
        y = dt.year
        while m <= 0:
            m += 12
            y -= 1
        trend_12m.append({
            "label": datetime(y, m, 1).strftime("%b"),
            "current_pct": monthly_pct.get(f"{y:04d}-{m:02d}"),
            "prior_pct": monthly_pct.get(f"{y - 1:04d}-{m:02d}"),
        })

    return {
        **s_cfg,
        "volume_ml": round(latest_ml, 1),
        "percent_full": pct,
        "delta_7d_pct": delta_7d,
        "net_7d_mld": net_7d,
        "timestamp": latest_ts,
        "ts_name": ts_name,
        "trend_12m": trend_12m,
    }


def fetch_flow_at(g_cfg, target_date):
    dt = datetime.fromisoformat(target_date)
    start = (dt - timedelta(days=3)).strftime("%Y-%m-%d")
    end = (dt + timedelta(days=1)).strftime("%Y-%m-%d")
    cands = sorted(
        bom_ts_list(g_cfg["bom"], "Water Course Discharge"),
        key=lambda r: 0 if "DailyMean.24HR" in r[1] else (1 if "AsStored" in r[1] else 2),
    )
    for ts_id, _ in cands[:4]:
        valid = bom_ts_values(ts_id, start, end)
        if valid:
            ts, cumecs = valid[-1]
            return {
                "id": g_cfg["id"], "name": g_cfg["name"], "arm": g_cfg["arm"],
                "station_no": g_cfg["bom"], "flow_mld": round(cumecs * 86.4, 1),
                "timestamp": ts, "source": "BOM KISTERS (Hist)",
            }
    return {
        "id": g_cfg["id"], "name": g_cfg["name"], "arm": g_cfg["arm"],
        "station_no": g_cfg["bom"], "flow_mld": None, "timestamp": None, "source": "OFFLINE",
    }


def fetch_height_at(h_cfg, target_date):
    dt = datetime.fromisoformat(target_date)
    start = (dt - timedelta(days=7)).strftime("%Y-%m-%d")
    end = (dt + timedelta(days=1)).strftime("%Y-%m-%d")
    cands = sorted(
        bom_ts_list(h_cfg["bom"], "Water Course Level"),
        key=lambda r: 0 if "AsStored" in r[1] else (1 if "DailyMean" in r[1] else 2),
    )
    hist = []
    for ts_id, _ in cands[:4]:
        valid = bom_ts_values(ts_id, start, end)
        if valid:
            pts = [{"t": ts[:16].replace("T", " "), "h": round(v, 2)} for ts, v in valid]
            step = max(1, len(pts) // 84)
            hist = pts[::step] + ([pts[-1]] if pts[-1] != pts[::step][-1] else [])
            break
    cur_h = hist[-1]["h"] if hist else None
    cur_ts = hist[-1]["t"] if hist else target_date
    trend = "0"
    if len(hist) >= 2:
        diff = hist[-1]["h"] - hist[-2]["h"]
        trend = "+" if diff >= 0.01 else ("-" if diff <= -0.01 else "0")
    return {
        **h_cfg,
        "height_m": cur_h,
        "trend": trend,
        "timestamp": cur_ts,
        "source": "BOM KISTERS (Hist)",
        "history_7d": hist,
    }


def main():
    out = {}
    for key, meta in SCENARIOS.items():
        d = meta["date"]
        print(f"\n=== Fetching {key} ({d}) ===")
        storages = {}
        for s in STORAGES:
            rec = fetch_storage_at(s, d)
            if rec:
                storages[s["id"]] = rec
                print(f"  STOR {s['name']:22} {rec['volume_ml']:10,.0f} ML ({rec['percent_full']:5.1f}%)")
            else:
                print(f"  STOR {s['name']:22} OFFLINE")
        flows = {}
        for g in FLOW_GAUGES:
            rec = fetch_flow_at(g, d)
            flows[g["id"]] = rec
            st = f"{rec['flow_mld']:9.1f} ML/d" if rec["flow_mld"] is not None else "OFFLINE"
            print(f"  FLOW {g['name']:22} {st}")
        heights = {}
        for h in HEIGHT_GAUGES:
            rec = fetch_height_at(h, d)
            heights[h["id"]] = rec
            print(f"  HGHT {h['name']:22} {rec['height_m']} m ({len(rec['history_7d'])} pts)")
        out[key] = {
            "label": meta["label"],
            "snapshot_date": d,
            "storages": storages,
            "flows": flows,
            "heights": heights,
        }
    OUT_FILE.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\n-> Saved {OUT_FILE}")


if __name__ == "__main__":
    main()