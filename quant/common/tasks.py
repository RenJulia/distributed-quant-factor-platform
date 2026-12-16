"""Task and lease data passed to the Worker after an HTTP claim."""
from dataclasses import dataclass


@dataclass(frozen=True)
class TaskLease:
    run_id: str
    task_name: str
    token: str


@dataclass(frozen=True)
class TaskAssignment:
    lease: TaskLease
    kind: str
    instrument_id: str | None
    lease_seconds: int
    admitted_mb: int

    @classmethod
    def from_reply(cls, reply, fallback_budget=0):
        return cls(
            lease=TaskLease(reply["run"], reply["name"], reply["token"]),
            kind=reply["kind"],
            instrument_id=reply["instrument_id"],
            lease_seconds=reply["lease"],
            admitted_mb=reply.get("admitted_mb", fallback_budget),
        )


@dataclass(frozen=True)
class TaskSpec:
    kind: str
    selection_no: int
    instrument_id: str | None
    total_units: int
