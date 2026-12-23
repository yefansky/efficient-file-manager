"""Keep the final Tcl interpreter release on the thread that owns it."""
import gc
import sys
import threading


_owner = threading.local()


class _Interpreter:
    def __init__(self, tk):
        self.tk = tk
        self.thread = threading.get_ident()

    def __del__(self):
        # Reopening a window or leaving its host thread releases this guard.
        # Keep the interpreter alive until retired widget cycles have been
        # collected here, so a later file worker cannot finalize it.
        if not sys.is_finalizing() and self.thread == threading.get_ident():
            gc.collect()


def keep_on_ui_thread(widget):
    """Called once per distinct Tk root, including standalone table hosts."""
    active = getattr(_owner, 'active', None)
    if active is None or active.tk is not widget.tk:
        _owner.active = _Interpreter(widget.tk)
