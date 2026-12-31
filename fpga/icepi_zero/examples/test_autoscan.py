#!/usr/bin/env python3
"""Run every test of the `autoscan` package; its files use relative imports, so they cannot run by path."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    suite = unittest.defaultTestLoader.discover(str(HERE / "autoscan"), pattern="test_*.py", top_level_dir=str(HERE))
    result = unittest.TextTestRunner().run(suite)
    files = len(list((HERE / "autoscan").glob("test_*.py")))
    if result.testsRun < files:
        sys.exit(f"only {result.testsRun} tests ran from {files} files")
    sys.exit(not result.wasSuccessful())
