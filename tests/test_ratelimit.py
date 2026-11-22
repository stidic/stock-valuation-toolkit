from __future__ import annotations

import pytest

from stock_valuation.ratelimit import RateLimiter


class FakeTime:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_first_request_is_not_delayed() -> None:
    fake = FakeTime()
    limiter = RateLimiter(5, clock=fake.clock, sleep=fake.sleep)
    assert limiter.wait() == 0.0
    assert fake.sleeps == []


def test_back_to_back_requests_are_spaced_by_the_interval() -> None:
    fake = FakeTime()
    limiter = RateLimiter(5, clock=fake.clock, sleep=fake.sleep)
    for _ in range(4):
        limiter.wait()
    assert fake.sleeps == pytest.approx([0.2, 0.2, 0.2])
    assert fake.now == pytest.approx(100.6)


def test_only_the_remaining_time_is_slept() -> None:
    fake = FakeTime()
    limiter = RateLimiter(5, clock=fake.clock, sleep=fake.sleep)
    limiter.wait()
    fake.now += 0.15
    assert limiter.wait() == pytest.approx(0.05)
    fake.now += 1.0
    assert limiter.wait() == 0.0


@pytest.mark.parametrize("rate", [0, -1, 10.5, 100])
def test_rates_outside_the_sec_limit_are_rejected(rate: float) -> None:
    with pytest.raises(ValueError):
        RateLimiter(rate)
