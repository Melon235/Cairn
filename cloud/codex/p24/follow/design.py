"""One new confirmation cohort after the initial P2.4 failure."""

from cloud.codex.p21.core import digest, exact, need

from .. import lock, plan, sealed

INITIAL = "7c3da8035280de7dd897feabe6e07707fd53ccef"
MAIN = "2cfa2d746d60ebbc72de14282caa7de680e51598df74f633df802e37385f398d"
AUX = "d1a3fa5b35b6788bb7b27cea2ee10be9ae5983f168472be44d824aa10cf15fd8"
CANDIDATES = (
    ("natsort", "8.4.0"),
    ("pluggy", "1.6.0"),
    ("platformdirs", "4.3.8"),
    ("toml", "0.10.2"),
)
ALTERNATES = (
    ("itsdangerous", "2.2.0"),
    ("colorama", "0.4.6"),
    ("tenacity", "9.1.2"),
    ("filelock", "3.16.1"),
)
BLOCKERS = (
    "RELEASE",
    "LICENSE",
    "ISOLATED_INSTALL",
    "FEWER_THAN_FOUR_MODULES",
    "DEPENDENCY",
    "COMMITMENT",
    "PRIOR_USE",
    "SOURCE",
    "BEHAVIOR",
)


def cohort(rejected):
    names = list(CANDIDATES)
    need(len(rejected) <= len(ALTERNATES))
    for i, (key, reason) in enumerate(rejected):
        need(reason in BLOCKERS)
        slot = [j for j, pair in enumerate(names) if pair[0] == key]
        exact(len(slot), 1)
        names[slot[0]] = ALTERNATES[i]
    return tuple(names)


def intent():
    exact(plan.manifest(), lock.PLAN)
    need(not set(dict(plan.PACKAGES)) & set(dict(CANDIDATES + ALTERNATES)))
    return digest(
        [
            INITIAL,
            MAIN,
            AUX,
            sealed.CORPUS,
            lock.PLAN,
            CANDIDATES,
            ALTERNATES,
            BLOCKERS,
            plan.long_schedule(),
        ]
    )


def criteria(scopes, risks, history):
    """Same two baselines and primary thresholds, apply the stress checks separately."""
    exact(sorted(scopes), sorted(plan.SCOPES))
    exact(sorted(risks), sorted(("stop_open", "swapped", "unstable", "distracted")))
    need(all(type(v) is int and v >= 0 for v in risks.values()))
    main = []
    for s in plan.SCOPES:
        data = scopes[s]["total"]["readers"]
        trial = data["candidate"]
        for tag in plan.READERS[:-1]:
            ref = data[tag]
            exact([trial["n"], ref["n"]], [48, 48])
            main.append(
                trial["first"] >= ref["first"]
                and trial["five"] >= ref["five"]
                and trial["wrong"] <= ref["wrong"]
            )
    need(type(history) is bool)
    return dict(
        ranking=all(main),
        handover=history,
        stress=not any(risks.values()),
        retained=all(main) and history and not any(risks.values()),
    )
