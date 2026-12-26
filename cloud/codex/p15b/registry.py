"""Cloud-03b pins the reviewed Cloud-03 contract and a distinct, certified run key."""

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from cloud.codex.p15 import claim, identity
from cloud.codex.p15 import registration as previous
from evaluation.development.flash.construction.trial import ledger, protocol
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require

from .common import HERE, ROOT

BASE = "01c5c9ccd394ad95cdddd31fbe8e1c26c0f9fb11"
ANCHOR = "5ff958c25853ac61fec4d6f304e00b0c86f71991fa2079dc9a987ee2fd505447"
PUBLIC = HERE / "registration.json"
CERT = HERE / "preflight.json"
VERSION = "yard-cloud-03b-v1"


def signing():
    parent, desc = identity.local()
    require(desc == previous.read(previous.PUBLIC)["identity"], "Cloud identity changed")
    key = Ed25519PrivateKey.from_private_bytes(
        HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=bytes.fromhex(ANCHOR),
            info=VERSION.encode(),
        ).derive(parent.private_bytes_raw())
    )
    return parent, key


def files():
    sources = [
        *HERE.glob("*.py"),
        *(HERE / "attest").glob("*.py"),
        *(HERE / "attest").glob("*.sh"),
        ROOT / "tests/integration/yard_cloud_approval.py",
        *HERE.glob("*.sh"),
        previous.PUBLIC,
        previous.SEAL,
        *(ROOT / "tests/integration").glob("p15b*.py"),
    ]
    require(all(p.is_file() and not p.is_symlink() for p in sources), "Missing sources")
    return {str(p.relative_to(ROOT)): previous.checksum(p) for p in sorted(sources)}


def create(public):
    old = previous.read(previous.PUBLIC)
    require(
        digest(old) == ANCHOR and public not in {old["identity"]["public"], ledger.RUN_KEY},
        "Wrong root or role",
    )
    return dict(
        version=VERSION,
        base=BASE,
        prior_registration=ANCHOR,
        protocol=previous.CLOUD,
        identity=dict(instance=old["identity"]["instance"], public=public),
        executors=files(),
        schedule=old["plan_sha256"],
        tickets=old["tickets_sha256"],
        limits=old["limits"],
        pricing=old["pricing"],
        thinking=old["thinking"],
        model=old["model"],
        traffic=dict(
            endpoint=old["transport"]["endpoint"],
            method="POST",
            redirects=0,
            retries=0,
            concurrency=1,
            connect_seconds=10,
            session_seconds=1200,
            proxy="CONNECT + CA + hostname",
            holder="isolated provider process",
            auth_probe="Separate one-shot GET https://api.deepseek.com/user/balance, signed booleans only",
            launch_balance_query=False,
            coverage=dict(
                USD="10.00",
                CNY="66.67",
                CNY_peak_per_million=["0.04", "2", "8"],
                source="https://api-docs.deepseek.com/zh-cn/quick_start/pricing/",
            ),
        ),
        launch=old["launch"],
        prior_trial=old["previous_trial"],
    )


def statement(record, evidence):
    require(
        set(evidence) == {"rehearsal", "controls"}
        and all(len(s) == 64 for s in evidence.values()),
        "Evidence",
    )
    return dict(
        purpose="cloud-03b-offline-only",
        registration=digest(record),
        evidence=evidence,
        simulated_positions=12,
        regraded=12,
        disconnect=True,
        cleanup=True,
        launch=False,
    )


def authority():
    old = previous.read(previous.PUBLIC)
    require(digest(old) == ANCHOR, "Unrecognized public key")
    return old["identity"]["public"]


def verify(public_only=False):
    record = previous.read(PUBLIC)
    cert = previous.read(CERT)
    require(
        encode(record) == encode(create(record["identity"]["public"])), "Registration drift"
    )
    payload = statement(record, cert["payload"]["evidence"])
    claim.verify(cert, authority(), payload)
    require(
        previous.sources() == previous.read(previous.PUBLIC)["executors"]
        and protocol.sources() == previous.read(protocol.PROTOCOL)["sources"]
        and digest(previous.read(protocol.PROTOCOL)) == previous.OLD,
        "Frozen source drift",
    )
    if not public_only:
        claim.git("merge-base", "--is-ancestor", BASE, "HEAD")
        require(digest(previous.verify_cloud()) == ANCHOR, "Cloud-03 drift")
    return record


def check(record):
    require(
        digest(verify()) == digest(record)
        and not protocol.SEALED.exists()
        and not (ROOT / claim.MARKER).exists(),
        "Executors or material changed",
    )


def binding(record, slot):
    return protocol.contract(record, slot)


def seal(evidence):
    require(
        not PUBLIC.exists() and not CERT.exists() and claim.git("rev-parse", "HEAD") == BASE,
        "Existing registration or wrong baseline",
    )
    identity.pristine(identity.ROOT)
    require(digest(previous.verify_cloud()) == ANCHOR, "Wrong original")
    parent, key = signing()
    record = create(key.public_key().public_bytes_raw().hex())
    certificate = claim.signed(statement(record, evidence), parent)
    for file, data in [(PUBLIC, record), (CERT, certificate)]:
        with file.open("x") as f:
            f.write(encode(data) + "\n")
    return digest(verify())
