# Thread and Cache Placement with coreward

The tracking camera's acquisition and processing threads must each run alone on a
quiet core: a wake-up that comes late is a lost frame. The kernel keeps its own
work off cores 0-5 (`isolcpus=`), but nothing in Linux puts a given thread on a
given core at real-time priority and keeps it there.
[coreward](https://github.com/COO-Utilities/coreward) does, on feiserver only, and
also keeps the Archon network card's interrupts off those cores. With it, the
timing jitter between frames is about 0.1 % of a frame (see
[Measured decisions](#measured-decisions)).

## Using it

Everything runs as a member of `hispec-ops` on feiserver:

```bash
coreward mode               # the current mode: tracking, unless someone released it
coreward verify             # exit 0: the host matches the mode
coreward status             # everything placed, one line each
coreward mode released      # give everything back
coreward mode tracking      # place everything again; exits 0 once applied
journalctl -u coreward -p warning -b    # anything wrong since boot
```

- **feiserver boots in `tracking`.** coreward places the camera threads every
  time they start, including after `hispec restart hsfei_atcam`, so there is
  nothing to switch per session or exposure.
- **A switch lasts until the next reboot.** After `coreward mode released`, a
  reboot returns to `tracking`.
- **Working by hand** (`taskset`, `chrt`, `cyclictest`): switch to `released`
  first, or coreward puts its placements back within seconds.
- **Stopping the service does not give anything back.** Switch to `released`
  before `systemctl stop coreward`.
- **Changes go through this repository:** `config/coreward/feiserver.toml`, then
  `install.sh`. Never edit `/etc/coreward/coreward.toml` on the host.

## What it promises and how it keeps them

| Promise | How | Check it |
|---|---|---|
| Camera threads run alone on their cores at real-time priority | The kernel reports each thread as it is named; coreward matches the name and unit against the config and sets core and `SCHED_FIFO` priority at once (0.2 to 2.4 ms measured) | `coreward status`; journal `[placed]` |
| They stay there | Every 5 s it compares the host with the mode and puts back anything that changed. Repaired drift is a warning; five repairs of one item in 60 s become an error, since something keeps changing it | `coreward verify`; journal `[drift]` |
| The Archon's interrupts stay off the real-time cores | All 30 vectors of the card are set to cores 6-13, and the core each one actually fires on is reported | `coreward status` (`fires on`); `/proc/interrupts` |
| Everything is given back | It records each item's original cores, priority or register before changing it, saves that in `/run/coreward/status.json`, and restores it on `released`, even after a daemon restart. Nothing it did not set is touched | `coreward mode released`, then `coreward status` |
| It warns instead of fighting | Services that move interrupts or priorities (irqbalance, tuned), a shielded core the kernel did not isolate, and stray threads on shielded cores are reported, not overridden | journal `[conflicting-service]`, `[not-isolated]`, `[unmanaged-thread]` |
| It fails safe | A config is checked before it is installed and an invalid one is refused; a switch either applies or reports why with an exit code; `released` gives everything back at any time | `coreward check`; exit codes below |
| It costs little | It runs at normal priority on the housekeeping cores, as root limited to two capabilities (`CAP_SYS_NICE`, `CAP_SYS_RAWIO`), and systemd restarts it on failure. About 1 % of one housekeeping core | `systemctl status coreward` |

## Cores and modes on feiserver

| Cores | Use |
|---|---|
| 0 | The kernel's: isolated, but keeps the timer tick and RCU work. coreward uses neither it nor places anything there |
| 1 | Shielded, unused |
| 2 | Shielded: `camerad:acq` in `tracking` |
| 3 | Shielded: `camerad:proc` in `tracking` |
| 4 | Shielded: reserved for the tracking loop (rule commented out until it exists) |
| 5 | Shielded: reserved for the accelerometer reader (rule commented out until it exists) |
| 6-13 | Housekeeping: the OS, every other daemon, interrupts, and coreward itself |

| Mode | What it does |
|---|---|
| `tracking` | `camerad:acq` on 2 and `camerad:proc` on 3, both `SCHED_FIFO` 70, only for `hispec@hsfei_atcam.service`; the Archon card's interrupts on 6-13. The mode after every boot |
| `released` | Places nothing and gives back everything, until the next switch or reboot |

The L3 cache can be split per core, but no mode reserves any yet.

## What good looks like on feiserver

Measured with coreward 1.0.0 on 2026-12-16 and 2026-12-18, during a guiding
freerun (`run_atcam_script.py -m guiding -e rx -r 50 -a -f`). Anything outside
these is worth a look.

| Check | How | Expect |
|---|---|---|
| Started cleanly | `journalctl -u coreward -g capability -o cat -n 5` | five lines, all `info` |
| Host matches the mode | `coreward verify` | exit 0 |
| After a reboot | `coreward mode`; `journalctl -u coreward -b -g mode -o cat` | `tracking`; `tracking: applying (at start, ...)` |
| Everything placed | `coreward status` | 32 lines `ok`: the two camera threads and the Archon card's 30 interrupts |
| Camera threads | the `ps` command in [A tracking session in detail](#a-tracking-session-in-detail) | `camerad:acq` on 2, `camerad:proc` on 3, both `FF` 70 |
| Placement time | `journalctl -u coreward -g placed` | 0.2 to 2.4 ms from the thread being named; `place-slow` above 1 ms clears itself |
| Archon interrupts | `grep mlx5 /proc/interrupts`, twice 10 s apart | the columns for cores 1-5 do not change; about 410 to 434 a second on 6-13 |
| A thread moved by hand | `taskset` it, wait 6 s | back on its core, journal `[drift] ... reapplied` |
| Release | `coreward mode released` | both threads on 6-13, `TS`, as before |
| Readout rate | the freerun's own output | about 60 frames a second, unchanged by the mode |
| Frame timing jitter | camerad's own summary every 1000 frames: `journalctl -u hispec@hsfei_atcam -o cat \| grep -A 2 'readout duration'` | after the first block (start-up), `stddev` 16 to 20 µs, about 0.1 % of the 16.7 ms frame; `peak2peak` 300 to 370 µs |
| Camera cores while reading out | `sudo turbostat --cpu 2,3 --interval 5` | about 0.5 % busy, idle only in C1, about 1 GHz while working (see [Measured decisions](#measured-decisions)) |

---

The rest of this page is reference. coreward's own
[README](https://github.com/COO-Utilities/coreward#readme) and
[guide](https://github.com/COO-Utilities/coreward/blob/main/docs/guide.md) cover
its design, the config format and every log code.

## How it fits into HISPEC

coreward is a separate, instrument-neutral tool, **not** a hispec daemon: no libby
service, no `hispec@` instance, not in the hispec virtualenv. It runs as its own
unit, `coreward.service`, from one file, `/usr/local/bin/coreward`, on the system
Python. Only feiserver installs it.

| Path in this repository | What it is |
|---|---|
| `external/coreward` | The coreward repository, a git submodule pinned to one commit |
| `config/coreward/feiserver.toml` | The feiserver config: cores, modes, thread and interrupt rules |
| `systemd/install.sh` | The step that installs coreward and its config on feiserver |

The submodule is marked `update = none` because only feiserver uses it:
`git clone --recurse-submodules`, `git submodule update` and CI all skip it. Only
`install.sh` on feiserver fetches it.

When the host role is `feiserver`, `install.sh`:

1. Creates the `hispec-ops` group if needed; its members may switch modes.
2. Fetches `external/coreward` at the recorded commit, if it is missing or
   `--checkout` was given; otherwise uses the clone as it is, local edits
   included. If the fetch fails, it warns and uses the existing clone, or keeps
   the coreward already installed; it stops only when there is neither.
3. Runs coreward's own `install.sh hispec-ops`, which checks the host's minimums
   and installs the command, the unit and the drop-in for `hispec-ops`.
4. Validates `config/coreward/feiserver.toml` with `coreward check`, and stops if
   it is invalid.
5. Installs it as `/etc/coreward/coreward.toml`, enables `coreward.service` and
   restarts it, which resumes the active mode.
6. Prints `installed coreward <commit> with <config>`, with `, modified` if the
   clone has local edits.

## First install

One-time checks on a new feiserver, then the install.

**1. Cores 0-5 are isolated at boot.** coreward checks isolation but does not
create it; the kernel command line is in the
[FEI real-time build notes](../build_notes/FEI_build/rt_build.rst):

```bash
cat /proc/cmdline                       # isolcpus=domain,0-5 rcu_nocbs=0-5 nohz_full=0-5 irqaffinity=6-13
cat /sys/devices/system/cpu/isolated    # 0-5
cat /sys/devices/system/cpu/nohz_full   # 1-5: the kernel keeps the tick on core 0
```

If they differ, change `shielded`, `housekeeping` and each rule's `cpu` in the
config first. `shielded` must be isolated cores other than 0.

**2. The host meets coreward's minimums:** Linux 6.6, systemd 245, Python 3.11,
cgroup v2. The installer refuses otherwise.

```bash
uname -r; systemctl --version | head -1; /usr/bin/python3 --version
stat -fc %T /sys/fs/cgroup              # cgroup2fs
```

**3. irqbalance and tuned are off.** They would fight coreward:

```bash
systemctl is-active irqbalance tuned
sudo systemctl disable --now irqbalance tuned   # if either is active
```

**4. Install.** After cloning `/opt/hispec/app` as in [Install](../install.md),
give the role and the operators:

```bash
sudo /opt/hispec/app/systemd/install.sh --host-role feiserver alice bob
```

The role is then recorded in `/etc/hispec/host`, so later runs need no arguments.
The output includes `installed coreward <commit> with <config>`, and coreward
starts in `tracking` right away. Operators join
`hispec-ops` and must log in again before they can switch modes
(`id -nG | tr ' ' '\n' | grep -x hispec-ops`).

## A tracking session in detail

```bash
hispec status hsfei_atcam               # start the camera if needed: hispec start hsfei_atcam
coreward mode                           # tracking; if released, coreward mode tracking
coreward verify                         # prints only what differs
```

To see the threads themselves (`PSR` is the core, `CLS` the policy, `FF` meaning
`SCHED_FIFO`):

```bash
ps -T -o tid,comm,psr,cls,rtprio \
    -p "$(systemctl show -p MainPID --value hispec@hsfei_atcam.service)" | grep -E 'TID|camerad'
grep mlx5 /proc/interrupts              # Archon card: counts grow only on 6-13
```

Placements, repaired drift, switches (with who asked) and problems go to the
journal: `journalctl -u coreward -f`. Nothing needs releasing after a session;
release only to work on the cores by hand.

A switch is refused (exit 2) while a thread of a rule marked `protect` runs;
`--force` overrides. No feiserver rule is marked `protect` yet.

## Scripts and monitoring

`coreward verify` exits 0 when the host matches and 5 when it does not;
`--strict` also fails on warnings. Every command takes `--json`. The daemon keeps
its current state in `/run/coreward/status.json`, readable by anyone.

| Exit | Meaning |
|---|---|
| 0 | Done; the host matches |
| 1 | Invalid config or unknown mode; nothing changed |
| 2 | Refused: a `protect` thread is alive |
| 3 | The mode was applied, with errors (listed) |
| 4 | Another error: bad arguments, no answer from the daemon, request not written |
| 5 | `verify`: the host does not match the mode |

## Changing the config

**1. Edit** `config/coreward/feiserver.toml` and **validate** it on any Linux
machine with Python 3.11 or newer, straight from the submodule:

```bash
git submodule update --init --checkout external/coreward   # once per clone
PYTHONPATH=external/coreward/src python3 -m coreward check \
    --config config/coreward/feiserver.toml
```

Unknown keys are errors, so a typo never passes.

**2. Commit and merge.** **3. Install on feiserver**, which restarts coreward in
the active mode:

```bash
sudo /opt/hispec/app/systemd/install.sh --checkout main
coreward verify
```

### Adding a thread rule

The tracking loop (core 4) and accelerometer reader (core 5) rules are in the
config, commented out. To enable one:

1. Name the thread in its code, at most 15 bytes. Python before 3.14, from inside
   the thread: `ctypes.CDLL(None).prctl(15, b"hs:track", 0, 0, 0)`; C or C++:
   `pthread_setname_np(pthread_self(), "hs:track");`.
2. Uncomment the rule and set `name`, `unit` (`hispec@<instance>.service`) and
   `priority`.
3. Validate, commit and install as above.

A running thread's exact name:
`ps -T -o tid,comm -p "$(systemctl show -p MainPID --value hispec@<instance>.service)"`.

## Updating coreward

hispec pins coreward to one commit, and the nightly submodule workflow does not
move it. In a clone of hispec:

```bash
git submodule update --init --checkout external/coreward
git -C external/coreward fetch origin
git -C external/coreward checkout origin/main
PYTHONPATH=external/coreward/src python3 -m coreward check --config config/coreward/feiserver.toml
git add external/coreward
git commit -m "Update coreward to <short commit>"
```

After it merges, on feiserver:

```bash
sudo /opt/hispec/app/systemd/install.sh --checkout main
coreward --version
```

Only `install.sh --checkout` moves the submodule: `hispec update` and
`git submodule update` skip it, since it is marked `update = none`. To try a
change on feiserver first, edit `/opt/hispec/app/external/coreward` and run
`install.sh` without `--checkout`; the install line ends in `, modified`.

## Measured decisions

Each was measured on feiserver with the camera reading out. The raw data is kept
outside the repo, on venus in `~elijahab/hispec-dev/coreward-work/measurements/`.

**Use `tracking` while reading out** (2026-12-18). A reader on the camera's shared
memory stream recorded when each frame was published, against the Archon's own
timestamp: guiding `rx` autofetch, 2 minutes per run, host otherwise idle. The
Archon's frame interval never varied, so all the jitter is the host's. Jitter is
the standard deviation of the interval between frames, also as a share of one
frame:

| Window | Frame | `tracking` | `released` | Peak to peak, `tracking` / `released` |
|---|---|---|---|---|
| 50x50 | 16.74 ms (59.7 Hz) | 15.9 µs, 0.095 % | 22.3 µs, 0.133 % | 1.3 % / 1.4 % of a frame |
| 32x32 | 7.31 ms (136.8 Hz) | 13.5 µs, 0.185 % | 20.6 µs, 0.281 % | 1.5 % / 10.1 % of a frame |

`tracking` lowers the jitter by about a third and bounds the worst frame: at 32x32
the latest was 48 µs late, against 374 µs in `released`. No frame was lost in
either mode. One of the two `tracking` runs at 50x50 rose to 0.19 % partway
through, already at frame arrival, with no cause found; the repeat did not. The
reader itself ran at normal priority on a housekeeping core, as a tracking loop
might: it woke about 15 µs after each frame, but up to 3 ms late, more than the
camera's own jitter. The tracking loop needs its own shielded core (4) and rule.

**Preliminary testing: 10x10 at 1 kHz** (2026-12-18). One or two 2-minute runs
per setup, not yet repeated. Same readout and reader as above at the smallest
window (992.8 µs frame), against a target of under 1 % of a frame:

| Setup | Jitter, share of a frame |
|---|---|
| `tracking` | 1.47 % |
| `released` | 1.75 % |
| Archon interrupts on core 2 with `camerad:acq` | 1.54 %, 1.57 % |
| Same, plus 4 of 12 L3 ways for core 2 | 1.56 %, 1.55 % |
| Reader on core 4 at fifo 70, as the tracking loop will be | 1.46 %, 1.47 % |
| Cores 2-4 fixed at 4.0 GHz, never idle, 2 L3 ways each (one-off) | 1.37 %, 1.50 % |

None reaches 1 %: the network card's hardware timestamps show the frames already
arrive with 1.3 to 1.6 %, before the host does anything. The reader on core 4
added nothing to the camera's jitter (4.8 % at normal priority on a housekeeping
core). Full testing results will be in SharePoint.

**Archon interrupts stay on 6-13, not on the acquisition core** (2026-12-11).
Routing the Archon card's receive interrupts to core 2, next to `camerad:acq`,
works and loses nothing, but gains no timing (readout jitter 325 µs peak to peak
on 6-13 against 363 µs on core 2) and costs acq: its CPU time doubled and its
wake-ups went from 185 to 1,106 a second, because the interrupt thread (fifo 50)
wakes acq (fifo 70) for every packet. Still to try: the interrupt thread above
acq (fifo 75).

**Core 0 is in neither list.** It is isolated but keeps the kernel's timer tick
and RCU work, so coreward places nothing there and does its own work on 6-13.

**CPU power management stays at the defaults** (2026-12-16). The camera cores
only ever idle in C1 (no cpuidle driver registers), so waking from deep idle is
not a source of jitter. They do their work at about 1 GHz: acq's work per frame
is about 90 µs, too short for the clock to rise. Energy preference
`performance` and a 2.4 GHz minimum clock raised that only to about 1.2 GHz,
without any cost in power or temperature. At 60 frames a second the work is
0.5 % of each frame, so the clock does not limit the camera. C1E
auto-promotion is enabled (`MSR_IA32_POWER_CTL` 0x00e4005b, checked 2026-12-16);
it lowers the clock in idle, which is the likely reason each wake starts slow.
It is a BIOS setting for the whole machine. Revisit with the tracking loop, where
latency matters.

## Troubleshooting

| Symptom | What to do |
|---|---|
| `warning: cannot fetch coreward` (`error:` on a host without coreward) | Root could not reach GitHub. The installed coreward is kept meanwhile; run `install.sh` again once it can |
| `install.sh: coreward needs ...` | The host is below coreward's minimums; see step 2 |
| `coreward mode` cannot write `/run/coreward/active` | Not in `hispec-ops`, or joined after logging in: log in again |
| `coreward mode` says the daemon did not apply the mode | `systemctl status coreward` and `journalctl -u coreward -b` |
| A camera thread is not placed | `coreward status` lists every thread a rule matched. Compare the name with `ps -T`, and check the camera runs as `hispec@hsfei_atcam.service` |
| `not-isolated` | Cores 1-5 are not isolated at boot; see the [real-time build notes](../build_notes/FEI_build/rt_build.rst) |
| `conflicting-service` | `sudo systemctl disable --now irqbalance tuned` |
| `drift`, repeatedly | Something keeps changing a placement (a script with `taskset` or `chrt`, a tuning service). Stop it; meanwhile `coreward mode released` |
| `irq-managed` | The kernel spreads the card's interrupts itself and refuses to move them. Limit its queues to 6-13 with `ethtool -L`, or add `managed_irq` to `isolcpus=` |

Every log code is explained in coreward's
[guide](https://github.com/COO-Utilities/coreward/blob/main/docs/guide.md#errors-and-warnings).

## Removing coreward from feiserver

```bash
coreward mode released
sudo systemctl disable --now coreward
sudo rm -r /usr/local/bin/coreward /etc/systemd/system/coreward.service{,.d} /etc/coreward /run/coreward
sudo systemctl daemon-reload
```

`install.sh` installs it again on its next run on feiserver.
