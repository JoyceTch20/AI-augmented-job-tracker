"""Worker process: runs queued workflow tasks. Start with: python -m careerpilot.worker"""

import asyncio

from careerpilot.bootstrap import build_container
from careerpilot.settings import get_settings
from careerpilot.shared.logging import configure_logging, get_logger


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    container = build_container(settings)
    await container.start()
    get_logger("worker").info("worker_started")
    try:
        await container.run_worker(concurrency=4)
    finally:
        await container.stop()


if __name__ == "__main__":
    asyncio.run(main())
