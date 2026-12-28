"""Optional loopback control for Live. Never retries an ambiguous mutation."""

from pathlib import Path
from math import isclose
import json
import socket
import time
import uuid
from .score import read, save
from .build import check
from .host import TARGET, installation, require_enabled, require_host

URL = "/wsmusic/call"
COLORS = [0xCE936A, 0xFFCC59, 0x347BA8, 0x6DA599, 0x9175BE, 0xDB6866, 0x76BED1]


class Client:
    def __init__(self, port=11000, reply=11001, timeout=5):
        require_enabled()
        self.timeout = timeout
        self.host_checked = False
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.socket.bind(("127.0.0.1", reply))
            self.socket.connect(("127.0.0.1", port))
        except OSError:
            self.socket.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.socket.close()

    def call(self, op, **kwargs):
        if op == "status":
            self.host_checked = False
        elif not self.host_checked:
            self.call("status")
        result = self._exchange(op, **kwargs)
        if op == "status":
            require_host(result)
            self.host_checked = True
        return result

    def _exchange(self, op, **kwargs):
        require_enabled()
        from pythonosc.osc_message_builder import OscMessageBuilder
        from pythonosc.osc_message import OscMessage

        uid = uuid.uuid4().hex
        msg = OscMessageBuilder(address=URL)
        msg.add_arg(uid)
        msg.add_arg(
            json.dumps(
                dict(kwargs, op=op), ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
        )
        data = msg.build().dgram
        if len(data) > 58000:
            raise ValueError("Excessive OSC message size. Split the part or use file import.")
        deadline = time.monotonic() + self.timeout
        try:
            self.socket.send(data)
            while time.monotonic() < deadline:
                self.socket.settimeout(max(0.01, deadline - time.monotonic()))
                packet = OscMessage(self.socket.recv(65535))
                if packet.address == URL and len(packet.params) == 2 and packet.params[0] == uid:
                    reply = json.loads(packet.params[1])
                    if "error" in reply:
                        raise RuntimeError(reply.get("details") or reply["error"])
                    return reply["result"]
        except (ConnectionResetError, ConnectionRefusedError, TimeoutError):
            pass
        raise RuntimeError(
            f"{op}: no verified response from WsMusicOSC. Check Live's MIDI slot and inspect status before retrying."
        )


def compare_notes(expected, actual):
    if len(expected) != len(actual):
        raise ValueError(f"Live changed note count: {len(expected)} -> {len(actual)}")
    error = 0.0
    for a, b in zip(sorted(expected), sorted(actual)):
        if a[0] != b[0] or a[3:] != b[3:]:
            raise ValueError(f"Pitch, velocity or mute mismatch: {a} vs {b}")
        error = max(error, abs(a[1] - b[1]), abs(a[2] - b[2]))
    if error > 1 / 960:
        raise ValueError(f"Timing error {error:g} beats")
    return dict(notes=len(expected), max_error_beats=error)


def target_value(target):
    if target == "scratch":
        return target
    file = Path(target).resolve(strict=True)
    if not file.name.startswith("WSM-") or file.suffix.lower() != ".als":
        raise ValueError("Choose a saved WSM-*.als or a deliberately marked scratch Set")
    return str(file)


def make_plan(root, mode="hybrid", mapping=None):
    check(root)
    score = read(root / "score.json")
    if len(score["tempo"]) != 1 or len(score["meter"]) != 1:
        raise ValueError(
            "For tempo or meter changes import the tempo map and aligned files manually."
        )
    result = dict(
        host=TARGET,
        tempo=score["tempo"][0][1],
        meter=score["meter"][0][1:],
        length=score["length_beats"],
        parts=[],
    )
    for i, part in enumerate(score["tracks"]):
        name = part["id"]
        notes = [[p, t, d, v, False] for t, d, p, v in part["notes"]]
        if len(json.dumps(notes).encode("utf-8")) > 54000:
            raise ValueError("Part too long for a single OSC transfer")
        preset = (mapping or {}).get(name, {})
        if mode != "audio":
            result["parts"].append(
                dict(
                    name="WSM:M-" + name,
                    kind="midi",
                    color=COLORS[i % 7],
                    notes=notes,
                    cc=part["cc"],
                    preset=preset,
                    mute=mode == "hybrid" and not preset.get("active"),
                )
            )
        if mode != "midi":
            path = (root / "stems" / (name + ".wav")).resolve(strict=True)
            result["parts"].append(
                dict(
                    name="WSM:A-" + name,
                    kind="audio",
                    color=COLORS[i % 7],
                    file=str(path),
                    mute=bool(mode == "hybrid" and preset.get("active")),
                )
            )
    return result


def stem_plan(root, tempo):
    """Plan an aligned 4/4 WAV-only production that has no MIDI score."""
    import wave

    if (root / "score.json").exists() or (root / "manifest.json").exists():
        raise ValueError("Use the verified score package with --mode audio and no --stems-bpm")
    if not 20 <= tempo <= 999:
        raise ValueError("Invalid Live tempo")
    folder = (root / "stems").resolve(strict=True)
    parts = []
    frames = None
    for file in sorted(folder.glob("*.wav")):
        if file.resolve(strict=True).parent != folder:
            raise ValueError("Stem points outside its directory")
        with wave.open(str(file), "rb") as stream:
            size = stream.getnframes()
            if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (
                2,
                3,
                48000,
            ):
                raise ValueError(f"Expected stereo 48 kHz 24-bit PCM in {file.name}")
            if not size or (frames is not None and frames != size):
                raise ValueError("All stems must be nonempty and of equal length")
            stream.setpos(size - 1)
            if len(stream.readframes(1)) != 6:
                raise ValueError(f"Truncated stem {file.name}")
            frames = size
        parts.append(
            dict(
                name="WSM:A-" + file.stem,
                kind="audio",
                file=str(file),
                color=COLORS[len(parts) % len(COLORS)],
                mute=False,
            )
        )
    if not parts:
        raise ValueError("No WAV stems found")
    return dict(
        host=TARGET,
        tempo=tempo,
        meter=[4, 4],
        length=frames * tempo / (48000 * 60),
        frames=frames,
        sample_rate=48000,
        parts=parts,
    )


def browser_items(client, path):
    page = client.call("browse", path=path)
    entries = page["items"]
    while len(entries) < page["count"]:
        batch = client.call("browse", path=path, start=len(entries))["items"]
        if not batch:
            raise ValueError("Browser changed during scan. Repeat verification.")
        entries.extend(batch)
    return entries


def find_preset(client, path):
    entries = browser_items(client, path[:-1])
    if sum(name == path[-1] and loadable for name, folder, loadable in entries) != 1:
        raise ValueError(f"Unresolved preset {path}. Check live browse before writing.")


def verify(client, mapping):
    """Read host version, capabilities and available presets without touching the Set."""
    current = require_host(client.call("status"))
    instruments = browser_items(client, ["instruments"])
    presets = {}
    for part, spec in mapping.items():
        if spec.get("path"):
            find_preset(client, spec["path"])
            presets[part] = spec["path"]
        elif spec.get("active"):
            raise ValueError(f"Missing preset path for {part}")
    return dict(
        **installation(),
        version=current["version"],
        patch=current["patch"],
        protocol=current["protocol"],
        tracks=len(current["tracks"]),
        track_methods=current["track_methods"],
        methods=current["methods"],
        instruments=[item[0] for item in instruments],
        presets=presets,
        read_only=True,
    )


def apply_plan(client, target, plan, report, blank=False):
    current = require_host(client.call("status"))
    report.update(host=TARGET, version=current["version"], patch=current.get("patch"))
    if current["playing"] or any(
        t["session"] or t["arrangement"] or t["name"].startswith("WSM:") for t in current["tracks"]
    ):
        raise ValueError("Start with a new blank Set, existing clips are never replaced")
    if target == "scratch":
        if (
            current["path"]
            or not current["tracks"]
            or (current["tracks"][0]["name"] != "WSM-LAB" and not blank)
        ):
            raise ValueError("Rename the first empty track WSM-LAB in a new untitled Set")
    elif not current["path"] or Path(current["path"]).resolve() != Path(target):
        raise ValueError("The active Set is not the target")
    for part in plan["parts"]:
        preset = part.get("preset", {})
        if preset.get("active") and not preset.get("path"):
            raise ValueError("An active MIDI part requires a local preset")
        if preset.get("path"):
            find_preset(client, preset["path"])
        if part["kind"] == "audio" and "create_audio_clip" not in current["track_methods"]:
            raise ValueError("This Live version does not expose create_audio_clip")
        if (
            part["kind"] == "midi"
            and "duplicate_clip_to_arrangement" not in current["track_methods"]
        ):
            raise ValueError("This Live version cannot copy Session clips to Arrangement")
    actual = client.call(
        "init", target=target, tempo=plan["tempo"], meter=plan["meter"], blank=blank
    )
    if not isclose(actual, plan["tempo"], abs_tol=0.0001):
        raise ValueError("Tempo mismatch")
    for part in plan["parts"]:
        name = part["name"]
        i = client.call("new", target=target, name=name, kind=part["kind"], color=part["color"])
        identity = dict(target=target, track=i, name=name)
        row = dict(index=i, name=name)
        report["tracks"].append(row)
        preset = part.get("preset", {})
        if preset.get("path"):
            client.call("load", **identity, path=preset["path"])
            for _ in range(25):
                devices = client.call("inspect", track=i)["devices"]
                if devices:
                    break
                time.sleep(0.12)
            if not devices:
                raise ValueError("No instrument found after loading " + name)
            row["device"] = devices[0][0]
        mix = dict(preset.get("mix", {}), mute=part["mute"])
        if part["kind"] == "midi":
            notes = part["notes"]
            row["written"] = compare_notes(
                notes, client.call("midi", **identity, length=plan["length"], notes=notes)
            )
            client.call("duplicate", **identity)
            info = client.call("inspect", track=i)
            row["session"] = compare_notes(notes, info["session"][0])
            row["arrangement"] = compare_notes(notes, info["arrangement"][0])
            row["cc_in_file_only"] = len(part["cc"])
        else:
            client.call("audio", **identity, file=part["file"])
            client.call("unwarp", **identity)
            info = client.call("inspect", track=i)
            wav, warp = info["arrangement"][0]
            if warp or Path(wav).resolve() != Path(part["file"]):
                raise ValueError("Audio path or Warp mismatch")
            row["wav"] = Path(wav).name
        row["mix"] = client.call("mix", **identity, mix=mix)
        if row["mix"][2] != part["mute"]:
            raise ValueError("Mute state mismatch")
    client.call("arrange", target=target, length=plan["length"])
    final = client.call("status")
    for part in report["tracks"]:
        track = final["tracks"][part["index"]]
        if len(track["arrangement"]) != 1:
            raise ValueError("Expected one clip")
        _, start, length = track["arrangement"][0]
        if abs(start) > 1 / 960 or abs(length - plan["length"]) > 0.01:
            raise ValueError("Unexpected clip range " + part["name"])
    report.update(verified=True, tempo=final["tempo"], length=final["length"])
    return report


def arguments(commands):
    sub = commands.add_parser("live", help=f"Local AbletonOSC bridge for {TARGET}").add_subparsers(
        dest="live", required=True
    )
    for op in (
        "verify",
        "status",
        "browse",
        "inspect",
        "plan",
        "build",
        "start",
        "stop",
        "mix",
        "parameter",
        "save",
        "export",
    ):
        cmd = sub.add_parser(op)
        if op in ("save", "export"):
            cmd.add_argument("--target", required=True)
            cmd.add_argument("--prefix", required=True, help="Project track prefix starting WSM:")
            cmd.add_argument("--out", required=True, type=Path, help="New directory under WsMusic/runs")
            if op == "export":
                cmd.add_argument("--rate", type=int, choices=(44100, 48000), required=True)
        if op == "verify":
            cmd.add_argument("--mapping", type=Path)
            cmd.add_argument("--out", type=Path)
        if op in ("plan", "build"):
            cmd.add_argument("package", type=Path)
            cmd.add_argument("--mode", choices=["midi", "audio", "hybrid"], default="hybrid")
            cmd.add_argument(
                "--stems-bpm", type=float, help="Tempo for WAV-only 4/4 stems in audio mode"
            )
            cmd.add_argument("--mapping", type=Path)
            cmd.add_argument("--out", required=True, type=Path)
        if op == "browse":
            cmd.add_argument("path", nargs="+")
            cmd.add_argument("--start", type=int, default=0)
        if op in ("inspect", "mix", "parameter"):
            cmd.add_argument("track", type=int)
        if op in ("mix", "parameter"):
            cmd.add_argument("name")
            cmd.add_argument("settings", type=Path)
        if op in ("start", "stop", "mix", "parameter", "build"):
            cmd.add_argument("--target", required=True)
        if op == "build":
            cmd.add_argument(
                "--blank", action="store_true", help="Allow a pristine unsaved Live default Set"
            )
        if op == "start":
            cmd.add_argument("--beat", type=float, default=0.0)


def execute(a):
    if a.live != "plan":
        require_enabled()
    if a.live in ("save", "export"):
        from .live_io import run
        with Client() as client:
            return run(client, target_value(a.target), a)
    if a.live == "verify":
        if a.out and a.out.exists():
            raise FileExistsError(a.out)
        with Client() as client:
            info = verify(client, read(a.mapping) if a.mapping else {})
        if a.out:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            save(a.out, info)
        return info
    if a.live in ("plan", "build"):
        if a.out.exists():
            raise FileExistsError(a.out)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        if a.stems_bpm is not None:
            if a.mode != "audio" or a.mapping:
                raise ValueError("--stems-bpm requires --mode audio without a MIDI mapping")
            plan = stem_plan(a.package, a.stems_bpm)
        else:
            plan = make_plan(a.package, a.mode, read(a.mapping) if a.mapping else None)
        if a.live == "plan":
            save(a.out, plan)
            return {"tracks": len(plan["parts"]), "plan": str(a.out)}
        report = dict(verified=False, tracks=[])
        try:
            with Client() as client:
                return apply_plan(client, target_value(a.target), plan, report, blank=a.blank)
        except Exception as e:
            report["error"] = str(e)
            raise
        finally:
            save(a.out, report)
    params = {k: getattr(a, k) for k in ("track", "path", "start", "beat", "name") if hasattr(a, k)}
    if hasattr(a, "target"):
        params["target"] = target_value(a.target)
    if a.live == "mix":
        params["mix"] = read(a.settings)
    if a.live == "parameter":
        fields = read(a.settings)
        params.update(
            {k: fields[k] for k in ("device", "index", "device_name", "param_name", "value")}
        )
    with Client() as client:
        return client.call(a.live, **params)
