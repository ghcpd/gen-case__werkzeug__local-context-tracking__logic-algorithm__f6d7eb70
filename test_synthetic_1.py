"""Synthetic test for context-local isolation in async tasks.

Verifies that werkzeug's Local namespace correctly isolates data
between concurrent asyncio tasks using ContextVar-backed storage.
"""
import asyncio
from contextvars import ContextVar

from werkzeug.local import Local


_cv = ContextVar("test_local_storage")


def test_local_async_context_isolation():
    """Setting attributes on a Local in concurrent async tasks should
    be isolated per-task via ContextVar copy-on-write semantics.
    Each task should see its own value, not the value set by another task.
    """
    ns = Local(_cv)
    ns.value = 0
    results = []

    async def worker(idx):
        await asyncio.sleep(0.01 * idx)
        ns.value = idx
        await asyncio.sleep(0.02)
        results.append(ns.value)

    async def main():
        tasks = [asyncio.ensure_future(worker(i)) for i in [1, 2, 3]]
        await asyncio.gather(*tasks)

    asyncio.run(main())
    assert sorted(results) == [1, 2, 3], (
        f"Expected each async task to retain its own value, "
        f"but got {sorted(results)} — context isolation is broken"
    )
