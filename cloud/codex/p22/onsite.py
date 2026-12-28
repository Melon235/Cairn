"""A real installed client. Only this case and its current code enter the worker."""

from functools import partial

from . import historical, lab, observe

if __name__ == "__main__":
    lab.isolated(lambda: observe.run(partial(historical.experiment, page=True)), child=True)
