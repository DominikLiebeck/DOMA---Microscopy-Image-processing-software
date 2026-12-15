#!/usr/bin/env python3
"""DOMA - Dominik's Microscopy Image Analyzer - start script.

Run from source:   python doma.py [files or folders]
Install on Windows: double-click install_windows.bat (see README.md)
"""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from nd2fb.main import main
    sys.exit(main())
