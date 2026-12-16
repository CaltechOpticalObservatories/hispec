#!/usr/bin/env bash
# Host setup for running the hispec daemons under systemd. For admins / IT.
# Run as root. Safe to re-run.
#
#   sudo ./systemd/install.sh                    # set the host up, asking its role once
#   sudo ./systemd/install.sh --host-role feiserver   # ... naming the role instead
#   sudo ./systemd/install.sh alice bob          # ... and enrol two operators
#   sudo HISPEC_OPS_USERS="alice bob" ./systemd/install.sh   # same thing
#   sudo ./systemd/install.sh --extra scripts    # ... with an optional extra
#   sudo ./systemd/install.sh --checkout main    # fetch and check out a branch or tag first
#
# By default it installs /opt/hispec/app as it is, edits included, and runs no
# git command that changes it. --checkout fetches and checks out the ref, with
# its submodules, refusing a checkout with edits. The venv is synced from the
# checkout's uv.lock, so every git dependency is the exact commit it records.
#
# The role (feiserver, hispecserver, ...) is recorded in /etc/hispec/host on the
# first run and read from there after; edit that file to change it.
#
# Extras are recorded in /etc/hispec/extras, and every later run syncs them
# again. Some follow the host role: feiserver always gets atcam, the tracking
# camera module, which any other role is refused, and scripts; feiserver and
# hispecserver always get atlas, the viewer.
#
# A clone in /opt/hispec/extra/ replaces the GitHub build of its extra, for
# changing that code on this host; see docs/install.md. Remove the clone and
# re-run to go back. On feiserver the camera module and atlas are cloned there
# when missing, and ImageStreamIO is built into /usr/local when missing; an
# existing clone is never pulled or reset.
#
# feiserver also runs coreward, which keeps the camera's threads on
# shielded cores. It is installed from the external/coreward submodule, which no
# other host fetches, and is not a hispec daemon or part of the venv; its config
# is config/coreward/feiserver.toml. Fetching it needs its own deploy key,
# /etc/hispec/coreward-deploy-key.
#
# feiserver also drives the fast steering mirror. The installer refuses to go on
# without the PI GCS and LibFT4222 libraries, writes the FT4222 udev rule, and
# builds the pi driver's E-727 C++ interface into /usr/local.
#
# Re-run it to enrol operators, after a dependency change, or to repair a host.
# It is NOT part of adding a daemon: once a host is set up, operators do that
# themselves with `hispec deploy <name>`, no root needed.
#
# Operators named here are added to hispec-ops and systemd-journal, which is
# what lets them start/stop/restart daemons and read logs without a password.
# Skipping that step is the single most common reason systemctl keeps
# prompting. See docs/operations/systemd.md.
#
# Everything past the virtualenv is `hispec install`, which lives in
# instrumentctl and is shared with other instruments.

set -euo pipefail
ORIGINAL_ARGS=("$@")

