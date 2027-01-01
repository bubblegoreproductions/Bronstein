from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path

from . import __version__
from . import engine as e

DEFAULT_ROOT = Path(__file__).resolve().parents[3]


def positive(value):
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return n


@contextmanager
def project_lock(project):
    import fcntl
    path = project / "05_FOOTAGE_INDEX" / ".bronstein.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise e.EngineError("Another Bronstein command is using this project. Wait for it to finish.") from exc
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def settings(root):
    config = root / "00_SYSTEM" / "Configuration" / "bronstein.local.json"
    return e.read_json(config) if config.is_file() else {}


def resolve_model(root, value):
    if not value:
        return None
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def parser():
    p = argparse.ArgumentParser(prog="bronstein", description="Local-first media indexing and rough-cut engine.")
    p.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="Bronstein directory (auto-detected by default)")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Check runtime and dependencies without installing anything")
    sub.add_parser("projects", help="List initialized processing projects")
    chat = sub.add_parser("chat", help="Local color-coded Ollama conversation on the external drive")
    chat.add_argument("--new", action="store_true", help="Start a fresh conversation without deleting history")
    chat.add_argument("--no-color", action="store_true", help="Disable ANSI response color")
    init = sub.add_parser("init", help="Create a project with standard folders")
    init.add_argument("project")
    ingest = sub.add_parser("ingest", help="Index original media; does not copy or modify it")
    ingest.add_argument("project")
    ingest.add_argument("paths", nargs="*", type=Path, help="Files or directories; defaults to 01_RAW_FOOTAGE")
    process = sub.add_parser("process", help="Run and resume processing stages")
    process.add_argument("project")
    process.add_argument("--scene-threshold", type=float, default=.30)
    process.add_argument("--model-dir", help="Existing local CTranslate2/faster-whisper model directory")
    process.add_argument("--device", default=None)
    process.add_argument("--compute-type", default=None)
    process.add_argument("--only", help="Process an asset ID prefix")
    status = sub.add_parser("status", help="Report processing stages and errors")
    status.add_argument("project")
    status.add_argument("--verbose", action="store_true")
    search = sub.add_parser("search", help="Search locally available transcript segments")
    search.add_argument("project")
    search.add_argument("term")
    search.add_argument("--limit", type=positive, default=100)
    rank = sub.add_parser("rank", help="Generate a ranked candidate list and offline review page")
    rank.add_argument("project")
    rank.add_argument("--count", type=positive, default=20)
    rank.add_argument("--window", type=positive, default=30, help="Candidate duration in seconds")
    rank.add_argument("--stride", type=positive, default=10, help="Candidate start spacing in seconds")
    rank.add_argument("--profile", choices=sorted(e.PROFILES), default="balanced")
    rank.add_argument("--max-per-source", type=positive, help="Optional cap on candidates per unique original")
    rank.add_argument("--brief", default="", help="Editorial context retained for human/Codex review")
    rank.add_argument("--keyword", action="append", default=[], help="Literal transcript search term (repeatable)")
    approve = sub.add_parser("approve", help="Create an ordered selection JSON from a candidate run")
    approve.add_argument("project")
    approve.add_argument("run_id")
    approve.add_argument("ids", nargs="*")
    approve.add_argument("--all", action="store_true", help="Explicitly approve all candidates in ranked order")
    desk = sub.add_parser("desk", help="Show or create a desk: settings, house rules and rulings for one department or client")
    desk.add_argument("name")
    desk.add_argument("--create", action="store_true")
    def editor_options(command):
        command.add_argument("--desk", default="default", help="Which desk's settings and taste to use")
        command.add_argument("--brief", default="", help="What to look for, in plain words")
        command.add_argument("--clips", type=positive, help="How many clips to suggest this time")
        command.add_argument("--editor", choices=["local", "claude", "signals"], default="local")
        command.add_argument("--share-with-claude", action="store_true",
                             help="Approve sending this run's transcript excerpts and stills to Claude")
        command.add_argument("--frames", choices=["auto", "0", "1", "2", "3", "4"], default="auto", help="Stills per moment")
        command.add_argument("--again", action="store_true", help="Repeat an identical earlier run")
    weekly = sub.add_parser("weekly", help="One long video in, a clip review page out")
    weekly.add_argument("project")
    weekly.add_argument("video", type=Path)
    editor_options(weekly)
    propose = sub.add_parser("propose", help="Ask an editor for clips from footage already processed")
    propose.add_argument("project")
    propose.add_argument("--only", help="Limit to an asset ID prefix")
    editor_options(propose)
    decide = sub.add_parser("decide", help="Check Claude's decision file and build the review page")
    decide.add_argument("project")
    decide.add_argument("run_id")
    decide.add_argument("--file", type=Path)
    compare = sub.add_parser("compare", help="Blind review of two editors' picks for the same brief")
    compare.add_argument("project")
    compare.add_argument("first")
    compare.add_argument("second")
    finish = sub.add_parser("finish", help="Render a downloaded review: clips, captions, covers, draft posting plan")
    finish.add_argument("project")
    finish.add_argument("review", type=Path)
    finish.add_argument("--start-date", help="First posting date, like 2027-01-15 (default: tomorrow)")
    rough = sub.add_parser("roughcut", help="Render a previously approved selection from originals")
    rough.add_argument("project")
    rough.add_argument("selection", type=Path)
    rough.add_argument("--width", type=positive, default=1280)
    rough.add_argument("--height", type=positive, default=720)
    rough.add_argument("--fps", type=positive, default=30)
    return p


