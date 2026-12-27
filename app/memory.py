"""Team memory: notes written by 运营 and shared with everyone. Code picks the related notes
(no LLM), and the LLM sees them as a colleague's opinion, never as data."""

from collections import Counter
from datetime import timezone
from functools import cache

from sqlmodel import Session, select

from app.dependencies import DataStore
from app.models import TeamNote
from app.schemas import Fact

MAX_NOTES = 5  # how many notes the LLM gets for one question

Scope = tuple[str, str]  # (applies_to, value), e.g. ("attribute", "解压玩具")


def item_scopes(item: dict) -> list[Scope]:
    """Everything a note can be attached to, for one item."""
    words = dict.fromkeys(w.strip() for w in item["attr_vals"].split("；") if w.strip())
    return [*(("attribute", w) for w in words), ("category", item["cate_code"]), ("shop", item["shop_id"]), ("all", "")]


@cache
def scope_sizes(store: DataStore) -> Counter[Scope]:
    """How many items each scope covers. A smaller scope is more specific."""
    return Counter(scope for item in store.items.values() for scope in item_scopes(item))


def related_notes(item: dict, store: DataStore, session: Session) -> list[TeamNote]:
    """Notes that match this item, retired ones included: most specific first, then newest."""
    scopes, sizes = set(item_scopes(item)), scope_sizes(store)
    notes = [n for n in session.exec(select(TeamNote)).all() if (n.applies_to, n.value) in scopes]
    return sorted(notes, key=lambda n: (sizes[(n.applies_to, n.value)], -n.id))


def note_fact(note: TeamNote) -> Fact:
    written = note.created_at.replace(tzinfo=timezone.utc).astimezone().date()  # SQLite drops the timezone
    scope = {"attribute": f"属性「{note.value}」", "category": f"类目 {note.value}", "shop": f"店铺 {note.value}", "all": "所有商品"}
    return Fact(
        ref=f"memory.{note.id}", label=f"团队记忆（{note.author}，{written}，适用于{scope[note.applies_to]}）",
        value=note.text, source="team memory",
    )
