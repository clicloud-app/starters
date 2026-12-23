"""Copies the shared kit (kit_*.py, and chain.js for the Node ones) into every Base starter. Run after editing the kit:
    python _kit/sync.py
Each starter folder is built on its own by CLI, so it carries its own copy. test_kit.py checks they match."""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent.parent
STARTERS = ["api-storefront", "lending-sentinel", "guarded-trader", "base-keeper", "treasury-watch", "farcaster-publisher"]
KIT = sorted(Path(__file__).parent.glob("kit_*.py"))
NODE_STARTERS = ["x402-api", "token-gate", "base-indexer", "mint-page", "usdc-checkout"]
NODE_KIT = Path(__file__).parent / "chain.js"
GECKO_STARTERS = ["gecko-agent", "gecko-portfolio", "gecko-pool-radar", "gecko-token-score", "gecko-token-hub", "gecko-market-brief"]
GECKO_KIT = [Path(__file__).parent / "gecko.js", Path(__file__).parent / "gecko-ui.js"]

if __name__ == "__main__":
    for s in STARTERS:
        d = ROOT / s
        d.mkdir(exist_ok=True)
        for f in KIT:
            shutil.copyfile(f, d / f.name)
    for s in NODE_STARTERS:
        shutil.copyfile(NODE_KIT, ROOT / s / NODE_KIT.name)
    for s in GECKO_STARTERS:
        for f in GECKO_KIT:
            shutil.copyfile(f, ROOT / s / f.name)
    for s in ["gecko-portfolio"]:
        shutil.copyfile(NODE_KIT, ROOT / s / NODE_KIT.name)
    print(f"Copied {len(KIT)} kit files into {len(STARTERS)} starters, and chain.js into {len(NODE_STARTERS)}.")
