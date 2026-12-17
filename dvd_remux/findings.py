"""Observations retain their category until the presentation boundary."""
from dataclasses import dataclass
from typing import Optional

from .analysis import RecoveryError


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


@dataclass(frozen=True)
class Decision:
    status: str
    accepted: tuple = ()


FORCEABLE = {"packet_count", "packet_hash", "ordinal_loss", "audio_timing"}


def decide(findings, recover=False, force=False, strict=False):
    """Classify completed checks only. Mandatory failures cannot be waived."""
    exceptions = []
    damaged = False
    for finding in findings:
        if strict:
            raise RecoveryError("Strict mode stopped on warnings")
        if finding.severity == "warning":
            continue
        if finding.severity == "mismatch" and finding.category in FORCEABLE and recover and force:
            exceptions.append(finding)
        elif finding.severity != "damage" or not recover:
            raise RecoveryError(str(finding))
        damaged = True
    return Decision("damaged" if damaged else "passed", tuple(exceptions))
