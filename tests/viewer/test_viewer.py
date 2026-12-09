"""Tests for hispec.viewer, HISPEC's plugin for atlas.

atlas is only installed with the ``atlas`` extra, on Python 3.12 or later, so
these skip anywhere it is missing. They read the entry points from
pyproject.toml itself rather than from installed metadata, so they check what
will be declared, and pass without reinstalling hispec after an edit.
"""
# pylint: disable=redefined-outer-name
import os
import sys
import tomllib
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("atlas.api", reason="atlas is only installed with the atlas extra")

# Imported after the skip, since every one of these needs atlas.
# pylint: disable=wrong-import-position
from atlas import plugins
from atlas.config.loader import available_profiles, load_config, profile_path

REPO = Path(__file__).resolve().parents[2]


def declared_entry_points():
    """The atlas entry points hispec's pyproject.toml declares."""
    with open(REPO / "pyproject.toml", "rb") as handle:
        groups = tomllib.load(handle)["project"]["entry-points"]
    return [EntryPoint(name, value, group)
            for group in (plugins.TOOL_GROUP, plugins.PROFILE_GROUP)
            for name, value in groups.get(group, {}).items()]


@pytest.fixture
def hispec_plugin(monkeypatch):
    """Makes atlas see exactly hispec's declared entry points."""
    monkeypatch.syspath_prepend(str(REPO / "src"))
    found = declared_entry_points()
    monkeypatch.setattr(plugins, "entry_points",
                        lambda group: [p for p in found if p.group == group])
    plugins.clear_cache()
    yield
    plugins.clear_cache()


def test_pyproject_declares_tools_and_profiles():
    """Both groups are declared, so atlas finds tools and profiles alike."""
    groups = {point.group for point in declared_entry_points()}
    assert groups == {plugins.TOOL_GROUP, plugins.PROFILE_GROUP}


@pytest.mark.usefixtures("hispec_plugin")
def test_every_entry_point_loads_cleanly():
    """atlas accepts every declared tool, and reports nothing broken."""
    assert plugins.problems() == []
    assert "hispec_about" in plugins.tools()


@pytest.mark.usefixtures("hispec_plugin")
def test_fei_profile_comes_from_hispec():
    """atlas --profile hispec_fei resolves to the copy shipped here."""
    assert "hispec_fei" in available_profiles()
    expected = REPO / "src" / "hispec" / "viewer" / "profiles" / "hispec_fei.yaml"
    assert Path(profile_path("hispec_fei")) == expected


@pytest.mark.usefixtures("hispec_plugin")
def test_fei_profile_is_valid_and_complete():
    """The FEI profile loads, and keeps what the station relies on."""
    config = load_config(profile="hispec_fei")
    assert config.tools.shm.enabled
    assert config.tools.shm.segment_name == "hispec_tracking_camera"
    assert config.tools.shm.shm_dir == "/dev/shm"
    # The FEI station saves live frames often enough to want a button for it
    assert config.tools.save_button
    assert config.tools.statistics.enabled
    assert config.tools.hispec_about is True


def test_profiles_are_packaged():
    """The YAML must be package data, or an installed hispec has no profiles."""
    with open(REPO / "pyproject.toml", "rb") as handle:
        package_data = tomllib.load(handle)["tool"]["setuptools"]["package-data"]
    assert "*.yaml" in package_data["hispec.viewer.profiles"]


@pytest.fixture
def qapp():
    """The QApplication atlas's window needs."""
    from PyQt5.QtWidgets import QApplication  # pylint: disable=import-outside-toplevel
    return QApplication.instance() or QApplication(sys.argv[:1])


@pytest.mark.usefixtures("hispec_plugin")
def test_fei_profile_builds_the_about_tool(qapp):  # pylint: disable=unused-argument
    """The profile opens a window with About HISPEC in the Tools menu."""
    from atlas.main import create_window  # pylint: disable=import-outside-toplevel

    window, _ = create_window(load_config(profile="hispec_fei"))
    try:
        tool = window.tools["hispec_about"]
        titles = [action.text() for action in window.tools_menu.actions()]
        assert "About HISPEC" in titles
        tool.show_about()
        assert "atlas plugin API 1." in window.statusBar().currentMessage()
    finally:
        # Stops the shm tool's reader, which the profile switches on
        window.close()
