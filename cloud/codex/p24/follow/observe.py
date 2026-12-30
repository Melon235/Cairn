"""Select the installed revised plugin in a one-use dsh test fixture, add a control view."""

import sys
from pathlib import Path

import cairn_navigation
import cairn_reports
from cairn.dsh_recall import Recall
from cairn_reports.bridge import stage
from cloud.codex.p21.core import exact, need
from cloud.codex.p22.observe import profile_for
from tests.integration.p20_blind import evidence

from .. import lab
from .. import observe as driver

# Keep the complete dsh exchange, transcript, receipt and rejection checks.
exchange = driver.collect


def collect(
    home, repo, cfg, memory, turn, pins, task, tree, *, prior=None, receipt=None, page=False
):
    request = Recall(task=task, details=True, max_bytes=3672)
    profile = profile_for(cfg, turn, pins, request, home, prior)
    control = cairn_navigation.search(memory, request, repo, profile=profile, receipt=receipt)
    original = evidence(control["display"], tree)
    row = exchange(
        home, repo, cfg, memory, turn, pins, task, tree, prior=prior, receipt=receipt, page=page
    )
    reason = control["retrieval"]["decision"]
    if reason != "REPORT":
        exact(row["route"], reason)
        exact(row["candidate"], original)
    return dict(**row, initial=original, prior_route=reason)


def main():
    for m in (cairn_navigation, cairn_reports):
        need(Path(m.__file__).resolve().is_relative_to(sys.prefix))
    need(driver.extension is cairn_navigation and driver.collect is exchange)
    # Select only in this process. The installed executable independently
    # imports its own bridge. The old driver compares the two real displays.
    driver.extension = cairn_reports
    driver.stage = stage
    driver.collect = collect
    driver.main()


if __name__ == "__main__":
    lab.isolated(main)
