import logging
import logging.handlers
import os

from rich.logging import RichHandler

LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


def setup_logging(console, log_file, level, verbose):
    # returns a problem text if the log file could not be opened, otherwise ""
    logger = logging.getLogger("dejavu")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    problem = ""

    # the log file: plain lines, rotated at 1 MB, 5 old files kept
    if log_file != "":
        if os.path.islink(log_file):
            problem = "refusing to write log file " + log_file + ": symbolic link is unsafe"
        else:
            try:
                folder = os.path.dirname(log_file)
                if folder != "":
                    os.makedirs(folder, mode=0o750, exist_ok=True)
                file_handler = logging.handlers.RotatingFileHandler(
                    log_file, maxBytes=1000000, backupCount=5
                )
                file_handler.setLevel(LEVELS[level])
                file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
                logger.addHandler(file_handler)
            except OSError as error:
                problem = "cannot write the log file " + log_file + ": " + str(error)

    # pretty lines on the screen, only with --verbose
    if verbose:
        screen = RichHandler(
            console=console,
            show_path=False,
            markup=False,
            rich_tracebacks=True,
            log_time_format="%H:%M:%S",
        )
        if level == "debug":
            screen.setLevel(logging.DEBUG)
        else:
            screen.setLevel(logging.INFO)
        logger.addHandler(screen)

    return problem
