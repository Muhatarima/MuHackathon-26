"""Lifecycle as a state machine: an invalid move cannot be expressed, only refused."""
TRANSITIONS = {
    "DETECTED": {"ATTRIBUTING"},
    "ATTRIBUTING": {"ATTRIBUTED", "NEEDS_REVIEW", "ESCALATED"},   # ESCALATED: the platform cannot proceed
    "ATTRIBUTED": {"PLANNING", "NEEDS_REVIEW"},
    "NEEDS_REVIEW": {"ATTRIBUTING"},
    "PLANNING": {"AWAITING_APPROVAL", "EXECUTING", "ESCALATED"},
    "AWAITING_APPROVAL": {"EXECUTING", "NEEDS_REVIEW", "ESCALATED"},
    "EXECUTING": {"VERIFYING", "ESCALATED"},
    "VERIFYING": {"RESOLVED", "PLANNING", "ESCALATED"},
    "ESCALATED": {"PLANNING", "ATTRIBUTING"},
    "RESOLVED": {"ATTRIBUTING"},
}


class InvalidTransition(Exception):
    def __init__(self, current: str, wanted: str):
        super().__init__(f"cannot move from {current} to {wanted}")
        self.current, self.wanted, self.allowed = current, wanted, sorted(TRANSITIONS.get(current, set()))


class State:
    """Immutable state value. `to()` returns the next state or raises; there is no setter."""
    __slots__ = ("name",)

    def __init__(self, name: str):
        if name not in TRANSITIONS:
            raise ValueError(f"unknown state {name}")
        object.__setattr__(self, "name", name)

    def __setattr__(self, *_):
        raise AttributeError("State is immutable; use .to()")

    def to(self, wanted: str) -> "State":
        if wanted not in TRANSITIONS[self.name]:
            raise InvalidTransition(self.name, wanted)
        return State(wanted)

    def __repr__(self):
        return f"State({self.name})"
