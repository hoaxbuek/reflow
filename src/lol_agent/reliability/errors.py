import time
import httpx


READ_TIMEOUTS = (TimeoutError, httpx.TimeoutException)


def retry_read(operation, on_retry):
    """A single bounded retry for transient read failures."""
    try:
        return operation()
    except (TimeoutError, ConnectionError, httpx.TimeoutException, httpx.ConnectError) as exc:
        on_retry(type(exc).__name__)
        time.sleep(0.2)
        return operation()