def suggest(root, project, args):
    """weekly = ingest + process + propose for one file. Each finished step is cached, so rerunning resumes."""
    from .desk import Desk
    from .editor import propose
    desk = Desk(root, args.desk)
    if args.clips:
        desk.settings = desk.check({**desk.settings, "clips": args.clips, "pool": max(desk.settings["pool"], args.clips)})
    if args.editor == "claude" and not args.share_with_claude:
        propose(project, desk, seat="claude")  # explains the approval before any long processing starts
    only = getattr(args, "only", None)
    if args.command == "weekly":
        video = args.video.expanduser()
        if not video.is_file() or video.suffix.lower() not in e.EXTENSIONS:
            raise e.EngineError(f"Not a readable video or audio file: {video}")
        if e.ingest(project, [video])["errors"]:
            raise e.EngineError("The video could not be indexed. See the message above.")
        with e.connect(project) as con:
            row = con.execute("SELECT asset_id FROM sources WHERE locator=?", (e.locator(project, video.resolve()),)).fetchone()
        if not row:
            raise e.EngineError("That file sits in a generated folder. Use the original recording.")
        only = row["asset_id"]
        config = settings(root)
        result = e.process(project, root, threshold=.30, model_dir=resolve_model(root, config.get("model_dir")),
                           device=config.get("device", "cpu"), compute_type=config.get("compute_type", "int8"), only=only)
        if result["failed"]:
            raise e.EngineError("Processing failed. Fix the problem above and run the same command; finished steps are kept.")
    page = propose(project, desk, seat=args.editor, brief=args.brief, only=only, frames=args.frames,
                   share=args.share_with_claude, again=args.again)
    print(f"{'Packet' if page.name == 'packet.json' else 'Review'}: {page}")
    return 0


