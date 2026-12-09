# Thread and Cache Placement with coreward

On the FEI server, the camera's acquisition and processing threads are timing
critical. [coreward](https://github.com/COO-Utilities/coreward) keeps each on its
own shielded core at a fixed real-time priority and routes the Archon network
card's interrupts away from those cores. The camera module only names its threads
(`camerad:acq`, `camerad:proc`); coreward does the rest. Core 4 is reserved for
the tracking loop and core 5 for the accelerometers; their rules are in the
config, commented out, until that code exists and names its threads.

coreward is a separate, instrument-neutral tool. HISPEC keeps two things for it:
the host config, `config/coreward/feiserver.toml`, and the step in
`systemd/install.sh` that installs both on feiserver. The design and its
requirements are in {download}`the design document <../architecture/coreward-design-and-requirements.docx>`.

## Modes

The config defines named modes; exactly one is active.

| Mode | What it does |
|---|---|
| `released` | Nothing; everything coreward placed is given back. The default at boot |
| `tracking` | Camera acquisition on core 2 and processing on core 3, both at fifo 70; both ports of the Archon card's interrupts on the housekeeping cores 6-13 |

Switch to `tracking` once, not each time tracking starts: it stays in effect
until the next switch or a reboot, and while it is active coreward places the
camera threads every time they start, within about a millisecond. A reboot
returns to `released`. The cache is not split yet; that comes once it has been
measured.

## Everyday commands

Members of `hispec-ops` can switch modes; anyone can look.

```
coreward status               # the active mode and everything it placed
coreward verify               # exit 0 if the host matches the mode
coreward mode tracking        # switch, and wait for coreward to confirm
coreward mode released        # give everything back
journalctl -u coreward -f     # placements, drift, mode switches (who and from), problems
```

A switch is refused while a thread of a rule marked `protect` is running;
`--force` overrides. Exit codes and every log code are listed in coreward's
README.

## Changing the config

Edit `config/coreward/feiserver.toml` in this repository, check it with
`coreward check --config config/coreward/feiserver.toml`, and re-run
`systemd/install.sh` on feiserver, which installs it and restarts coreward in
the active mode.
