"""Small, read-only views shared by CLI and MCP across the whole workspace."""
import argparse
import re
from pathlib import Path

from .agent_output import ROOT, alerts, page, public, read_result
from .io import read_spec
from .versions import Library, delivery_for, split_key, task_projects

GLOBAL = ("commands", "guides", "projects", "settings", "capabilities", "neural", "search", "report")
PROJECT = ("overview", "deliveries", "motion", "three", "music", "backgrounds", "blender", "audio", "fonts", "assets", "color", "grade",
           "review", "versions", "references", "bin", "exports", "timeline", "story", "drama", "ad",
           "continuity", "sequence", "history", "finishing", "intake")
LIVE = {"gradeJob":"grade/job", "exportJob":"export/latest", "sessions":"agent/sessions"}
AREAS = ("areas", *GLOBAL, *PROJECT, *LIVE)


def commands():
    # Inspect argparse definitions without starting a service or touching an app.
    from .__main__ import parser

    def describe(p):
        result = {}
        for a in p._actions:
            if isinstance(a, argparse._SubParsersAction):
                result.update({key:describe(child) for key,child in a.choices.items()})
            elif a.dest != "help":
                key = a.option_strings[-1] if a.option_strings else a.dest
                result[key] = {k:v for k,v in (
                    ("required", a.required), ("help", a.help if a.help != argparse.SUPPRESS else None),
                    ("choices", list(a.choices) if a.choices else None)) if v}
        return result

    return describe(parser())


def guide(path):
    """Read only indexed documentation, never user-supplied file paths."""
    docs = {ROOT.joinpath(name).stem: ROOT / name for name in (
        "AGENT-WORKFLOWS.md", "README.md", "WINDOWS-DEPLOYMENT.md", "architecture_blueprint.md")}
    # Keep the original short names stable for CLI/MCP callers after moving the manuals.
    docs["docs"] = ROOT / "docs" / "README.md"
    for group in ("studio", "operations", "engineering", "history"):
        prefix = "history:" if group == "history" else ""
        for manual in (ROOT / "docs" / group).glob("*.md"):
            if manual.resolve() == manual and manual.is_file():
                docs[prefix + manual.stem] = manual
    guides = ROOT/"knowledge"/"guides"
    docs.update({p.relative_to(guides).with_suffix("").as_posix().replace("/", ":"):p
                 for p in guides.rglob("*.md") if p.resolve().is_relative_to(guides)})
    if not path:
        return sorted(docs)
    name, _, section = path.partition("/")
    if name not in docs or docs[name].resolve() != docs[name]:
        raise ValueError("请从 guides 列表选择文档名")
    lines = docs[name].read_text(encoding="utf-8-sig").splitlines()
    headings = []
    fenced = False
    for i, line in enumerate(lines):
        if line.startswith(("```", "~~~")):
            fenced = not fenced
        if not fenced and re.match(r"^#{1,4} ", line):
            headings.append((i,line))
    if not headings or headings[0][0]:
        headings.insert(0,(0,name))
    if not section:
        return [title for _,title in headings]
    if not section.isdecimal() or int(section) >= len(headings):
        raise ValueError("请指定文档内章节序号，从 0 开始")
    n = int(section)
    end = headings[n+1][0] if n+1 < len(headings) else len(lines)
    return "\n".join(lines[headings[n][0]:end])


def inventory(spec, area):
    task = spec.parent.parent
    root = delivery_for(spec) if area=="deliveries" else task/"02-work"
    if area == "blender":
        root /= "blender"
    if not root.is_dir():
        return []
    if root.resolve() != root or not root.is_relative_to(task):
        raise ValueError("资料目录超出工程")
    if area in ("music", "backgrounds"):
        pattern = "music/*/job.json" if area=="music" else "video-backgrounds.json"
        rows = []
        for path in sorted(root.glob(pattern)):
            if not path.is_file() or path.resolve() != path:
                continue
            try:
                data = read_spec(path)
                if area=="music":
                    rows.append({k:data[k] for k in ("id","status","files","error") if k in data})
                else:
                    for key, row in data.get("shots", {}).items():
                        rows.append(dict(page=key, **{k:row[k] for k in ("status","state","reason","submitId",
                                         "minimumCreditCeiling","applied","file","clearedAutoCamera",
                                         "transformWarning","batchBlockedBy","reasonCode","batchCredits",
                                         "maxCredits","quotedCredits","actualCredits","creditStatus") if k in row}))
            except (OSError, ValueError, AttributeError, TypeError):
                rows.append({"file":path.name,"status":"unreadable"})
        return rows
    items = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if (not path.is_file() or path.resolve() != path or rel.parts[0]=="versions"
                or any(p.startswith(".") for p in rel.parts)):
            continue
        stat = path.stat()
        items.append({"file":rel.as_posix(),"bytes":stat.st_size,"modified":stat.st_mtime_ns})
    return items


