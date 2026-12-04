"""Circuit breaker, retry budget and bulkhead. Time comes from an injected clock."""
from datetime import timedelta


class BreakerOpen(Exception):
    pass


class CircuitBreaker:
    def __init__(self, clock, failures=3, reset_after_s=30):
        self.clock, self.limit, self.reset = clock, failures, timedelta(seconds=reset_after_s)
        self.fails, self.opened_at = 0, None

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half_open" if self.clock.now() - self.opened_at >= self.reset else "open"

    def call(self, fn, *a, **kw):
        if self.state == "open":
            raise BreakerOpen("circuit open")
        try:
            out = fn(*a, **kw)
        except Exception:
            self.fails += 1
            if self.fails >= self.limit or self.state == "half_open":
                self.opened_at = self.clock.now()
            raise
        self.fails, self.opened_at = 0, None
        return out


class RetryBudget:
    """At most `ratio` retries per original call, so retries cannot become a storm."""
    def __init__(self, ratio=0.2, floor=1):
        self.ratio, self.floor, self.calls, self.retries = ratio, floor, 0, 0

    def note_call(self):
        self.calls += 1

    def allow_retry(self) -> bool:
        if self.retries < max(self.floor, int(self.calls * self.ratio)):
            self.retries += 1
            return True
        return False


class Bulkhead:
    """Cap concurrent use of one adapter so a slow one cannot starve the others."""
    def __init__(self, limit=4):
        self.limit, self.active = limit, 0

    def enter(self) -> bool:
        if self.active >= self.limit:
            return False
        self.active += 1
        return True

    def leave(self):
        self.active = max(0, self.active - 1)
