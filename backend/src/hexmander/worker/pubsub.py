"""Live snapshots of a run, through Redis.

Wire format of one frame (the Redis message and the WebSocket message are the same bytes):

    uint32 little-endian   L, the length of the header, a multiple of 4
    L bytes                UTF-8 JSON header, padded with spaces
    2 * n bytes            district of every hex, little-endian uint16, idx order (empty for a failed run)

The body starts at byte 4 + L, so a `Uint16Array` can be laid over it. Keys:

    run:{id}:live     pub/sub channel, every frame
    run:{id}:latest   the latest frame, with a TTL, for a client that joins late
    run:{id}:cancel   set to ask the run to stop
"""

import json
import struct
from typing import Any

import numpy as np
import redis
import redis.asyncio as aredis
from numpy.typing import NDArray

from hexmander.districting import metrics

LATEST_TTL_S = 3600
CANCEL_TTL_S = 86400
KIND_SNAPSHOT = "snapshot"
KIND_FINAL = "final"


def channel(run_id: int) -> str:
    return f"run:{run_id}:live"


def latest_key(run_id: int) -> str:
    return f"run:{run_id}:latest"


def cancel_key(run_id: int) -> str:
    return f"run:{run_id}:cancel"


def encode_frame(header: dict[str, Any], assignment: NDArray[np.integer] | None) -> bytes:
    raw = json.dumps(header, separators=(",", ":"), allow_nan=False).encode()
    raw += b" " * (-len(raw) % 4)
    body = b"" if assignment is None else np.ascontiguousarray(assignment, dtype="<u2").tobytes()
    return struct.pack("<I", len(raw)) + raw + body


def decode_frame(data: bytes) -> tuple[dict[str, Any], NDArray[np.uint16]]:
    (length,) = struct.unpack_from("<I", data, 0)
    if length % 4 or 4 + length > len(data) or (len(data) - 4 - length) % 2:
        raise ValueError("malformed frame")
    header = json.loads(data[4 : 4 + length])
    return header, np.frombuffer(data, dtype="<u2", offset=4 + length)


def frame_kind(data: bytes) -> str:
    return decode_header(data).get("kind", "")


def decode_header(data: bytes) -> dict[str, Any]:
    (length,) = struct.unpack_from("<I", data, 0)
    return json.loads(data[4 : 4 + length])


class Publisher:
    """Synchronous, for the child process that runs the optimiser."""

    def __init__(self, url: str) -> None:
        self.redis = redis.Redis.from_url(url)

    def publish(self, run_id: int, frame: bytes) -> None:
        pipe = self.redis.pipeline(transaction=False)
        pipe.set(latest_key(run_id), frame, ex=LATEST_TTL_S)
        pipe.publish(channel(run_id), frame)
        pipe.execute()

    def cancelled(self, run_id: int) -> bool:
        return bool(self.redis.exists(cancel_key(run_id)))

    def close(self) -> None:
        self.redis.close()


async def publish_final(url: str, run_id: int, frame: bytes) -> None:
    client = aredis.Redis.from_url(url)
    try:
        await client.set(latest_key(run_id), frame, ex=LATEST_TTL_S)
        await client.publish(channel(run_id), frame)
    finally:
        await client.aclose()


async def request_cancel(client: aredis.Redis, run_id: int) -> None:
    await client.set(cancel_key(run_id), "1", ex=CANCEL_TTL_S)


def votes_block(nda: NDArray[np.floating], india: NDArray[np.floating]) -> dict[str, Any]:
    """Per-district votes for a header. The winner and margin come from the unrounded sums, so a near tie is decided
    as the server decides it and the rounded votes are only for display."""
    return {
        "nda": np.round(nda, 2).tolist(),
        "india": np.round(india, 2).tolist(),
        "winner": metrics.winners(nda, india),
        "margin": np.round(metrics.margins(nda, india), 6).tolist(),
    }


HEADER_METRICS = ("vote_share", "efficiency_gap", "mean_median", "competitive_seats", "seats_votes", "compactness", "reserved")


def stored_header_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    """The `metrics` block of a header, taken from the metrics stored with a frame (same keys and shapes as the block a
    live snapshot carries)."""
    return {k: metrics[k] for k in HEADER_METRICS if k in metrics}


def stored_frame(
    run_id: int,
    status: str,
    metrics: dict[str, Any],
    blob: bytes | None,
    kind: str = KIND_FINAL,
    extra: dict[str, Any] | None = None,
) -> bytes:
    """A stored frame (or the stored final plan of a run) as one wire frame, built from what is in `run_results`: the
    header of a live frame, so a client decodes a replayed frame with the code that decodes a live one. `blob` is the
    compressed assignment; None is a run that has no plan (a failed run), whose header carries the error."""
    from hexmander.districting import store  # not at import: store does not need Redis

    header: dict[str, Any] = {"v": 1, "kind": kind, "status": status, "run_id": run_id, **(extra or {})}
    if blob is None:
        header["error"] = metrics.get("error")
        return encode_frame(header, None)
    info = metrics["run"]
    header.update(
        n=len(store.unpack_assignment(blob)),
        districts=len(metrics["districts"]["population"]),
        base_districts=info.get("base_seats"),
        new_seats=info.get("new_seats", 0),
        parents=info.get("parents", []),
        steps=info["steps"],
        step=info.get("steps_done", info["step"]),
        objective=info["objective"],
        objective_value=info["objective_value"],
        seats=metrics["seats"],
        metrics=stored_header_metrics(metrics),
        best_objective_value=info["objective_value"],
        best_efficiency_gap=metrics.get("efficiency_gap"),
        best_mean_median=metrics.get("mean_median"),
        initial_seats=info["initial_seats"],
        feasible=info["feasible"],
        note=info.get("note"),
        stopped_by_time=info.get("stopped_by_time", False),
        repair=info.get("repair"),
        out_of_tolerance=[f["district"] for f in info["failing"]],
        max_deviation=metrics["population"]["max_deviation"],
        min_deviation=metrics["population"]["min_deviation"],
        per_district={
            "population": np.round(metrics["districts"]["population"]).astype(np.int64).tolist(),
            **votes_block(np.asarray(metrics["districts"]["nda"]), np.asarray(metrics["districts"]["india"])),
            "kept_area": [None if v is None else round(v, 4) for v in info["kept_area"]],
        },
    )
    return encode_frame(header, store.unpack_assignment(blob))
