"""The version the API reports is the one that is packaged."""

import re
from pathlib import Path

from voxora import __version__


def test_reported_version_matches_the_package() -> None:
    text = (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    packaged = re.search(r'^version = "([^"]+)"', text, re.MULTILINE)
    assert packaged and packaged.group(1) == __version__
