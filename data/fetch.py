"""Download pinned source files, verify their sha256 and write per-state outlines.

Usage: python data/fetch.py [--only adm1|ac|pc_check]

Without --only it fetches every source that is not marked optional.
"""

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
# geoboundaries.org answers 403 to urllib's default agent.
USER_AGENT = "data-fetch/1.0"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(source: dict) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    target = RAW / source["filename"]
    expected = source["sha256"]
    if target.exists() and sha256_of(target) == expected:
        print(f"cached  {target.name} (sha256 ok)")
        return target

    partial = target.with_name(target.name + ".part")
    print(f"fetching {source['url']}")
    request = urllib.request.Request(source["url"], headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=120) as resp, partial.open("wb") as out:
            while chunk := resp.read(1 << 20):
                out.write(chunk)
    except (urllib.error.URLError, TimeoutError) as exc:
        partial.unlink(missing_ok=True)
        sys.exit(f"download failed for {source['url']}: {exc}")
    actual = sha256_of(partial)
    if actual != expected:
        partial.unlink()
        sys.exit(
            f"sha256 mismatch for {source['url']}\n  expected {expected}\n  got      {actual}\n"
            "Refusing to use it. Update data/sources.yaml only after checking the new file."
        )
    partial.replace(target)
    print(f"fetched {target.name} (sha256 ok)")
    return target


def write_outlines(adm1: Path, states: dict[str, dict]) -> None:
    features = json.loads(adm1.read_text())["features"]
    by_iso: dict[str, list[dict]] = {}
    for feature in features:
        by_iso.setdefault(feature["properties"].get("shapeISO"), []).append(feature)

    PROCESSED.mkdir(parents=True, exist_ok=True)
    for code, spec in states.items():
        matches = by_iso.get(spec["shape_iso"], [])
        if len(matches) != 1:
            sys.exit(f"expected exactly one feature with shapeISO={spec['shape_iso']}, found {len(matches)}")
        out = PROCESSED / f"{code}.geojson"
        out.write_text(json.dumps({"type": "FeatureCollection", "features": matches}))
        print(f"wrote   {out.relative_to(ROOT)} ({matches[0]['properties']['shapeName']})")


def fetch_source(source: dict) -> list[Path]:
    """A source is one file, or `files`: several that each have their own url, filename and sha256."""
    return [fetch(f) for f in source.get("files", [source])]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="fetch just this source (the only way to fetch an optional one)")
    args = parser.parse_args()
    sources = yaml.safe_load((DATA / "sources.yaml").read_text())["sources"]
    states = yaml.safe_load((ROOT / "config" / "app.yaml").read_text())["states"]
    if args.only and args.only not in sources:
        sys.exit(f"unknown source {args.only!r}; choose from {', '.join(sources)}")
    wanted = [args.only] if args.only else [k for k, v in sources.items() if not v.get("optional")]
    for name in wanted:
        files = fetch_source(sources[name])
        if name == "adm1":
            write_outlines(files[0], states)


if __name__ == "__main__":
    main()
