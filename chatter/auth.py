"""Lock-screen settings and the wrong-password back-off.

The lock password itself is checked by unlocking the vault (chatter/vault.py).
"""

IDLE_KEY = "lock_idle_minutes"
DEFAULT_IDLE_MINUTES = 5


def backoff_seconds(failures: int) -> int:
    if failures <= 0:
        return 0
    return 2 ** (failures - 1) if failures <= 5 else 30
