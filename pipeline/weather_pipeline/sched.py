"""Scheduling primitives, the same ideas an operating system uses for CPU and I/O.

TokenBucket       rate limiting per upstream host: tokens refill at `rate` per second up to `burst`;
                  each request takes one or waits. Keeps us inside weather.gov's and Nominatim's
                  usage policies no matter how many workers run.
run_jobs          a priority queue (min-heap on priority, here staleness: the station whose data is
                  oldest goes first) drained by a fixed pool of async workers. The pool size bounds
                  concurrency; the bounded queue applies backpressure (the producer waits when the
                  queue is full instead of building an unbounded backlog in memory).

Both take an injectable clock and sleep, so tests run instantly and deterministically.
"""

import asyncio
import itertools
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any


class TokenBucket:
    def __init__(self, rate: float, burst: int, clock=time.monotonic, sleep=asyncio.sleep):
        self.rate, self.burst = rate, burst
        self.tokens = float(burst)
        self.clock, self.sleep = clock, sleep
        self.last = clock()
        self.lock = asyncio.Lock()  # FIFO: waiters are served in arrival order, so none starves
        self.waited = 0.0  # total seconds spent waiting, reported per run

    def _refill(self) -> None:
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
        self.last = now

    async def acquire(self) -> None:
        async with self.lock:
            self._refill()
            if self.tokens < 1:
                wait = (1 - self.tokens) / self.rate
                self.waited += wait
                await self.sleep(wait)
                self._refill()
            self.tokens -= 1


@dataclass(order=True)
class Job:
    priority: float  # lower runs first; the pipeline uses the last successful run time
    seq: int  # tie-breaker keeps insertion order among equal priorities (stable, no comparing payloads)
    key: str = field(compare=False)
    payload: Any = field(compare=False, default=None)


async def run_jobs(
    jobs: Iterable[Job],
    work: Callable[[Job], Awaitable[Any]],
    workers: int = 4,
    queue_size: int = 8,
) -> dict[str, Any]:
    """Run every job through `work` on `workers` concurrent workers, highest priority first.

    A failing job records its exception and never stops the others (failure isolation).
    Returns {job key: result or exception} plus timing stats under the "_stats" key.
    """
    ordered = sorted(jobs)  # the heap order, materialized once: jobs are known up front each run
    q: asyncio.Queue = asyncio.Queue(maxsize=queue_size)
    results: dict[str, Any] = {}
    in_flight = 0
    peak = 0
    started: list[str] = []

    async def producer():
        for job in ordered:
            await q.put(job)  # blocks while the queue is full: backpressure
        for _ in range(workers):
            await q.put(None)  # one stop sentinel per worker

    async def worker():
        nonlocal in_flight, peak
        while (job := await q.get()) is not None:
            in_flight += 1
            peak = max(peak, in_flight)
            started.append(job.key)
            try:
                results[job.key] = await work(job)
            except Exception as e:  # noqa: BLE001  isolation is the point
                results[job.key] = e
            finally:
                in_flight -= 1

    await asyncio.gather(producer(), *[worker() for _ in range(workers)])
    results["_stats"] = {"jobs": len(ordered), "workers": workers, "peak_in_flight": peak, "start_order": started}
    return results


def jobs_by_staleness(keys: Iterable[str], last_success: dict[str, float]) -> list[Job]:
    """Never-run keys first (priority -inf), then oldest success first."""
    seq = itertools.count()
    return [Job(last_success.get(k, float("-inf")), next(seq), k) for k in keys]
