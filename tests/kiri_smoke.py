"""Original Kiri-only entry point for existing test installations."""

import asyncio

from tests.engine_smoke import main

if __name__ == "__main__":
    asyncio.run(main("kiri"))
