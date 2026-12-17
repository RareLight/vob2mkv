"""Observations retain their category until the presentation boundary."""
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Finding:
    category: str
    message: str
    stage: str = "verification"
    severity: str = "warning"
    file: Optional[str] = None
    track: Optional[int] = None
    seconds: Optional[float] = None
    measurements: tuple = ()

    def __str__(self):
        return self.message
