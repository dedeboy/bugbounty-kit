#!/usr/bin/env python3
"""Entry point for standalone builds (PyInstaller / frozen apps).

- with arguments: behaves exactly like the `bb` CLI
- without arguments: starts the local web console and opens the browser
"""
import sys


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args:
        from bbkit.cli import main as cli_main

        return cli_main(args)
    from bbkit import webui

    return webui.launch(open_browser=True)


if __name__ == "__main__":
    raise SystemExit(main())
