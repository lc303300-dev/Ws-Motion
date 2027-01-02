"""Optional read and trial entry points. Nothing here executes a tool or implies permission."""
from functools import lru_cache

# The first column is a set of public decisions, never a genre or a project label.
# A capability entry only points at discovery. Host availability must be checked locally.
_GROUPS = (
    ("av/use/script av/voices av/proof av-edit/brief",
     "story drama ad", "cues", "source-cues"),
    ("av/use/board av/use/image av/use/video av/presence av/device",
     "story references", "impact", "story-impact"),
    ("av/use/assets av-edit/stills",
     "intake assets", "impact", "story-impact"),
    ("av/use/space av/distance av-visual/axis av-visual/space av-visual/frame",
     "three motion", "cameraMotion referenceMotion", "camera-motion"),
    ("av-camera/blend av-camera/follow av-camera/scale av-camera/arc",
     "motion three", "cameraMotion", "camera-motion"),
    ("av-camera/timing av-camera/pass av-camera/hold",
     "timeline motion", "cameraMotion riskFrames", "camera-motion"),
    ("av/use/motion av/motion av-edit/gesture av-edit/reference av-visual/transfer",
     "motion", "referenceMotion riskFrames", "temporal-visuals"),
    ("av/use/type",
     "fonts timeline", "riskFrames cues", "workbench-quality"),
    ("av-visual/crop av-visual/focus av-edit/detail",
     "timeline motion", "riskFrames preflight", "workbench-quality"),
    ("av/count",
     "sequence motion", "cutPlan referenceMotion", "reference-motion"),
    ("av/use/grade av/color av-visual/color av-visual/light av-visual/material",
     "color grade", "preflight riskFrames", "workbench-quality"),
    ("av/use/audio av/use/music av/peak av-sound/swell av-sound/space av-sound/end",
     "audio music", "mixTrial", "mix-delivery"),
    ("av-sound/voice av-sound/pause av-sound/breath av-sound/opening",
     "audio", "cues mixTrial", "source-cues"),
    ("av-sound/foley av-sound/trigger av-sound/sync",
     "audio motion", "referenceMotion cutPlan", "reference-motion"),
    ("av-sound/bridge av/sound-bridge av-edit/pace av-edit/return av-edit/ending",
     "sequence audio", "cutPlan", "workbench-quality"),
    ("av/use/edit av/reveal av/black av-edit/trial av-edit/recut av-edit/reveal av-edit/continuity",
     "sequence continuity", "cutPlan riskFrames", "workbench-quality"),
    ("av/use/review av-edit/compare",
     "review deliveries", "riskFrames preflight", "review-intervals"),
    ("av/use/handoff",
     "versions continuity", "reuse preflight", "reuse"),
)


@lru_cache(maxsize=1)
def links():
    result={}
    for decisions,areas,checks,guide in _GROUPS:
        for key in decisions.split():
            if key in result:
                raise ValueError("经验工具索引重复 "+key)
            result[key]=dict(workspace=areas.split(),cut=checks.split(),guide=guide)
    return result


def navigation(key):
    from copy import deepcopy
    return deepcopy(links().get(key))
