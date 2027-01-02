"""Advisory audio measurements on decoded delivery samples, independent of playback QC."""

import math

import av
import numpy as np


VERSION = 1
REFERENCE_DBTP = -1.0


def report(status, *, peak=None, lufs=None, error=None, rate=None):
    result = dict(version=VERSION, status=status, truePeakDbtp=peak, integratedLufs=lufs,
                  referenceDbtp=REFERENCE_DBTP, overReference=None)
    if rate:
        result["peakSampleRate"] = rate
    if peak is not None:
        result["overReference"] = peak > REFERENCE_DBTP
        if result["overReference"]:
            result["advice"] = "真峰值超过参考线，建议复听叠加段并检查混音余量。"
    if error:
        result["error"] = str(error)[:240]
    return result


class AudioMeter:
    """EBU R128 integration and true peak share the existing PyAV decode.

    FFmpeg's ebur128 metadata rounds linear peaks to three decimals. Read the
    floating-point oversampled stream instead, including the last partial block.
    The graph is private to the audio worker and retains no programme buffers.
    """

    def __init__(self, declared=None):
        self.declared = declared
        self.graph = self.failure = self.lufs = self.rate = None
        self.peak = 0.0
        self.samples = 0

    def _start(self, frame):
        self.rate = max(192000, frame.sample_rate)
        graph = av.filter.Graph()
        graph.threads = 1
        nodes = [graph.add_abuffer(sample_rate=frame.sample_rate, format=frame.format.name,
                                   layout=frame.layout.name, time_base=frame.time_base)]
        if self.declared:
            # Exclude padding outside a container's audio edit list.
            nodes.append(graph.add("atrim", f"end_sample={round(self.declared * frame.sample_rate)}"))
        nodes.extend((graph.add("ebur128", "metadata=1"),
                      graph.add("aresample", f"{self.rate}:osf=dbl"),
                      graph.add("abuffersink")))
        graph.link_nodes(*nodes)
        graph.configure()
        self.graph = graph

    def feed(self, frame):
        if self.failure:
            return
        try:
            if self.graph is None:
                self._start(frame)
            self.graph.push(frame)
            while True:
                try:
                    block = self.graph.pull()
                except (av.error.BlockingIOError, av.error.EOFError):
                    return
                values = np.frombuffer(block.planes[0], dtype=np.float64,
                                       count=block.samples * len(block.layout.channels))
                peak = float(np.max(np.abs(values)))
                if not math.isfinite(peak):
                    raise ValueError("音轨含非有限采样")
                self.peak = max(self.peak, peak)
                self.samples += block.samples
                if "lavfi.r128.I" in block.metadata:
                    self.lufs = float(block.metadata["lavfi.r128.I"])
                    if not math.isfinite(self.lufs):
                        raise ValueError("综合响度无效")
        except Exception as exc:
            # Filter availability depends on the local PyAV build. A meter
            # failure must never be mistaken for a failed delivery decode.
            self.failure = report("unavailable" if self.graph is None else "failed", error=exc)
            self.graph = None

    def finish(self):
        self.feed(None)
        if self.failure:
            return self.failure
        if not self.samples:
            return report("tooShort", rate=self.rate)
        if not self.peak:
            return report("silent", rate=self.rate)
        peak = round(20 * math.log10(self.peak), 3)
        if self.samples < .4 * self.rate:
            return report("tooShort", peak=peak, rate=self.rate)
        if self.lufs is None:
            return report("unavailable", peak=peak, rate=self.rate, error="未收到 R128 响度数据")
        if self.lufs <= -70:
            return report("belowGate", peak=peak, rate=self.rate)
        return report("measured", peak=peak, lufs=self.lufs, rate=self.rate)
