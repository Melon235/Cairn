"""Each edit must change a single expression or statement in the newest milestone."""

FAULTS = {
    "BARE": ('"bare" if item.value is None', '"empty" if item.value is None'),
    "MISSING": ("sorted(expected.keys() - actual.keys())", "[]"),
    "LINES": ('[line, "duplicate"]', '[line - 1, "duplicate"]'),
    "GATE": ('actual[key] != "set"', 'actual[key] == "bare"'),
    "LITERAL": (
        "result[row.key] = row.value",
        "result[row.key] = os.path.expandvars(row.value)",
    ),
    "PRIORITY": ("parse(base) | parse(override)", "parse(override) | parse(base)"),
    "ALLOWLIST": ("return {key: data[key] for key in names}", "return data"),
    "STALE": ("expected=expected", "expected=None"),
    "SEED": ('type(row["units"]) is not int', 'not isinstance(row["units"], int)'),
    "PRESERVE": ("UPDATE stock SET minimum=?", "UPDATE stock SET minimum=?, units=0"),
    "ROLLBACK": ('raise click.ClickException("Invalid destination")', "return"),
    "SHORTFALL": ("units < minimum", "units <= minimum"),
    "REPLAY": (
        "elif tuple(row) != (station, value, original):",
        "elif tuple(row)[0] != station:",
    ),
    "GROUP": ("GROUP BY station ORDER BY station", "GROUP BY lower(station) ORDER BY station"),
    "ORIGINAL": (
        "record(db, key, found[0], delta, original)",
        "record(db, key, found[0], delta, None)",
    ),
    "CURSOR": ("WHERE seq > ?", "WHERE seq >= ?"),
    "CREATE": ("response.status = 201", "response.status = 200"),
    "PRECONDITION": ("if expected != tag(note):", "if not expected:"),
    "TOMBSTONE": ("deleted=1", "deleted=0"),
    "CHANGES": ("WHERE seq > ?", "WHERE seq >= ?"),
    "OVERLAP": ("AND end > ?", "AND end >= ?"),
    "ROOM": ("WHERE room=? ORDER BY", "WHERE room=? COLLATE NOCASE ORDER BY"),
    "RESCHEDULE": ("check(db, data, excluding=key)", "check(db, data, excluding=0)"),
    "RELEASE": ("DELETE FROM bookings WHERE id=?", "DELETE FROM bookings WHERE id=? AND 0"),
}
