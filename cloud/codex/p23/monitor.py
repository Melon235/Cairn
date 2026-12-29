"""One scoped or whole-package case, using the installed reader without its labels."""

from functools import partial

from cloud.codex.p22 import historical, observe

from . import lab

if __name__ == "__main__":
    lab.isolated(lambda: observe.run(partial(historical.experiment, page=True)))
