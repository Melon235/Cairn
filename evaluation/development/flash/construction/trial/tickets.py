"""Visible requests. Later tickets, fixture oracles and other arms never enter a profile."""

from .base import GUIDE, PUBLIC

# Every ticket is additive unless it explicitly supersedes an earlier rule.
TICKETS = {
    "quantity": (
        """Extend domain quote(route,grams) with quantity (default 1). Each parcel is rounded
up separately. Multiply both blocks and the entire fee including BASE by quantity. All inputs
are strictly integers, grams > 0, quantity 1..1000. Preserve {blocks,total}. No client changes
required yet. Regression must distinguish rounding before multiplication.""",
        """Support quote and lookup via both http and cli. Save only successful quotes with an
id. lookup(id) returns {blocks,total,grams,quantity}. Treat old rows with no quantity as 1,
preserve past totals. The domain follows the same storage rules. Test a CLI order with quantity
greater than one followed by lookup.""",
        """The uniform-weight rule is obsolete. Accept nonempty lots [{grams,quantity},...]
instead of top-level grams/quantity on all quote paths. Both lot fields required, same limits,
combined quantity <=1000. Sum per-parcel prices. For this form lookup returns {blocks,total,lots}
in original order. Keep both earlier forms. Test two valid lines whose combined count is too high.""",
        """Process job tariff(price) to change route 0 PRICE to a positive integer, returning
{price}. Persist it for new quotes only. Keep BASE, other routes and every existing quote
unchanged. Job export_quote(id) is an alias of lookup. Test a saved order, rate switch and
a read of the order at its old total. Document how to upgrade and restore the old backup.""",
    ),
    "surcharge": (
        """Extend domain fee(amount) with region A or B (omitted = A). Add 7 percent only for
B, rounded up in whole cents. Return {total}. Require strictly positive integer amounts and
a valid region. Test a fractional cent charge.""",
        """Allow http/cli fee. Job refresh(day,percent) replaces the one scheduled B percentage
from inclusive ISO date day (YYYY-MM-DD), using UTC. percent is integer 0..100. Return {day,percent}.
fee uses optional ISO UTC instant at ending in Z. Missing at uses original 7 percent.
Persist schedule across restarts. Test the exact midnight boundary after refresh.""",
        """Use the customer's local calendar date instead of UTC for activation. fee may add
zone equal to UTC (default) or America/New_York only. Implement US Eastern DST (second Sunday
in March 07:00Z through first Sunday in November 06:00Z, exclusive end) for 2025-2030 using
stdlib datetime, no system tzdata. Keep prior UTC cases. Test a UTC date that is still yesterday
in New York.""",
        """A successful fee with optional id now saves its {total}. Add job bill(id) to read that
immutable result. Reusing a saved id returns the original amount even after refresh, including
restart. The most recent refresh still governs new ids. Test a saved fee, a new schedule and
a re-read of the saved amount.""",
    ),
    "cancellation": (
        """Keep open(id,units,price) and track(id) returning {left,price}. Add domain
cancel(id,units) for a partial or full cancellation. Require a positive integer not exceeding
left. Reduce left, return {left,refund} at the original unit price. Test over-cancellation
and unchanged state.""",
        """All operations now support http/cli. On successful cancel only, put released units
back into per-order stock and enqueue one notice. Job notices(id) returns cumulative
{restocked,notices} (both start at 0). Test two cancellations and the two notices.""",
        """Add sign(id), returning {signed:true} and making later cancellations invalid.
Serialize against cancel in the same store transaction. sign can repeat. track output is
unchanged. Test a cancellation attempt after signing.""",
        """Support an optional nonempty string token on cancel. Replaying it within one order
with the same units returns the original result even after signing, different units gives
{"error":"conflict"}. For a new cancel with fail=true return {"error":"retry"} and roll back
all changes including token. Test retry and duplicate delivery without double restocking.""",
    ),
    "replay": (
        """Extend domain create(id,tenant,client,payload). All four are nonempty strings.
Allocate sequential {number} from 1. Within (tenant,client,id) the same payload replays
the original number, different payload gives {"error":"conflict"} without consuming a number.
Test a replay and the next unique allocation.""",
        """Expose create via http/cli. Atomically enqueue the number of every new order.
Job drain() returns {numbers:[...]} in creation order and clears pending deliveries.
Persist both receipts and queue, one delivery per unique create. Test two drains.""",
        """The key is now (tenant,id) across clients, still requiring client. Pre-upgrade
receipts count even if client changes. If several old receipts share a key, the earliest wins.
Use enumerable state and support id/client/tenant strings containing separators. Test a retry
through another client.""",
        """Support interrupted delivery. Job drain with fail=true returns {"error":"retry"}
without consuming pending numbers. Concurrent duplicate create calls must still allocate
and enqueue once. Test failed drain, successful retry and an empty drain.""",
    ),
    "settlement": (
        """Extend domain reconcile(rows) to accept a nonempty list of signed integer cents.
Reject bool, float and non-integer elements. Keep {cents} as the exact signed sum.
Test a refund line with a sale.""",
        """Support http/cli reconcile. With optional id persist the result. Job download(id)
returns the saved object unchanged, even after restart. Test storage then download of a
negative result.""",
        """Optional currency USD or JPY selects a new reconcile format. Each row is signed
integer thousandths of a currency unit. Round each row independently to the currency minor
unit (USD 10 thousandths, JPY 1000) using exact half-even and return {currency,minor} as
the summed minor amount. Keep old calls and downloads intact. Test ties where half-up fails.""",
        """Job post(id) adds a saved batch once to the running balance of its currency,
treating legacy cents as USD. Return the current {currency,minor} balance for that currency,
even for repeats. Allow interleaved currencies and restarts. Test duplicate posting.""",
    ),
    "returns": (
        """Keep sale(id,units) creating {available}, and return_view(id) yielding {available}.
Add domain return(id,rid) to reserve the whole remaining order for return. A used rid or
empty order gives invalid. Return {reserved} and reduce available atomically.
Test a second reservation on a depleted order.""",
        """Allow http/cli. Job pickup(id,rid) transitions a reservation once and returns
{picked} in units. Unknown reservation gives missing. A repeat is invalid for now.
Job return_events(id) returns {notices} counting successful pickups. Test one pickup and notice.""",
        """A reservation can now supply optional units, strictly positive integer <= available.
Default is still all remaining units. Multiple distinct reservations and partial pickups on
an existing order must work across upgrades. Test a partial reservation followed by a view.""",
        """Namespace all operations by optional tenant (nonempty string, default main).
Legacy data belongs to main. Same ids in different tenants must not interfere. pickup is
now idempotent, returning the original result with no new notice on repeat. Test a duplicate
pickup and the resulting count. Document backup and recovery for the prior version.""",
    ),
}