REPO_DIR="${HISPEC_REPO_DIR:-/opt/hispec/app}"
VENV_DIR="${HISPEC_VENV_DIR:-/opt/hispec/venv}"
EXTRAS_FILE="${HISPEC_ETC_DIR:-/etc/hispec}/extras"
HOST_FILE="${HISPEC_ETC_DIR:-/etc/hispec}/host"
CAMERA_EXTRA=atcam
CAMERA_ROLE=feiserver
CAMERA_ROLE_EXTRAS=(scripts)
VIEWER_EXTRA=atlas
VIEWER_ROLES=(feiserver hispecserver)
EXTRA_DIR="${HISPEC_EXTRA_DIR:-/opt/hispec/extra}"
INSTRUMENT_SRC="$EXTRA_DIR/hispec-tracking-camera-instrument"
CORE_SRC="$EXTRA_DIR/camera-interface"
VIEWER_SRC="$EXTRA_DIR/atlas"
INSTRUMENT_URL=git@github.com:CaltechOpticalObservatories/hispec-tracking-camera-instrument.git
VIEWER_URL=https://github.com/CaltechOpticalObservatories/atlas.git
IMAGESTREAMIO_URL=https://github.com/milk-org/ImageStreamIO.git
IMAGESTREAMIO_REF="${HISPEC_IMAGESTREAMIO_REF:-3b366508f79f996fc47c9006b09e074a2e6c9bc9}"
IMAGESTREAMIO_CONFIG=/usr/local/lib/cmake/ImageStreamIOConfig.cmake
# A submodule marked update = none, so only feiserver fetches the private repo
COREWARD_PATH=external/coreward
COREWARD_SRC="$REPO_DIR/$COREWARD_PATH"
# instrumentctl's default operators' group for hispec; members may switch coreward modes
COREWARD_GROUP=hispec-ops
DEPLOY_KEY="${HISPEC_ETC_DIR:-/etc/hispec}/deploy-key"
# coreward's own read-only deploy key, on feiserver. GitHub lets a deploy key read only the
# repository it is registered on, so coreward's URL is rewritten to a host alias that ssh
# pairs with this key, and every other github.com URL keeps the deploy key above
COREWARD_KEY="${HISPEC_ETC_DIR:-/etc/hispec}/coreward-deploy-key"
COREWARD_URL=git@github.com:COO-Utilities/coreward.git
COREWARD_HOST=github.com-coreward
# Root's only; rewritten on every run, and once more after --checkout's exec
SSH_CONFIG=/run/hispec-install-ssh_config
# Who may open the FT4222. Swap in another group (e.g. dialout) or set an
# owning account (e.g. hsfei); an empty owner leaves the board owned by root
FT4222_GROUP=hispec-ops
FT4222_OWNER=
FSM_LIBRARIES=(libpi_pi_gcs2 libft4222)
DRIVERS_DOC=https://caltechopticalobservatories.github.io/hispec/build_notes/FEI_build/software_build.html#section-drivers
FT4222_UDEV_RULE=/etc/udev/rules.d/99_HISPEC_spi_ftdi_4222.rules
FT4222_UDEV_RULE_TEXT="SUBSYSTEM==\"usb\", ATTRS{idVendor}==\"0403\", ATTRS{idProduct}==\"601c\"${FT4222_OWNER:+, OWNER=\"$FT4222_OWNER\"}, GROUP=\"$FT4222_GROUP\", MODE=\"0660\""
PI_CPP_SRC="$REPO_DIR/src/hispec/driver/pi/cpp"
# Kept between runs, so an unchanged interface is neither rebuilt nor reinstalled
PI_CPP_BUILD=/var/cache/hispec/pi-cpp-build
UV_VERSION="${HISPEC_UV_VERSION:-0.12.23}"
# Its own copy rather than whatever uv is on PATH, since a snap refreshes
# itself and would unpin the resolver
UV_BIN=/usr/local/bin/uv

# Keeps uv out of .venv and on the path every unit already references
export UV_PROJECT_ENVIRONMENT="$VENV_DIR"

# The daemons run as `hispec`, and this script runs as root, so a uv-managed
# interpreter would land under root's home where they could not read it. Use
# the system Python.
export UV_NO_MANAGED_PYTHON=1

if [[ $EUID -ne 0 ]]; then
    echo "Run as root (sudo)." >&2
    exit 1
fi

if [[ ! -d "$REPO_DIR" ]]; then
    echo "error: REPO_DIR $REPO_DIR does not exist." >&2
    echo "Clone the hispec repo there first, e.g.:" >&2
    echo "  git clone <repo-url> $REPO_DIR" >&2
    echo "  cd $REPO_DIR && git submodule update --init --recursive" >&2
    exit 1
fi

# --extra is ours; everything else goes to `hispec install`
read -ra INSTALL_ARGS <<<"${HISPEC_OPS_USERS:-}"
EXTRAS=()
if [[ -f "$EXTRAS_FILE" ]]; then
    mapfile -t EXTRAS <"$EXTRAS_FILE"
