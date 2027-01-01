import asyncio
import logging
import os
import signal
from pathlib import Path

import aiohttp

from .codex import Codex, ResumeError


class Retired(Exception):
    pass


class Worker:
    def __init__(self, client, api, token, root):
        self.client = client
        self.api = api.rstrip("/")
        self.token = token
        self.codex = Codex(root, self.api, token)

    async def post(self, endpoint, **payload):
        async with self.client.post(
            self.api + "/runtime/" + endpoint,
            json=payload,
            allow_redirects=False,
            headers={"Authorization": "Bearer " + self.token},
        ) as r:
            if r.status in (401, 403, 409):
                raise Retired
            if r.status != 200:
                raise OSError("Center unavailable")
            return await r.json()

    async def pulse(self, run):
        while True:
            await asyncio.sleep(20)
            await self.post("heartbeat", run_id=run)

    async def process(self, job):
        if not self.codex.thread:
            await self.codex.open(job)
        elif self.codex.thread != job["thread_id"]:
            raise ResumeError
        await self.post("heartbeat", run_id=job["run_id"], thread_id=self.codex.thread)
        return await self.codex.turn(job)

    async def step(self):
        job = await self.post("claim")
        if "wait" in job:
            return job["wait"]
        run = job["run_id"]
        pulse = asyncio.create_task(self.pulse(run))
        task = asyncio.create_task(self.process(job))
        outcome = "completed"
        tokens = 0
        try:
            async with asyncio.timeout(300):
                done, _ = await asyncio.wait([task, pulse], return_when=asyncio.FIRST_COMPLETED)
                if pulse in done:
                    await pulse
                tokens = await task
        except Retired:
            raise
        except TimeoutError:
            outcome = "timed_out"
        except ResumeError:
            outcome = "resume_failed"
        except Exception as exc:
            logging.error("Codex turn stopped (%s)", type(exc).__name__)
            outcome = "codex_failed"
        finally:
            pulse.cancel()
            task.cancel()
            await asyncio.gather(pulse, task, return_exceptions=True)
        await self.post("finish", run_id=run, outcome=outcome, tokens=tokens)
        if outcome != "completed":
            raise Retired
        return 0

    async def serve(self):
        try:
            while True:
                try:
                    wait = await self.step()
                except (aiohttp.ClientError, OSError):
                    wait = 5
                await asyncio.sleep(wait)
        except Retired:
            return
        finally:
            await self.codex.close()


async def serve_until_stopped(worker):
    # The worker is PID 1. Explicitly handle the engine's stop signal so the
    # native app server can flush the thread before the stop timeout expires.
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(worker.serve())
    stopping = False

    def stop():
        nonlocal stopping
        if not stopping:
            stopping = True
            task.cancel()

    loop.add_signal_handler(signal.SIGTERM, stop)
    try:
        await task
    except asyncio.CancelledError:
        if not stopping:
            raise
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


async def main():
    os.umask(0o077)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as client:
        worker = Worker(client, os.environ["ROOM_API"], os.environ["ROOM_TOKEN"], Path("/data"))
        await serve_until_stopped(worker)


if __name__ == "__main__":
    asyncio.run(main())
