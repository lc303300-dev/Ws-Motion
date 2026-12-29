"""Single-version WsData archives with verified background delivery."""


def add_command(commands):
    description = "WsData归档 · 保存指定的 Studio 版本，默认在后台上传至 Mac mini"
    cmd = commands.add_parser("wsdata", help=description, description=description)
    actions = cmd.add_subparsers(dest="action", required=True)
    for verb in ("plan", "create"):
        sub = actions.add_parser(verb, help="Inspect one version" if verb == "plan" else "Archive and queue transfer to the Mac mini")
        sub.add_argument("project", help="Exact Studio project or version ID")
        mode = sub.add_mutually_exclusive_group()
        mode.add_argument("--movie", help="Use this delivery MP4 instead of rendering the full timeline")
        mode.add_argument("--structure-only", action="store_true", help="Omit raw project text and video")
        sub.description = "Default contents include unredacted project prompts, timed feedback and a silent timeline proxy."
        if verb == "create":
            sub.description += " Verified archives upload to macmini-ts in the background by default."
        sub.add_argument("--local-only", action="store_true", help="Use the private local/ folder excluded from startup uploads")
        sub.add_argument("--edge", type=int, choices=[640, 960], default=960, help="Silent proxy long edge")
        sub.add_argument("--outcome", choices=["unknown","internal_pass","approved","rejected","published"],default="unknown")
        sub.add_argument("--evidence-id", help="Reference to an existing acceptance record for this version")
    actions.add_parser("status", help="Read local background upload states and receipts")
    actions.add_parser("pair", help="Enable HTTPS and auto-upload the latest saved version per project, including drafts").add_argument("file")
    actions.add_parser("latest", help="Preview latest saved version IDs without archiving or uploading")
    actions.add_parser("verify", help="Recheck one local package and its media").add_argument("package")
    actions.add_parser("video", help="Verify and copy the silent proxy beside the package").add_argument("package")
    compare = actions.add_parser("compare", help="Compare stable placements and proxy samples of two packages")
    compare.add_argument("before")
    compare.add_argument("after")
    send = actions.add_parser("upload", help="Send one named archive via paired HTTPS or operator SFTP")
    send.add_argument("package", help="One .wsdata file in the workspace. Full archives contain unredacted text and images.")
    send.add_argument("--to", required=True, choices=["macmini-ts"], help="Mac mini destination (uses HTTPS when paired)")
    send.add_argument("--check", action="store_true", help="Use the separate checks folder instead of the production inbox")
    cmd.set_defaults(handler=run)


def run(args):
    from pathlib import Path
    from motionforge.__main__ import report
    from .archive import process, verify, video_copy
    if args.action == "status":
        from .outbox import status
        result = status()
    elif args.action == "pair":
        from .https import pair
        result = pair(args.file)
    elif args.action == "latest":
        from .latest import selected, ROOT
        result = dict(ok=True, projects=dict(selected(ROOT)))
    elif args.action == "upload":
        from .upload import upload
        result = upload(Path(args.package), host=args.to, check=args.check)
    elif args.action == "compare":
        from .compare import compare
        result = compare(args.before,args.after)
    elif args.action == "verify":
        result = verify(Path(args.package))
    elif args.action == "video":
        result = video_copy(Path(args.package))
    else:
        result = process(args.project, args.movie, args.edge, create=args.action == "create",
                         structure_only=args.structure_only, outcome=args.outcome, evidence_id=args.evidence_id,
                         local_only=args.local_only)
        if args.action == "create":
            if args.local_only:
                result["upload"] = dict(state="local_only")
            else:
                from .outbox import enqueue
                try:
                    result["upload"] = enqueue(result)
                except (OSError, ValueError):
                    result["upload"] = dict(state="failed", reason="queue_unavailable")
    report(result)
    return 0
