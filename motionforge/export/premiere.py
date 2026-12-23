"""Premiere interchange via legacy Final Cut Pro XML and linked original media."""
from pathlib import Path
import json
import uuid
from xml.etree import ElementTree as ET

import av

from motionforge.core.cut_color import original
from motionforge.export.interview import captions
from motionforge.export.jianying import placement, _card
from motionforge.export.native_grade import check_editable
from motionforge.schema.project import resolve_asset
from motionforge.versions import version_name


def fields(node, **items):
    for key, value in items.items():
        ET.SubElement(node, key).text = str(value)


def rate(node, fps):
    if abs(fps-round(fps)) > 1e-6:
        raise ValueError("Pr XML 暂只支持整数帧率")
    fields(ET.SubElement(node,"rate"),timebase=round(fps),ntsc="FALSE")


def effect(clip, name, code, kind, params):
    fx = ET.SubElement(ET.SubElement(clip,"filter"),"effect")
    fields(fx, name=name, effectid=code, effecttype="motion" if kind=="video" else "audiolevels",
           mediatype=kind)
    for key, value in params.items():
        param = ET.SubElement(fx,"parameter")
        fields(param, parameterid=key, name=key.title())
        if isinstance(value,dict):
            fields(ET.SubElement(param,"value"), **value)
        else:
            fields(param,value=value)


def stamp(seconds):
    ms = round(seconds*1000)
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


