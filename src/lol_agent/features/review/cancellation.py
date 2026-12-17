from threading import Event


class ReviewCancelled(RuntimeError):
    """The client stopped waiting for this review."""


def check_cancelled(cancellation: Event | None) -> None:
    if cancellation is not None and cancellation.is_set():
        raise ReviewCancelled("本次复盘已取消。")
