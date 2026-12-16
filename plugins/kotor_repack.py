"""MO2 entry point for the KOTOR archive repacker."""
import sys
from pathlib import Path

_shared = Path(__file__).resolve().parent / "basic_games" / "games" / "kotor"
if str(_shared) not in sys.path:
    sys.path.insert(0, str(_shared))

from vogga_packer.installer import KotorRepackInstaller


def createPlugin():
    return KotorRepackInstaller()
