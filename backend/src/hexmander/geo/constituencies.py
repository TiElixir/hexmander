"""Real constituencies of one state, read from the DataMeet assembly-constituency shapefile.

Only assembly constituencies (ACs) are loaded; a Lok Sabha seat (PC) is the set of ACs that carry its PC_NO. Never
key by name: two Bihar ACs share one (Kalyanpur, Pipra). Districts are numbered by their official number minus one.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import shapely
import yaml
from shapely.geometry.base import BaseGeometry

SHAPEFILE = "India_AC.shp"
PROJECTED_CRS = "EPSG:7755"  # India NSF Lambert conformal conic: distances stay true to about 1% across both states
_RESERVED = re.compile(r"\s*\((SC|ST)\)\s*$", re.IGNORECASE)


class DataError(Exception):
    pass


@dataclass(frozen=True)
class Constituency:
    number: int  # AC_NO
    name: str
    reserved: str | None  # "SC" or "ST" as the file writes it; the file is not consistent about it
    pc_no: int
    geometry: BaseGeometry  # lon/lat


@dataclass(frozen=True)
class StateConstituencies:
    acs: tuple[Constituency, ...]  # ordered by AC_NO, so index == number - 1
    pc_names: tuple[str, ...]  # index == PC_NO - 1
    pc_reserved: tuple[str | None, ...]
    pc_of_ac: tuple[int, ...]  # PC index of each AC
    overrides: tuple[dict[str, Any], ...] = ()  # corrections applied to PC_NO, for the plan log


def split_reserved(name: str) -> tuple[str, str | None]:
    base = _RESERVED.sub("", " ".join(name.split()))
    match = _RESERVED.search(" ".join(name.split()))
    return base, match.group(1).upper() if match else None


def pc_title(name: str) -> str:
    return " ".join(w.capitalize() for w in name.split())


def load_overrides(path: Path) -> dict[str, list[dict[str, Any]]]:
    """`pc_overrides` from the baseline config: {state code: [{ac_no, pc_no, evidence}]}."""
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text()) or {}
    return {code: list(items or []) for code, items in (raw.get("pc_overrides") or {}).items()}


def read_state(
    shapefile: Path,
    st_name: str,
    expected_acs: int,
    expected_pcs: int,
    overrides: list[dict[str, Any]] | None = None,
) -> StateConstituencies:
    frame = gpd.read_file(shapefile)
    rows = frame[frame["ST_NAME"] == st_name].sort_values("AC_NO")  # exact match: "UTTARAKHAND" is not Uttar Pradesh
    if len(rows) != expected_acs:
        raise DataError(f"{st_name}: expected {expected_acs} assembly constituencies, found {len(rows)}")
    numbers = [int(v) for v in rows["AC_NO"]]
    if numbers != list(range(1, expected_acs + 1)):
        raise DataError(f"{st_name}: AC_NO is not 1..{expected_acs} without gaps or repeats")
    if rows.geometry.isna().any() or rows.geometry.is_empty.any() or not rows.geometry.is_valid.all():
        raise DataError(f"{st_name}: an assembly constituency has a missing, empty or invalid geometry")

    pc_no = {int(a): int(p) for a, p in zip(rows["AC_NO"], rows["PC_NO"])}
    applied = []
    for item in overrides or []:
        ac, pc = int(item["ac_no"]), int(item["pc_no"])
        if ac not in pc_no:
            raise DataError(f"{st_name}: override for unknown AC {ac}")
        applied.append({"ac_no": ac, "was": pc_no[ac], "pc_no": pc, "evidence": str(item.get("evidence", "")).strip()})
        pc_no[ac] = pc
    if sorted(set(pc_no.values())) != list(range(1, expected_pcs + 1)):
        raise DataError(f"{st_name}: PC_NO is not 1..{expected_pcs} without gaps")

    pc_label: dict[int, set[str]] = {}
    for p, label in zip(rows["PC_NO"], rows["PC_NAME"]):
        pc_label.setdefault(int(p), set()).add(label.strip())
    pc_names, pc_reserved = [], []
    for p in range(1, expected_pcs + 1):
        labels = pc_label[p]
        if len(labels) != 1:
            raise DataError(f"{st_name}: PC_NO {p} has several names: {sorted(labels)}")
        base, reserved = split_reserved(next(iter(labels)))
        pc_names.append(pc_title(base))
        pc_reserved.append(reserved)

    acs = []
    for number, name, geometry in zip(rows["AC_NO"], rows["AC_NAME"], rows.geometry):
        base, reserved = split_reserved(name)
        if not base:
            raise DataError(f"{st_name}: AC {number} has no name")
        acs.append(Constituency(int(number), base, reserved, pc_no[int(number)], geometry))
    return StateConstituencies(tuple(acs), tuple(pc_names), tuple(pc_reserved), tuple(a.pc_no - 1 for a in acs), tuple(applied))


def project_polygons(geometries: list[BaseGeometry]) -> list[BaseGeometry]:
    return list(gpd.GeoSeries(geometries, crs="EPSG:4326").to_crs(PROJECTED_CRS))


def project_points(lat: list[float], lng: list[float]) -> Any:
    series = gpd.GeoSeries(shapely.points(list(zip(lng, lat))), crs="EPSG:4326").to_crs(PROJECTED_CRS)
    return shapely.get_coordinates(series.values)
