=======================================================
Software Build: Packages, Python, Drivers and Utilities
=======================================================

:Prerequisite: :doc:`rt_build` complete and verified
:Next: run :ref:`section-sw-verify`, then the instrument is ready

.. contents::
   :depth: 1
   :local:

Install only what the instrument needs. GUIs are not run locally; they are
exported over SSH or VNC and plots are written to disk.

----

.. _section-packages:

1. System Packages
==================

Core Build and Runtime
----------------------

.. code-block:: bash

   sudo apt update
   sudo apt install -y \
       build-essential \
       cmake \
       git \
       pkg-config \
       software-properties-common \
       wget curl \
       net-tools iproute2 \
       htop \
       tmux \
       rsync \
       libffi-dev libssl-dev zlib1g-dev libbz2-dev liblzma-dev \
       libreadline-dev libsqlite3-dev libncurses-dev \
       libxml2-dev libxmlsec1-dev xz-utils llvm \
       python3-pip python3-dev python3-venv \
       libboost-all-dev \
       libcfitsio-dev libccfits-dev \
       libopencv-dev \
       libzmq3-dev \
       nlohmann-json3-dev

``libzmqpp-dev`` is not packaged for 26.04, and camera-interface looks for
``libzmqpp`` in ``/usr/local/lib``. On hispecfei it was built from source
(`zeromq/zmqpp <https://github.com/zeromq/zmqpp>`_) and installed into
``/usr/local``.

Headless GUI Export
-------------------

Minimal X client libraries and a lightweight window manager. **No display
manager, no desktop environment.**

.. code-block:: bash

   sudo apt install -y \
       xauth x11-apps x11-utils \
       tigervnc-standalone-server tigervnc-common \
       openbox \
       xterm \
       fonts-dejavu-core

.. note::
   Without ``xauth``, ``ssh -X`` silently fails to set ``$DISPLAY`` and every
   remote GUI dies with ``cannot open display``.

Qt Runtime (only if Qt GUIs run here)
-------------------------------------

Prefer running Qt GUIs on an operator workstation.

.. code-block:: bash

   sudo apt install -y \
       python3-pyqt5 \
       qtbase5-dev qtbase5-dev-tools \
       libxcb-xinerama0 libxkbcommon-x11-0

.. warning::
   ``qt5-default`` does not exist on Ubuntu 26.04. Use ``qtbase5-dev`` and set
   ``QT_SELECT=5`` if a legacy build script demands it.

----

.. _section-drivers:

2. Vendor Drivers
=================

Install these before the HISPEC software: on ``feiserver``, ``install.sh``
refuses to run until both the PI library and LibFT4222 are installed. Both
come from vendor downloads that only a browser can fetch.

Physik Instrumente (PI) Driver
------------------------------

#. Download the Linux driver package from the `PI Software Suite
   <https://www.physikinstrumente.com/en/products/software-suite>`_ on a
   workstation and ``scp`` it over.
#. Extract and run the installer:

   .. code-block:: bash

      cd <path_to_unpacked_PI_driver>
      sudo ./INSTALL

#. Installer prompts:

   .. list-table::
      :header-rows: 1
      :widths: 65 15

      * - Prompt
        - Answer
      * - Do you agree to the General Software License Agreement? [yn]
        - ``y``
      * - *(license text shown in pager)*
        - ``q``
      * - Install the PI ``${PI_PRODUCT_NAME}`` high level GCS library? [ynq]
        - ``y``
      * - To enable the access rights to a user group now press 'y'
        - ``y``
      * - Enable the access rights to a user group now? [ynq]
        - ``y``
      * - *(license text shown again)*
        - ``n``
      * - Install ``${PIPython}`` now? [ynq]
        - ``y``
      * - Install ``${PI Terminal}`` now? [ynq]
        - ``y``
      * - Please enter the name of the user group ...
        - ``dialout``

SPI Driver (libft4222)
----------------------

The FT4222 is an external USB-to-SPI board (USB ``0403:601c``) that links the
server to instrument hardware.

#. Connect the board over USB. In SPI master mode, its Slave Select (SS) pin
   **must be tied high**.
#. Extract and install:

   .. code-block:: bash

      tar xfvz libft4222-1.4.4.232.tgz
      sudo ./install4222.sh
      sudo ldconfig
      ldconfig -p | grep ft4222

   This installs ``libft4222.so`` to ``/usr/local/lib`` and headers to
   ``/usr/local/include``.

#. Build and run the test binary (no ``sudo`` needed):

   .. code-block:: bash

      cd examples
      cc get-version.c -lft4222 -Wl,-rpath,/usr/local/lib -o ft4222-version
      ./ft4222-version

   Expected: ``Chip version: 42220400, LibFT4222 version: 010404E8``

