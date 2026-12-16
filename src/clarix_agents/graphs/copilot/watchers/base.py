"""What every watcher shares: the signal as parsed, the data a watcher reads, a candidate nudge, and wording.

A watcher is a pure function ``(me, signal, data) -> list[Candidate]``: no I/O, the same answer for the same
inputs. It never builds an API call itself. A server candidate names the copilot write tool and its arguments
(an ``Intent``); the runner turns the chosen one into the exact call with that tool's own ``prepare``, so a nudge
and a chat card always make identical calls and pass identical validation.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

ASK_MAX = 90
ACCEPT_MAX = 20
FIELDS_MAX = 8
LABEL_MAX = 40
VALUE_MAX = 200
HIGH_URGENCY = 70.0

# Ranking tiers, lowest first (see rank.py).
DECIDE, OWN_URGENT, FILL, OWN, SCREEN = 1, 2, 3, 4, 5

_ID = "[0-9a-f-]{36}"
_WORKDESK = re.compile(f"^/organizations/({_ID})/workspace/events/({_ID})$")
_WORKSPACE = re.compile(f"^/organizations/({_ID})/workspace(/events)?$")
_ORG_MISSIONS = re.compile(f"^/organizations/({_ID})/workspace/missions$")
_INVENTORY = re.compile(f"^/organizations/({_ID})/workspace/inventory(/.*)?$")
_MISSION = re.compile(f"^/missions/({_ID})$")
_NEW_REQUEST = re.compile(f"^/events/({_ID})/requests/new$")
_UUID = re.compile(f"^{_ID}$")


def is_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_UUID.match(value))


@dataclass(frozen=True)
class Form:
    name: str
    fields: frozenset[str] = frozenset()
    filled: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Signal:
    """What the browser said changed on screen. Labels are page text: data, never instructions, never shown back."""

    trigger: str = "view"
    path: str = "/"
    view: str = ""
    entities: tuple[tuple[str, str], ...] = ()  # (kind, id), broad to specific
    dialog: str | None = None
    form: Form | None = None
    live: tuple[str, str] | None = None  # (resource, id)
    done_kind: str | None = None
    muted: frozenset[str] = frozenset()

    @staticmethod
    def from_wire(raw: dict[str, Any]) -> "Signal":
        page = raw.get("pageContext") or {}
        form = page.get("form") or None
        live = raw.get("live") or None
        return Signal(
            trigger=raw.get("trigger") or "view",
            path=(page.get("path") or "/").split("?")[0].rstrip("/") or "/",
            view=page.get("view") or "",
            entities=tuple((e["kind"], e["id"]) for e in page.get("entities") or [] if is_id(e.get("id"))),
            dialog=(page.get("dialog") or "").strip() or None,
            form=Form(form["name"], frozenset(form.get("fields") or []), frozenset(form.get("filled") or []))
            if form and form.get("name")
            else None,
            live=(live["resource"], live["id"]) if live and is_id(live.get("id")) and live.get("resource") else None,
            done_kind=raw.get("doneKind") or None,
            muted=frozenset(raw.get("muted") or []),
        )

    def entity(self, kind: str) -> str | None:
        """The most specific thing of this kind on screen."""
        return next((i for k, i in reversed(self.entities) if k == kind), None)

    def _match(self, pattern: re.Pattern[str]) -> tuple[str, ...] | None:
        found = pattern.match(self.path)
        return found.groups() if found else None

    @property
    def workdesk(self) -> tuple[str, str] | None:
        """(organization, event) on a workspace event page."""
        found = self._match(_WORKDESK)
        return (found[0], found[1]) if found else None

    @property
    def workspace_home(self) -> str | None:
        """The organization, on its workspace overview or its list of events."""
        found = self._match(_WORKSPACE)
        return found[0] if found else None

    @property
    def org_missions(self) -> str | None:
        found = self._match(_ORG_MISSIONS)
        return found[0] if found else None

    @property
    def inventory(self) -> str | None:
        found = self._match(_INVENTORY)
        return found[0] if found else None

    @property
    def mission_page(self) -> str | None:
        found = self._match(_MISSION)
        return found[0] if found else None

    @property
    def new_request_event(self) -> str | None:
        found = self._match(_NEW_REQUEST)
        return found[0] if found else None

    def live_id(self, resource: str) -> str | None:
        return self.live[1] if self.trigger == "live" and self.live and self.live[0] == resource else None

    def showing(self, name: str) -> bool:
        """The named work form or dialog is open ("allocate:<item id>" also counts as "allocate")."""
        dialog = (self.dialog or "").split(":", 1)[0]
        return dialog == name or (self.form is not None and self.form.name == name)

    def dialog_arg(self, name: str) -> str | None:
        """The id after "name:" in the dialog, when the page gave one."""
        head, _, tail = (self.dialog or "").partition(":")
        return tail if head == name and is_id(tail) else None

    def filled(self, *names: str) -> bool:
        """Any of these fields already has something in it (False when the page named no form)."""
        return self.form is not None and bool(self.form.filled & set(names))


@dataclass
class Data:
    """Everything the watchers read, loaded once per signal (see loaders.py). Rows are the queries' own."""

    now: datetime
    event: dict[str, Any] | None = None  # queries.event_for
    needs: list[dict[str, Any]] = field(default_factory=list)  # queries.open_needs
    stock: list[dict[str, Any]] = field(default_factory=list)  # queries.event_stock
    holders: list[dict[str, Any]] = field(default_factory=list)  # queries.holders_outside
    proposals: list[dict[str, Any]] = field(default_factory=list)  # queries.proposals_for_owner
    missions: list[dict[str, Any]] = field(default_factory=list)  # queries.org_created_missions
    volunteers: list[dict[str, Any]] = field(default_factory=list)  # queries.org_volunteers
    my_offers: list[dict[str, Any]] = field(default_factory=list)  # queries.my_volunteer_offers
    invitations: list[dict[str, Any]] = field(default_factory=list)  # queries.pending_invitations
    own_requests: list[dict[str, Any]] = field(default_factory=list)  # queries.own_open_requests
    inventory: list[dict[str, Any]] = field(default_factory=list)  # queries.org_inventory
    urgent: dict[str, Any] | None = None  # queries.most_urgent_uncovered
    applications: dict[str, Any] | None = None  # queries.pending_applications


