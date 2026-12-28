"""WsData 1.0 core. Validate a single JSON document, offline, without media access."""
from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

Id = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")]
Nat = Annotated[int, Field(ge=0)]
Pos = Annotated[int, Field(gt=0)]
Reason = Literal["unknown", "missing_source", "not_applicable", "not_retained", "extraction_failed"]
Origin = Literal["declared", "observed", "derived", "estimated", "inferred"]
Span = tuple[Nat, Pos]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Asset(Record):
    id: Id
    kind: Literal["image", "video", "audio"]
    source: Id | None = None
    operation: Literal["neural", "crop", "retime", "color", "render", "other"] | None = None
    time_base: tuple[Pos, Pos] | None = None
    duration_ticks: Pos | None = None


class Take(Record):
    id: Id
    origin: Literal["explicit", "timeline", "unknown"]
    state: Literal["ready", "failed", "pending", "generating"]
    asset: Id | None = None
    references: list[Id] = Field(default_factory=list)


class Shot(Record):
    id: Id
    origin: Literal["explicit", "timeline", "unknown"]
    set_complete: bool | None
    takes: list[Take]
    selected: Id | None


class Placement(Record):
    id: Id
    shot: Id | None
    asset: Id
    frames: Span
    enabled: bool
    mapping: Literal["linear", "curve", "loop", "freeze", "still", "unknown"]
    # Ordered pairs of timeline boundary frame and source presentation tick.
    anchors: list[tuple[Nat, Nat]] = Field(default_factory=list)


class Output(Record):
    id: Id
    link: Literal["verified", "same_version_only", "unknown"]
    state: Literal["exported", "submitted", "internal_pass", "approved", "rejected", "published", "unknown"]
    evidence: Id | None = None


class Sample(Record):
    id: Id
    target: Id
    role: Literal["proxy", "overview", "source", "handles", "cut", "pair", "motion", "reference"]
    size: tuple[Pos, Pos]
    layout: tuple[Pos, Pos] | None = None
    # Row-major positions in target time base. A proxy has no contact-sheet cells.
    ticks: list[Nat] = Field(default_factory=list)
    audio: Literal["absent", "withheld", "present", "unknown"] = "unknown"


class Fact(Record):
    target: Id
    domain: Literal["intent", "story", "generation", "selection", "cut", "motion", "spatial",
                    "color", "audio", "visual", "change", "cost", "quality", "outcome"]
    key: Id
    origin: Origin
    method: Id
    unit: Id
    value: float | bool | list[float] | Id | None
    reason: Reason | None = None
    evidence: Id | None = None


class Snapshot(Record):
    schema_version: Literal["1.0"]
    extractor: Id
    scope: Literal["simulation", "internal_statistics"]
    work: Id
    variant: Id
    snapshot: Id
    parent: Id | None
    observed_by: Literal["inventory", "export", "review", "delivery", "fixture"]
    fps: tuple[Pos, Pos]
    canvas: tuple[Pos, Pos]
    frame_count: Nat
    assets: list[Asset]
    shots: list[Shot]
    placements: list[Placement]
    outputs: list[Output]
    samples: list[Sample]
    facts: list[Fact]
    gaps: dict[Id, Reason]

    @model_validator(mode="after")
    def relations(self):
        def require(ok, msg):
            if not ok:
                raise ValueError(msg)

        ids = [self.work, self.variant, self.snapshot]
        for rows in (self.assets, self.shots, self.placements, self.outputs, self.samples):
            ids.extend(x.id for x in rows)
        ids.extend(t.id for s in self.shots for t in s.takes)
        known = set(ids)
        require(len(ids) == len(known) and self.parent not in known, "duplicate or self-referencing id")
        assets = {a.id: a for a in self.assets}
        shots = {s.id for s in self.shots}
        outputs = {o.id: o for o in self.outputs}
        for a in self.assets:
            require((a.operation is None) == (a.source is None), "derived asset requires source and operation")
            require(a.duration_ticks is None or a.time_base is not None, "missing asset time base")
            seen = {a.id}
            while a.source:
                require(a.source in assets and a.source not in seen, "missing source or cycle")
                seen.add(a.source)
                a = assets[a.source]
        for s in self.shots:
            ready = set()
            for t in s.takes:
                require(all(x in assets for x in t.references), "unresolved input")
                require((t.state == "ready") == (t.asset is not None), "invalid take state")
                if t.asset:
                    require(t.asset in assets, "unresolved candidate")
                    ready.add(t.id)
            require(s.selected is None or s.selected in ready, "invalid selection")
        for p in self.placements:
            lo, hi = p.frames
            require(lo < hi <= self.frame_count, "invalid timeline range")
            require(p.asset in assets and (p.shot is None or p.shot in shots), "unresolved placement")
            a = assets[p.asset]
            if p.mapping in ("linear", "freeze", "curve"):
                require(len(p.anchors) >= 2, "mapping needs anchors")
            if p.anchors:
                xs = [x for x, _ in p.anchors]
                ys = [y for _, y in p.anchors]
                require(a.time_base and xs[0] == lo and xs[-1] == hi and xs == sorted(set(xs)),
                        "invalid anchor coverage")
                require(a.duration_ticks is None or max(ys) <= a.duration_ticks, "source overflow")
                require(p.mapping != "freeze" or len(set(ys)) == 1, "invalid freeze")
                require(p.mapping != "linear" or (len(xs) == 2 and ys[0] != ys[1]), "invalid linear map")
        for o in self.outputs:
            if o.state not in ("unknown", "exported"):
                require(o.link == "verified" and o.evidence, "unverified outcome")
        for m in self.samples:
            require(m.target in assets or m.target in outputs or m.target == self.snapshot,
                    "invalid sample target")
            if m.role == "proxy":
                require(not m.ticks and not m.layout, "proxy has no tiles")
            else:
                require(m.layout and m.layout[0]*m.layout[1] == len(m.ticks), "invalid tile count")
                if m.target in assets:
                    a = assets[m.target]
                    require(a.kind == "image" or a.time_base, "missing sample time base")
                    require(a.duration_ticks is None or max(m.ticks) < a.duration_ticks, "tile beyond source")
                else:
                    require(m.target == self.snapshot or outputs[m.target].link == "verified",
                            "unverified timeline alignment")
                    require(max(m.ticks) < self.frame_count, "tile beyond timeline")
        for f in self.facts:
            require(f.target in known, "unresolved measurement")
            require((f.value is None) == (f.reason is not None), "missingness mismatch")
            require(f.origin not in ("estimated", "inferred") or f.evidence, "estimate needs evidence")
        return self


def parse_snapshot(raw: bytes) -> Snapshot:
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate JSON key")
        return result

    json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    return Snapshot.model_validate_json(raw)
