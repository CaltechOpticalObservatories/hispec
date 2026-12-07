# Thread and Cache Placement with coreward

On the FEI server, the camera's acquisition and processing threads and the FSM's
control thread are timing critical. [coreward](https://github.com/COO-Utilities/coreward)
keeps each on its own shielded core at a fixed real-time priority, routes the
Archon network card's interrupts away from those cores, and gives each core its
own share of the L3 cache. The programs only name their threads
(`camerad:acq`, `camerad:proc`, `hs:fsm`); coreward does the rest.

coreward is a separate, instrument-neutral tool. HISPEC keeps two things for it:
the host config, `config/coreward/feiserver.toml`, and the step in
`systemd/install.sh` that installs both on feiserver. The design and its
requirements are in {download}`the design document <../architecture/coreward-design-and-requirements.docx>`.

## Modes

The config defines named modes; exactly one is active.

| Mode | What it does |
|---|---|
| `released` | Nothing: everything coreward placed is given back. The default for now |
| `tracking` | Camera acquisition on core 2, processing on 3, FSM on 4, Archon interrupts on the housekeeping cores, an L3 share per core |
| `engineering` | Camera acquisition only, with more cache, for bench tests |

A reboot returns to the default mode. `released` stays the default until
`tracking` has been validated on the hardware.

## Everyday commands

Members of `hispec-ops` can switch modes; anyone can look.

```
coreward status               # the active mode and everything it placed
coreward verify               # exit 0 if the host matches the mode
coreward mode tracking        # switch, and wait for coreward to confirm
coreward mode released        # give everything back
journalctl -u coreward -f     # placements, drift, warnings and errors
```

A switch is refused while a thread of a rule marked `protect` is running;
`--force` overrides. Exit codes and every log code are listed in coreward's
README.

## Changing the config

Edit `config/coreward/feiserver.toml` in this repository, check it with
`coreward check --config config/coreward/feiserver.toml`, and re-run
`systemd/install.sh` on feiserver, which installs it and restarts coreward in
the active mode.
