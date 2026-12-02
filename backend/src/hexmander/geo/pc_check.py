"""Check each assembly constituency's PC_NO against an independent Lok Sabha outline file. A check only.

Usage (after `python data/fetch.py --only pc_check`): python -m hexmander.geo.pc_check

The outline file (ECI-derived, 2024) is not read by the app and is not shipped; its licence is not stated. For each
state the AC polygons are merged by PC_NO into derived PCs, every derived PC is matched to the file's PC with the best
IoU, and every AC whose area lies mostly in a different PC than its PC_NO says is listed.
"""

import json
import sys
from typing import Any

import geopandas as gpd
import yaml

from hexmander.config import get_settings
from hexmander.geo import constituencies

AREA_CRS = "EPSG:6933"  # equal area
MIN_SHARE = 0.5  # an AC is listed when more than this share of its area is in another PC


def check_state(acs: Any, pcs: Any, pc_state_name: str) -> dict[str, Any]:
    """acs: GeoDataFrame with AC_NO, AC_NAME, PC_NO, PC_NAME (equal-area CRS). pcs: the same CRS, with pc_no, pc_name."""
    ref = pcs.reset_index(drop=True)
    derived = acs.dissolve(by="PC_NO", as_index=False)
    matches = []
    for row in derived.itertuples():
        inter = ref.geometry.intersection(row.geometry).area
        iou = inter / (ref.geometry.area + row.geometry.area - inter)
        best = int(iou.idxmax())
        matches.append(
            {
                "pc_no": int(row.PC_NO),
                "name": row.PC_NAME,
                "ref_pc_no": int(ref.loc[best, "pc_no"]),
                "ref_name": ref.loc[best, "pc_name"],
                "iou": round(float(iou[best]), 4),
            }
        )
    ref_of = {m["pc_no"]: m["ref_pc_no"] for m in matches}
    duplicates = sorted({v for v in ref_of.values() if list(ref_of.values()).count(v) > 1})

    odd = []
    for ac in acs.itertuples():
        inter = ref.geometry.intersection(ac.geometry).area
        share = inter / ac.geometry.area
        best = int(share.idxmax())
        if int(ref.loc[best, "pc_no"]) != ref_of[int(ac.PC_NO)] and share[best] > MIN_SHARE:
            own = ref.index[ref["pc_no"] == ref_of[int(ac.PC_NO)]][0]
            odd.append(
                {
                    "ac_no": int(ac.AC_NO),
                    "ac_name": ac.AC_NAME,
                    "pc_no": int(ac.PC_NO),
                    "pc_name": ac.PC_NAME,
                    "ref_pc_no": int(ref.loc[best, "pc_no"]),
                    "ref_pc_name": ref.loc[best, "pc_name"],
                    "share_in_ref_pc": round(float(share[best]), 3),
                    "share_in_own_pc": round(float(share[own]), 3),
                }
            )
    return {"state": pc_state_name, "matches": matches, "ref_pcs_matched_twice": duplicates, "odd_acs": odd}


def with_overrides(acs: Any, overrides: list[dict[str, Any]]) -> Any:
    out = acs.copy()
    for item in overrides:
        out.loc[out["AC_NO"] == int(item["ac_no"]), "PC_NO"] = int(item["pc_no"])
    return out


def main() -> int:
    settings = get_settings()
    sources = yaml.safe_load((settings.data_dir / "sources.yaml").read_text())["sources"]
    ref_path = settings.data_dir / "raw" / sources["pc_check"]["filename"]
    if not ref_path.exists():
        print(f"{ref_path} is missing; run: python data/fetch.py --only pc_check", file=sys.stderr)
        return 2
    overrides = constituencies.load_overrides(settings.config_dir / "baseline.yaml")
    allacs = gpd.read_file(settings.data_dir / "raw" / constituencies.SHAPEFILE).to_crs(AREA_CRS)
    allpcs = gpd.read_file(ref_path).to_crs(AREA_CRS)
    report = []
    for state in settings.states.values():
        acs = allacs[allacs["ST_NAME"] == state.ac_state_name]
        pcs = allpcs[allpcs["st_name"] == state.ac_state_name]
        found = check_state(acs, pcs, state.ac_state_name)
        fixes = overrides.get(state.code, [])
        if fixes:
            found["with_overrides"] = check_state(with_overrides(acs, fixes), pcs, state.ac_state_name)
        report.append(found)
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
