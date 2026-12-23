"""WsMusic additions to AbletonOSC. Executed inside Ableton Live 12 Suite."""

import json
import os
import traceback
import Live
from .manager import Manager
from .location import RUNS


def within(path):
    return os.path.normcase(os.path.realpath(path)).startswith(
        os.path.normcase(os.path.realpath(RUNS)) + os.sep
    )


def notes(clip):
    return [
        [n.pitch, n.start_time, n.duration, n.velocity, n.mute]
        for n in clip.get_notes_extended(0, 128, 0, clip.length)
    ]


def item_info(item):
    return [item.name, item.is_folder, item.is_loadable]


def browse(path):
    browser = Live.Application.get_application().browser
    if path[0] not in ("instruments", "sounds", "drums", "packs", "audio_effects"):
        raise ValueError("Unknown browser root")
    item = getattr(browser, path[0])
    for name in path[1:]:
        matches = [c for c in item.children if c.name == name]
        if len(matches) != 1:
            raise ValueError("Browser item not unique: " + name)
        item = matches[0]
    return item


class Surface(Manager):
    def init_api(self):
        super().init_api()
        self.stock = self.osc_server._callbacks.copy()
        # Do not expose unrestricted Live mutation or wildcard commands.
        self.osc_server.clear_handlers()
        for name in (
            "/live/application/get/version",
            "/live/song/get/tempo",
            "/live/song/get/num_tracks",
            "/live/test",
        ):
            self.osc_server.add_handler(name, self.stock[name])
        self.osc_server.add_handler("/wsmusic/call", self.request)
        self.handled = {}
        self.scratch_song = None

    def request(self, params):
        uid, payload = params
        if uid in self.handled:
            return uid, self.handled[uid]
        try:
            result = self.dispatch(json.loads(payload))
            answer = json.dumps({"result": result}, allow_nan=False)
            if len(answer) > 59000:
                raise ValueError("Response too large, request a smaller page")
        except Exception as e:
            answer = json.dumps({"error": str(e), "details": traceback.format_exc()[-700:]})
        if len(self.handled) > 64:
            self.handled.pop(next(iter(self.handled)))
        self.handled[uid] = answer
        return uid, answer

    def dispatch(self, p):
        song = self.song
        app = Live.Application.get_application()
        op = p["op"]
        path = getattr(song, "file_path", "")
        if op == "status":
            return dict(
                protocol=2,
                version=self.stock["/live/application/get/version"]([]),
                patch=getattr(app, "get_bugfix_version", lambda: None)(),
                name=getattr(song, "name", ""),
                path=path,
                tempo=song.tempo,
                playing=song.is_playing,
                time=song.current_song_time,
                length=song.song_length,
                tracks=[
                    dict(
                        id=i,
                        name=t.name,
                        midi=t.has_midi_input,
                        devices=[d.name for d in t.devices],
                        session=[j for j, s in enumerate(t.clip_slots) if s.has_clip],
                        arrangement=[(c.name, c.start_time, c.length) for c in t.arrangement_clips],
                        level=getattr(t, "output_meter_level", 0) if t.has_audio_output else 0,
                        mute=t.mute,
                    )
                    for i, t in enumerate(song.tracks)
                ],
                methods=[
                    n
                    for n in ("save", "save_as", "export_audio", "render", "file_path")
                    if hasattr(song, n)
                ],
                track_methods=[
                    n
                    for n in ("create_midi_clip", "create_audio_clip", "duplicate_clip_to_arrangement")
                    if song.tracks and hasattr(song.tracks[0], n)
                ],
            )
        if op == "browse":
            item = browse(p["path"])
            start = p.get("start", 0)
            children = list(item.children)
            return {
                "count": len(children),
                "items": [item_info(c) for c in children[start : start + 200]],
            }
        if op == "inspect":
            t = song.tracks[p["track"]]
            return dict(
                volume=t.mixer_device.volume.value,
                pan=t.mixer_device.panning.value,
                devices=[
                    [
                        d.name,
                        [[i, v.name, v.value, v.min, v.max] for i, v in enumerate(d.parameters)][:100],
                    ]
                    for d in t.devices
                ],
                session=[
                    notes(s.clip) if s.has_clip and s.clip.is_midi_clip else [] for s in t.clip_slots
                ],
                arrangement=[
                    notes(c) if c.is_midi_clip else [c.file_path, c.warping]
                    for c in t.arrangement_clips
                ],
            )
        # The unsaved scratch option requires a deliberate marker in a blank Set.
        if (
            op == "init"
            and not path
            and p.get("target") == "scratch"
            and p.get("blank") is True
            and [t.name for t in song.tracks] == ["1-MIDI", "2-MIDI", "3-Audio", "4-Audio"]
            and not any(
                t.devices or t.arrangement_clips or any(s.has_clip for s in t.clip_slots)
                for t in song.tracks
            )
        ):
            self.scratch_song = song
        scratch = (
            not path
            and p.get("target") == "scratch"
            and len(song.tracks) > 0
            and (song.tracks[0].name == "WSM-LAB" or song == self.scratch_song)
            and not any(
                t.arrangement_clips or any(slot.has_clip for slot in t.clip_slots)
                for t in song.tracks
                if not t.name.startswith("WSM:")
            )
        )
        saved = (
            path
            and within(path)
            and os.path.basename(path).startswith("WSM-")
            and os.path.normcase(os.path.realpath(path))
            == os.path.normcase(os.path.realpath(p["target"]))
        )
        if not (scratch or saved):
            raise ValueError("Select a saved WSM-*.als inside this workspace's runs directory")
        if op == "stop":
            song.stop_playing()
            return True
        if song.is_playing or song.record_mode or song.session_record:
            raise ValueError("Stop playback and recording first")
        if op == "start":
            song.current_song_time = p.get("beat", 0.0)
            song.start_playing()
            return True
        if op == "arrange":
            app.view.show_view("Arrangement")
            if song.back_to_arranger:
                song.back_to_arranger = False
            song.loop = False
            song.loop_start = 0.0
            song.loop_length = float(p["length"])
            song.current_song_time = 0.0
            return True
        if op == "init":
            if any(
                t.arrangement_clips
                or any(s.has_clip for s in t.clip_slots)
                or t.name.startswith("WSM:")
                for t in song.tracks
            ):
                raise ValueError("Expected a blank test Set")
            song.tempo = float(p["tempo"])
            song.signature_numerator, song.signature_denominator = p["meter"]
            return song.tempo
        if op == "new":
            if (
                p["kind"] not in ("audio", "midi")
                or any(t.name == p["name"] for t in song.tracks)
                or not p["name"].startswith("WSM:")
            ):
                raise ValueError("Track name in use")
            self.stock["/live/song/create_" + p["kind"] + "_track"]([-1])
            t = song.tracks[-1]
            t.name = p["name"]
            t.color = p["color"]
            return len(song.tracks) - 1
        i = p["track"]
        t = song.tracks[i]
        if not t.name.startswith("WSM:") or t.name != p.get("name"):
            raise ValueError("Track identity changed")
        if op == "mix":
            m = t.mixer_device
            for k, v in p["mix"].items():
                if k == "send":
                    m.sends[0].value = float(v)
                elif k == "mute":
                    t.mute = bool(v)
                elif k in ("volume", "panning"):
                    self.stock["/live/track/set/" + k]([i, float(v)])
                else:
                    raise ValueError("Unknown mixer field")
            return [m.volume.value, m.panning.value, t.mute]
        if op == "parameter":
            dev = t.devices[p["device"]]
            param = dev.parameters[p["index"]]
            if (
                dev.name != p["device_name"]
                or param.name != p["param_name"]
                or not param.min <= p["value"] <= param.max
            ):
                raise ValueError("Parameter identity or range changed")
            param.value = float(p["value"])
            return param.value
        if op == "load":
            item = browse(p["path"])
            if not item.is_loadable or (len(t.devices) and p["path"][0] != "audio_effects"):
                raise ValueError("Load only into an empty instrument slot")
            song.view.selected_track = t
            app.browser.load_item(item)
            return item.name
        if op == "midi":
            if t.clip_slots[0].has_clip or t.arrangement_clips:
                raise ValueError("Refuse to overwrite clips")
            self.stock["/live/clip_slot/create_clip"]([i, 0, float(p["length"])])
            clip = t.clip_slots[0].clip
            clip.name = t.name
            clip.looping = False
            clip.color = t.color
            data = [value for note in p["notes"] for value in note]
            self.stock["/live/clip/add/notes"]([i, 0] + data)
            return notes(clip)
        if op == "duplicate":
            if t.arrangement_clips:
                raise ValueError("Arrangement is occupied")
            t.duplicate_clip_to_arrangement(t.clip_slots[0].clip, 0.0)
            return len(t.arrangement_clips)
        if op == "audio":
            file = p["file"]
            if t.arrangement_clips or not within(file) or not file.lower().endswith(".wav"):
                raise ValueError("Invalid WAV destination or source")
            t.create_audio_clip(file, 0.0)
            return len(t.arrangement_clips)
        if op == "unwarp":
            clip = t.arrangement_clips[0]
            clip.warping = False
            return clip.warping
        raise ValueError("Unrecognized request")