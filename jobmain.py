"""A video-studio job's worker: `python jobmain.py <job-id>`, in
its own process.

Analysis and rendering take minutes and hold the card; a job runs
here, detached from the controller, so a restart never kills work
in flight. It writes its stage and outcome into the job index it
shares with the page. This file is run as a plain script, so it
loads the app package from its own folder first, under the
package's own name, and offers the house's services in this
process the way core's route worker does - without that, the
card service here would be the standalone one and the job would
load beside the house's card queue instead of waiting its turn.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _same_folder(entry: str, here: Path) -> bool:
    try:
        return Path(entry or ".").resolve() == here
    except OSError:
        return False


def _clean_path(folder: Path) -> None:
    """Take the worker's own folder off the import path: it holds
    a code.py, whose name is also a standard library module's,
    and the model stack reaching `import code` must get the
    library's, not the app's."""
    here = folder.resolve()
    sys.path[:] = [entry for entry in sys.path
                   if not _same_folder(entry, here)]


def _load_studio():
    folder = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location(
        "video_studio", folder / "__init__.py",
        submodule_search_locations=[str(folder)])
    package = importlib.util.module_from_spec(spec)
    sys.modules["video_studio"] = package
    spec.loader.exec_module(package)
    from video_studio import studio

    return studio


def _offer_house_services() -> bool:
    try:
        core_services = importlib.import_module("yui.services")
    except ImportError:
        return False
    try:
        core_services.provide()
    except Exception as exc:  # noqa: BLE001 - the job still runs
        print(f"the house's services could not be offered: {exc}",
              file=sys.stderr)
        return False
    return True


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: jobmain.py <job-id>", file=sys.stderr)
        return 2
    _clean_path(Path(__file__).resolve().parent)
    _offer_house_services()
    _load_studio().execute_job(argv[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
