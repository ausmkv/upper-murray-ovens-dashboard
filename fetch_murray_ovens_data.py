#!/usr/bin/env python3
"""
Hybrid live data fetcher for the Upper Murray & Ovens Water System Dashboard.
- Hourly river & channel flows: Victoria WMIS TELEM -> automatic BOM KISTERS fallback
- Reservoir storage volumes & 730-day history: BOM Water Data Online (KISTERS)
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests

WMIS_URL = "https://data.water.vic.gov.au/WMIS/cgi/webservice.exe"
BOM_URL = "https://www.bom.gov.au/waterdata/services"
OUT_FILE = Path(__file__).parent / "murray_ovens_data.json"

STORAGES = [
    {"id": "dartmouth", "station_no": "sp-o10298", "name": "Dartmouth Dam", "river": "Mitta Mitta River", "capacity_ml": 3856000, "arm": "murray"},
    {"id": "hume", "station_no": "sp-o10510", "name": "Lake Hume", "river": "River Murray", "capacity_ml": 3005000, "arm": "murray"},
    {"id": "mulwala", "station_no": "sp-o10814", "name": "Lake Mulwala", "river": "Yarrawonga Weir", "capacity_ml": 117500, "arm": "murray"},
    {"id": "buffalo", "station_no": "sp-o10109", "name": "Lake Buffalo", "river": "Buffalo River", "capacity_ml": 23504, "arm": "ovens"},
    {"id": "william_hovell", "station_no": "sp-o11590", "name": "Lake William Hovell", "river": "King River", "capacity_ml": 13690, "arm": "ovens"},
]

FLOW_GAUGES = [
    {"id": "jingellic", "wmis": "401201", "bom": "401201", "name": "Murray @ Jingellic", "arm": "murray"},
    {"id": "hinnomunjie", "wmis": "401203", "bom": "401203", "name": "Mitta @ Hinnomunjie", "arm": "murray"},
    {"id": "colemans", "wmis": "401211", "bom": "401211", "name": "Mitta @ Colemans", "arm": "murray"},
    {"id": "tallandoon", "wmis": "401204", "bom": "401204", "name": "Mitta @ Tallandoon", "arm": "murray"},
    {"id": "heywoods", "wmis": "409016", "bom": "409016", "name": "Murray @ Heywoods", "arm": "murray"},
    {"id": "kiewa", "wmis": "402205", "bom": "402205", "name": "Kiewa @ Bandiana", "arm": "murray"},
    {"id": "doctors_point", "wmis": "409017", "bom": "409017", "name": "Murray @ Doctors Pt", "arm": "murray"},
    {"id": "corowa", "wmis": "409002", "bom": "409002", "name": "Murray @ Corowa", "arm": "murray"},
    {"id": "yarrawonga_ds", "wmis": "409025", "bom": "409025", "name": "Murray @ Yarrawonga", "arm": "murray"},
    {"id": "yarrawonga_ch", "wmis": "409710", "bom": "409710", "name": "Yarrawonga Main Ch", "arm": "canal"},
    {"id": "mulwala_canal", "wmis": "409026", "bom": "409026", "name": "Mulwala Canal (NSW)", "arm": "canal"},
    {"id": "abbeyard", "wmis": "403222", "bom": "403222", "name": "Buffalo @ Abbeyard", "arm": "ovens"},
    {"id": "buffalo_ds", "wmis": "403220", "bom": "403220", "name": "Buffalo @ Buffalo", "arm": "ovens"},
    {"id": "cheshunt", "wmis": "403227", "bom": "403227", "name": "King @ Cheshunt", "arm": "ovens"},
    {"id": "myrtleford", "wmis": "403210", "bom": "403210", "name": "Ovens @ Myrtleford", "arm": "ovens"},
    {"id": "rocky_point", "wmis": "403230", "bom": "403230", "name": "Ovens @ Rocky Point", "arm": "ovens"},
    {"id": "docker_rd", "wmis": "403223", "bom": "403223", "name": "King @ Docker Rd", "arm": "ovens"},
    {"id": "peechelba", "wmis": "403241", "bom": "403241", "name": "Ovens @ Peechelba", "arm": "ovens"},
]

HEIGHT_GAUGES = [
    {
        "id": "wangaratta",
        "wmis": "403200",
        "bom": "403200",
        "name": "Ovens @ Wangaratta",
        "cease_to_flow_m": 7.15,
        "minor_m": 11.90,
        "moderate_m": 12.40,
        "major_m": 12.70,
    },
]


def fetch_wmis_flows(site_ids):
    """Batch query Victoria WMIS TELEM for latest ML/day flows."""
    payload = {
        "function": "get_latest_ts_values",
        "version": "2",
        "params": {
            "site_list": ",".join(site_ids),
            "datasource": "TELEM",
            "trace_list": [{"varfrom": "100.00", "varto": "141.00"}],
        },
    }
    results = {}
    try:
        r = requests.post(WMIS_URL, data=json.dumps(payload), headers={"Content-Type": "application/json"}, timeout=30)
        data = r.json()
        if data.get("error_num"):
            print(f"[WARN] WMIS error {data.get('error_num')}: {data.get('error_msg')}", file=sys.stderr)
        ret = data.get("return", {})
        if isinstance(ret, dict):
            for site, traces in ret.items():
                if not isinstance(traces, list) or not traces:
                    continue
                vals = traces[0].get("values") or []
                if vals and vals[0].get("v") not in (None, ""):
                    val = float(vals[0]["v"])
                    raw_t = str(vals[0].get("time", ""))
                    if len(raw_t) >= 12:
                        ts = f"{raw_t[0:4]}-{raw_t[4:6]}-{raw_t[6:8]}T{raw_t[8:10]}:{raw_t[10:12]}:00"
                    else:
                        ts = raw_t
                    results[str(site)] = {"flow_mld": round(val, 1), "timestamp": ts, "source": "WMIS TELEM"}
    except Exception as e:
        print(f"[WARN] WMIS batch error: {e}", file=sys.stderr)
    return results


def fetch_bom_latest_flow(station_no):
    """Fallback to BOM KISTERS Water Course Discharge (cumecs * 86.4 -> ML/day)."""
    try:
        ts_rows = requests.get(BOM_URL, params={
            "service": "kisters", "type": "queryServices", "request": "getTimeseriesList",
            "datasource": "0", "format": "json", "station_no": station_no,
            "parametertype_name": "Water Course Discharge",
            "returnfields": "ts_id,ts_name",
        }, timeout=25).json()
        if len(ts_rows) < 2:
            return None
        candidates = sorted(
            ts_rows[1:],
            key=lambda r: (0 if "DailyMean.24HR" in r[1] else 1 if "AsStored" in r[1] else 2)
        )
        start = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")
        for ts_id, ts_name in candidates[:5]:
            vals = requests.get(BOM_URL, params={
                "service": "kisters", "type": "queryServices", "request": "getTimeseriesValues",
                "datasource": "0", "format": "json", "ts_id": ts_id, "from": start,
            }, timeout=25).json()
            data_pts = vals[0].get("data", []) if vals else []
            valid = [p for p in data_pts if len(p) >= 2 and p[1] is not None]
            if valid:
                ts, cumecs = valid[-1][0], float(valid[-1][1])
                return {"flow_mld": round(cumecs * 86.4, 1), "timestamp": ts, "source": "BOM KISTERS"}
        return None
    except Exception as e:
        print(f"[WARN] BOM flow fallback failed for {station_no}: {e}", file=sys.stderr)
        return None


def fetch_bom_storage(storage_cfg):
    """Fetch latest Storage Volume + 730-day monthly history from BOM KISTERS."""
    st = storage_cfg["station_no"]
    ts_rows = requests.get(BOM_URL, params={
        "service": "kisters", "type": "queryServices", "request": "getTimeseriesList",
        "datasource": "0", "format": "json", "station_no": st,
        "parametertype_name": "Storage Volume",
        "returnfields": "ts_id,ts_name",
    }, timeout=25).json()
    if len(ts_rows) < 2:
        return None

    candidates = ts_rows[1:]
    start = (datetime.now(timezone.utc) - timedelta(days=730)).strftime("%Y-%m-%d")
    best_valid, chosen = None, None
    for ts_id, ts_name in candidates[:6]:
        if "Yearly" in ts_name or "Monthly" in ts_name:
            continue
        vals = requests.get(BOM_URL, params={
            "service": "kisters", "type": "queryServices", "request": "getTimeseriesValues",
            "datasource": "0", "format": "json", "ts_id": ts_id, "from": start,
        }, timeout=30).json()
        data_pts = vals[0].get("data", []) if vals else []
        valid = [(p[0], float(p[1])) for p in data_pts if len(p) >= 2 and p[1] is not None]
        if valid and (best_valid is None or valid[-1][0] > best_valid[-1][0]):
            best_valid, chosen = valid, (ts_id, ts_name)
    if not best_valid:
        return None
    valid = best_valid

    latest_ts, latest_ml = valid[-1]
    cap = storage_cfg["capacity_ml"]
    pct = round((latest_ml / cap) * 100, 1) if cap else 0.0

    # 7-day delta (% full and net ML/day)
    latest_dt = datetime.fromisoformat(latest_ts[:10])
    target_7d = (latest_dt - timedelta(days=7)).strftime("%Y-%m-%d")
    prior_7d = [v for ts_str, v in valid if ts_str[:10] <= target_7d]
    if prior_7d and cap:
        prev_ml = prior_7d[-1]
        delta_7d_pct = round(((latest_ml - prev_ml) / cap) * 100, 1)
        net_7d_mld = round((latest_ml - prev_ml) / 7.0, 1)
    else:
        delta_7d_pct, net_7d_mld = None, None

    # Monthly averages (% full) for rolling 12-month Current vs Prior Year
    monthly = {}
    for ts_str, v in valid:
        ym = ts_str[:7]
        monthly.setdefault(ym, []).append(v)
    monthly_pct = {ym: round((sum(vs) / len(vs) / cap) * 100, 1) if cap else 0.0 for ym, vs in monthly.items()}

    trend_12m = []
    cur_y, cur_m = latest_dt.year, latest_dt.month
    for offset in range(11, -1, -1):
        m = cur_m - offset
        y = cur_y
        while m <= 0:
            m += 12
            y -= 1
        ym_cur = f"{y:04d}-{m:02d}"
        ym_prev = f"{y - 1:04d}-{m:02d}"
        label = datetime(y, m, 1).strftime("%b")
        trend_12m.append({
            "label": label,
            "current_pct": monthly_pct.get(ym_cur),
            "prior_pct": monthly_pct.get(ym_prev),
        })

    return {
        **storage_cfg,
        "volume_ml": round(latest_ml, 1),
        "percent_full": pct,
        "delta_7d_pct": delta_7d_pct,
        "net_7d_mld": net_7d_mld,
        "timestamp": latest_ts,
        "ts_name": chosen[1],
        "trend_12m": trend_12m,
    }


def fetch_wmis_heights(site_ids):
    """Batch query Victoria WMIS TELEM for latest river height (m) and trend."""
    payload = {
        "function": "get_latest_ts_values",
        "version": "2",
        "params": {
            "site_list": ",".join(site_ids),
            "datasource": "TELEM",
            "trace_list": [{"varfrom": "100.00", "varto": "100.00"}],
        },
    }
    results = {}
    try:
        r = requests.post(WMIS_URL, data=json.dumps(payload), headers={"Content-Type": "application/json"}, timeout=30)
        ret = r.json().get("return", {})
        if isinstance(ret, dict):
            for site, traces in ret.items():
                if not isinstance(traces, list) or not traces:
                    continue
                vals = traces[0].get("values") or []
                if vals and vals[0].get("v") not in (None, ""):
                    raw_t = str(vals[0].get("time", ""))
                    ts = f"{raw_t[0:4]}-{raw_t[4:6]}-{raw_t[6:8]}T{raw_t[8:10]}:{raw_t[10:12]}:00" if len(raw_t) >= 12 else raw_t
                    results[str(site)] = {
                        "height_m": round(float(vals[0]["v"]), 2),
                        "trend": str(vals[0].get("trend", "0")),
                        "timestamp": ts,
                        "source": "WMIS TELEM",
                    }
    except Exception as e:
        print(f"[WARN] WMIS height error: {e}", file=sys.stderr)
    return results


def fetch_wmis_height_history(site_id, days=7):
    """Fetch live 7-day 2-hourly river height history (m) directly from WMIS TELEM."""
    now_dt = (datetime.now(timezone.utc) + timedelta(hours=11)).replace(minute=0, second=0, microsecond=0)
    start_str = (now_dt - timedelta(days=days)).strftime("%Y%m%d%H%M%S")
    end_str = now_dt.strftime("%Y%m%d%H%M%S")
    payload = {
        "function": "get_ts_traces",
        "version": "2",
        "params": {
            "site_list": str(site_id),
            "datasource": "TELEM",
            "varfrom": "100.00",
            "varto": "100.00",
            "start_time": start_str,
            "end_time": end_str,
            "data_type": "point",
            "interval": "hour",
            "multiplier": "2",
        },
    }
    try:
        r = requests.post(WMIS_URL, data=json.dumps(payload), headers={"Content-Type": "application/json"}, timeout=30)
        traces = r.json().get("return", {}).get("traces", [])
        if traces and traces[0].get("trace"):
            pts = []
            for p in traces[0]["trace"]:
                v = p.get("v")
                t = str(p.get("t", ""))
                if v not in (None, "") and float(v) > 0 and int(p.get("q", 0)) < 200 and len(t) >= 12:
                    ts = f"{t[0:4]}-{t[4:6]}-{t[6:8]} {t[8:10]}:{t[10:12]}"
                    pts.append({"t": ts, "h": round(float(v), 2)})
            return pts
    except Exception as e:
        print(f"[WARN] WMIS height history failed for {site_id}: {e}", file=sys.stderr)
    return []


def fetch_bom_height_history(station_no, days=7):
    """Fetch 7-day river height history (m) from BOM KISTERS Water Course Level."""
    try:
        ts_rows = requests.get(BOM_URL, params={
            "service": "kisters", "type": "queryServices", "request": "getTimeseriesList",
            "datasource": "0", "format": "json", "station_no": station_no,
            "parametertype_name": "Water Course Level",
            "returnfields": "ts_id,ts_name",
        }, timeout=25).json()
        if len(ts_rows) < 2:
            return []
        candidates = sorted(
            ts_rows[1:],
            key=lambda r: (0 if "AsStored" in r[1] else 1 if "DailyMean" in r[1] else 2)
        )
        start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
        for ts_id, _ in candidates[:4]:
            vals = requests.get(BOM_URL, params={
                "service": "kisters", "type": "queryServices", "request": "getTimeseriesValues",
                "datasource": "0", "format": "json", "ts_id": ts_id, "from": start,
            }, timeout=25).json()
            pts = vals[0].get("data", []) if vals else []
            valid = [{"t": p[0][:16].replace("T", " "), "h": round(float(p[1]), 2)} for p in pts if len(p) >= 2 and p[1] is not None]
            if valid:
                step = max(1, len(valid) // 48)
                return valid[::step] + ([valid[-1]] if valid[-1] != valid[::step][-1] else [])
    except Exception as e:
        print(f"[WARN] BOM height history failed for {station_no}: {e}", file=sys.stderr)
    return []


def main():
    print("Fetching WMIS TELEM hourly flows...")
    wmis_map = fetch_wmis_flows([g["wmis"] for g in FLOW_GAUGES])

    flows = {}
    for g in FLOW_GAUGES:
        rec = wmis_map.get(g["wmis"])
        if not rec:
            rec = fetch_bom_latest_flow(g["bom"])
        flows[g["id"]] = {
            "id": g["id"],
            "name": g["name"],
            "arm": g["arm"],
            "station_no": g["bom"],
            "flow_mld": rec["flow_mld"] if rec else None,
            "timestamp": rec["timestamp"] if rec else None,
            "source": rec["source"] if rec else "OFFLINE",
        }
        status = f"{rec['flow_mld']:>8.1f} ML/d ({rec['source']})" if rec else "OFFLINE"
        print(f"  [FLOW] {g['name']:<22} | {status}")

    print("\nFetching BOM KISTERS storages (730d)...")
    storages = {}
    for s in STORAGES:
        rec = fetch_bom_storage(s)
        if rec:
            storages[s["id"]] = rec
            print(f"  [STOR] {s['name']:<22} | {rec['volume_ml']:>10,.0f} ML ({rec['percent_full']:>5.1f}%) | {rec['timestamp'][:10]}")
        else:
            print(f"  [STOR] {s['name']:<22} | OFFLINE")

    print("\nFetching WMIS river heights & 7-day flood history...")
    h_map = fetch_wmis_heights([h["wmis"] for h in HEIGHT_GAUGES])
    heights = {}
    for h in HEIGHT_GAUGES:
        rec = h_map.get(h["wmis"])
        hist = fetch_wmis_height_history(h["wmis"], days=7) or fetch_bom_height_history(h["bom"], days=7)
        cur_h = rec["height_m"] if rec else (hist[-1]["h"] if hist else None)
        cur_ts = rec["timestamp"] if rec else (hist[-1]["t"] if hist else None)
        if cur_h is not None and cur_ts:
            cur_t_fmt = cur_ts[:16].replace("T", " ")
            if not hist or cur_t_fmt > hist[-1]["t"]:
                hist.append({"t": cur_t_fmt, "h": round(cur_h, 2)})
            elif cur_t_fmt == hist[-1]["t"]:
                hist[-1]["h"] = round(cur_h, 2)
        native_t = rec.get("trend") if rec else None
        if native_t in ("+", "-", "0"):
            calc_trend = native_t
        else:
            calc_trend = "0"
            if len(hist) >= 2:
                diff = hist[-1]["h"] - hist[-2]["h"]
                if diff >= 0.01:
                    calc_trend = "+"
                elif diff <= -0.01:
                    calc_trend = "-"
        heights[h["id"]] = {
            **h,
            "height_m": cur_h,
            "trend": calc_trend,
            "timestamp": cur_ts,
            "source": rec["source"] if rec else "BOM KISTERS",
            "history_7d": hist,
        }
        print(f"  [HGHT] {h['name']:<22} | {cur_h if cur_h is not None else 'OFFLINE'} m (Minor: {h['minor_m']} m)")

    output = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "storages": storages,
        "flows": flows,
        "heights": heights,
    }
    OUT_FILE.write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(f"\nSaved -> {OUT_FILE}")


if __name__ == "__main__":
    main()