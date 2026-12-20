"""Keep explicit offline replay outputs separate from the project and its inputs."""

import os
from pathlib import Path


def isolated_path(output, *protected):
    path = Path(output).resolve()
    roots = [Path(__file__).resolve().parents[1], *(Path(root).resolve() for root in protected)]
    if os.environ.get("APPDATA"):
        roots.append((Path(os.environ["APPDATA"]) / "MetaQuotes" / "Terminal").resolve())
    if any(path.is_relative_to(root) for root in roots):
        raise ValueError(
            "Choose an isolated output outside the project, publication and source data directories"
        )
    return path


def new_shadow_directory(output, *protected):
    path = isolated_path(output, *protected)
    path.mkdir(parents=True, exist_ok=False)
    return path
