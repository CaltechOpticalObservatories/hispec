# Thread and Cache Placement with coreward

On the FEI server the tracking camera's acquisition and processing threads are
timing critical: a wake-up that comes late means a lost frame. Shielding cores at
boot (`isolcpus=`) keeps the kernel's own work off them, but nothing in Linux
puts a particular thread on a particular shielded core, at a real-time priority,
and keeps it there. [coreward](https://github.com/COO-Utilities/coreward) does
that. It also moves the Archon network card's interrupts off the shielded cores,
and can reserve part of the L3 cache for them.

The camera module only names its threads (`camerad:acq`, `camerad:proc`).
coreward matches those names against the host config and places each thread as
soon as it is named (0.5 to 2.3 ms measured on feiserver), every time the camera
starts.

coreward's own [README](https://github.com/COO-Utilities/coreward#readme) and
[guide](https://github.com/COO-Utilities/coreward/blob/main/docs/guide.md) are
the full reference for its design, the config format, every log code and exit
codes; this page covers running it on HISPEC.

## How it fits into HISPEC

coreward is a separate, instrument-neutral tool. It is **not** a hispec daemon:

- It is not a libby service and has no `hispec@` instance. It runs as its own
  systemd unit, `coreward.service`.
- It is not installed into the hispec virtualenv. Its own installer builds it
  into one file, `/usr/local/bin/coreward`, which runs on the system Python with
  only the standard library.
- It runs on **feiserver only**. No other host fetches or installs it.

HISPEC keeps three things for it:

| Path | What it is |
|---|---|
| `external/coreward` | The coreward repository, as a git submodule pinned to one commit |
| `config/coreward/feiserver.toml` | The feiserver host config: cores, modes, thread and interrupt rules |
| `systemd/install.sh` | The step that installs coreward and its config on feiserver |

The submodule is marked `update = none` in `.gitmodules`, because coreward is a
private repository. `git clone --recurse-submodules`, `git submodule update` and
the CI checkouts all skip it, so hosts without access to the repository never try
to fetch it. Only `install.sh` on feiserver fetches it, by asking for it
explicitly.

### What install.sh does on feiserver

When the host role is `feiserver`, `systemd/install.sh`:

1. Creates the `hispec-ops` group if it does not exist yet. Its members may switch
   coreward modes.
2. Fetches `external/coreward` at the commit hispec records, if it is not there
   yet or `--checkout` was given. Otherwise it uses the existing clone as it is,
   local edits included, the same as the rest of the checkout. If the fetch
   fails (root cannot read coreward; see
   [Before the first install](#before-the-first-install), step 3), it warns and goes on with
   the existing clone, or else keeps the coreward already installed; it stops
   only when there is neither.
3. Runs coreward's own `install.sh hispec-ops`, which checks the kernel, systemd
   and Python versions, then installs `/usr/local/bin/coreward`,
   `coreward.service`, and a drop-in that gives `hispec-ops` the right to switch
   modes.
4. Validates `config/coreward/feiserver.toml` with `coreward check`, and stops
   if it is invalid.
5. Installs the config to `/etc/coreward/coreward.toml`, enables
   `coreward.service`, and restarts it so a new coreward or config takes effect.
6. Prints `installed coreward <commit> with <config>`, adding `, modified` if
   the clone has local edits.

## Modes

The config defines named modes, and exactly one is active.

| Mode | What it does |
|---|---|
| `released` | Places nothing, and gives back everything coreward placed. The default at boot |
| `tracking` | `camerad:acq` on core 2 and `camerad:proc` on core 3, both `SCHED_FIFO` priority 70, both only for `hispec@hsfei_atcam.service`; both ports of the Archon card's interrupts on the housekeeping cores 6-13 |

The core layout on feiserver (i5-13500E):

| Cores | Use |
|---|---|
| 0 | The kernel's core: isolated at boot, so no service or daemon runs there, but it keeps the timer tick and runs RCU work for the other cores. Not used by coreward |
| 1 | Real-time, shielded, unused |
| 2 | Real-time, shielded: `camerad:acq` in `tracking` |
| 3 | Real-time, shielded: `camerad:proc` in `tracking` |
| 4 | Real-time, shielded: reserved for the tracking loop (rule commented out until it exists) |
| 5 | Real-time, shielded: reserved for the accelerometer reader (rule commented out until it exists) |
| 6-13 | Housekeeping: the OS, every other daemon, interrupts, and coreward itself |

The real-time cores are 1-5: `shielded` in the config, and every `cpu` a thread
rule names. They must be among the cores isolated on the kernel command line
(0-5); `coreward check` rejects a rule whose core is not shielded, and the daemon
warns `not-isolated` for a shielded core the kernel did not isolate. Cores 6-13
are `housekeeping` in the config. Core 0 is in neither list: real-time threads
there would share it with the tick, and coreward does its own work (such as the
cache registers) on a housekeeping core, so listing 0 would put that work on it.

Switch to `tracking` once, not each time the camera starts. A mode stays in
effect until the next switch or a reboot, and while `tracking` is active
coreward places the camera threads every time they appear, including after
`hispec restart hsfei_atcam`. A reboot returns to `released`, so a host that has
just booted changes nothing until someone asks for `tracking`. The L3 cache is
not split yet (`cache_ways` is set, but no mode reserves ways); that comes once
it has been measured.

## Before the first install

All of these are one-time checks on feiserver.

**1. The shielded cores are isolated at boot.** coreward checks isolation but does
not create it. The kernel command line is set up in the
[FEI real-time build notes](../build_notes/FEI_build/rt_build.rst):

```bash
cat /proc/cmdline                       # expect isolcpus=domain,0-5 rcu_nocbs=0-5 nohz_full=0-5 irqaffinity=6-13
cat /sys/devices/system/cpu/isolated    # expect 0-5
cat /sys/devices/system/cpu/nohz_full   # expect 1-5: the kernel keeps the tick on core 0
lscpu -e=CPU,CORE,MAXMHZ                # 0-5 are the performance cores, 6-13 the efficient ones
```

If the isolated cores differ, change `shielded`, `housekeeping` and the thread
rules' `cpu` in `config/coreward/feiserver.toml` to match before installing:
`shielded` must be isolated cores other than core 0.

**2. The host meets coreward's minimums**: Linux 6.6, systemd 245, Python 3.11.
coreward's installer refuses to go on otherwise, and `install.sh` stops with it.

```bash
uname -r
systemctl --version | head -1
/usr/bin/python3 --version
stat -fc %T /sys/fs/cgroup              # expect cgroup2fs; the thread rules match by unit
```

**3. The host can fetch coreward.** coreward is private, and a GitHub deploy key
reads only the one repository it is registered on, so `/etc/hispec/deploy-key`
(the tracking camera's) cannot fetch it. feiserver has a second key for coreward,
`/etc/hispec/coreward-deploy-key`. When it exists, `install.sh` rewrites coreward's
URL to a host alias, `github.com-coreward`, that ssh pairs with this key (a git
`insteadOf` rule), and every other GitHub URL keeps the camera key. Create the
key once, as root on feiserver:

```bash
sudo ssh-keygen -t ed25519 -N '' -C 'feiserver: coreward read-only' \
    -f /etc/hispec/coreward-deploy-key
sudo cat /etc/hispec/coreward-deploy-key.pub
```

Add the printed public key to coreward on GitHub (Settings, Deploy keys, Add
deploy key), leaving write access off. Then check that GitHub takes it for
coreward:

```bash
sudo ssh -i /etc/hispec/coreward-deploy-key -o IdentitiesOnly=yes -T git@github.com
# expect: Hi COO-Utilities/coreward! You've successfully authenticated, ...
```

**4. irqbalance and tuned are off.** They move interrupts and priorities
themselves and would fight coreward (`conflicting-service` in its log):

```bash
systemctl is-active irqbalance tuned
sudo systemctl disable --now irqbalance tuned   # if either is active
```

## Installing

coreward is installed by the normal host setup. On a new feiserver, after
cloning `/opt/hispec/app` as in [Install](../install.md), name the role and the
operators:

```bash
sudo /opt/hispec/app/systemd/install.sh --host-role feiserver alice bob
```

On a feiserver that is already set up, the role is recorded in
`/etc/hispec/host`, so re-running is enough:

```bash
sudo /opt/hispec/app/systemd/install.sh
```

Either way the output includes a line like:

```
installed coreward c15befa with /opt/hispec/app/config/coreward/feiserver.toml
```

Operators named on the command line are added to `hispec-ops`, which is the
group allowed to switch coreward modes. They must log out and back in before the
membership applies. To check:

```bash
id -nG | tr ' ' '\n' | grep -x hispec-ops
```

## Checking it is running

```bash
systemctl status coreward               # active (running)
coreward --version                      # the installed version
coreward mode                           # the active mode; released after a boot
coreward status                         # the active mode and everything it placed
journalctl -u coreward -b -g capability # what the host offers, one line each
```

The `capability` lines report what coreward found at start: process events
(placing a thread as it is named), the real-time kernel, cgroup v2 (needed by the
`unit` in each thread rule), where interrupts fire, and cache allocation. Each
one the host lacks is a warning saying what coreward does without it. A shielded
core the kernel did not isolate is reported separately, as `not-isolated`.

## Running a tracking session

**1. Start the camera**, if it is not already running:

```bash
hispec status hsfei_atcam
hispec start hsfei_atcam
```

**2. Switch to tracking.** The command waits for coreward to apply the mode and
exits 0 when it has:

```bash
coreward mode tracking
```

**3. Confirm the host matches the mode.** `verify` prints only what differs, and
exits 0 when nothing does:

```bash
coreward verify
coreward status
```

**4. Optionally, look at the threads directly.** `PSR` is the core each thread is
on, `CLS` its policy (`FF` is `SCHED_FIFO`) and `RTPRIO` its priority. Expect
`camerad:acq` on 2 and `camerad:proc` on 3, both `FF` 70:

```bash
ps -T -o tid,comm,psr,cls,rtprio \
    -p "$(systemctl show -p MainPID --value hispec@hsfei_atcam.service)" | grep -E 'TID|camerad'
```

And the Archon card's interrupts, which should fire only on cores 6-13:

```bash
grep mlx5 /proc/interrupts
```

**5. Watch it during the session**, if needed. Placements, drift that coreward
put back, mode switches (with who asked and from which mode) and problems all go
to the journal:

```bash
journalctl -u coreward -f
journalctl -u coreward -p warning -b    # warnings and errors only, since boot
```

Restarting the camera during a session needs nothing from coreward: the new
threads are placed as soon as they are named.

```bash
hispec restart hsfei_atcam
coreward verify
```

**6. When tracking is over**, give everything back:

```bash
coreward mode released
```

A switch is refused (exit 2) while a thread of a rule marked `protect` is
running; `coreward mode released --force` overrides. No rule on feiserver is
marked `protect` yet.

### Working by hand

To pin or prioritise threads yourself for a while (`taskset`, `chrt`, a latency
test such as `cyclictest`), switch to `released` first. Otherwise coreward treats
your changes as drift and puts its placements back within seconds:

```bash
coreward mode released
# ... work by hand ...
coreward mode tracking
```

### Checking from a script or monitoring

`coreward verify` exits 0 when the host matches the active mode and 5 when it
does not. `--strict` also fails on warnings, and `--json` gives a
machine-readable report. The daemon writes the same state to
`/run/coreward/status.json`, readable by anyone:

```bash
coreward verify --strict --json
cat /run/coreward/status.json
```

### Exit codes

The same codes apply to every command, so scripts can rely on them:

| Exit | Meaning |
|---|---|
| 0 | Done; the host matches |
| 1 | The config is invalid, or the mode does not exist; nothing changed |
| 2 | Refused: a `protect` thread is alive |
| 3 | The mode was applied, with errors (listed) |
| 4 | Another error: bad arguments, the daemon did not answer, or the request could not be written |
| 5 | `verify`: the host does not match the mode |

Every command also takes `--json` to print one JSON document instead of text.

## What good looks like on feiserver

Measured with coreward 1.0.0 on 2026-12-16, during a guiding freerun
(`run_atcam_script.py -m guiding -e rx -r 50 -a -f`). Anything outside these is
worth a look.

| Check | How | Expect |
|---|---|---|
| Started cleanly | `journalctl -u coreward -g capability -o cat -n 5` | five lines, all `info` |
| Host matches the mode | `coreward verify` | exit 0 |
| Everything placed | `coreward status` | 32 lines `ok`: the two camera threads and the Archon card's 30 interrupts |
| Camera threads | step 4 above | `camerad:acq` on 2, `camerad:proc` on 3, both `FF` 70 |
| Placement time | `journalctl -u coreward -g placed` | 0.2 to 2.4 ms from the thread being named; `place-slow` above 1 ms clears itself |
| Archon interrupts | `grep mlx5 /proc/interrupts`, twice 10 s apart | the columns for cores 1-5 do not change; about 410 to 434 a second on 6-13 |
| A thread moved by hand | `taskset` it, wait 6 s | back on its core, journal `[drift] ... reapplied` |
| Release | `coreward mode released` | both threads on 6-13, `TS`, as before |
| Readout rate | the freerun's own output | about 60 frames a second, unchanged by the mode |
| Camera cores while reading out | `sudo turbostat --cpu 2,3 --interval 5` | about 0.5 % busy, idle only in C1, about 1 GHz while working (expected, see below) |

## Measured decisions

Each was measured on feiserver with the camera reading out. The raw data is kept
outside the repo, on venus in `~elijahab/hispec-dev/coreward-work/measurements/`.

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

## Changing the config

The config lives in this repository; never edit `/etc/coreward/coreward.toml` on
the host, since the next `install.sh` overwrites it.

**1. Edit** `config/coreward/feiserver.toml`, then **validate it** on any Linux
machine with Python 3.11 or newer. This runs coreward straight from the
submodule, with no install and no root:

```bash
git submodule update --init --checkout external/coreward   # once per clone
PYTHONPATH=external/coreward/src python3 -m coreward check \
    --config config/coreward/feiserver.toml
```

It lists each mode with its description and exits 1 with the reason if anything
is wrong. Unknown keys are errors, so a typo never passes.

**2. Commit and merge** the change as usual.

**3. Install it on feiserver.** `install.sh` validates the file again, installs it
and restarts coreward, which comes back in the mode that was active:

```bash
sudo /opt/hispec/app/systemd/install.sh --checkout main
coreward verify
```

### Adding a thread rule

The tracking loop (core 4) and the accelerometer reader (core 5) already have
rules in the config, commented out. To enable one:

1. Name the thread in its code. Names are at most 15 bytes. In Python before 3.14,
   from inside the thread: `ctypes.CDLL(None).prctl(15, b"hs:track", 0, 0, 0)`;
   in C or C++: `pthread_setname_np(pthread_self(), "hs:track");`.
2. Uncomment the rule and set `name`, `unit` (the `hispec@<instance>.service`
   that runs it) and `priority`.
3. Validate, commit and install as above.

To find the exact name a running thread has:

```bash
ps -T -o tid,comm -p "$(systemctl show -p MainPID --value hispec@<instance>.service)"
```

## Updating coreward

hispec pins coreward to one commit, and the nightly submodule workflow does not
move it, so a new coreward reaches feiserver only when this repository records it.

**1. In your clone of hispec**, move the submodule to coreward's latest `main`,
validate the config against it, and commit:

```bash
git submodule update --init --checkout external/coreward
git -C external/coreward fetch origin
git -C external/coreward checkout origin/main
PYTHONPATH=external/coreward/src python3 -m coreward check \
    --config config/coreward/feiserver.toml
git add external/coreward
git commit -m "Update coreward to <short commit>"
```

**2. On feiserver**, after it is merged:

```bash
sudo /opt/hispec/app/systemd/install.sh --checkout main
coreward --version
```

`--checkout` is what moves `external/coreward` to the new commit. A plain
`git pull` with `git submodule update --init --recursive`, or `hispec update`,
skips coreward because of `update = none`. After one of those, re-run
`install.sh --checkout main`; a bare `git` command as root cannot fetch coreward,
since only `install.sh` sets up its key.

### Testing a coreward change on feiserver

Edits in `/opt/hispec/app/external/coreward` are installed as they are by a plain
`install.sh` run, the same as edits anywhere else in the checkout, and the
install line ends in `, modified`. Commit them to coreward and move the pin
here when they work. `install.sh --checkout` refuses to run while the submodule
has edits.

## Troubleshooting

| Symptom | What to do |
|---|---|
| `warning: cannot fetch coreward` (or `error:` on a host without coreward) | Root cannot read coreward; see [Before the first install](#before-the-first-install), step 3. The host keeps the coreward it has meanwhile |
| `install.sh: coreward needs ...` | The host is below coreward's minimums; see step 2 |
| `coreward mode` says it cannot write `/run/coreward/active` | You are not in `hispec-ops`, or joined it after logging in: log in again |
| `coreward mode` says the daemon did not apply the mode | `systemctl status coreward` and `journalctl -u coreward -b` |
| A camera thread is not placed | `coreward status` lists every thread a rule matched. Compare the name with the `ps -T` command above, and check the camera runs as `hispec@hsfei_atcam.service` |
| `not-isolated` | Cores 1-5 are not isolated at boot; check the kernel command line in the [real-time build notes](../build_notes/FEI_build/rt_build.rst) |
| `conflicting-service` | `sudo systemctl disable --now irqbalance tuned` |
| `drift`, repeatedly | Something keeps changing a placement back (a script using `taskset` or `chrt`, a tuning service). Stop it; meanwhile `coreward mode released` |
| `irq-managed` | The kernel spreads the Archon card's interrupts itself and refuses to move them. Limit its queues to the housekeeping cores with `ethtool -L`, or add `managed_irq` to `isolcpus=` |

Every log code is explained in coreward's
[guide](https://github.com/COO-Utilities/coreward/blob/main/docs/guide.md#errors-and-warnings).

## Removing coreward from feiserver

```bash
sudo systemctl disable --now coreward
sudo rm -r /usr/local/bin/coreward /etc/systemd/system/coreward.service{,.d} /etc/coreward /run/coreward
sudo systemctl daemon-reload
```

`install.sh` installs it again on its next run on feiserver.