.. note::
   Link dynamically. If a static build is needed:
   ``cc -static get-version.c -lft4222 -ldl -lpthread -lrt -lstdc++ -o ft4222-version-static``.
   Ignore old advice to install ``binutils-2.26``; it does not exist on 26.04.

----

.. _section-python:

3. Python Environment
=====================

HISPEC Software
---------------

Install the HISPEC software as described in :doc:`../../install`:

.. code-block:: bash

   sudo /opt/hispec/app/systemd/install.sh hsfei --host-role feiserver

The ``feiserver`` role brings the tracking camera module, ImageStreamIO, atlas
and the analysis script extras; :doc:`tracking_camera` covers them. It also
installs coreward, which places the camera threads on the shielded cores; check
its prerequisites (``tuned`` off, minimum versions) in "First install" in
:doc:`/operations/coreward`.

``feiserver`` also runs the fast steering mirror daemon, which uses the PI
library from :ref:`section-drivers`. Log out and back in first, so ``hsfei``'s
new ``hispec-ops`` membership applies, then:

.. code-block:: bash

   hispec deploy hsfei_fsm

.. warning::
   ``PyQt5`` comes from ``apt``, not the venv.

Headless Matplotlib
-------------------

Force the non-interactive backend so scripts never block on ``$DISPLAY``:

.. code-block:: bash

   sudo tee /etc/profile.d/mpl-headless.sh > /dev/null <<'EOF'
   export MPLBACKEND=Agg
   EOF

Override when tunnelling a GUI: ``MPLBACKEND=Qt5Agg python plot.py``.

----

.. _section-remote-gui:

4. Remote GUI and Plot Access
=============================

Preferred: write plots, FITS previews and diagnostics to disk and pull them:

.. code-block:: bash

   rsync -avz hsfei@hispecfei:/opt/hispec/data/YYYYMMDD/ ./frames/
   scp hsfei@hispecfei:/opt/hispec/data/YYYYMMDD/<frame>.fits .

Occasional GUI applications:

.. code-block:: bash

   ssh -X hsfei@hispecfei

For persistent graphical sessions, use TigerVNC over an SSH tunnel.

.. warning::
   Never expose VNC ports to the network. Use ``-localhost yes`` and SSH port
   forwarding only, and keep the VNC server off cores 0-5
   (:ref:`section-rt-placement`).

----

5. Hardware Interfaces
======================

``install.sh`` sets these up on ``feiserver`` from the vendor libraries in
:ref:`section-drivers`.

.. _section-ft4222-udev:

FT4222 udev Rules
-----------------

``install.sh`` writes ``/etc/udev/rules.d/99_HISPEC_spi_ftdi_4222.rules`` on
``feiserver``. By default it gives the board to ``hispec-ops``, so the daemons'
account and the operators can open it:

.. code-block:: text

   SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="601c", GROUP="hispec-ops", MODE="0660"

The names are settings, not requirements. To give the board to another group or
account, change ``FT4222_GROUP`` and ``FT4222_OWNER`` at the top of
``systemd/install.sh`` and re-run it. That edits a tracked file in
``/opt/hispec/app``, so keep it with ``hispec hotfix`` or the next update
refuses to run and the edit is lost. For example, ``FT4222_GROUP=dialout`` with
``FT4222_OWNER=hsfei`` writes:

.. code-block:: text

   SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="601c", OWNER="hsfei", GROUP="dialout", MODE="0660"

Whatever group you choose, the ``hispec`` account needs to be in it for a daemon
to open the board.

Verify with the board plugged in:

.. code-block:: bash

   lsusb -d 0403:601c                      # board detected: Bus BBB Device DDD
   ls -l /dev/bus/usb/BBB/DDD              # crw-rw---- root hispec-ops

E-727 C++ Interface
-------------------

``install.sh`` also builds the ``pi`` driver's C++ interface to the E-727 from
``src/hispec/driver/pi/cpp`` and installs it into ``/usr/local``: the headers in
``include/e727``, the ``e727_spi_check`` diagnostic, and the ``pi_cpp`` CMake
package. It builds against the PI and LibFT4222 libraries from
:ref:`section-drivers`. Link against it with:

.. code-block:: cmake

   find_package(pi_cpp 0.1 REQUIRED)
   target_link_libraries(my_app PRIVATE e727::spi)

Tracking Camera
---------------

The camera software comes with the ``feiserver`` role; see
:doc:`tracking_camera`. See ``archongui.rst`` for Archon-side configuration.

----

.. _section-rt-placement:

6. Real-Time Process Placement
==============================

