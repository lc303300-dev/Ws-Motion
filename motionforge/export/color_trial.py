"""Optional local control chart. Never reads footage, changes a tag, or enables HDR output."""
from math import isfinite
import struct
import subprocess

# Neutral RGB signals and expected display luminance in units of 100 cd/m².
# BT.2100 PQ and HLG (1000 cd/m² display, gamma 1.2, zero black).
# https://www.itu.int/rec/R-REC-BT.2100/en
# https://ffmpeg.org/ffmpeg-filters.html#tonemap
_CHARTS={
    "PQ": ("smpte2084", (0.,.06233687,.149946,.299699,.5080784,.58069,.7518271),
           (0.,.001,.01,.1,1.,2.03,10.)),
    "HLG": ("arib-std-b67",(0.,.1,.25,.5,.65,.75,1.),
            (0.,.010654,.096053,.506970,1.122596,2.03152,10.)),
}
_SDR = ("tonemap=mobius:param=0.30:desat=0:peak=10,"
        "zscale=rin=full:min=gbr:pin=bt709:tin=linear:r=full:m=gbr:p=bt709:t=bt709:npl=100,"
        "format=gbrpf32le")


def _samples(signal,filters):
    row=[v for v in signal for _ in range(8)]
    # Three planar channels, each with sixteen identical rows. No color media on disk.
    w=len(row)
    payload=struct.pack("<"+"f"*w,*row)*(3*16)
    cmd=["ffmpeg","-hide_banner","-loglevel","error","-nostdin","-filter_threads","1","-threads","1",
         "-f","rawvideo","-pixel_format","gbrpf32le","-video_size",f"{w}x16","-i","pipe:0",
         "-vf",filters,"-frames:v","1","-threads","1","-f","rawvideo","-pix_fmt","gbrpf32le","pipe:1"]
    data=subprocess.run(cmd,input=payload,capture_output=True,check=True,timeout=8).stdout
    if len(data)!=len(payload):
        raise ValueError("frameSize")
    values=struct.unpack("<"+"f"*(3*16*w),data)
    if not all(isfinite(v) for v in values):
        raise ValueError("nonFinite")
    samples=values[4:w:8]
    if any(abs(value-samples[(i%w)//8])>.0005 for i,value in enumerate(values)):
        raise ValueError("neutrality")
    return samples


def _measure(transfer,signal,expected):
    linear=(f"zscale=rin=full:min=gbr:pin=bt2020:tin={transfer}:r=full:m=gbr:p=bt709:"
            "t=linear:npl=100,format=gbrpf32le")
    decoded=_samples(signal,linear)
    encoded=_samples(signal,linear+","+_SDR)
    if (any(abs(actual-target)>max(.0001,.003*target) for actual,target in zip(decoded,expected))
            or any(a>=b for a,b in zip(encoded,encoded[1:]))
            or abs(encoded[0])>.001 or abs(encoded[-1]-1)>.005):
        raise ValueError("transfer")
    return dict(inputWhiteNits=round(decoded[-2]*100,2),
                sdrWhiteSignal=round(encoded[-2],5),sdrSteps=[round(v,5) for v in encoded])


def controls():
    """Calibrate installed filters only, explicitly separate this from a production transform."""
    result=dict(scope="neutralChart",displayPeakNits=1000,referenceNits=203,method="mobius",
                applied=False,masterHDR=False)
    try:
        charts={name:_measure(*data) for name,data in _CHARTS.items()}
        if abs(charts["PQ"]["sdrWhiteSignal"]-charts["HLG"]["sdrWhiteSignal"])>.003:
            raise ValueError("referenceWhite")
    except (OSError,subprocess.SubprocessError):
        return dict(result,state="unavailable",reason="ffmpegFilters")
    except ValueError as exc:
        return dict(result,state="review",reason=str(exc))
    return dict(result,state="verified",charts=charts)
