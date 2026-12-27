"""Refresh tracked projections only after the calculation has succeeded."""
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from model import ROOT


def main():
    with TemporaryDirectory() as work:
        subprocess.run([sys.executable, str(ROOT / "model.py"), "--out", work], check=True)
        for name in ("forecast.md", "investor-growth-monthly.csv", "investor-growth-annual.csv"):
            shutil.copyfile(f"{work}/{name}", ROOT / name)


if __name__ == "__main__":
    main()
