"""Local machine paths, resolved from the environment instead of hardcoded.

Public copies of this repository must never contain a contributor's user
profile, replay directory or game install path.  Research scripts import these
values; users override them with:

    LOL_REPLAY_DIR   directory holding this machine's *.rofl replays
    LOL_GAME_DIR     League of Legends "Game" directory (client logs/assets)

Defaults follow the standard Windows layout so an unconfigured machine still
fails with a clear "file not found" instead of a leaked personal path.
"""
import os
from pathlib import Path

_DEFAULT_REPLAY_DIR = Path.home() / "Documents" / "League of Legends" / "Replays"
# Windows is the supported client; elsewhere fall back to an absolute home path so a missing
# setting still fails as "file not found" instead of resolving against the working directory.
_DEFAULT_GAME_DIR = (Path("C:/Riot Games/League of Legends/Game") if os.name == "nt"
                     else Path.home() / "Riot Games" / "League of Legends" / "Game")

REPLAY_DIR = Path(os.environ.get("LOL_REPLAY_DIR", _DEFAULT_REPLAY_DIR))
GAME_DIR = Path(os.environ.get("LOL_GAME_DIR", _DEFAULT_GAME_DIR))
