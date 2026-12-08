"""Notification sounds for sent and received messages."""
import sys
import time
from pathlib import Path
from typing import Literal

import pygame

SENT_FILE = "sent.wav"
RECEIVED_FILE = "received.wav"
VOLUME = 0.3


class Sounds:
    """Loads the notification sounds and plays them with a minimum gap.

    If the audio device or the wav files are unavailable, ``load()`` returns
    False and ``play()`` does nothing, so the app runs without sound.
    """

    def __init__(self, sound_dir: Path, cooldown: float = 0.1):
        self._sound_dir = Path(sound_dir)
        self._cooldown = cooldown
        self._effects: dict[str, pygame.mixer.Sound] = {}
        self._last_played = float("-inf")

    def load(self) -> bool:
        try:
            pygame.mixer.init(
                frequency=44100,
                size=-16,
                channels=2,
                buffer=512,
            )
            pygame.mixer.set_num_channels(8)
            effects = {
                "sent": pygame.mixer.Sound(str(self._sound_dir / SENT_FILE)),
                "received": pygame.mixer.Sound(str(self._sound_dir / RECEIVED_FILE)),
            }
        except (pygame.error, FileNotFoundError) as e:
            print(f"Sound disabled: {e}", file=sys.stderr)
            return False
        for effect in effects.values():
            effect.set_volume(VOLUME)
        self._effects = effects
        return True

    def play(self, kind: Literal["sent", "received"]) -> None:
        effect = self._effects.get(kind)
        if effect is None:
            return
        now = time.monotonic()
        if now - self._last_played < self._cooldown:
            return
        try:
            effect.play()
        except pygame.error as e:
            print(f"Error playing {kind} sound: {e}", file=sys.stderr)
            return
        self._last_played = now

    def close(self) -> None:
        self._effects = {}
        try:
            if pygame.mixer.get_init():
                pygame.mixer.quit()
        except pygame.error as e:
            print(f"Error closing sound system: {e}", file=sys.stderr)
