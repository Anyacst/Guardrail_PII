import pytest

from guard.masking.vault import MemoryVault


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_put_get_find():
    v = MemoryVault()
    v.put("s1", "<PAN_1>", "ABCDE1234F", key="abcde1234f")
    assert v.get("s1", "<PAN_1>") == "ABCDE1234F"
    assert v.find("s1", "abcde1234f") == "<PAN_1>"
    assert v.items("s1") == {"<PAN_1>": "ABCDE1234F"}


def test_sessions_are_isolated():
    v = MemoryVault()
    v.put("a", "<PERSON_1>", "Priya Sharma")
    assert v.get("b", "<PERSON_1>") is None
    assert v.items("b") == {}


def test_ttl_expiry_and_sliding_refresh():
    clock = FakeClock()
    v = MemoryVault(ttl_seconds=10, clock=clock)
    v.put("s", "<UPI_1>", "priya@okhdfc")
    clock.t = 8
    assert v.get("s", "<UPI_1>") == "priya@okhdfc"  # access refreshes the timer
    clock.t = 16
    assert v.get("s", "<UPI_1>") == "priya@okhdfc"  # 8s since last access
    clock.t = 27
    assert v.get("s", "<UPI_1>") is None  # 11s idle -> expired and deleted
    assert v.items("s") == {}


def test_purge_expired():
    clock = FakeClock()
    v = MemoryVault(ttl_seconds=5, clock=clock)
    v.put("old", "<A_1>", "x")
    clock.t = 4
    v.put("new", "<A_1>", "y")
    clock.t = 7
    assert v.purge_expired() == 1
    assert v.get("new", "<A_1>") == "y"


def test_drop():
    v = MemoryVault()
    v.put("s", "<A_1>", "x")
    v.drop("s")
    assert v.get("s", "<A_1>") is None


def test_ttl_must_be_positive():
    with pytest.raises(ValueError):
        MemoryVault(ttl_seconds=0)
