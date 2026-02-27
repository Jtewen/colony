"""Terminal player view — box-drawing panels with natural language."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from colony.player import Player
    from colony.world import Colony

# ---------------------------------------------------------------------------
# Natural language mappings
# ---------------------------------------------------------------------------

# (threshold, label) — first match where value <= threshold wins
STANCE_LABELS: list[tuple[float, str]] = [
    (-0.6, "furious"),
    (-0.3, "unhappy"),
    (-0.1, "uneasy"),
    (0.1, "neutral"),
    (0.3, "content"),
    (0.6, "supportive"),
    (1.1, "devoted"),
]

AWE_LABELS: list[tuple[float, str]] = [
    (0.2, "fading"),
    (0.4, "dim"),
    (0.6, "steady"),
    (0.8, "strong"),
    (1.1, "blazing"),
]

WIDTH = 72


def _label(value: float, table: list[tuple[float, str]]) -> str:
    for threshold, word in table:
        if value <= threshold:
            return word
    return table[-1][1]


def stance_word(value: float) -> str:
    return _label(value, STANCE_LABELS)


def awe_word(value: float) -> str:
    return _label(value, AWE_LABELS)


# ---------------------------------------------------------------------------
# Box drawing
# ---------------------------------------------------------------------------

def _box_top(title: str = "") -> str:
    if title:
        inner = f" {title} ".center(WIDTH - 2, "-")
        return f"+{inner}+"
    return "+" + "-" * (WIDTH - 2) + "+"


def _box_bottom() -> str:
    return "+" + "-" * (WIDTH - 2) + "+"


def _box_line(text: str) -> str:
    """Pad/truncate text to fit inside the box."""
    inner = WIDTH - 4  # "| " + content + " |"
    return f"| {text:<{inner}} |"


def _box_blank() -> str:
    return _box_line("")


# ---------------------------------------------------------------------------
# Report deduplication
# ---------------------------------------------------------------------------

def _dedup_reports(reports: list[dict]) -> list[dict]:
    """Keep only the latest report per visitor."""
    seen: dict[str, dict] = {}
    for r in reports:
        seen[r["visitor"]] = r
    return list(seen.values())


# ---------------------------------------------------------------------------
# Panel: PSI VISION
# ---------------------------------------------------------------------------

def _render_psi(snapshot: dict | None) -> list[str]:
    lines: list[str] = []
    lines.append(_box_top("PSI VISION"))
    if snapshot is None:
        lines.append(_box_line("No vision this cycle."))
        lines.append(_box_bottom())
        return lines

    lines.append(_box_line(
        f"Tick {snapshot['tick']}  |  Food: {snapshot['food_level']}  |  "
        f"Pop: {snapshot['population']}  |  Leader: {snapshot.get('leader', 'none')}"
    ))
    lines.append(_box_blank())

    # Agent roster
    agents = snapshot.get("agents", [])
    for a in agents:
        parts = [a["name"]]
        if a.get("role"):
            parts.append(a["role"])
        parts.append(a.get("health", "fine"))
        parts.append(a.get("hunger", "fed"))
        if a.get("imprisoned"):
            parts.append("IMPRISONED")
        if a.get("faction"):
            parts.append(f"[{a['faction']}]")
        lines.append(_box_line("  ".join(parts)))

    # Visible events
    events = snapshot.get("visible_events", [])
    if events:
        lines.append(_box_blank())
        lines.append(_box_line("Observed:"))
        for ev in events:
            lines.append(_box_line(f"  {ev}"))

    lines.append(_box_bottom())
    return lines


# ---------------------------------------------------------------------------
# Panel: VISITORS
# ---------------------------------------------------------------------------

def _render_visitors(
    reports: list[dict],
    colony: Colony,
    dev: bool = False,
) -> list[str]:
    lines: list[str] = []
    lines.append(_box_top("VISITORS"))

    reports = _dedup_reports(reports)
    if not reports:
        lines.append(_box_line("No visitors this cycle."))
        lines.append(_box_bottom())
        return lines

    agents_map = colony.agents_map
    for r in reports:
        visitor = agents_map.get(r["visitor"])
        own_word = stance_word(r["own_stance"])

        line = f"{r['visitor']} visits. Seems {own_word} with leadership."
        lines.append(_box_line(line))

        if dev and visitor:
            real = visitor.satisfaction.get("regime", 0.0)
            gap = abs(r["own_stance"] - real)
            traits = ",".join(visitor.traits) if visitor.traits else "none"
            lines.append(_box_line(
                f"  [{traits}]  reported:{r['own_stance']:+.2f}  "
                f"real:{real:+.2f}  gap:{gap:.2f}"
            ))

        for relay in r.get("relayed", []):
            subj_word = stance_word(relay["disclosed"])
            lines.append(_box_line(
                f'  On {relay["about"]}: "I think they\'re {subj_word}."'
            ))
            if dev:
                subject = agents_map.get(relay["about"])
                if subject:
                    real_sub = subject.satisfaction.get("regime", 0.0)
                    sub_gap = abs(relay["disclosed"] - real_sub)
                    lines.append(_box_line(
                        f"    reported:{relay['disclosed']:+.2f}  "
                        f"real:{real_sub:+.2f}  gap:{sub_gap:.2f}"
                    ))

    lines.append(_box_bottom())
    return lines


# ---------------------------------------------------------------------------
# Panel: DIRECTIVES
# ---------------------------------------------------------------------------

def _render_directives(player: Player) -> list[str]:
    lines: list[str] = []
    lines.append(_box_top("DIRECTIVES"))

    active = [d for d in player.active_directives if d.status == "active"]
    done = [d for d in player.active_directives if d.status != "active"]

    if not active and not done:
        lines.append(_box_line("No directives issued."))
        lines.append(_box_bottom())
        return lines

    for d in done[-5:]:
        result_str = f": {d.result}" if d.result else ""
        lines.append(_box_line(
            f"  {d.kind.upper()} {d.target} via {d.assignee} "
            f"-- {d.status}{result_str}"
        ))
    for d in active:
        lines.append(_box_line(
            f"  {d.kind.upper()} {d.target} via {d.assignee} "
            f"-- pending (t{d.issued_tick})"
        ))

    lines.append(_box_bottom())
    return lines


# ---------------------------------------------------------------------------
# Status bar
# ---------------------------------------------------------------------------

def _render_status(player: Player, tick: int) -> list[str]:
    awe = awe_word(player.awe)
    return [
        f"  Awe: {awe} ({player.awe:.2f})  |  "
        f"Followers: {len(player.followers)}  |  Tick: {tick}"
    ]


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def render_player_view(
    player: Player,
    colony: Colony,
    snapshot: dict | None,
    reports: list[dict],
) -> None:
    """Render what the human player sees — no ground truth."""
    lines: list[str] = []
    lines.append("")
    lines.extend(_render_status(player, colony.tick))
    lines.extend(_render_psi(snapshot))
    lines.extend(_render_visitors(reports, colony, dev=False))
    lines.extend(_render_directives(player))
    print("\n".join(lines))


def render_dev_view(
    player: Player,
    colony: Colony,
    snapshot: dict | None,
    reports: list[dict],
) -> None:
    """Render player view + ground truth gaps for development."""
    lines: list[str] = []
    lines.append("")
    lines.extend(_render_status(player, colony.tick))
    lines.extend(_render_psi(snapshot))
    lines.extend(_render_visitors(reports, colony, dev=True))
    lines.extend(_render_directives(player))
    print("\n".join(lines))
