"""Keepout zones and referencing order for the axes of one Xeryon controller.

Pure rules, no hardware: the daemon feeds in axis positions and referenced
states and gets back a reason to refuse, or None. Everything comes from the
daemon config:

- ``keepout``: boxes over axis letters, ``{A: [lo, hi], C: [lo, null]}``. A
  point inside every interval of a box is forbidden; null is unbounded.
- ``homing_order``: axis letters in the order they must be referenced.
- per stage ``homing_direction`` (0 negative, 1 positive) and
  ``homing_requires``: ``{A: {max: 2.0}}``, bounds on other axes that must hold
  before this axis starts an index search.
"""

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

Interval = Tuple[float, float]


@dataclass(frozen=True)
class AxisState:
    """What the rules need to know about one axis right now."""

    referenced: bool
    position: Optional[float]


def _bound(value: Any, unbounded: float) -> float:
    return unbounded if value is None else float(value)


def _parse_box(letters: Sequence[str], spec: Mapping[str, Any]) -> Dict[str, Interval]:
    if not isinstance(spec, Mapping) or len(spec) < 2:
        raise ValueError(f"keepout box {spec!r} must bound at least two axes")
    box = {}
    for letter, interval in spec.items():
        letter = str(letter).upper()
        if letter not in letters:
            raise ValueError(f"keepout box names unknown axis {letter}")
        low, high = interval
        low, high = _bound(low, -math.inf), _bound(high, math.inf)
        if low >= high:
            raise ValueError(f"keepout box interval {interval!r} on {letter} is empty")
        box[letter] = (low, high)
    return box


def _parse_requires(letters: Sequence[str], spec: Mapping[str, Any]) -> Dict[str, Interval]:
    requires = {}
    for letter, bounds in (spec or {}).items():
        letter = str(letter).upper()
        if letter not in letters:
            raise ValueError(f"homing_requires names unknown axis {letter}")
        unknown = set(bounds) - {"min", "max"}
        if unknown:
            raise ValueError(f"homing_requires on {letter}: unknown keys {sorted(unknown)}")
        requires[letter] = (_bound(bounds.get("min"), -math.inf),
                            _bound(bounds.get("max"), math.inf))
    return requires


def _segment_hits(start: float, end: float, interval: Interval) -> bool:
    low, high = interval
    return min(start, end) <= high and max(start, end) >= low


@dataclass(frozen=True)
class MotionRules:
    """Keepout boxes and referencing rules for one controller."""

    boxes: Tuple[Dict[str, Interval], ...] = ()
    homing_order: Tuple[str, ...] = ()
    homing_direction: Dict[str, int] = field(default_factory=dict)
    homing_requires: Dict[str, Dict[str, Interval]] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config: Mapping[str, Any],
                    stages: Sequence[Mapping[str, Any]]) -> "MotionRules":
        """Build the rules from the daemon config and its stage list."""
        letters = [str(spec.get("axis", "A")).upper() for spec in stages]
        boxes = tuple(_parse_box(letters, box) for box in config.get("keepout") or ())

        order = tuple(str(letter).upper() for letter in config.get("homing_order") or ())
        unknown = [letter for letter in order if letter not in letters]
        if unknown or len(set(order)) != len(order):
            raise ValueError(f"homing_order {list(order)} must list known axes once each")

        directions, requires = {}, {}
        for letter, spec in zip(letters, stages):
            if spec.get("homing_direction") is not None:
                direction = int(spec["homing_direction"])
                if direction not in (0, 1):
                    raise ValueError(f"homing_direction on {letter} must be 0 or 1")
                directions[letter] = direction
            if spec.get("homing_requires"):
                requires[letter] = _parse_requires(letters, spec["homing_requires"])
        return cls(boxes, order, directions, requires)

    @property
    def has_keepout(self) -> bool:
        """Return whether any keepout box is configured."""
        return bool(self.boxes)

    @property
    def serializes_motion(self) -> bool:
        """Return whether only one axis may move at a time."""
        return bool(self.boxes or self.homing_order or self.homing_requires)

    def check_move(self, letter: str, target: float,
                   axes: Mapping[str, AxisState]) -> Optional[str]:
        """Return why moving ``letter`` to ``target`` is refused, else None.

        The path from the current position to the target must stay out of
        every box, with the other axes where they are now.
        """
        for box in self.boxes:
            if letter not in box:
                continue
            unknown = [other for other in box
                       if not axes[other].referenced or axes[other].position is None]
            if unknown:
                return f"keepout needs referenced positions for axes {sorted(unknown)}"
            current = axes[letter].position
            if not _segment_hits(current, target, box[letter]):
                continue
            if all(box[other][0] <= axes[other].position <= box[other][1]
                   for other in box if other != letter):
                return f"path {current} -> {target} enters keepout {_describe(box)}"
        return None

    def check_home(self, letter: str, axes: Mapping[str, AxisState]) -> Optional[str]:
        """Return why an index search on ``letter`` is refused, else None."""
        if letter in self.homing_order:
            earlier = self.homing_order[:self.homing_order.index(letter)]
            pending = [other for other in earlier if not axes[other].referenced]
            if pending:
                return f"reference {pending} first (homing_order {list(self.homing_order)})"
        for other, (low, high) in self.homing_requires.get(letter, {}).items():
            state = axes[other]
            if not state.referenced or state.position is None:
                return f"homing requires axis {other} referenced"
            if not low <= state.position <= high:
                return (f"homing requires axis {other} in {_describe({other: (low, high)})}, "
                        f"it is at {state.position}")
        return None

    def homing_sequence(self, letters: Sequence[str]) -> Tuple[str, ...]:
        """Return ``letters`` with those in ``homing_order`` first, in that order."""
        ordered = [letter for letter in self.homing_order if letter in letters]
        return tuple(ordered + [letter for letter in letters if letter not in ordered])


def _describe(box: Mapping[str, Interval]) -> str:
    return ", ".join(f"{low} <= {letter} <= {high}" for letter, (low, high) in box.items())
