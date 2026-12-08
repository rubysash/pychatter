"""Peer-to-peer chat: entry point."""
import ttkbootstrap as tb

from chatter.app import ChatApp
from chatter.config import DB_PATH, SOUND_DIR
from chatter.sound import Sounds
from chatter.storage import ChatStore


def main() -> None:
    store = ChatStore(DB_PATH)
    store.init_schema()
    sounds = Sounds(SOUND_DIR)
    sounds.load()  # the app runs without sound if this fails
    try:
        root = tb.Window(themename="darkly")
        root.withdraw()  # no chat content may be drawn before the lock is up
        app = ChatApp(root, store, sounds)
        try:
            app.lock.start()  # create-password view on first run, else locked
            root.deiconify()
            root.mainloop()
        finally:
            app.close()
    finally:
        sounds.close()


if __name__ == "__main__":
    main()
