"""HISPEC's additions to atlas, the FITS and shared-memory viewer.

atlas stays generic; what only HISPEC needs lives here and reaches atlas as a
plugin. atlas finds it through the entry points in pyproject.toml once both
are installed, which the ``atlas`` extra does on feiserver and hispecserver:

* ``atlas.tools``: the tools below, switched on under ``tools:`` by name;
* ``atlas.profiles``: :mod:`hispec.viewer.profiles`, so
  ``atlas --profile hispec_fei`` works like a bundled profile.

Everything here imports atlas, which needs Python 3.12 and is only present
with the ``atlas`` extra. Nothing else in hispec may import this package, so
the daemons and the CLI keep running without it. Tools use only
``atlas.api``; the rest of atlas is internal to it and changes without notice.
"""
