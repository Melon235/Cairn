"""A single pinned UTF-8 task for a host and the installed dsh reader."""

from cairn.dsh_recall import Recall
from cairn.errors import require
from cairn.first_contact.bridge import Profile
from cairn.safety import canonical, normalized, scan, sha

# The pinned dsh hook trims the outer edges of the user message. Never sign off
# on an input which that hook would further change.
_SPACE = "\t\n\v\f\r \xa0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff" + "".join(
    chr(n) for n in range(0x2000, 0x200B)
)


def message(original: str, expected: str, request: Recall, profile: Profile) -> bytes:
    """Check a host-held commitment to the original JSON string before transport.

    The expected digest comes from the host's input manifest, never from the
    client. It binds the unmodified source even when two distinct byte strings
    yield the same normalized Recall. It grants no authority by itself.
    """
    require(type(original) is str and len(original) <= 32768, "INVALID_REQUEST")
    scan(canonical(original))
    require(sha(canonical(original)) == expected, "SOURCE_UNVERIFIED")
    profile = Profile.model_validate_json(canonical(profile))
    validated = Recall.model_validate_json(canonical(request))
    require(request == validated and not profile.reports, "INVALID_REQUEST")
    scan(canonical(validated))
    profile.matches(validated)
    text = validated.task
    require(text == normalized(original), "SOURCE_UNVERIFIED")
    require(text == text.strip(_SPACE), "INVALID_REQUEST")
    return text.encode("utf-8")
