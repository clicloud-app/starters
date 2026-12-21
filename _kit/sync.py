"""Copies the shared kit (kit_*.py) into every Base agent starter. Run after editing the kit:
    python _kit/sync.py
Each starter folder is built on its own by CLI, so it carries its own copy. test_kit.py checks they match."""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent.parent
STARTERS = ["api-storefront", "lending-sentinel", "guarded-trader", "base-keeper", "treasury-watch", "farcaster-publisher"]
KIT = sorted(Path(__file__).parent.glob("kit_*.py"))

if __name__ == "__main__":
    for s in STARTERS:
        d = ROOT / s
        d.mkdir(exist_ok=True)
        for f in KIT:
            shutil.copyfile(f, d / f.name)
    print(f"Copied {len(KIT)} kit files into {len(STARTERS)} starters.")
