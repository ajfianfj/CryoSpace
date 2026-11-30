"""PyInstaller entry point for the windowed CryoSpace.exe.

Hidden commands from the scheduled task and the elevated copy (``_guard``,
``_execute-plan``, ``_run-undo``) run without any window; everything else opens the GUI.
"""

import sys

from cryospace.gui.app import run

sys.exit(run(sys.argv[1:]))
