import argparse
import json
import sys
import time
from pathlib import Path
from . import build
from .score import picture, read, save


def main():
    parser = argparse.ArgumentParser(prog="wsmusic")
    cmds = parser.add_subparsers(dest="action", required=True)
    cmds.add_parser("doctor")
    production = cmds.add_parser(
        "produce", help="Render and verify a batch locally without a host or network"
    )
    production.add_argument("plan", type=Path)
    production.add_argument("--out", type=Path, required=True)
    production.add_argument("--pack", action="store_true", help="Include importable ZIPs")
    arguments = sys.argv[1:]
    if arguments and arguments[0] == "live":
        from . import live

        live.arguments(cmds)
    else:
        cmds.add_parser("live", help="Optional host integration. See live --help")
    for name in ["brief", "sketch", "render", "check", "pack", "return"]:
        cmd = cmds.add_parser(name)
        cmd.add_argument("input", type=Path)
        if name != "check":
            cmd.add_argument("--out", type=Path, required=name != "render")
        if name == "brief":
            cmd.add_argument("--bpm", type=int, default=96)
        if name == "render":
            cmd.add_argument("--take", choices=list("ABC"), default="B")
            cmd.add_argument("--mode", choices=["full", "short"], default="full")
            cmd.add_argument("--brief", type=Path)
            cmd.add_argument("--score", type=Path)
            cmd.add_argument("--template", type=Path)
        if name == "return":
            cmd.add_argument("--wav", type=Path, required=True)
            cmd.add_argument("--source", required=True)
    a = parser.parse_args()
    started = time.perf_counter()
    out = getattr(a, "out", None) or getattr(a, "input", None)
    try:
        if a.action == "doctor":
            from .host import installation

            result = dict(build.tools(), live=installation())
        elif a.action == "produce":
            from .production import produce

            result = produce(a.plan, a.out, a.pack)
        elif a.action == "live":
            result = live.execute(a)
        else:
            if a.action != "check":
                out.parent.mkdir(parents=True, exist_ok=True)
            if a.action == "brief":
                result = picture(read(a.input), a.bpm)
                if out.exists():
                    raise FileExistsError(out)
                save(out, result)
            elif a.action == "sketch":
                result = build.sketch(a.input, out)
            elif a.action == "render":
                result = build.render(a.input, out, a.take, a.mode, a.score, a.template, a.brief)
            elif a.action == "check":
                result = build.check(a.input)
            else:
                from .handoff import pack, receive

                result = (
                    pack(a.input, out) if a.action == "pack" else receive(a.input, a.wav, out, a.source)
                )
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except Exception as exc:
        if out and out.parent.is_dir() and a.action != "check" and not (
            a.action == "live" and a.live in ("save", "export")
        ):
            build.log(out, a.action, started, error=str(exc))
        print(f"wsmusic: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
