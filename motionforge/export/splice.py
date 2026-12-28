"""Join independently coded H.264 groups from two Studio renders, without re-encoding."""

import av


def _idr(packet, size):
    """The first coded slice must reset the decoder, not just be an I picture."""
    data = memoryview(packet)
    pos = 0
    while pos + size < len(data):
        length = int.from_bytes(data[pos:pos + size], "big")
        pos += size
        if not 0 < length <= len(data) - pos:
            return False
        kind = data[pos] & 31
        if 1 <= kind <= 5:
            return kind == 5
        pos += length
    return False


def _signature(stream):
    video = stream.codec_context
    if (video.name != "h264" or video.pix_fmt != "yuv420p" or stream.start_time != 0
            or not video.extradata or video.extradata[:1] != b"\x01" or len(video.extradata) < 6):
        raise ValueError("需要从零开始的 AVC 视频")
    return (stream.time_base, stream.average_rate, video.width, video.height,
            video.extradata, video.color_range, video.colorspace, video.color_primaries, video.color_trc)


def _packets(media, count, tick, group, cancel):
    stream = media.streams.video[0]
    length_size = (stream.codec_context.extradata[4] & 3) + 1
    if stream.frames != count:
        raise ValueError("视频帧数不一致")
    seen = set()
    index = 0
    for packet in media.demux(stream):
        if not packet.size:
            continue
        if not index % 32:
            cancel()
        if (packet.duration != tick or packet.pts is None or packet.dts is None
                or packet.pts % tick or packet.dts % tick or index >= count):
            raise ValueError("视频帧时间戳不连续")
        start = index - index % group
        frame = packet.pts // tick
        if index == start:
            if frame != start or not packet.is_keyframe or not _idr(packet, length_size):
                raise ValueError("拼接边界缺少独立关键帧")
            seen.clear()
        if not start <= frame < min(start + group, count) or frame in seen:
            raise ValueError("画面时间戳跨越关键帧边界")
        seen.add(frame)
        index += 1
        yield packet
    if index != count:
        raise ValueError("视频帧不完整")


def splice(source, patch, pending, span, frames, group, cancel):
    """The two files must have the same SPS/PPS, clocks, IDR grid and reorder delay."""
    start, stop = span
    if not 0 <= start < stop <= frames or start % group or (stop < frames and stop % group):
        raise ValueError("补帧区间必须覆盖完整关键帧组")
    cancel()
    with av.open(str(source)) as base, av.open(str(patch)) as edit:
        template = base.streams.video[0]
        if _signature(template) != _signature(edit.streams.video[0]):
            raise ValueError("编码器参数发生变化")
        interval = 1 / (template.time_base * template.average_rate)
        if interval.denominator != 1:
            raise ValueError("视频时基无法精确表示帧率")
        tick = int(interval)
        old = _packets(base, frames, tick, group, cancel)
        new = _packets(edit, stop - start, tick, group, cancel)
        with av.open(str(pending), "w") as out:
            target = out.add_stream_from_template(template)
            target.time_base = template.time_base
            for index, packet in enumerate(old):
                if index == 0:
                    initial_dts = packet.dts
                if start <= index < stop:
                    packet = next(new)
                    packet.pts += start * tick
                    packet.dts += start * tick
                if packet.dts != initial_dts + index * tick:
                    raise ValueError("两次渲染的解码顺序不兼容")
                packet.stream = target
                out.mux(packet)
            if next(new, None) is not None:
                raise ValueError("补帧区间长度发生变化")