def global_data(area, query, job):
    if area == "capabilities":
        from .studio.local_apps import app_permissions, finishing_apps
        from .dreamina_credits import policy_summary
        permissions = app_permissions()
        return dict(native={
            "story": "镜头意图、选片与入轨分别查证。选片不授予生成权。",
            "motion": "文字、矢量、关键帧。按层试算并验帧，可用原生撤销。",
            "cut": "原片、画面与声音，按稳定 ID 和源区间修改。查 sequence 与 continuity。",
            "three": "内置三维与 Three.js。检查摄影机和锚点投影，几何改动回源。",
            "cinema": "粒子、景深、拖影，画面烘焙，回源重渲。"},
            apps=permissions, finishing=finishing_apps(permissions), credits=policy_summary(),
            services="settings/pool 查当前授权和可用性，实际操作前按整批核价。",
            delegation="主 Agent 自主选择直做、批处理或授权 CLI。delegate check/run/status/cancel 供纯文字核查。单方写入，按原请求查回执。")
    if area == "commands":
        return commands()
    if area == "report":
        return read_result(job)
    if area == "projects":
        from .studio.runtime import tasks_root
        tasks = tasks_root()
        catalog = Library(tasks, task_projects(tasks))
        return [dict(id=k, title=catalog.title(k), versions=len(catalog.entries(k)),
                     archived=all(m.startswith("_archive/") for m in members))
                for k,members in catalog.groups.items()]
    if area == "settings":
        from .studio.local_apps import app_permissions
        from .studio.api_settings import APISettings
        apps = app_permissions()
        api = APISettings()
        flags = ("id","name","kind","group","categories","models","enabled","available","hasKey","account","browser")
        pool = api.read()["pool"]
        return dict(apps=apps, pool=[{k:r[k] for k in flags if k in r} for r in pool],
                    catalog=api.catalog(pool))
    if area == "neural":
        from .studio.neural_setup import status
        return status()
    if area == "search":
        from .knowledge import search
        if not query.strip():
            raise ValueError("search requires query")
        return search(query, 50, brief=True)
    raise ValueError("未知模块")


def project_data(area, spec, key, tasks):
    if area == "intake":
        from .intake import review_intake
        file = spec.parent.parent / "02-work/intake.json"
        if file.resolve() != file:
            raise ValueError("开工记录不能是链接")
        return review_intake(read_spec(file) if file.is_file() else {})
    if area == "finishing":
        from .studio.finishing import request
        return request(spec, {"action":"list"}, project_id=key)
    if area == "history":
        from .studio.native_log import events, summary
        return [summary(e) for e in reversed(events(spec))]
    if area in ("deliveries","blender","music","backgrounds"):
        return inventory(spec, area)
    if area in ("versions", "references"):
        catalog = Library(tasks, task_projects(tasks))
        base, _ = split_key(key)
        root = catalog.roots[base]
        if area == "versions":
            return {"versions":catalog.entries(base), "deleted":catalog.entries(base, deleted=True)}
        from .studio.project_references import local_references
        sources = [(key, spec.parent)]
        if root != base:
            sources.append((root, catalog.paths[root].parent))
        return local_references(sources)
    if area == "review":
        from .studio.review import read_sheet, review_path
        return read_sheet(review_path(spec,tasks,key),key).model_dump()
    if area == "bin":
        from .studio.source_bin import inventory as bin_inventory
        return bin_inventory(spec)
    if area == "exports":
        from .studio.export_catalog import list_exports
        return list_exports(spec)
    if area == "grade":
        from .studio.grade import load, bench
        plan, _ = load(spec)
        return {"revision":bench.stamp(plan), "title":plan["title"], "shots":plan["shots"], "assets":plan["assets"]}

    doc = read_spec(spec)
    comps = doc["compositions"]
    if area == "story":
        from .studio.story import board
        return {s["id"]: s for s in board(doc)}
    if area in ("drama","ad"):
        from .studio.story_episode import index, detail
        return {s["name"]: {**s, **detail(doc,s["name"])} for s in index(doc)
                if s.get("production","drama")==area}
    if area == "overview":
        return {"meta":doc["meta"], "compositions":{k:len(c.get("layers", [])) for k,c in comps.items()},
                "scenes3d":len(doc.get("scenes3d", {})), "fonts":len(doc.get("fonts", {})),
                "assets":len(doc.get("assets", {})), "audio":len(doc.get("audio", {}).get("tracks", [])),
                "adjustments":len(doc.get("adjustments", []))}
    if area == "motion":
        return {name:{**comp, "layers":{row["id"]:row for row in comp.get("layers", [])}}
                for name,comp in comps.items()}
    if area == "three":
        return doc.get("scenes3d", {})
    if area in ("fonts", "assets", "audio"):
        return doc.get(area, {})
    if area == "color":
        return {"adjustments":doc.get("adjustments", []),
                "layers":{row["id"]:{k:row[k] for k in ("grade","finishMix","neural") if k in row}
                          for row in comps["main"]["layers"] if any(k in row for k in ("grade","finishMix","neural"))}}
    if area == "timeline":
        from .studio.cut_edits import rows
        return [{k:v for k,v in r.items() if k!="item"} for r in rows(doc)]
    raise ValueError("未知工程模块")


