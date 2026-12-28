"""Verbatim professional fields for local, explicitly selected project archives."""
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from motionforge.workspace import project_data
from .contract import Id
from .project import token


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Prompt(Record):
    shot: Id
    take: Id
    purpose: Literal["picture","audio","reference"]
    model: str
    provider: str
    text: str = Field(min_length=1)


class Opinion(Record):
    note: Id
    revision: Id
    frame: int = Field(ge=0)
    fps: float = Field(gt=0)
    seconds: float = Field(ge=0)
    status: Literal["pending","resolved"]
    current: bool
    rounds: list[Id]
    text: str = Field(min_length=1)


class Professional(Record):
    profile: Literal["verbatim_local_1"] = "verbatim_local_1"
    snapshot: Id
    prompts: list[Prompt]
    feedback: list[Opinion]

    def check(self, snap):
        shots = {s.id:{t.id for t in s.takes} for s in snap.shots}
        if self.snapshot != snap.snapshot or any(
                p.shot not in shots or (p.purpose=="picture" and p.take not in shots[p.shot])
                for p in self.prompts):
            raise ValueError("专业原文与快照不匹配")

    def counts(self):
        return dict(prompts=len(self.prompts), feedback=len(self.feedback))


def collect(spec, key, tasks, family, digest):
    from starlette.exceptions import HTTPException
    work = token("w",family)
    prompts = []
    for shot in project_data("story",spec,key,tasks).values():
        qid = token("q",work,shot["id"])
        for t in shot["takes"] + shot["resources"]:
            if t.get("prompt"):
                prompts.append(Prompt(shot=qid,take=token("t",qid,t["id"]),purpose=t["purpose"],
                                      model=t["model"],provider=t["provider"],text=t["prompt"]))
    try:
        review = project_data("review",spec,key,tasks)
    except HTTPException as exc:
        raise ValueError("审阅标识或路径不匹配") from exc
    notes = {}
    def include(n, receipt=None):
        # Imported chat in Studio is explicitly untimed. Do not ingest threads or attachments.
        if n["frame"] is None or n["seconds"] is None or not n["text"]:
            return
        fields = dict(note=token("n",key,n["id"]),revision=token("r",n["fingerprint"]),
                      frame=n["frame"],fps=n["fps"],seconds=n["seconds"],
                      text=n["text"],status=n["status"])
        row = notes.setdefault(token("u",fields),Opinion(**fields,current=False,rounds=[]))
        if receipt is None:
            row.current = True
        elif receipt not in row.rounds:
            row.rounds.append(receipt)
    for n in review["notes"]:
        include(n)
    for r in review["rounds"]:
        for n in r["notes"]:
            include(n,token("rr",key,r["id"]))
    return Professional(snapshot=token("s",token("v",key),digest),prompts=prompts,
                        feedback=list(notes.values()))
