"""ratelimit for the browser: the decorators Pushpin uses (limits, sleep_and_retry)."""

import functools
import time


class RateLimitException(Exception):
    def __init__(self, message="Too many calls", period_remaining=0):
        super().__init__(message)
        self.period_remaining = period_remaining


def limits(calls=15, period=900, raise_on_limit=True, clock=time.monotonic):
    def decorator(func):
        state = {"start": clock(), "n": 0}

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            now = clock()
            if now - state["start"] >= period:
                state["start"], state["n"] = now, 0
            state["n"] += 1
            if state["n"] > calls:
                if raise_on_limit:
                    raise RateLimitException("too many calls", period - (now - state["start"]))
                return None
            return func(*args, **kwargs)

        return wrapper

    return decorator


def sleep_and_retry(func):
    return func


RateLimitDecorator = limits
