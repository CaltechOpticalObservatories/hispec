"""FIB trunk interface box (TIB)."""

from __future__ import annotations

from typing import ClassVar

from .board import FibBoard
from .replies import (Attenuation, BankPower, Channel, LaserEmission, LaserState,
                      PhotodiodeSettings, PowerMode)


class TrunkInterfaceBox(FibBoard):
    """The FIB trunk interface box: MEMS routing, laser bank, attenuators and photodiodes."""

    BOARD: ClassVar[str] = "tib"

    def emission(self, channel: Channel) -> dict[str, LaserEmission]:
        """Return the cached output and attenuation of one channel's three lasers."""
        reply = self.request("status", {"view": "emission", "channel": Channel(channel).value})
        return {name: LaserEmission.from_reply(entry)
                for name, entry in reply["emission"].items()}

    def laser(self, name: str) -> LaserState:
        """Return one laser controller's readiness, output and timers."""
        return LaserState.from_reply(self.request("laser", {"name": name}))

    def set_laser(self, name: str, value: float, off_in_s: int) -> LaserState:
        """Drive one laser at ``value`` of its nominal output, stopping it after ``off_in_s``.

        A positive value powers the laser bank and prepares the TEC as needed.
        """
        if off_in_s <= 0:
            raise ValueError("off_in_s must be positive")
        payload = {"name": name, "value": value, "off_in_s": off_in_s}
        return LaserState.from_reply(self.request("laser", payload))

    def stop_laser(self, name: str) -> LaserState:
        """Shut one laser down: zero current, STOP and the configured TEC-off policy."""
        return LaserState.from_reply(self.request("laser", {"name": name, "stop": True}))

    def bank_power(self) -> BankPower:
        """Return the laser bank power mode and state."""
        reply = self.request("laser/bankpower")
        return BankPower(reply["mode"], reply["powered"])

    def set_bank_power(self, mode: PowerMode) -> BankPower:
        """Set the laser bank power mode; override_off stops every laser and powers it off."""
        reply = self.request("laser/bankpower", {"mode": PowerMode(mode).value})
        return BankPower(reply["mode"], reply["powered"])

    def attenuation(self, laser: str) -> Attenuation:
        """Return one laser's applied attenuation."""
        return Attenuation.from_reply(self.request(f"atten/{laser}"))

    def set_attenuation_db(self, laser: str, loss_db: float) -> Attenuation:
        """Set one laser's total attenuation, balanced across its pair of attenuators."""
        return Attenuation.from_reply(self.request(f"atten/{laser}", {"value_db": loss_db}))

    def photodiode_settings(self, channel: Channel) -> PhotodiodeSettings:
        """Return one photodiode's settings; unlike ``pd``, this never powers the relay."""
        reply = self.request(f"pd/settings/{Channel(channel).value}")
        return PhotodiodeSettings(reply["power"], reply["powered"], reply["autooff_s"])

    def set_photodiode_power(self, channel: Channel, power: PowerMode) -> None:
        """Set one photodiode's relay intent for this boot, without persisting it."""
        self.request(f"pd/settings/{Channel(channel).value}", {"power": PowerMode(power).value})

    def stop_throughput(self, channel: Channel) -> None:
        """Stop one channel's throughput measurement and the laser it started."""
        self.request("measure_throughput", {"stop": Channel(channel).value})