Cores 0-5 are isolated at boot (:ref:`section-grub`). Core 0 is the kernel's
own core (timer tick, RCU), and 1-5 are for the real-time instrument threads.
coreward places them: in ``tracking`` it pins each named thread to its core at
its real-time priority every time it starts, as set in
``config/coreward/feiserver.toml``. Today that is ``camerad:acq`` on core 2 and
``camerad:proc`` on core 3, both at FIFO 70; see "Cores and modes on
feiserver" in :doc:`/operations/coreward`. RT privileges for hand-run tests are
set up in :ref:`section-rt-privileges`.

To place a program by hand for a test, switch coreward to ``released`` first,
or it puts its own placements back within seconds:

.. code-block:: bash

   coreward mode released
   taskset -c 2 chrt -f 80 ./program
   coreward mode tracking        # when done

Must never run on cores 0-5: VNC / Xvnc / Openbox, SSH sessions and shells,
``rsync`` / ``scp``, monitoring tools, and compilation. Nothing extra is needed
for login shells: ``sshd`` inherits ``CPUAffinity=6-13``
(:ref:`section-grub`), so every SSH session already starts on 6-13.

----

.. _section-sw-verify:

7. Final Reboot and Verification
================================

.. code-block:: bash

   sudo reboot

.. list-table::
   :header-rows: 1
   :widths: 25 50 25

   * - Check
     - Command
     - Expected
   * - HISPEC
     - ``hispec doctor``
     - ``No problems found.``, after a ``warn`` for each clone in
       ``/opt/hispec/extra``, which is expected
   * - Groups
     - ``id hsfei``
     - includes ``hispec-ops``
   * - coreward
     - ``coreward mode``, then ``coreward verify``
     - ``tracking``, exit 0; more in "What good looks like on feiserver" in
       :doc:`/operations/coreward`
   * - FT4222
     - ``./ft4222-version``
     - ``Chip version: 42220400``
   * - udev perms
     - ``lsusb -d 0403:601c``, then ``ls -l /dev/bus/usb/BBB/DDD``
     - ``crw-rw---- root hispec-ops``
   * - X11 forward
     - ``ssh -X hsfei@hispecfei xeyes``
     - window appears
   * - VNC pinning (once VNC is set up)
     - ``taskset -cp $(pgrep Xvnc)``
     - **not** 0-5

Do not re-run the latency baseline (:ref:`section-verify`) on 1-5 with the
camera running: in ``tracking``, ``cyclictest`` at FIFO 80 would preempt the
camera threads on cores 2 and 3. Use coreward's checks above instead, or switch
to ``released`` first as :doc:`/operations/coreward` describes.

----

8. Troubleshooting
==================

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Symptom
     - Resolution
   * - ``cannot open display`` over SSH
     - Install ``xauth``; confirm ``X11Forwarding yes`` in ``sshd_config``;
       connect with ``ssh -X``. Do not set ``$DISPLAY`` manually.
   * - ``ssh -X`` fails, ``-Y`` works
     - Untrusted-X restriction. Acceptable on a trusted LAN.
   * - VNC shows a grey screen
     - ``~/.vnc/xstartup`` not executable or ``openbox`` missing. Check
       ``~/.vnc/*.log``.
   * - VNC refuses remote connections
     - Expected with ``-localhost yes``. Use the SSH tunnel.
   * - Qt: ``could not load the Qt platform plugin "xcb"``
     - Install ``libxcb-xinerama0`` and ``libxkbcommon-x11-0``. Debug with
       ``QT_DEBUG_PLUGINS=1``.
   * - Matplotlib fails with no display
     - Check ``echo $MPLBACKEND`` is ``Agg`` (:ref:`section-python`).
   * - ``import serial`` fails
     - Install ``pyserial``, not ``serial``.
   * - FT4222 not found
     - ``lsusb`` for ``0403:601c``. Absent: cable/board problem. Present but
       inaccessible: reload udev rules and replug (:ref:`section-ft4222-udev`).
   * - FT4222 ABI mismatch on ``libft4222.so``
     - Usually a stale ``.so`` in ``/usr/local/lib``. Remove old copies and run
       ``sudo ldconfig``.
   * - SPI master mode misbehaves
     - Slave Select (SS) must be tied **high**.

----

9. Pending Tasks
================

* [ ] **VNC setup**: document the pinned TigerVNC unit and ``xstartup``.
* [ ] **Software stack**: track upstream GitHub build notes for Python
  libraries, C++ sources and hardware drivers.

----

10. References
==============

* ``archongui.rst``: Archon GUI and controller configuration
* `camera-interface <https://github.com/CaltechOpticalObservatories/camera-interface>`_
* `Physik Instrumente Software Suite <https://www.physikinstrumente.com/en/products/software-suite>`_
