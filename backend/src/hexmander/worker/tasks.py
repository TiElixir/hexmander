from typing import Any

from hexmander.worker import runs


async def ping(ctx: dict[str, Any]) -> str:
    return "pong"


async def execute_run(ctx: dict[str, Any], run_id: int) -> str:
    return await runs.execute(run_id, ctx["executor"])