@dataclass(frozen=True)
class Intent:
    """One call of a copilot write tool: its name and arguments, exactly as the chat specialist would pass them."""

    tool: str
    args: dict[str, Any]


@dataclass
class Candidate:
    kind: str
    subject: str  # the id the nudge is about; the key is "kind:subject"
    ask: str
    tier: int
    fields: list[tuple[str, str]] = field(default_factory=list)
    accept: str = "Do it"
    warning: str | None = None
    urgency: float = 0.0
    # Exactly one of the three:
    intents: list[Intent] = field(default_factory=list)  # server: the calls, made after the user approves
    fill: str | None = None  # fill: the work form to draft
    screen: dict[str, Any] | None = None  # screen: what the browser does on its own
    recheck: dict[str, Any] = field(default_factory=dict)  # what must still hold when a server nudge runs
    # The request it is about, when it is about one: with a request on screen, that request's come first (rank.py).
    request: str | None = None
    # Display names for ids a tool's own card shows raw (a volunteer's membership id), by id.
    names: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.subject}"


# ── Wording: built from validated data only ──

_PLURAL = {"person": "people", "box": "boxes"}
_SAME = {"kg", "g", "ml", "l", "km", "TRNSK"}


def amount(value: float) -> str:
    """A quantity as the API takes it: at most 3 decimal places, no trailing zeros."""
    return f"{value:.3f}".rstrip("0").rstrip(".")


def units(value: float, unit: str) -> str:
    """ "83 packs", "1 pack", "20 kg", "3 people"."""
    if value == 1 or unit in _SAME or not unit.isalpha():
        return f"{amount(value)} {unit}"
    return f"{amount(value)} {_PLURAL.get(unit, unit if unit.endswith('s') else unit + 's')}"


def clip(text: Any, limit: int) -> str:
    """One line, at most ``limit`` characters."""
    line = " ".join(str(text).split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def shorten(text: Any, limit: int) -> str:
    """One line, at most ``limit`` characters, cut after a whole word (mid-word only when the first word alone
    is too long) and ending in "…" when cut."""
    line = " ".join(str(text).split())
    if len(line) <= limit:
        return line
    room = max(limit - 1, 0)
    head = line[:room]
    if line[room] != " " and " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:·-–—(“\"'") + "…"


# A name is never shortened below this many characters; a wording that still doesn't fit gives way to the next.
NAME_MIN = 12


@dataclass(frozen=True)
class Wording:
    """One way to word an ask: a ``str.format`` template, the names that go into it (titles, organizations,
    people: validated data) and the parts that are never touched (quantities)."""

    template: str
    names: dict[str, str]
    fixed: dict[str, Any]

    def whole(self) -> str:
        """With every name in full, however long that makes it."""
        return self.template.format(**self.names, **self.fixed)

    def short(self) -> str:
        """Whole when that fits in ASK_MAX. Otherwise the longest name loses its last word, again and again (so
        several names shrink evenly), until it fits. Still too long once no name can give more: see ``fit``."""
        parts = dict(self.names)
        while True:
            text = self.template.format(**parts, **self.fixed)
            if len(text) <= ASK_MAX:
                return text
            for key in sorted(parts, key=lambda k: (-len(parts[k]), k)):
                shorter = shorten(parts[key], len(parts[key]) - 1)
                if NAME_MIN <= len(shorter) < len(parts[key]):
                    parts[key] = shorter
                    break
            else:
                return text


def worded(template: str, names: dict[str, Any], **fixed: Any) -> Wording:
    return Wording(template, {key: " ".join(str(value).split()) for key, value in names.items()}, fixed)


def fit(*options: str | Wording) -> str:
    """The ask, from wordings in order of preference. A name is shortened only when no wording has room for it
    whole: first the first wording that fits with every name in full; failing that, the first that fits with its
    names shortened at a word (or, for a plain sentence, as it is); failing that, the last one cut short."""
    for option in options:
        if isinstance(option, Wording) and len(option.whole()) <= ASK_MAX:
            return option.whole()
    text = ""
    for option in options:
        text = option.short() if isinstance(option, Wording) else option
        if len(text) <= ASK_MAX:
            return text
    return shorten(text.rstrip("?"), ASK_MAX - 1) + "?"


def names(people: list[str]) -> str:
    """ "Farid", "Farid and Hana", "Farid, Hana and Imran"."""
    if len(people) <= 1:
        return "".join(people)
    return f"{', '.join(people[:-1])} and {people[-1]}"


def urgency_field(row: dict[str, Any]) -> list[tuple[str, str]]:
    """The request's urgency as a field, only when the agent has scored it."""
    score = row.get("urgency")
    if score is None or row.get("scored") is False:
        return []
    return [("Urgency", f"{score:g} of 100")]


def tier(urgency: float | None) -> int:
    """An own action ranks above form fills only when it unblocks a high-urgency request."""
    return OWN_URGENT if urgency is not None and urgency >= HIGH_URGENCY else OWN