def export_xml(path, project, target, cancel, publish):
    check_editable(project)
    comp = project.compositions["main"]
    layers = sorted((l for l in comp.layers if l.enabled),key=lambda l:l.start)
    shots = [l for l in layers if l.type=="video"]
    if not shots:
        raise ValueError("需要主画面")
    fps = project.meta.fps
    canvas = project.meta.renderCanvas
    duration = project.meta.duration
    root = path.parent
    target = Path(target).resolve()
    side = target.parent/(target.stem+"-素材-"+uuid.uuid4().hex[:8])
    side.mkdir(parents=True,exist_ok=False)
    xml = ET.Element("xmeml", version="5")
    seq = ET.SubElement(xml,"sequence",id="sequence-1")
    fields(seq,name=project.meta.title+" · "+(version_name(path) or "主版"),duration=round(duration*fps))
    rate(seq,fps)
    media = ET.SubElement(seq,"media")
    video = ET.SubElement(media,"video")
    fmt = ET.SubElement(ET.SubElement(video,"format"),"samplecharacteristics")
    rate(fmt,fps)
    fields(fmt,width=canvas.width,height=canvas.height,pixelaspectratio="square",fielddominance="none")
    main = ET.SubElement(video,"track")
    known, assets, grades = {}, {}, []
    count = 0

    def segment(track, file, kind, start, stop, at, speed=1, still=False):
        nonlocal count
        cancel()
        count += 1
        if file not in known:
            native, seconds, w, h = fps, duration, canvas.width, canvas.height
            if not still:
                with av.open(str(file)) as source:
                    stream = getattr(source.streams,kind)[0]
                    seconds = float(stream.duration*stream.time_base if stream.duration else source.duration/av.time_base)
                    if kind=="video":
                        native = float(stream.average_rate)
                        w,h = stream.width,stream.height
            known[file] = (f"file-{len(known)+1}", native, seconds, w, h)
            first = True
        else:
            first = False
        key, native, seconds, w,h = known[file]
        if at+(stop-start)*speed > seconds+1e-5 or at<0:
            raise ValueError(f"{file.name} 原片余量不足")
        item = ET.SubElement(track,"clipitem",id=f"clipitem-{count}")
        fields(item,name=file.name,duration=round(seconds*native/speed))
        rate(item,native)
        # Legacy XML expresses source in/out on the speed-adjusted clip clock.
        fields(item,start=round(start*fps),end=round(stop*fps),
               **{"in":round(at*native/speed),"out":round((at/speed+stop-start)*native)})
        if still:
            fields(item,stillframe="TRUE",alphatype="straight")
        entry = ET.SubElement(item,"file",id=key)
        if first:
            fields(entry,name=file.name,pathurl=file.as_uri(),duration=round(seconds*native))
            rate(entry,native)
            sub = ET.SubElement(ET.SubElement(entry,"media"),kind)
            sample = ET.SubElement(sub,"samplecharacteristics")
            if kind=="video":
                rate(sample,native)
                fields(sample,width=w,height=h,pixelaspectratio="square")
                if still:
                    fields(sub,stillframe="TRUE")
            else:
                fields(sample,depth=24,samplerate=stream.rate)
                fields(sub,channelcount=stream.channels)
        fields(ET.SubElement(item,"sourcetrack"),mediatype=kind,trackindex=1)
        if speed!=1:
            effect(item,"Time Remap","timeremap","video",
                   dict(variablespeed=0,speed=speed*100,reverse="FALSE",frameblending="FALSE"))
        return item,w,h

    last = 0
    for layer in shots:
        if layer.start<last:
            raise ValueError("主画面重叠")
        asset = project.assets[layer.assetId]
        if layer.assetId not in assets:
            assets[layer.assetId] = original(root,asset)
        source = assets[layer.assetId]
        last = layer.out or duration
        item,w,h = segment(main,source,"video",layer.start,last,layer.mediaStart,layer.playbackRate)
        pose = placement(layer,comp.width,comp.height)
        effect(item,"Basic Motion","basic","video",dict(
            scale=100*pose["scale_x"]*max(canvas.width/w,canvas.height/h),
            center=dict(horiz=pose["transform_x"]/2,vert=-pose["transform_y"]/2)))
        grades.append(dict(id=layer.id,file=source.name,start=layer.start,end=last,sourceIn=layer.mediaStart,
                           speed=layer.playbackRate,grade=layer.grade.model_dump() if layer.grade else None,
                           inputLut=asset.inputLut))
    groups = {}
    for layer in layers:
        if layer.type!="video" and not captions(layer):
            groups.setdefault((layer.group or layer.id,layer.start,layer.out or duration),[]).append(layer)
    occupied = []
    for i,((label,start,stop),group) in enumerate(groups.items()):
        cancel()
        image = side/f"graphic-{i:03}.png"
        _card(project,root,group,(start+stop)/2,image)
        slot = next((s for s in occupied if s[0]<=start),None)
        if slot is None:
            slot = [0,ET.SubElement(video,"track")]
            occupied.append(slot)
        segment(slot[1],image,"video",start,stop,0,still=True)
        slot[0] = stop
    audio = ET.SubElement(media,"audio")
    for tr in project.audio.tracks:
        if tr.enabled:
            track = ET.SubElement(audio,"track")
            src = resolve_asset(root,project.assets[tr.assetId].src)
            item,_,_ = segment(track,src,"audio",tr.start,tr.start+tr.dur,tr.mediaStart)
            effect(item,"Audio Levels","audiolevels","audio",dict(level=10**(tr.gainDb/20)))
    lines = [l for l in layers if captions(l)]
    (side/"dialogue.srt").write_text("".join(
        f"{i}\n{stamp(l.start)} --> {stamp(l.out or duration)}\n{l.text}\n\n"
        for i,l in enumerate(lines,1)),encoding="utf-8-sig")
    (side/"clip-grades.json").write_text(json.dumps(dict(shots=grades,
        adjustments=[f.model_dump() for f in project.adjustments]),ensure_ascii=False,indent=2),encoding="utf-8")
    ET.indent(xml)
    content = b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n'+ET.tostring(xml,encoding="utf-8")
    parsed = ET.fromstring(content)
    if len(parsed.findall("./sequence/media/video/track[1]/clipitem"))!=len(shots):
        raise ValueError("Pr XML 镜头数量不符")
    cancel()
    publish()
    with target.open("xb") as output:
        output.write(content)
    return dict(output=str(target),resources=str(side),shots=len(shots),subtitles=len(lines))
