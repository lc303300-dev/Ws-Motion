"""Run the real CLI with OSC, socket creation and non-FFmpeg children blocked."""

import json
import sys
from pathlib import Path


children = []


def audit(name, args):
    if name in ("socket.__new__", "socket.connect", "socket.bind", "os.startfile", "os.system"):
        raise RuntimeError("Unexpected external interaction: " + name)
    if name == "subprocess.Popen":
        binary = Path(args[0] or args[1].split()[0].strip('"')).stem.casefold()
        if binary == "cmd" and str(args[1]).lower().endswith('/c "ver"'):
            children.append("windows-version-query")
            return
        if binary not in ("ffmpeg", "ffprobe"):
            raise RuntimeError("Unexpected subprocess: " + binary)
        children.append(binary)


if __name__ == "__main__":
    sys.addaudithook(audit)
    from wsmusic.cli import main

    sys.stdin.close()
    status = main()
    assert not any(
        m in sys.modules for m in ("wsmusic.live", "pythonosc", "tkinter", "motionforge", "Live")
    )
    print(
        json.dumps(
            {
                "allowed_children_seen": sorted(set(children)),
                "calls": len(children),
                "stdin": "closed",
                "socket_creation": "blocked",
                "desktop_host_imports": 0,
            }
        ),
        file=sys.stderr,
    )
    raise SystemExit(status or 0)
