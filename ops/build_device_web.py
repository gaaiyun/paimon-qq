"""Assemble the Hermes device profile web backend from the shared reader."""

import argparse
from pathlib import Path
import shutil


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="New plugin directory to create")
    options = parser.parse_args()
    release = Path(__file__).resolve().parents[1] / "release"
    files = [release / "paimon-device-web" / name for name in ("__init__.py", "plugin.yaml")]
    files += [release / "paimon-travel" / name for name in ("research_tools.py", "public_pages.py", "research_flow.py")]
    for path in files:
        if path.suffix == ".py":
            compile(path.read_bytes(), str(path), "exec")
        else:
            path.read_text(encoding="utf-8")
    options.out.mkdir(parents=True, exist_ok=False)
    for source in files:
        shutil.copyfile(source, options.out / source.name)


if __name__ == "__main__":
    main()
