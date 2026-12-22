"""Typed replies from the FIB PCB firmware command API."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from .transport import Reply

NO_SOURCE: Final = "no source"


class Channel(StrEnum):
    """Spectrograph channel: YJ (blue) or HK (red)."""

    YJ = "yj"
    HK = "hk"


class SwitchState(StrEnum):
    """MEMS switch control state; A and B name firmware states, not optical ports."""

    A = "A"
    B = "B"


class PowerMode(StrEnum):
    """Relay intent shared by the laser bank, its heater and the photodiodes."""

    AUTO = "auto"
    OVERRIDE_ON = "override_on"
    OVERRIDE_OFF = "override_off"


def _number(value: Any) -> float | None:
    """Return a numeric reply field, or None for null or an error string."""
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


@dataclass(frozen=True)
class BoardOptions:
    """Static names for the board's profile, from ``help/options``."""

    board: str
    lasers: tuple[str, ...]
    route_inputs: tuple[str, ...]
    route_outputs: tuple[str, ...]
    routes: tuple[tuple[str, str], ...]

    @classmethod
    def from_reply(cls, reply: Reply) -> BoardOptions:
        """Build from a ``help/options`` reply."""
        return cls(
            board=reply["board"],
            lasers=tuple(reply["lasers"]),
            route_inputs=tuple(reply["route_inputs"]),
            route_outputs=tuple(reply["route_outputs"]),
            routes=tuple((source, output) for source, output in reply["routes"]),
        )


@dataclass(frozen=True)
class BankStatus:
    """Laser bank power and heater, each ``on``/``off`` with its mode, e.g. ``on (auto)``."""

    power: str
    heater: str
    idle_tec_avg_c: float | None


@dataclass(frozen=True)
class OutputStatus:
    """Sources connected to one output and the modeled flux reaching it.

    ``flux_nw`` is text such as ``"125 (not including split)"`` while MEMS
    toggling can connect the output, and None when it is unknown.
    """

    sources: tuple[str, ...] | None
    flux_nw: float | str | None
    light: str | None = None


@dataclass(frozen=True)
class PhotodiodeStatus:
    """Cached photodiode reading; levels are None while the detector is off."""

    power: str
    source: str
    net_mv: float | None
    power_nw: float | None


@dataclass(frozen=True)
class BoardStatus:  # pylint: disable=too-many-instance-attributes
    """Cached operating state from the default ``status`` view.

    ``bank``, ``lasers``, ``outputs`` and ``photodiodes`` are TIB only and
    empty or None on other profiles. ``errors`` lists current problems.
    """

    device: str
    firmware: str
    boots: int
    utc_ms: int
    uptime_s: int
    reset_cause: str | None
    ambient_c: float | None
    bank: BankStatus | None
    lasers: Mapping[str, str]
    outputs: Mapping[str, OutputStatus]
    photodiodes: Mapping[str, PhotodiodeStatus]
    activity: tuple[str, ...]
    errors: tuple[str, ...]

    @classmethod
    def from_reply(cls, reply: Reply) -> BoardStatus:
        """Build from a default ``status`` reply."""
        bank = reply.get("bank")
        return cls(
            device=reply["device"],
            firmware=reply["fw"],
            boots=reply["boots"],
            utc_ms=reply["utc"],
            uptime_s=reply["uptime_s"],
            reset_cause=reply["reset_cause"],
            ambient_c=_number(reply.get("ambient_c")),
            bank=(BankStatus(bank["power"], bank["heater"], bank["idle_tec_avg_c"])
                  if bank else None),
            lasers=dict(reply.get("lasers", {})),
            outputs={name: OutputStatus(None if entry["from"] is None else tuple(entry["from"]),
                                        entry.get("flux_nw"), entry.get("light"))
                     for name, entry in reply.get("outputs", {}).items()},
            photodiodes={channel: PhotodiodeStatus(entry["power"], entry["from"],
                                                   entry["net_mv"], entry["power_nw"])
                         for channel, entry in reply.get("pd", {}).items()},
            activity=tuple(reply.get("activity", ())),
            errors=tuple(reply.get("errors", ())),
        )


@dataclass(frozen=True)
class BoardTime:
    """Board clock as reported by the ``time`` query."""

    utc_ms: int
    uptime_s: int


@dataclass(frozen=True)
class Temperatures:
    """Fresh temperatures from ``temps``; laser entries are TIB only."""

    ambient_c: float | None
    laser_bank_c: float | None
    lasers: Mapping[str, float | None]


@dataclass(frozen=True)
class MemsSwitch:
    """One MEMS switch; the timing fields are set only while it toggles between A and B."""

    state: str
    duty_cycle: float | None = None
    cycle_ms: int | None = None
    off_in_s: int | None = None

    @classmethod
    def from_reply(cls, reply: Reply) -> MemsSwitch:
        """Build from a ``mems`` entry or a ``mems/<switch>`` reply."""
        return cls(reply["state"], reply.get("duty_cycle"), reply.get("cycle_ms"),
                   reply.get("off_in_s"))


@dataclass(frozen=True)
class Attenuation:
    """Applied loss of one laser's attenuator pair, total and per physical device."""

    loss_db: float
    loss1_db: float
    loss2_db: float
    mv1: float
    mv2: float

    @classmethod
    def from_reply(cls, reply: Reply) -> Attenuation:
        """Build from an ``atten/<laser>`` reply or an emission entry's ``atten``."""
        return cls(reply["loss_db"], reply["loss1_db"], reply["loss2_db"], reply["mv1"],
                   reply["mv2"])


@dataclass(frozen=True)
class LaserEmission:
    """One laser's cached output from the ``emission`` status view."""

    output_state: str
    current_ma: float
    power_mw: float
    tuned_nm: float | None
    off_in_s: int | None
    attenuation: Attenuation

    @classmethod
    def from_reply(cls, reply: Reply) -> LaserEmission:
        """Build from one ``emission.<laser>`` entry."""
        return cls(reply["output_state"], reply["i_mA"], reply["power_mw"], reply["tuned_nm"],
                   reply.get("off_in_s"), Attenuation.from_reply(reply["atten"]))


@dataclass(frozen=True)
class LaserState:  # pylint: disable=too-many-instance-attributes
    """One laser controller's state from ``laser``; active times are None while inactive."""

    name: str
    powered: bool
    ready: bool
    output_state: str
    blocked_reason: str | None
    tec_on_s: int | None
    emit_on_s: int | None
    temp_c: float | None
    current_ma: float
    value: float
    power_mw: float
    off_in_s: int | None
    overcurrent: bool

    @classmethod
    def from_reply(cls, reply: Reply) -> LaserState:
        """Build from a ``laser`` reply."""
        return cls(
            name=reply["name"],
            powered=reply["powered"],
            ready=reply["ready"],
            output_state=reply["output_state"],
            blocked_reason=reply["blocked_reason"],
            tec_on_s=reply["tec_on_s"],
            emit_on_s=reply["emit_on_s"],
            temp_c=reply["temp_c"],
            current_ma=reply["i_mA"],
            value=reply["value"],
            power_mw=reply["power_mw"],
            off_in_s=reply["off_in_s"],
            overcurrent=reply["oc_fault"],
        )


@dataclass(frozen=True)
class BankPower:
    """Laser bank power mode and whether the firmware has it powered."""

    mode: str
    powered: bool


@dataclass(frozen=True)
class PhotodiodeSettings:
    """One photodiode channel's relay intent, actual power and auto-off delay."""

    power: str
    powered: bool
    autooff_s: int
