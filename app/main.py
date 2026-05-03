import asyncio
import contextlib
import signal

from app.scheduler import start_polling
from app.utils.logging import setup_logging


async def _run_until_signal() -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    polling_task = asyncio.create_task(start_polling())
    stop_task = asyncio.create_task(stop_event.wait())

    try:
        done, _ = await asyncio.wait(
            {polling_task, stop_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if stop_task in done and not polling_task.done():
            polling_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await polling_task
        elif polling_task in done:
            stop_task.cancel()
            await polling_task
    finally:
        stop_task.cancel()


def main() -> None:
    setup_logging()
    try:
        asyncio.run(_run_until_signal())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
