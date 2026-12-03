import logging
import os
from typing import Any

from arq import func
from arq.connections import RedisSettings

from hexmander.config import get_settings
from hexmander.worker import runs
from hexmander.worker.tasks import execute_run, ping

log = logging.getLogger("hexmander.worker")
# One job and one child process per run. A compare queues three runs at once, so there must be at least three
# slots; the fourth keeps a single run or an initial plan from waiting behind a whole compare.
POOL_SIZE = int(os.environ.get("HEXMANDER_WORKER_JOBS", "4"))
assert POOL_SIZE >= 3, "HEXMANDER_WORKER_JOBS must be at least 3 so that a compare's three runs can run together"


def _warm_up() -> None:
    from gerrychain.partition import recursive_tree_part  # noqa: F401  (imported in the child, once)

    from hexmander.worker import optimize  # noqa: F401


async def on_startup(ctx: dict[str, Any]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    stale = runs.fail_interrupted_runs()
    if stale:
        log.warning("marked %d interrupted run(s) as failed", stale)
    ctx["executor"] = runs.PlanPool(POOL_SIZE)
    for _ in range(POOL_SIZE):
        ctx["executor"].submit(_warm_up)


async def on_shutdown(ctx: dict[str, Any]) -> None:
    ctx["executor"].kill()


class WorkerSettings:
    functions = [ping, func(execute_run, timeout=runs.OPT_JOB_TIMEOUT_S)]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    health_check_interval = 10
    max_jobs = POOL_SIZE
    max_tries = 1
    job_timeout = runs.JOB_TIMEOUT_S
    keep_result = 300
