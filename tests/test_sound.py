import pygame
import pytest

from chatter import sound
from chatter.config import SOUND_DIR
from chatter.sound import Sounds


def test_missing_files_load_false_and_play_is_noop(tmp_path):
    s = Sounds(tmp_path)
    assert s.load() is False
    s.play("received")  # must not raise
    s.close()


def test_loads_repo_sounds():
    try:
        pygame.mixer.init()
    except pygame.error:
        pytest.skip("no audio device available")
    pygame.mixer.quit()

    s = Sounds(SOUND_DIR)
    try:
        assert s.load() is True
        s.play("sent")
    finally:
        s.close()


def test_cooldown_suppresses_rapid_repeats(tmp_path, monkeypatch):
    plays = []

    class FakeSound:
        def __init__(self, path):
            pass

        def set_volume(self, volume):
            pass

        def play(self):
            plays.append(1)

    class FakeMixer:
        @staticmethod
        def init(**kwargs):
            pass

        @staticmethod
        def set_num_channels(n):
            pass

        @staticmethod
        def quit():
            pass

        @staticmethod
        def get_init():
            return True

    monkeypatch.setattr(pygame.mixer, "init", FakeMixer.init)
    monkeypatch.setattr(pygame.mixer, "set_num_channels", FakeMixer.set_num_channels)
    monkeypatch.setattr(pygame.mixer, "quit", FakeMixer.quit)
    monkeypatch.setattr(pygame.mixer, "Sound", FakeSound)
    for name in ("sent.wav", "received.wav"):
        (tmp_path / name).write_bytes(b"")

    clock = iter([100.0, 100.05, 100.2])
    monkeypatch.setattr(sound.time, "monotonic", lambda: next(clock))

    s = Sounds(tmp_path, cooldown=0.1)
    assert s.load() is True
    s.play("received")  # t=100.0 plays
    s.play("sent")      # t=100.05 suppressed by cooldown
    s.play("sent")      # t=100.2 plays
    assert len(plays) == 2
    s.close()
