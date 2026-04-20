"""Thread-safe token-bucket rate limiter.

Used to cap API call rates across worker threads.
"""
import threading
import time


class RateLimiter:
    """Token bucket: `rate` tokens per `per` seconds, burst up to capacity."""

    def __init__(self, rate, per=1.0, capacity=None):
        self.rate = float(rate)
        self.per = float(per)
        self.capacity = float(capacity if capacity is not None else rate)
        self.tokens = self.capacity
        self.last = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, n=1):
        """Block until `n` tokens are available, then consume them."""
        while True:
            with self._lock:
                now = time.monotonic()
                elapsed = now - self.last
                self.tokens = min(self.capacity,
                                  self.tokens + elapsed * (self.rate / self.per))
                self.last = now
                if self.tokens >= n:
                    self.tokens -= n
                    return
                needed = n - self.tokens
                wait = needed * (self.per / self.rate)
            time.sleep(wait)


# Preset limiters (import and use if you need throttling)
CH_PER_KEY_RPS = RateLimiter(rate=120, per=60)      # 120/min per key (headroom vs 600/5min)
MV_RPS = RateLimiter(rate=1000, per=60)             # 1000/min
AF_RPS = RateLimiter(rate=300, per=60)              # 300/min
HTTP_RPS = RateLimiter(rate=30, per=1)              # 30/sec generic scraping