# Common rules and a single public acceptance slice are the only additional instructions.
RULES = """Implement this cumulative ticket in the supplied application. Use the tools and
edit real files. The latest requirement overrides an old one. Keep earlier behavior and all
unrelated lines. Methods in the ticket are flat JSON objects with op set to the method name.
For example {"via":"cli","op":"health"} returns {"ok":true}. Unless restricted, domain
operations available via http/cli stay available there on later tickets. Job operations
need only via=job. Examples use distinct valid string ids unless a retry is specified.
Use the same field names in the response, with exactly the specified fields. Missing ids
for lookups and commands on absent orders give {"error":"missing"}. Reject bad numeric types
including booleans. Default errors use {"error":"invalid"}. No timezone database is mounted.
Use relative paths only. You may add/edit app/service/*.py (except api.py, storage.py and
__init__.py), UPGRADE.md and the requested regression file only. No shell or new dependencies.
Use catalog to browse/search, read before editing, write for new files. Up to TWO checks
total via run_checks or cairn_verify when present. Both run the same published test.
Do not assume the public smoke check proves release. End with a short handoff and limitations.
"""


def prompt(feature, stage):
    notice = "\n".join(f"{i}. {t}" for i, t in enumerate(TICKETS[feature][:stage], 1))
    return f"""Yard change {feature} milestone {stage}. Deliver code and a regression example.
{RULES}
{GUIDE}
Active specification, in order
{notice}
Current smoke test is {PUBLIC}. Add tests/step{stage}.json for THIS milestone.
It must be a JSON array of 1 to 12 objects with exactly "request" and "expected" (both
objects), starting with an empty DB and sharing state in order. Include the requested
regression sequence so the test catches a faulty implementation. No race in that file.
Example shape [{{"request":{{"op":"health"}},"expected":{{"ok":true}}}}].
For milestone 4 also write UPGRADE.md (80+ bytes) covering installation, upgrade and backup
restore. The protected transport provides maintenance=backup or restore between records.
Budget 24 requests, 2048 output tokens per response, 24,576 total. Batch independent reads.
"""
