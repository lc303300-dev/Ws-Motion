"""Offline MediaPipe person mattes, tracked on the timing-locked edit proxy."""

import hashlib
from uuid import uuid4

import av
import cv2
import numpy as np

from motionforge.io import replace_file
from .workflow import digest

WIDTH, HEIGHT = 256, 144
GRID = np.stack(np.meshgrid(np.arange(WIDTH), np.arange(HEIGHT)), axis=-1).astype("float32")
ALGORITHM = "selfie6-flow-v1"


def restrict(mask, bounds):
    """Feather a static subject area for locked cameras with distracting set pieces."""
    if not bounds:
        return mask
    l, t, r, b = bounds
    x, y = (GRID + 0.5).transpose(2, 0, 1)
    fade = np.clip(
        1
        + np.minimum(
            np.minimum(x - l * WIDTH, r * WIDTH - x), np.minimum(y - t * HEIGHT, b * HEIGHT - y)
        )
        / 9,
        0,
        1,
    )
    fade = (fade * fade * (3 - 2 * fade))[..., None]
    return mask * fade + (1 - fade) * np.array([0, 0, 1], np.float32)


class BoundedMasks:
    def __init__(self, raw, bounds):
        self.raw = raw
        self.bounds = bounds

    def __len__(self):
        return len(self.raw)

    def __getitem__(self, index):
        if isinstance(index, tuple):
            n, *slices = index
            return self[n][tuple(slices)]
        return np.uint8(
            np.rint(255 * restrict(self.raw[index].astype(np.float32) / 255, self.bounds))
        )


def create_session(model):
    import onnxruntime as ort

    ort.set_default_logger_severity(3)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    session = ort.InferenceSession(
        str(model), sess_options=opts, providers=["CPUExecutionProvider"]
    )
    if session.get_inputs()[0].shape != [1, 256, 256, 3] or session.get_outputs()[0].shape != [
        1,
        256,
        256,
        6,
    ]:
        raise ValueError("Expected MediaPipe selfie multiclass NHWC logits")
    return session


def segment(session, rgb):
    tensor = cv2.resize(rgb, (256, 256), interpolation=cv2.INTER_LINEAR).astype("float32") / 255
    logits = session.run(None, {session.get_inputs()[0].name: tensor[None]})[0][0]
    if not np.isfinite(logits).all():
        raise ValueError("Non-finite segmentation")
    p = np.exp(logits - logits.max(-1, keepdims=True))
    p /= p.sum(-1, keepdims=True)
    # Store skin, clothing and environment. Hair and accessories stay on the base grade.
    masks = np.stack((p[..., 2] + p[..., 3], p[..., 4], p[..., 0]), axis=-1)
    masks = cv2.resize(masks, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(masks, (0, 0), 1.25)


def motion(a, b):
    return cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 3, 17, 2, 5, 1.2, 0)


def warp(x, flow):
    return cv2.remap(x, GRID + flow, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def between(a, b, ma, mb, count):
    """Transport masks in both directions, never blend through a hard cut."""
    if count < 2:
        return
    if cv2.absdiff(a, b).mean() > 36:
        for i in range(1, count):
            yield ma if i * 2 < count else mb
        return
    forward, backward = motion(a, b), motion(b, a)
    for i in range(1, count):
        t = i / count
        yield cv2.addWeighted(warp(ma, -t * forward), 1 - t, warp(mb, -(1 - t) * backward), t, 0)


def cache_path(folder, source_hash, model_hash, step=4):
    key = hashlib.sha256(f"{ALGORITHM}:{source_hash}:{model_hash}:{step}".encode()).hexdigest()
    return folder / f"{key}.npy"


def matte_cache(source, session, model_hash, folder, step=4):
    if not 1 <= step <= 8:
        raise ValueError("Mask interval must be 1..8 frames")
    folder.mkdir(parents=True, exist_ok=True)
    path = cache_path(folder, digest(source), model_hash, step)
    with av.open(str(source)) as con:
        stream = con.streams.video[0]
        total = stream.frames
        shape = (total, HEIGHT, WIDTH, 3)
        if not total:
            raise ValueError("Mask generation needs a known frame count")
        if path.exists():
            cached = np.load(path, mmap_mode="r", allow_pickle=False)
            if cached.shape != shape or cached.dtype != np.uint8:
                raise ValueError(f"Invalid matte cache: {path}")
            return cached
        temp = folder / f"{path.stem}-{uuid4().hex}.tmp"
        masks = np.lib.format.open_memmap(temp, mode="w+", dtype=np.uint8, shape=shape)
        previous = None
        last = -1
        stream.thread_type = "AUTO"
        stream.codec_context.thread_count = 4
        try:
            for i, frame in enumerate(con.decode(stream)):
                if i % step and i != total - 1:
                    continue
                rgb = frame.reformat(
                    width=WIDTH, height=HEIGHT, format="rgb24", src_colorspace="ITU709"
                ).to_ndarray()
                grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
                matte = segment(session, rgb)
                if previous is not None:
                    old, old_mask = previous
                    for j, m in enumerate(between(old, grey, old_mask, matte, i - last), last + 1):
                        masks[j] = np.rint(m * 255)
                masks[i] = np.rint(matte * 255)
                previous = (grey, matte)
                last = i
            if last != total - 1:
                raise ValueError(f"Incomplete matte sequence: {source}")
            masks.flush()
        except BaseException:
            del masks
            temp.unlink(missing_ok=True)
            raise
        del masks
        replace_file(temp, path)
    return np.load(path, mmap_mode="r", allow_pickle=False)