fi
ROLE_ARG=""
CHECKOUT_REF=""
while (($#)); do
    case $1 in
        --extra) EXTRAS+=("$2"); shift 2 ;;
        --checkout) CHECKOUT_REF=$2; shift 2 ;;
        --checkout=*) CHECKOUT_REF=${1#*=}; shift ;;
        --host-role) ROLE_ARG=$2; INSTALL_ARGS+=("$1" "$2"); shift 2 ;;
        --host-role=*) ROLE_ARG=${1#*=}; INSTALL_ARGS+=("$1"); shift ;;
        *) INSTALL_ARGS+=("$1"); shift ;;
    esac
done

# Same precedence as `hispec install`, which never overwrites a recorded role
ROLE=""
if [[ -f "$HOST_FILE" ]]; then
    ROLE=$(tr -d '[:space:]' <"$HOST_FILE")
    if [[ -n $ROLE_ARG && $ROLE_ARG != "$ROLE" ]]; then
        echo "warning: this host is recorded as '$ROLE' in $HOST_FILE, so --host-role $ROLE_ARG is ignored; edit that file to change it." >&2
    fi
fi
ROLE=${ROLE:-$ROLE_ARG}
if [[ -z $ROLE ]]; then
    mapfile -t KNOWN_ROLES < <(sed -n 's/^HISPEC_HOST=//p' "$REPO_DIR"/systemd/instances/*.env | sort -u)
    if [[ ! -t 0 || ${#KNOWN_ROLES[@]} -eq 0 ]]; then
        echo "error: no host role yet; pass --host-role <role>, one of: ${KNOWN_ROLES[*]}" >&2
        exit 1
    fi
    echo "Which role does this host play? It is recorded in $HOST_FILE."
    PS3="role: "
    select ROLE in "${KNOWN_ROLES[@]}"; do
        [[ -n $ROLE ]] && break
    done
    if [[ -z $ROLE ]]; then
        echo "error: no role chosen." >&2
        exit 1
    fi
fi
if [[ -z $ROLE_ARG ]]; then
    INSTALL_ARGS+=(--host-role "$ROLE")
fi

if [[ $ROLE == "$CAMERA_ROLE" ]]; then
    EXTRAS+=("$CAMERA_EXTRA" "${CAMERA_ROLE_EXTRAS[@]}")
elif printf '%s\n' "${EXTRAS[@]}" | grep -qx "$CAMERA_EXTRA"; then
    echo "error: the $CAMERA_EXTRA extra is for $CAMERA_ROLE only; this host is '$ROLE'." >&2
    echo "Drop --extra $CAMERA_EXTRA, or remove it from $EXTRAS_FILE." >&2
    exit 1
fi
if printf '%s\n' "${VIEWER_ROLES[@]}" | grep -qx "$ROLE"; then
    EXTRAS+=("$VIEWER_EXTRA")
fi

has_extra() {
    printf '%s\n' "${EXTRAS[@]}" | grep -qx "$1"
}

# A clone only replaces an extra this host installs; checked before syncing
for source in "$INSTRUMENT_SRC:$CAMERA_EXTRA" "$CORE_SRC:$CAMERA_EXTRA" "$VIEWER_SRC:$VIEWER_EXTRA"; do
    if [[ -d ${source%:*} ]] && ! has_extra "${source#*:}"; then
        echo "error: ${source%:*} is for the ${source#*:} extra, which this host ('$ROLE') does not install." >&2
        exit 1
    fi
done
if [[ -d $CORE_SRC && ! -d $INSTRUMENT_SRC ]]; then
    echo "error: $CORE_SRC is only built through $INSTRUMENT_SRC, which is missing." >&2
    exit 1
fi

if ((${#EXTRAS[@]})); then
    mapfile -t EXTRAS < <(printf '%s\n' "${EXTRAS[@]}" | sort -u)
fi
EXTRA_FLAGS=()
for extra in "${EXTRAS[@]}"; do
    EXTRA_FLAGS+=(--extra "$extra")
done

# Fetching with --checkout and syncing the lock reach the private camera repo, and on
# feiserver the private coreward repo
SSH_OPTIONS="-o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
if [[ -f "$COREWARD_KEY" ]]; then
    trap 'rm -f "$SSH_CONFIG"' EXIT
    cat >"$SSH_CONFIG" <<EOF
Host $COREWARD_HOST
    HostName github.com
    HostKeyAlias github.com
    IdentityFile $COREWARD_KEY
Host github.com
    IdentityFile $DEPLOY_KEY
EOF
    export GIT_SSH_COMMAND="ssh -F $SSH_CONFIG $SSH_OPTIONS"
    # In the environment rather than a config file, so every git this script runs gets it,
    # the submodule clone and uv's fetches included
    export GIT_CONFIG_COUNT=1
    export GIT_CONFIG_KEY_0="url.git@$COREWARD_HOST:${COREWARD_URL#git@github.com:}.insteadOf"
    export GIT_CONFIG_VALUE_0=$COREWARD_URL
elif [[ -f "$DEPLOY_KEY" ]]; then
    export GIT_SSH_COMMAND="ssh -i $DEPLOY_KEY $SSH_OPTIONS"
fi

if [[ -n $CHECKOUT_REF && -z ${HISPEC_INSTALL_CHECKED_OUT:-} ]]; then
    # Checking out over edits would carry them along or stop halfway
    if [[ -n $(git -C "$REPO_DIR" status --porcelain --untracked-files=no) ]]; then
        echo "error: $REPO_DIR has uncommitted edits, so --checkout will not move it:" >&2
        git -C "$REPO_DIR" status --short --untracked-files=no >&2
        echo 'Save them with: hispec hotfix "what you fixed"   (or discard: hispec hotfix --undo)' >&2
        exit 1
    fi
    git -C "$REPO_DIR" fetch --quiet --tags --force origin
    if git -C "$REPO_DIR" show-ref --verify --quiet "refs/remotes/origin/$CHECKOUT_REF"; then
        # A branch: follow its tip on origin, refusing rather than dropping local commits
        git -C "$REPO_DIR" checkout --quiet "$CHECKOUT_REF"
        git -C "$REPO_DIR" merge --quiet --ff-only "origin/$CHECKOUT_REF"
    else
        git -C "$REPO_DIR" checkout --quiet --detach "$CHECKOUT_REF"
    fi
    git -C "$REPO_DIR" submodule update --quiet --init --recursive
    # The checkout may have replaced this very script; carry on in its copy,
    # with the role so it is not asked twice
    HISPEC_INSTALL_CHECKED_OUT=1 exec "$REPO_DIR/systemd/install.sh" "${ORIGINAL_ARGS[@]}" \
        --host-role "$ROLE"
fi

CHECKOUT_DESC=$(git -C "$REPO_DIR" symbolic-ref --short -q HEAD ||
    git -C "$REPO_DIR" rev-parse --short HEAD)
if [[ -n $(git -C "$REPO_DIR" status --porcelain --untracked-files=no) ]]; then
    CHECKOUT_DESC+=", modified"
fi
echo "installing $REPO_DIR ($CHECKOUT_DESC)"

# Both come from vendor downloads that only a browser can fetch, so they are
# installed by hand and checked here
if [[ $ROLE == "$CAMERA_ROLE" ]]; then
    for library in "${FSM_LIBRARIES[@]}"; do
        if ! ldconfig -p | grep -q "^[[:space:]]*$library\.so "; then
            echo "error: $library is not installed; see $DRIVERS_DOC" >&2
            exit 1
        fi
    done
fi

# On the camera host, edits to the camera module and atlas are the norm
if [[ $ROLE == "$CAMERA_ROLE" ]]; then
    mkdir -p "$EXTRA_DIR"
    for clone in "$INSTRUMENT_SRC=$INSTRUMENT_URL" "$VIEWER_SRC=$VIEWER_URL"; do
        if [[ ! -d ${clone%%=*} ]]; then
            git clone --quiet "${clone#*=}" "${clone%%=*}"
            echo "cloned ${clone#*=} into ${clone%%=*}"
        fi
    done
fi

# The camera module builds against ImageStreamIO, which no distro packages
if has_extra "$CAMERA_EXTRA" && [[ ! -f $IMAGESTREAMIO_CONFIG ]]; then
    for tool in git cmake cc; do
        if ! command -v "$tool" >/dev/null; then
            echo "error: building ImageStreamIO needs $tool: apt install build-essential cmake git" >&2
            exit 1
        fi
    done
    IMAGESTREAMIO_BUILD=$(mktemp -d)
    git clone --quiet "$IMAGESTREAMIO_URL" "$IMAGESTREAMIO_BUILD/src"
    git -C "$IMAGESTREAMIO_BUILD/src" checkout --quiet "$IMAGESTREAMIO_REF"
    cmake -S "$IMAGESTREAMIO_BUILD/src" -B "$IMAGESTREAMIO_BUILD/build" \
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local >/dev/null
    cmake --build "$IMAGESTREAMIO_BUILD/build" -j"$(nproc)" >/dev/null
    cmake --install "$IMAGESTREAMIO_BUILD/build" >/dev/null
    ldconfig
    rm -rf "$IMAGESTREAMIO_BUILD"
    echo "installed ImageStreamIO ${IMAGESTREAMIO_REF:0:7} in /usr/local"
fi

# The FT4222 is opened through usbfs. The default group, hispec-ops, covers the
# daemons' account and the operators; on a new host it is created by
# `hispec install` below, so a board plugged in before then needs a replug
if [[ $ROLE == "$CAMERA_ROLE" ]]; then
    if [[ "$(cat "$FT4222_UDEV_RULE" 2>/dev/null)" != "$FT4222_UDEV_RULE_TEXT" ]]; then
        printf '%s\n' "$FT4222_UDEV_RULE_TEXT" >"$FT4222_UDEV_RULE"
        udevadm control --reload-rules
        udevadm trigger --subsystem-match=usb --attr-match=idVendor=0403 --attr-match=idProduct=601c
        echo "installed $FT4222_UDEV_RULE"
    fi
fi

# Built every run to keep /usr/local in step with the pi submodule; the build
# directory makes an unchanged run a no-op
if [[ $ROLE == "$CAMERA_ROLE" ]]; then
    for tool in cmake c++ ctest; do
        if ! command -v "$tool" >/dev/null; then
            echo "error: building the E-727 C++ interface needs $tool: apt install build-essential cmake" >&2
            exit 1
        fi
    done
    cmake -S "$PI_CPP_SRC" -B "$PI_CPP_BUILD" -DCMAKE_INSTALL_PREFIX=/usr/local >/dev/null
    cmake --build "$PI_CPP_BUILD" -j"$(nproc)" >/dev/null
    if ! PI_CPP_TESTS=$(ctest --test-dir "$PI_CPP_BUILD" --output-on-failure); then
        echo "$PI_CPP_TESTS" >&2
        exit 1
    fi
    cmake --install "$PI_CPP_BUILD" | sed -n 's/^-- Installing: /installed /p'
fi

# Thread, interrupt and cache placement (coreward). The host config starts in released,
# which changes nothing, until the tracking mode is validated on this host
if [[ $ROLE == "$CAMERA_ROLE" ]]; then
    COREWARD_CONFIG="$REPO_DIR/config/coreward/$ROLE.toml"
    # `hispec install` below creates the group too, but coreward's unit needs it first
    getent group "$COREWARD_GROUP" >/dev/null || groupadd --system "$COREWARD_GROUP"
    # --checkout overrides update = none. Like the rest of the checkout, an existing
    # clone is installed as it is unless --checkout moves it
    COREWARD_KEPT=""
    if [[ -n $CHECKOUT_REF || ! -f $COREWARD_SRC/install.sh ]] &&
        ! git -C "$REPO_DIR" submodule update --quiet --init --checkout "$COREWARD_PATH"; then
        # Until root can read the private repo (see $COREWARD_KEY), the host keeps the
        # coreward it has rather than the whole setup stopping here
        if [[ -f $COREWARD_SRC/install.sh ]]; then
            echo "warning: cannot fetch coreward; installing the clone already in $COREWARD_SRC" >&2
        elif command -v coreward >/dev/null; then
            COREWARD_KEPT=$(coreward --version)
            echo "warning: cannot fetch coreward; keeping the installed $COREWARD_KEPT" >&2
        else
            echo "error: cannot fetch coreward, and none is installed; see docs/operations/coreward.md" >&2
            exit 1
        fi
    fi
    if [[ -z $COREWARD_KEPT ]]; then
        COREWARD_COMMIT=$(git -C "$COREWARD_SRC" rev-parse --short HEAD)
        if [[ -n $(git -C "$COREWARD_SRC" status --porcelain --untracked-files=no) ]]; then
            COREWARD_COMMIT+=", modified"
        fi
        "$COREWARD_SRC/install.sh" "$COREWARD_GROUP" >/dev/null
    fi
    coreward check --config "$COREWARD_CONFIG" >/dev/null
    install -m 0644 "$COREWARD_CONFIG" /etc/coreward/coreward.toml
    systemctl enable --quiet coreward
    # A restart picks up a new coreward or config and resumes the active mode
    systemctl restart coreward
    if [[ -n $COREWARD_KEPT ]]; then
        echo "kept $COREWARD_KEPT, installed $COREWARD_CONFIG"
    else
        echo "installed coreward $COREWARD_COMMIT with $COREWARD_CONFIG"
    fi
fi

# Pinned, so re-running the installer cannot resolve with a different uv
if [[ "$("$UV_BIN" --version 2>/dev/null)" != "uv $UV_VERSION"* ]]; then
    curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" |
        env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
    echo "installed uv $UV_VERSION at $UV_BIN"
fi

# The virtualenv has to exist before the rest, since `hispec install` lives in
# it. --locked installs exactly the committed lock, and fails rather than
# re-resolving if the lock no longer matches pyproject.toml.
(
    cd "$REPO_DIR"
    # --all-packages installs the vendored drivers too; plain sync covers only
    # the root project and leaves their dependencies out
    "$UV_BIN" sync --locked --all-packages "${EXTRA_FLAGS[@]}"
)

# Local clones go in after the sync, which installs every extra from GitHub
LOCAL_FLAGS=(--python "$VENV_DIR/bin/python" --no-deps --reinstall --no-cache)
if [[ -d $INSTRUMENT_SRC ]]; then
    CORE_FLAGS=()
    if [[ -d $CORE_SRC ]]; then
        CORE_FLAGS=(-C "cmake.define.FETCHCONTENT_SOURCE_DIR_CAMERA_INTERFACE=$CORE_SRC")
    fi
    "$UV_BIN" pip install "${LOCAL_FLAGS[@]}" "${CORE_FLAGS[@]}" "$INSTRUMENT_SRC"
    echo "local source: $INSTRUMENT_SRC${CORE_FLAGS:+, against $CORE_SRC}"
fi
if [[ -d $VIEWER_SRC ]]; then
    # Editable, so a Python edit takes effect the next time atlas starts
    "$UV_BIN" pip install "${LOCAL_FLAGS[@]}" --editable "$VIEWER_SRC"
    echo "local source: $VIEWER_SRC"
fi

# Only once the sync accepted them, so a mistyped extra is not kept
if ((${#EXTRAS[@]})); then
    mkdir -p "$(dirname "$EXTRAS_FILE")"
    printf '%s\n' "${EXTRAS[@]}" >"$EXTRAS_FILE"
fi
exec "$VENV_DIR/bin/hispec" install "${INSTALL_ARGS[@]}"
