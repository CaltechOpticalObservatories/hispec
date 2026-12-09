"""Tools → About HISPEC: which hispec and atlas plugin API a session is running.

The smallest useful tool, and the one that shows the plugin is wired up: if
the entry is in the Tools menu, atlas found hispec's entry points, accepted
its configuration and built its tools. HISPEC tools that do real work go
beside it in this package.
"""
from importlib.metadata import PackageNotFoundError, version

from atlas.api import API_VERSION, Tool


def hispec_version():
    """The installed hispec's version, or "unknown" outside an install."""
    try:
        return version("hispec")
    except PackageNotFoundError:
        return "unknown"


class AboutTool(Tool):
    """Adds Tools → About HISPEC, which reports versions in the status bar."""

    requires_api = (1, 0)

    def build(self):
        """Adds the menu entry; atlas calls this once, at start up."""
        self.add_action("About HISPEC", self.show_about)

    def show_about(self):
        """Says which hispec and atlas plugin API this session is running."""
        major, minor = API_VERSION
        self.show_message(f"HISPEC {hispec_version()}, atlas plugin API {major}.{minor}")
