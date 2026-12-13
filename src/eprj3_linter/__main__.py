"""支持 `python -m eprj3_linter` 直接调用。"""

from eprj3_linter.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
