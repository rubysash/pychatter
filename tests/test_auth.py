from chatter import auth
from chatter.auth import backoff_seconds


def test_backoff():
    assert [backoff_seconds(n) for n in range(1, 9)] == [1, 2, 4, 8, 16, 30, 30, 30]
    assert backoff_seconds(0) == 0


def test_hashing_removed():
    assert not hasattr(auth, "hash_password")
    assert not hasattr(auth, "verify_password")
    assert not hasattr(auth, "validate_new_password")
    assert (auth.IDLE_KEY, auth.DEFAULT_IDLE_MINUTES) == ("lock_idle_minutes", 5)
