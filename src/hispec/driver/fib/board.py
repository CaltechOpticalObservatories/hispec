"""Commands common to every FIB PCB board profile."""

from __future__ import annotations

from collections.abc import Callable
from typing import ClassVar, Final

import paho.mqtt.client as mqtt
from hardware_device_base import HardwareDeviceBase

from .replies import (NO_SOURCE, BoardOptions, BoardStatus, BoardTime, MemsSwitch, SwitchState,
                      Temperatures)
from .transport import (DEFAULT_PORT, EventCallback, FibError, FibPcbClient, Payload,
                        PendingQuery, Reply)

DEFAULT_TIMEOUT_S: Final = 5.0


class FibBoard(HardwareDeviceBase):
    """One FIB PCB, reached through the MQTT broker by its device name.

    Subclasses set ``BOARD`` to the firmware profile name; ``connect`` fails if
    the board at that device name reports a different profile. Query methods
    have no side effects; ``set_`` and ``toggle_`` methods change hardware state.
    """

    BOARD: ClassVar[str]

    def __init__(self, timeout_s: float = DEFAULT_TIMEOUT_S,
                 client_factory: Callable[[], mqtt.Client] | None = None,
                 log: bool = True, logfile: str | None = None) -> None:
        super().__init__(log=log, logfile=logfile)
        self.timeout_s = timeout_s
        self.on_warning: EventCallback | None = None
        self.on_boot: EventCallback | None = None
        self._client_factory = client_factory
        self._transport: FibPcbClient | None = None
        self._pending: PendingQuery | None = None

    def connect(self, device: str, broker: str,  # pylint: disable=arguments-differ
                port: int = DEFAULT_PORT) -> None:
        """Connect through the broker and confirm the board profile."""
        transport = FibPcbClient(device, broker, port, self._client_factory, self.logger)
        transport.on_warning = self._handle_warning
        transport.on_boot = self._handle_boot
        transport.open()
        self._transport = transport
        try:
            board = self.options().board
        except FibError:
            self.disconnect()
            raise
        if board != self.BOARD:
            self.disconnect()
            raise FibError(f"{device} reports board {board!r}, expected {self.BOARD!r}")
        self._set_connected(True)
        self.report_info(f"Connected to {device} via {broker}:{port}")

    def disconnect(self) -> None:
        """Close the broker connection."""
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        self._set_connected(False)

    def is_connected(self) -> bool:
        """Return True while connected and the broker link is up."""
        return self.connected and self._transport is not None and self._transport.is_open

    def request(self, key: str, payload: Payload | None = None) -> Reply:
        """Return the board's reply to one command; without a payload most commands are queries."""
        with self.lock:
            self._send_command(key, payload)
            return self._read_reply()

    def options(self) -> BoardOptions:
        """Return the laser, route input and route output names for this profile."""
        return BoardOptions.from_reply(self.request("help/options"))

    def board_status(self) -> BoardStatus:
        """Return the board's cached operating state."""
        return BoardStatus.from_reply(self.request("status"))

    def time(self) -> BoardTime:
        """Return the board clock."""
        reply = self.request("time")
        return BoardTime(reply["utc"], reply["uptime_s"])

    def temps(self) -> Temperatures:
        """Return fresh ambient and, on the TIB, laser bank temperatures."""
        reply = self.request("temps")
        return Temperatures(reply["ambient_c"], reply.get("laserbank_c"),
                            reply.get("lasers", {}))

    def mems(self) -> dict[str, MemsSwitch]:
        """Return every MEMS switch's requested state, keyed by switch name."""
        return {name: MemsSwitch.from_reply(entry)
                for name, entry in self.request("mems").items()}

    def mems_switch(self, name: str) -> MemsSwitch:
        """Return one MEMS switch's state and toggle timing."""
        return MemsSwitch.from_reply(self.request(f"mems/{name}"))

    def set_mems_switch(self, name: str, state: SwitchState) -> MemsSwitch:
        """Hold one MEMS switch in state A or B."""
        payload = {"state": SwitchState(state).value}
        return MemsSwitch.from_reply(self.request(f"mems/{name}", payload))

    def toggle_mems_switch(self, name: str, duty_cycle: float, off_in_s: int) -> MemsSwitch:
        """Alternate one MEMS switch, in state A for ``duty_cycle`` of each cycle.

        After ``off_in_s`` the switch holds whichever state it last reached.
        """
        payload = {"state": SwitchState.A.value, "duty_cycle": duty_cycle, "off_in_s": off_in_s}
        return MemsSwitch.from_reply(self.request(f"mems/{name}", payload))

    def active_routes(self) -> dict[str, tuple[str, ...]]:
        """Return the inputs currently routed to each output; empty when none."""
        routes = self.request("mems/route")["active_routes"]
        return {output: tuple(source for source in sources if source != NO_SOURCE)
                for output, sources in routes.items()}

    def set_route(self, source: str, output: str) -> None:
        """Route one named input to an output, switching every MEMS switch on the path."""
        self.request("mems/route", {"input": source, "output": output})

    def _send_command(self, key: str,  # pylint: disable=arguments-differ
                      payload: Payload | None = None) -> bool:
        if self._transport is None:
            raise FibError("not connected")
        self._pending = self._transport.send(key, payload)
        return True

    def _read_reply(self) -> Reply:
        if self._transport is None or self._pending is None:
            raise FibError("no request in flight")
        pending, self._pending = self._pending, None
        return self._transport.result(pending, self.timeout_s)

    def _handle_warning(self, event: Reply) -> None:
        self.report_warning(f"{event.get('code')}: {event.get('msg')} "
                            f"({event.get('context')})")
        if self.on_warning is not None:
            self.on_warning(event)

    def _handle_boot(self, event: Reply) -> None:
        self.report_warning(f"Board rebooted, reset cause {event.get('reset_cause')}")
        if self.on_boot is not None:
            self.on_boot(event)
