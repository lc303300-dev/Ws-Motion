"""Track annotated 2D landmarks on a short, continuous reference shot."""
import math

import av
import cv2
import numpy as np


def follow(previous, current, xy, tolerance=1.5):
    if previous.shape != current.shape or previous.ndim != 2 or not 0 < tolerance < math.inf:
        raise ValueError("需要同尺寸灰度帧和正误差限")
    source = np.asarray(xy, np.float32).reshape(-1,1,2)
    next_xy, forward, _ = cv2.calcOpticalFlowPyrLK(previous,current,source,None)
    check, back, _ = cv2.calcOpticalFlowPyrLK(current,previous,next_xy,None)
    delta = np.linalg.norm((check-source).reshape(-1,2), axis=1)
    result = next_xy.reshape(-1,2)
    valid = ((forward.ravel() > 0) & (back.ravel() > 0) & (delta <= tolerance)
             & ((result >= 0) & (result < current.shape[::-1])).all(axis=1))
    return result, valid


def track(path, marks, start, end, *, tolerance=1.5):
    """Yield frame number and pixel positions. Manual start marks, inclusive decoded indices."""
    if not marks or not 0 <= start <= end:
        raise ValueError("请标记起始点并检查帧区间")
    xy = np.array(list(marks.values()),np.float32)
    if xy.shape != (len(marks),2) or not np.isfinite(xy).all():
        raise ValueError("起始点需要二维像素坐标")
    with av.open(str(path)) as media:
        for index, frame in enumerate(media.decode(video=0)):
            if index < start:
                continue
            gray = frame.to_ndarray(format="gray")
            if index == start:
                if np.any((xy < 0) | (xy >= gray.shape[::-1])):
                    raise ValueError("标记超出画面")
            else:
                xy, valid = follow(previous, gray, xy, tolerance)
                lost = [key for key, good in zip(marks,valid) if not good]
                if lost:
                    raise ValueError(f"第 {index} 帧需重新标记 {lost}")
            previous = gray
            yield index, dict(zip(marks, xy.tolist()))
            if index == end:
                return
    raise ValueError("参考视频长度不足")
