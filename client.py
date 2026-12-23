#!/usr/bin/env python3
"""Shortcut to balatro-player/scripts/client.py, so there is only one copy to maintain."""
import os
import runpy

HERE = os.path.dirname(os.path.abspath(__file__))
runpy.run_path(os.path.join(HERE, "balatro-player", "scripts", "client.py"), run_name="__main__")
