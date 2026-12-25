"""Portable reconstruction of straight, printed arrangements from WsMusicOSC."""
from copy import deepcopy
import gzip
from pathlib import Path
import shutil
import wave
from xml.etree import ElementTree as ET

from .host import installation
from .live_io import digest

SEQ = "DeviceChain/MainSequencer/"
EVENTS = "/ArrangerAutomation/Events"


def put(node, path, value):
    element = node.find(path)
    if element is None:
        raise ValueError(f"Unsupported Live 12 template: {path}")
    element.set("Value", str(value))


def read_als(file):
    with gzip.open(file) as stream:
        return ET.parse(stream).getroot()


def midi_data(clip, notes):
    data = clip.find("Notes")
    keys = data.find("KeyTracks")
    keys.clear()
    data.find("PerNoteEventStore/EventLists").clear()
    data.find("NoteProbabilityGroups").clear()
    put(data, "NoteIdGenerator/NextId", len(notes) + 1)
    groups = {}
    for i, (pitch, time, length, velocity, muted) in enumerate(notes, 1):
        if pitch not in groups:
            k = ET.SubElement(keys, "KeyTrack", Id=str(len(groups)))
            groups[pitch] = ET.SubElement(k, "Notes")
            ET.SubElement(k, "MidiKey", Value=str(int(pitch)))
        e = ET.SubElement(groups[pitch], "MidiNoteEvent", Time=str(time), Duration=str(length),
                          Velocity=str(velocity), OffVelocity="64", NoteId=str(i))
        if muted:
            e.set("IsEnabled", "false")


def audio_data(clip, row, root):
    src = Path(row["file"])
    file = root / "Samples" / "Imported" / f"{row['index']:02d}-{src.name}"
    file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, file)
    if digest(file) != row["sha256"]:
        raise ValueError("Source changed after readback")
    with wave.open(str(file)) as stream:
        frames, rate = stream.getnframes(), stream.getframerate()
    for key, value in dict(RelativePathType=3, RelativePath=file.relative_to(root).as_posix(),
                           Path=file.as_posix(), LivePackName="", LivePackId="",
                           OriginalFileSize=file.stat().st_size, OriginalCrc=0).items():
        put(clip, "SampleRef/FileRef/" + key, value)
    for key, value in dict(DefaultDuration=frames, DefaultSampleRate=rate,
                           LastModDate=int(file.stat().st_mtime)).items():
        put(clip, "SampleRef/" + key, value)
    for key, value in dict(PitchFine=0, PitchCoarse=0, SampleVolume=1,
                           IsWarped="false", Fade="false").items():
        put(clip, key, value)
    markers = clip.find("WarpMarkers")
    markers.clear()
    for i in range(2):
        ET.SubElement(markers, "WarpMarker", Id=str(i), SecTime=str(i*frames/rate),
                      BeatTime=str(i*row["beats"]))


def write_set(data, root):
    resources = Path(installation()["default_executable"]).parents[1] / "Resources"
    tree = read_als(resources / "Builtin/Templates/DefaultLiveSet.als")
    lessons = resources / "Core Library/Lessons/Demo Songs"
    demo = next(lessons.glob("*12 Intro*als"), None)
    if not demo:
        raise ValueError("Missing Live 12 Core Library clip template")
    # Use factory XML structure only. Discard all events, automation and sample references.
    templates = read_als(demo)
    song = tree.find("LiveSet")
    tracks = song.find("Tracks")
    bases = {k: tracks.find(k + "Track") for k in ("Midi", "Audio")}
    for track in list(tracks):
        if track.tag != "ReturnTrack":
            tracks.remove(track)
    uid = int(song.find("NextPointeeId").get("Value")) + 1000
    beats = data["beats"]
    put(song, "MainTrack/DeviceChain/Mixer/Tempo/Manual", data["tempo"])
    put(song, "SelectedDocumentViewInMainWindow", 0)
    put(song, "Transport/LoopStart", 0)
    put(song, "Transport/LoopLength", beats)
    put(song, "TimeSelection/OtherTime", beats)
    put(song, "HighlightedTrackIndex", 0)
    put(song, "Annotation", "WsMusicOSC arrangement snapshot / printed audio and MIDI guides")
    for i, row in enumerate(data["tracks"]):
        if abs(row["volume"] - .85) > 1e-5:
            raise ValueError("Snapshot only supports unity-gain stems")
        midi = "notes" in row
        kind, lane = ("Midi", "ClipTimeable") if midi else ("Audio", "Sample")
        tr = deepcopy(bases[kind])
        tr.set("Id", str(100 + i))
        for item in tr.iter():
            if "Id" in item.attrib and (item.tag == "Pointee" or item.tag.endswith("Target")):
                item.set("Id", str(uid))
                uid += 1
        for field in ("EffectiveName", "UserName"):
            put(tr, "Name/" + field, row["name"])
        put(tr, "DeviceChain/Mixer/Speaker/Manual", str(not row["mute"]).lower())
        put(tr, "DeviceChain/Mixer/Pan/Manual", row["pan"])
        put(tr, "DeviceChain/Mixer/Volume/Manual", 1)
        color = (13, 11, 3, 19, 16, 25, 40)[i % 7]
        put(tr, "Color", color)
        path = SEQ + lane + EVENTS
        clip = deepcopy(templates.find(".//" + kind + "Track/" + path + "/" + kind + "Clip"))
        clip.attrib.update(Time="0", Id=str(i + 1))
        clip.find("Envelopes/Envelopes").clear()
        limit = beats if midi else beats * 60 / data["tempo"]
        for key, value in {"Name": row["clip"], "CurrentStart": 0, "CurrentEnd": beats,
                           "Loop/LoopStart": 0, "Loop/LoopEnd": limit, "Loop/OutMarker": limit,
                           "Loop/HiddenLoopEnd": limit, "Loop/LoopOn": "false", "TakeId": -1,
                           "ScrollerTimePreserver/RightTime": limit, "Color": color,
                           "TimeSelection/AnchorTime": 0, "TimeSelection/OtherTime": 0,
                           "Annotation": "", "Disabled": "false", "IsInKey": "false"}.items():
            put(clip, key, value)
        if midi:
            midi_data(clip, row["notes"])
        else:
            audio_data(clip, row, root)
        tr.find(path).append(clip)
        tracks.insert(i, tr)
    put(song, "NextPointeeId", uid + 1)
    file = root / "WSM-Arrangement.als"
    with gzip.open(file, "wb") as stream:
        stream.write(ET.tostring(tree, encoding="utf-8", xml_declaration=True))
    saved = read_als(file).find("LiveSet")
    ids = [e.get("Id") for e in saved.iter() if "Id" in e.attrib and
           (e.tag.endswith("Target") or e.tag == "Pointee")]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate Live automation IDs")
    for row, track in zip(data["tracks"], saved.find("Tracks")):
        if track.find("Name/UserName").get("Value") != row["name"]:
            raise ValueError("Track order changed")
        if "notes" in row:
            notes = [(int(k.find("MidiKey").get("Value")), float(e.get("Time")),
                      float(e.get("Duration")), float(e.get("Velocity")),
                      e.get("IsEnabled") == "false")
                     for k in track.findall(".//MidiClip/Notes/KeyTracks/KeyTrack")
                     for e in k.findall("Notes/MidiNoteEvent")]
            if sorted(notes) != sorted(map(tuple, row["notes"])):
                raise ValueError("MIDI event mismatch")
        else:
            rel = track.find(".//AudioClip/SampleRef/FileRef/RelativePath").get("Value")
            if digest(root / rel) != row["sha256"]:
                raise ValueError("Sample mismatch")
    return file
