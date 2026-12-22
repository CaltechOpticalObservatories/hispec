# fib

Drivers for the HISPEC FIB PCBs. Every board runs the
[hispec-tib](https://github.com/COO-Utilities/hispec-tib) firmware and is reached through the
MQTT 5 broker by its device name; the board strap selects the profile (`hsfib-tib` for the
trunk interface box).

## Commands

The driver follows the firmware command reference in hispec-tib `doc/commands.md`. Query methods
have no side effects: `board_status()` and `emission()` read the board's cached state, and
`photodiode_settings()` reads a photodiode without powering it. Methods named `set_`, `toggle_`
and `stop_` change hardware state; `set_laser` requires a positive `off_in_s`, so every laser it
starts turns itself off.

```python
from hispec.driver.fib import Channel, TrunkInterfaceBox

tib = TrunkInterfaceBox()
tib.connect("hsfib-tib", "hispec.caltech.edu")
tib.board_status()             # firmware, laser states, outputs, photodiodes, activity, errors
tib.emission(Channel.YJ)       # per-laser output, timers and attenuation for one channel
tib.laser("1028y")             # one laser's readiness, blocker and TEC time
tib.mems()                     # MEMS switch states by name
tib.active_routes()            # inputs routed to each output
tib.temps()                    # ambient, laser bank and per-laser TEC temperatures
tib.bank_power()               # laser bank power mode and state
tib.photodiode_settings(Channel.YJ)  # photodiode relay intent and actual power
tib.disconnect()
```

`connect` fails if the board at that device name reports another profile. Each request blocks
until its reply arrives, matched by MQTT 5 correlation data, and raises `FibTimeoutError` after
`timeout_s` (5 s by default) or `FibCommandError` when the board replies with an error. Board
warnings and watchdog reboots are logged and passed to `on_warning` and `on_boot` when set.

## Tests

`tests/util/fib/` runs against a fake MQTT client, so no broker or board is needed:

```bash
python -m pytest tests/util/fib
```
