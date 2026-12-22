"""One eligible view shared by maintenance, retrieval and index status."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .binding import Binding
from .pages import WikiPage, page_is_current, source_checker
from .safety import digest
from .views import Records

if TYPE_CHECKING:
    from .service import Snapshot


def view_hash(versions: dict[str, str], sections: list[tuple[str, str, str]]) -> str:
    # Preserve the exact record-only contract of existing generations.
    return digest([versions, sorted(sections)] if sections else versions)


@dataclass(frozen=True)
class IndexView:
    records: Records
    pages: dict[str, WikiPage]
    stale: tuple[tuple[str, str], ...]
    stale_pages: tuple[WikiPage, ...]

    @property
    def fingerprint(self) -> str:
        return view_hash(
            {mid: record.record_version for mid, record in self.records.items()},
            [
                (page.page_id, page.page_version, section.section_id)
                for page in self.pages.values()
                for section in page.sections
            ],
        )


def index_view(bound: Binding, state: "Snapshot") -> IndexView:
    """Unverified text never becomes a semantic candidate or relation endpoint.

    An active hard rule stays in the structured channel even when its sources
    need review. A pending page may retain its previous published version.
    """
    applicable = state.view.applicable(state.code)
    matches = source_checker(
        bound.repo,
        bound.project_id,
        state.code.head_commit,
        sources=(s for record in applicable.values() for s in record.sources),
    )
    records: Records = {}
    stale: list[tuple[str, str]] = []
    for mid, record in sorted(applicable.items()):
        missing = [s.source_id for s in record.sources if not matches(s)]
        if missing:
            stale.extend((mid, sid) for sid in missing)
        else:
            records[mid] = record
    pages = {}
    stale_pages = []
    for page_id, wiki in sorted(state.wiki.items()):
        page = wiki.published_page
        if page is None:
            continue
        if page_is_current(page, records, matches):
            pages[page_id] = page
        else:
            stale_pages.append(page)
    return IndexView(records, pages, tuple(stale), tuple(stale_pages))
