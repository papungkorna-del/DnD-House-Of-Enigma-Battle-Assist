import os
import sys
import time
import builtins
import importlib
import traceback

# Always run from this file's folder so "data/" and imports work no matter where you start it from
HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import dnd_gui_wrapper as gui

# 1) everything the game prints (print AND sys.stdout.write typewriter) -> GUI log
sys.stdout = gui.StdoutCapture(sys.__stdout__)
# 2) every input() -> GUI buttons / text box   (must be set BEFORE importing the game)
builtins.input = gui.ask
# 3) typewriter delays would freeze the window -> replace with an event pump
time.sleep = gui.sleep

GAME_MODULE = "HoEBA_v9"


def run_game():
    """Play ONE full game. The game code runs while its module is imported, so importing it again
    (after removing it from sys.modules) is what starts a brand-new game.
    Returns (note, is_error)."""
    sys.modules.pop(GAME_MODULE, None)
    try:
        importlib.import_module(GAME_MODULE)
        return "", False
    except SystemExit:                       # the game called exit() (Escape / Quit)
        return "", False
    except Exception:
        err = traceback.format_exc()
        sys.__stderr__.write(err)
        for line in err.strip().splitlines()[-6:]:
            gui.add_log(line)
        return "ERROR: " + err.strip().splitlines()[-1], True


def main():
    while True:
        gui.reset_session()
        note, is_error = run_game()
        if gui.show_end_screen(note, is_error) != "new":      # COMBAT REPORT screen: NEW GAME / QUIT
            break
    sys.modules.pop(GAME_MODULE, None)
    import pygame
    pygame.quit()
    sys.exit()


if __name__ == "__main__":
    main()