def inspect(area="areas", project=None, path="", fields=None, limit=8, offset=0,
            since=None, query="", resultId=None, port=8765):
    if area == "areas":
        from .studio.local_apps import app_permissions
        apps = app_permissions()
        return {"local":GLOBAL,"project":tuple(k for k in PROJECT if k != "blender" or apps["blender"]),
                "live":list(LIVE), "apps":apps,
                "3d":"首选内置三维工作室、Three.js render-3d、Cinema。查 guides/THREE-STUDIO。关闭的应用禁探测和调用。",
                "help":"continuity query=focus|layer:ID|shot:ID|asset:ID. sequence fields for all rows. "
                       "capabilities for tools and delegation. Repeat with since:cursor."}
    if area not in AREAS:
        raise ValueError("未知模块，请查 workspace areas")
    from starlette.exceptions import HTTPException

    try:
        if area == "guides":
            data = guide(path)
        elif area == "settings" and (path == "credits" or path.startswith("credits/")):
            from .dreamina_credits import policy_summary
            data = {"credits":policy_summary()}
        elif area == "settings" and (path == "apps" or path.startswith("apps/")):
            from .studio.local_apps import app_permissions
            data = {"apps": app_permissions()}
        elif area in GLOBAL:
            data = global_data(area, query, resultId)
            if area == "commands" and not path and not fields:
                # Listing command names must not expand every subparser's options.
                from .studio.local_apps import app_permissions
                apps = app_permissions()
                gated = {"blender":"blender", "live":"ableton", "mj":"wsmj"}
                data = [key for key in data if not key.startswith("-") and
                        (key not in gated or apps[gated[key]])]
                data.sort(key=lambda key: key != "render-3d")
        else:
            if not project:
                raise ValueError("请指定任务或完整版本 ID")
            from .__main__ import resolve_studio_target
            spec, key, tasks = resolve_studio_target(project)
            if key == "." or not spec.resolve().is_relative_to(tasks.resolve()):
                raise ValueError("仅支持工作区内已登记的版本")
            if area in ("continuity", "sequence"):
                from .studio.continuity import view
                if offset or path:
                    raise ValueError("此视图完整返回。请用 query 定位，fields 选列")
                return view(spec, key, tasks, fields=fields,
                            query=query or ("focus" if area == "continuity" else ""),
                            since=since, table=area == "sequence")
            if area in LIVE:
                from .studio.cut_agent import Studio
                client = Studio(key, port, page=True)
                health = client.call("health")
                if health.get("service") != "motionforge-studio" or Path(health.get("tasksRoot","")).resolve() != tasks.resolve():
                    raise ValueError("Studio 工作区不符")
                data = client.call(LIVE[area])
                if area == "sessions":
                    # A heartbeat updates the clock even when the state is identical.
                    for row in data["sessions"]:
                        row.pop("updatedAt", None)
            else:
                data = project_data(area, spec, key, tasks)
            project = key
    except HTTPException as exc:
        raise ValueError(f"{exc.status_code}: {exc.detail}") from exc
    if area == "projects" and query:
        term = query.casefold()
        data = [r for r in data if term in (r["id"]+" "+(r["title"] or "")).casefold()]
    if area in ("blender","deliveries") and query:
        data = [r for r in data if query.casefold() in r["file"].casefold()]
    result = page(data if area == "guides" else public(data), scope=[area,project,resultId,query,path],
                  path="" if area == "guides" else path, fields=fields,
                  limit=limit, offset=offset, since=since)
    if project and not result.get("unchanged"):
        result["projectId"] = project
    if area in ("backgrounds", "music", "report", "history") and not result.get("unchanged"):
        result.update(alerts(public(data)))
    return result


def add_command(commands):
    cmd = commands.add_parser("workspace", help="Read a bounded view across Studio, tools or prior results")
    cmd.add_argument("area", nargs="?", choices=AREAS, default="areas")
    cmd.add_argument("--project")
    cmd.add_argument("--path", default="")
    cmd.add_argument("--fields", help="Comma-separated keys")
    cmd.add_argument("--query", default="")
    cmd.add_argument("--result-id")
    cmd.add_argument("--offset", type=int, default=0)
    cmd.add_argument("--limit", type=int, default=8)
    cmd.add_argument("--since")
    cmd.add_argument("--port", type=int, default=8765)
    cmd.set_defaults(handler=run)


def run(args):
    from .__main__ import report
    report(inspect(args.area, args.project, path=args.path, fields=[k.strip() for k in args.fields.split(",")] if args.fields else None,
                   query=args.query, resultId=args.result_id, offset=args.offset, limit=args.limit,
                   since=args.since, port=args.port))
    return 0