def main(argv=None):
    args = parser().parse_args(argv)
    root = args.root.expanduser().resolve()
    try:
        if args.command == "chat":
            from .chat import chat
            return chat(root, new=args.new, no_color=args.no_color)
        if args.command == "doctor":
            config = settings(root)
            model = resolve_model(root, config.get("model_dir"))
            data = {"bronstein": __version__, "root": str(root), "python": sys.version.split()[0],
                    "platform": platform.platform(), "architecture": platform.machine(),
                    "ffmpeg": shutil.which("ffmpeg"), "ffprobe": shutil.which("ffprobe"),
                    "faster_whisper": importlib.util.find_spec("faster_whisper") is not None,
                    "configured_model": str(model) if model else None,
                    "local_model_present": bool(model and all((model / f).is_file() for f in ("model.bin", "tokenizer.json", "config.json"))),
                    "free_gib": round(shutil.disk_usage(root if root.exists() else root.parent).free / 2**30, 2)}
            if data["ffmpeg"] and data["ffprobe"]:
                try:
                    encoders = e.command(["ffmpeg", "-hide_banner", "-encoders"])
                    data["libx264_available"] = any(" libx264 " in line for line in encoders.splitlines())
                    data["aac_available"] = any(" aac " in line for line in encoders.splitlines())
                    from .deliver import filters
                    data["can_burn_captions"] = "ass" in filters()
                    data["can_draw_titles"] = "drawtext" in filters()
                    data["ffmpeg_version"] = e.command(["ffmpeg", "-version"]).splitlines()[0]
                    data["ffprobe_version"] = e.command(["ffprobe", "-version"]).splitlines()[0]
                except (e.EngineError, OSError, IndexError) as exc:
                    data["codec_check_error"] = str(exc)
            data["core_ready"] = bool(data["ffmpeg"] and data["ffprobe"] and
                                      data.get("libx264_available") and data.get("aac_available"))
            print(json.dumps(data, indent=2))
            return int(not data["core_ready"])
        if args.command == "projects":
            folder = root / "01_PROJECTS"
            if folder.is_dir():
                for project in sorted(folder.iterdir()):
                    if (project / "05_FOOTAGE_INDEX" / "bronstein.sqlite3").is_file():
                        print(project.name)
            return 0
        if args.command == "init":
            print(e.initialize(root, args.project))
            return 0
        if args.command == "desk":
            from .desk import Desk
            desk = Desk.create(root, args.name) if args.create else Desk(root, args.name)
            print(json.dumps({"folder": str(desk.folder), "settings": desk.settings, "scoreboard": desk.scoreboard()}, indent=2))
            return 0
        project = e.project_path(root, args.project)
        if not (project / "05_FOOTAGE_INDEX" / "bronstein.sqlite3").is_file():
            raise e.EngineError(f"Project not initialized: {args.project}. Run init first.")
        with project_lock(project):
            if args.command == "ingest":
                result = e.ingest(project, args.paths or [project / "01_RAW_FOOTAGE"])
                print(json.dumps(result, indent=2))
                return int(result["errors"] > 0)
            if args.command == "process":
                if not 0 < args.scene_threshold < 1:
                    raise e.EngineError("Scene threshold must be between 0 and 1")
                config = settings(root)
                model = resolve_model(root, args.model_dir or config.get("model_dir"))
                result = e.process(project, root, threshold=args.scene_threshold, model_dir=model,
                                   device=args.device or config.get("device", "cpu"),
                                   compute_type=args.compute_type or config.get("compute_type", "int8"), only=args.only)
                print(json.dumps(result, indent=2))
                return int(result["failed"] > 0)
            if args.command == "status":
                data = e.status(project)
                if not args.verbose:
                    data.pop("stages")
                print(json.dumps(data, indent=2))
                return 0
            if args.command == "search":
                results = []
                with e.connect(project) as con:
                    for asset in e.active_assets(con):
                        path = e.asset_outputs(project, asset["id"])["transcript"]
                        if path.is_file() and e.stage_done(con, asset["id"], "transcription"):
                            for segment in e.read_json(path)["segments"]:
                                if args.term.casefold() in segment["text"].casefold():
                                    results.append({"asset_id": asset["id"], "source_name": asset["name"], **segment})
                print(json.dumps(results[:args.limit], indent=2, ensure_ascii=False))
                return 0
            if args.command == "rank":
                manifest, html, count = e.rank(project, count=args.count, window=args.window, stride=args.stride,
                                               keywords=args.keyword, brief=args.brief, profile=args.profile, max_per_source=args.max_per_source)
                print(f"Candidates: {count}\nManifest: {manifest}\nReview: {html}")
                return 0
            if args.command == "approve":
                if args.all and args.ids:
                    raise e.EngineError("Use candidate IDs OR --all, not both")
                ids = [c["id"] for c in e.manifest_for(project, args.run_id)["candidates"]] if args.all else args.ids
                print(e.approve(project, args.run_id, ids))
                return 0
            if args.command in ("weekly", "propose"):
                return suggest(root, project, args)
            if args.command == "decide":
                from .editor import decide
                print(f"Review: {decide(project, args.run_id, args.file)}")
                return 0
            if args.command == "compare":
                from .editor import compare
                print(f"Review: {compare(project, args.first, args.second)}")
                return 0
            if args.command == "finish":
                from .deliver import finish, parse_date
                start = parse_date(args.start_date) if args.start_date else None
                print(json.dumps(finish(project, root, args.review, start_date=start), indent=2, ensure_ascii=False))
                return 0
            if args.command == "roughcut":
                if args.width % 2 or args.height % 2:
                    raise e.EngineError("Width and height must be even")
                print(f"Rough cut: {e.roughcut(project, root, args.selection, width=args.width, height=args.height, fps=args.fps)}")
                return 0
    except (e.EngineError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Bronstein: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Bronstein: interrupted; rerun to resume cached processing.", file=sys.stderr)
        return 130
    return 0
