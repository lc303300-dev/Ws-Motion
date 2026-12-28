"""Optional offline GL film renderer. Keep GPU imports out of ordinary Studio sessions."""
from pathlib import Path

from motionforge.core.defaults import DEFAULT_FPS, LONG_EDGE


def add_command(commands):
    from motionforge.export.dlss5 import add_switch
    parser = commands.add_parser("cinema", help="Render a JSON preset or trusted Python/GL scene")
    add_switch(parser)
    parser.add_argument("source", type=Path, help="Brand preset (.json) or trusted Python scene, see docs/studio/CINEMA.md")
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--width", type=int, default=LONG_EDGE)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS)
    parser.add_argument("--samples", type=int, default=4)
    parser.add_argument("--shutter", type=float, default=.46)
    parser.add_argument("--codec", choices=["libx264", "h264_nvenc"], default="libx264")
    parser.add_argument("--replace", action="store_true")
    parser.set_defaults(handler=run)


def run(args):
    try:
        from .render import render
    except ModuleNotFoundError as exc:
        if exc.name not in {"moderngl", "glcontext"}:
            raise
        raise RuntimeError('Install the cinema extra with python -m pip install -e ".[cinema]"') from exc
    render(args)
    return 0
