"""Register review commands without initializing the media and Studio stacks."""

from pathlib import Path

TEMPLATES = ("image-selection", "image-compare", "storyboard", "video-selection", "proposal", "film")
ACTIONS = ("create", "update", "status", "results")


def add_command(commands):
    cmd = commands.add_parser("review", help="WsReview local review boards")
    cmd.add_argument("action", choices=ACTIONS)
    cmd.add_argument("board", nargs="?")
    cmd.add_argument("--template", choices=TEMPLATES)
    cmd.add_argument("--source")
    cmd.add_argument("--project")
    cmd.add_argument("--title")
    cmd.add_argument("--group-by", dest="groupBy", choices=["none", "shot", "folder"])
    cmd.add_argument("--selection", choices=["single", "multiple"])
    cmd.add_argument("--compare", action="store_true", default=None)
    cmd.add_argument("--config", type=Path, help="UTF-8 JSON request")
    cmd.set_defaults(handler=run)


def run(args):
    from motionforge.__main__ import report
    from motionforge.wsreview import execute, read

    options = read(args.config) if args.config else {}
    for key in ("board", "source", "project", "title", "template", "groupBy", "selection", "compare"):
        if getattr(args, key) is not None:
            options[key] = getattr(args, key)
    report(execute(args.action, **options))
