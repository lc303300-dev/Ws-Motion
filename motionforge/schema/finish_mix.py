from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Percent = Annotated[int, Field(ge=0, le=100, strict=True)]


class Mix(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    detail: Percent = 96
    light: Percent = 85
    color: Percent = 78
    skin: Percent = 50
    skinTone: Percent = 0
    highlights: Percent = 65
    shadows: Percent = 35

