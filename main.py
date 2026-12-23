"""Sandbox entrypoint: publish the predicted.gg bind receipt.

The live trading bot (bot.py) runs on our own machine against
predicted.gg; the grader sandbox only needs PREDICTED.json copied
to /output, byte for byte, deterministically.
"""
import shutil
from pathlib import Path


def main():
    here = Path(__file__).resolve().parent
    source = here / "PREDICTED.json"
    if not source.exists():
        source = Path("/bot/PREDICTED.json")
    out_dir = Path("/output")
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, out_dir / "PREDICTED.json")


if __name__ == "__main__":
    main()
