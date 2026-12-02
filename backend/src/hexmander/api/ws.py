"""WS /runs/{id}/live: snapshots of a running optimisation as the binary frames of worker/pubsub.py.

A client that joins late gets the latest snapshot first. Frames are never queued per client: the reader keeps only
the newest one, so a slow client skips frames. The final frame is always delivered, and then the socket closes. A run
that has already ended gets its stored final plan.
"""

import asyncio
import logging
from contextlib import suppress

import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from hexmander.districting import store
from hexmander.worker import pubsub

log = logging.getLogger("hexmander.ws")
router = APIRouter()

CLOSE_UNKNOWN_RUN = 4404
MAX_RUN_ID = 2**63 - 1


def _lookup(app, run_id: int) -> tuple[str, dict | None, bytes | None] | None:
    """(status, final metrics, final assignment blob) of a run, or None if there is no such run."""
    with app.state.pool.connection() as conn:
        run = store.get_run(conn, run_id)
        if run is None:
            return None
        if run.status not in store.TERMINAL:
            return run.status, None, None
        latest = store.latest_result(conn, run_id, with_assignment=True)
        if latest is None or latest[1] != "final":
            return run.status, {"error": run.error}, None
        return run.status, latest[2], latest[3]


def _stored_final(run_id: int, status: str, metrics: dict, blob: bytes | None) -> bytes:
    header = {"v": 1, "kind": pubsub.KIND_FINAL, "status": status, "run_id": run_id}
    if blob is None:
        header["error"] = metrics.get("error")
        return pubsub.encode_frame(header, None)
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
        metrics=pubsub.stored_header_metrics(metrics),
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
            **pubsub.votes_block(np.asarray(metrics["districts"]["nda"]), np.asarray(metrics["districts"]["india"])),
            "kept_area": [None if v is None else round(v, 4) for v in info["kept_area"]],
        },
    )
    return pubsub.encode_frame(header, store.unpack_assignment(blob))


class LatestFrame:
    """Holds only the newest frame, so a client that is slower than the run skips frames instead of falling behind
    (nothing is queued per client)."""

    def __init__(self) -> None:
        self._data: bytes | None = None
        self._final = False
        self._wake = asyncio.Event()
        self.has_final = False
        self.dropped = 0

    def put(self, data: bytes) -> None:
        if self._data is not None:
            self.dropped += 1
        self._data = data
        self._final = pubsub.frame_kind(data) == pubsub.KIND_FINAL
        self.has_final = self.has_final or self._final
        self._wake.set()

    async def take(self) -> tuple[bytes, bool]:
        await self._wake.wait()
        self._wake.clear()
        assert self._data is not None
        data, final, self._data = self._data, self._final, None
        return data, final


@router.websocket("/runs/{run_id}/live")
async def live(ws: WebSocket, run_id: int) -> None:
    found = await run_in_threadpool(_lookup, ws.app, run_id) if 1 <= run_id <= MAX_RUN_ID else None
    if found is None:
        await ws.close(code=CLOSE_UNKNOWN_RUN, reason="no such run")
        return
    await ws.accept()
    redis = ws.app.state.arq
    sub = redis.pubsub()
    await sub.subscribe(pubsub.channel(run_id))
    try:
        # Subscribed first, then the stored state is read, so a frame cannot fall in between.
        status, metrics, blob = (await run_in_threadpool(_lookup, ws.app, run_id)) or found
        if metrics is not None:
            await ws.send_bytes(_stored_final(run_id, status, metrics, blob))
            return
        latest = await redis.get(pubsub.latest_key(run_id))

        mailbox = LatestFrame()
        if latest:
            mailbox.put(latest)

        async def read_redis() -> None:
            async for message in sub.listen():
                if message["type"] == "message":
                    mailbox.put(message["data"])
                    if mailbox.has_final:
                        return

        async def send() -> None:
            while True:
                data, final = await mailbox.take()
                await ws.send_bytes(data)
                if final:
                    return

        async def watch_client() -> None:
            while True:
                await ws.receive()

        tasks = [asyncio.create_task(read_redis()), asyncio.create_task(send()), asyncio.create_task(watch_client())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            # the reader is done once it has the final frame, but the sender still has to write it
            if tasks[0].done() and not tasks[1].done() and not tasks[2].done():
                await asyncio.wait({tasks[1], tasks[2]}, return_when=asyncio.FIRST_COMPLETED)
            if mailbox.dropped:
                log.info("run %s: a slow client missed %d frame(s)", run_id, mailbox.dropped)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("live socket for run %s failed", run_id)
    finally:
        await sub.aclose()
        with suppress(RuntimeError, WebSocketDisconnect):
            await ws.close()
