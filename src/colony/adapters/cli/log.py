"""Terminal output — tick summaries, faction state, agent activity."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from colony.graph import SocialGraph
    from colony.world import Colony

# Event types considered "routine" (hidden in drama mode)
ROUTINE_EVENTS = {
    "tax_collected", "job_change", "job_change:guard", "job_change:politick",
    "job_change:doctor", "job_change:gather", "share_food", "hoard_food",
}

# Event types considered "dramatic" (highlighted in drama mode)
DRAMA_EVENTS = {
    "coup_success", "coup_failed", "election_won", "execution", "exile",
    "imprisonment", "killed_in_raid", "raid_breached", "debt_welched",
    "spread_rumor", "confront", "mental_break:berserk", "mental_break:sabotage",
    "faction_strategy:coup_prep", "death",
}


def log_tick(
    tick: int,
    colony: Colony,
    graph: SocialGraph,
    every: int = 10,
    level: str = "normal",
    hide: list[str] | None = None,
) -> None:
    """Print a summary every `every` ticks.

    Levels:
    - minimal: just header + events
    - normal: header + summaries + events (default)
    - drama: focus on dramatic events, hide routine
    - all: everything including all events
    """
    if tick % every != 0:
        return

    hide = hide or []

    pop = len(colony.population)
    alive = sum(1 for a in colony.population if a.alive)

    # Pool summary
    pool_parts = [f"{k}: {v:.1f}" for k, v in colony.pools.items()]
    pool_str = "  ".join(pool_parts)

    print(f"\n{'=' * 72}")
    print(f"TICK {tick:>4}  |  {pool_str}  |  Pop: {alive}/{pop}  |  Next raid: t{colony.next_raid_tick}")
    leader_str = colony.leader or "none"
    print(f"  Leader: {leader_str}  Policy: {colony.policy.label}  Tenure: {colony.leader_tenure}")
    print(f"{'=' * 72}")

    # Job distribution (skip in minimal mode)
    if level != "minimal":
        jobs: dict[str, int] = {}
        for a in colony.population:
            if a.alive:
                jobs[a.role or "none"] = jobs.get(a.role or "none", 0) + 1
        job_str = "  ".join(f"{k}: {v}" for k, v in sorted(jobs.items()))
        print(f"  Jobs: {job_str}")

    # Agent resource pools summary
    living = [a for a in colony.population if a.alive]
    if living:
        agent_res_parts: list[str] = []
        for res in ("food", "medicine", "salvage", "luxury"):
            total = sum(a.pools.get(res, 0.0) for a in living)
            if total > 0.01:
                holders = sum(1 for a in living if a.pools.get(res, 0.0) > 0.01)
                agent_res_parts.append(f"{res}: {total:.1f}({holders})")
        if agent_res_parts:
            print(f"  Agent pools: {', '.join(agent_res_parts)}")
        # Trade volume from recent events
        trade_count = sum(1 for e in colony.event_log if e.kind == "trade")
        exploit_count = sum(1 for e in colony.event_log if e.kind == "trade_exploit")
        if trade_count > 0:
            trade_str = f"  Trades: {trade_count}"
            if exploit_count > 0:
                trade_str += f" ({exploit_count} exploitative)"
            print(trade_str)

        # Debt summary
        total_debts_owed = sum(len(a.debts_owed) for a in living)
        total_debts_held = sum(len(a.debts_held) for a in living)
        total_pledges = sum(len(a.vote_pledges) for a in living)
        debt_created = sum(1 for e in colony.event_log if e.kind == "debt_created")
        debt_called = sum(1 for e in colony.event_log if e.kind == "debt_called")
        debt_honored = sum(1 for e in colony.event_log if e.kind == "debt_honored")
        debt_welched = sum(1 for e in colony.event_log if e.kind == "debt_welched")
        if total_debts_owed > 0 or debt_created > 0 or debt_called > 0:
            debt_parts = [f"active: {total_debts_owed}"]
            if total_pledges > 0:
                debt_parts.append(f"pledges: {total_pledges}")
            if debt_created > 0:
                debt_parts.append(f"+{debt_created} new")
            if debt_called > 0:
                debt_parts.append(f"{debt_called} called")
            if debt_honored > 0:
                debt_parts.append(f"{debt_honored} honored")
            if debt_welched > 0:
                debt_parts.append(f"{debt_welched} welched")
            print(f"  Debts: {', '.join(debt_parts)}")

        # Concerns summary (grievances, gratitudes, threats)
        total_concerns = sum(len(a.concerns) for a in living)
        if total_concerns > 0:
            grievances = sum(1 for a in living for c in a.concerns if c.kind == "grievance")
            gratitudes = sum(1 for a in living for c in a.concerns if c.kind == "gratitude")
            threats = sum(1 for a in living for c in a.concerns if c.kind == "threat")
            concern_parts = [f"total: {total_concerns}"]
            if grievances > 0:
                concern_parts.append(f"grievances: {grievances}")
            if gratitudes > 0:
                concern_parts.append(f"gratitudes: {gratitudes}")
            if threats > 0:
                concern_parts.append(f"threats: {threats}")
            print(f"  Concerns: {', '.join(concern_parts)}")

            # Show top grievances (most urgent)
            all_grievances = [(a, c) for a in living for c in a.concerns if c.kind == "grievance"]
            if all_grievances:
                top_grievances = sorted(all_grievances, key=lambda x: x[1].urgency(tick), reverse=True)[:3]
                grievance_strs = [f"{a.name}→{c.target}({c.source_event})" for a, c in top_grievances]
                print(f"    Top grievances: {', '.join(grievance_strs)}")

    # Needs summary (skip in minimal mode)
    if living and level not in ("minimal",):
        avg_hunger = sum(a.hunger for a in living) / len(living)
        max_hunger = max(a.hunger for a in living)
        avg_energy = sum(a.energy for a in living) / len(living)
        min_energy = min(a.energy for a in living)
        avg_health = sum(a.health for a in living) / len(living)
        min_health = min(a.health for a in living)
        avg_mood = sum(a.mood for a in living) / len(living)
        min_mood = min(a.mood for a in living)
        print(f"  Hunger avg: {avg_hunger:.2f}  max: {max_hunger:.2f}  |  Energy avg: {avg_energy:.2f}  min: {min_energy:.2f}")
        print(f"  Health avg: {avg_health:.2f}  min: {min_health:.2f}  |  Mood avg: {avg_mood:.2f}  min: {min_mood:.2f}")

    # Colony skill summary — show what capabilities the colony has
    if living and tick % (every * 3) == 0:  # less frequent, more detail
        from colony.agent import SKILLS
        print(f"  Colony skills (best agent):")
        for skill in SKILLS:
            best_agent = max(living, key=lambda a: a.skills.get(skill, 0.0))
            best_val = best_agent.skills.get(skill, 0.0)
            avg_val = sum(a.skills.get(skill, 0.0) for a in living) / len(living)
            print(f"    {skill:<10} best: {best_agent.name} ({best_val:.1f})  avg: {avg_val:.1f}")

    # Factions
    agents_map = colony.agents_map
    if colony.factions:
        print(f"  Factions ({len(colony.factions)}):")
        for f in colony.factions:
            centroid = f.virtue_centroid(agents_map)
            dominant_axis = max(centroid.items(), key=lambda x: abs(x[1]))
            sign = "+" if dominant_axis[1] > 0 else "-"
            leader_str = f" led by {f.leader}" if f.leader else ""
            print(
                f"    [{f.id}] {len(f.members)} members, "
                f"coh={f.coherence:.2f}, "
                f"leans {dominant_axis[0][:12]}={sign}"
                f"{leader_str}"
            )
    else:
        unaligned = sum(1 for a in colony.population if a.faction_id is None and a.alive)
        print(f"  No factions. {unaligned} unaligned agents.")

    # Most active agents
    movers = sorted(
        [a for a in colony.population if a.alive],
        key=lambda a: sum(abs(v) for v in a.satisfaction_momentum.values()),
        reverse=True,
    )[:5]
    if movers and tick > 0:
        print(f"  Most active:")
        for a in movers:
            sat_parts = [f"{k[:3]}:{v:+.2f}" for k, v in a.satisfaction.items()]
            faction_str = f" [{a.faction_id}]" if a.faction_id else ""
            skill_str = f" ({a.best_skill()[0][:3]}:{a.best_skill()[1]:.0f})"
            health_str = f" hp={a.health:.2f}" if a.health < 1.0 else ""
            print(f"    {a.name:<14} {a.role or 'none':<9}{skill_str} {' '.join(sat_parts)}{faction_str}{health_str}")

    # Events since last log
    if colony.event_log:
        # Filter events based on level and hide list
        filtered = []
        for event in colony.event_log:
            # Skip explicitly hidden events
            if event.kind in hide:
                continue
            # In drama mode, skip routine events
            if level == "drama" and event.kind in ROUTINE_EVENTS:
                continue
            filtered.append(event)

        if filtered:
            if level == "drama":
                # In drama mode, show all filtered events (they're all interesting)
                print(f"  Drama ({len(filtered)} events):")
                for event in filtered[-20:]:
                    marker = "★" if event.kind in DRAMA_EVENTS else " "
                    print(f"   {marker} t{event.tick}: {event.source} — {event.kind} {event.detail}")
                if len(filtered) > 20:
                    print(f"    ... and {len(filtered) - 20} more")
            elif level == "all":
                # Show everything
                print(f"  Events ({len(colony.event_log)} total):")
                for event in colony.event_log:
                    if event.kind not in hide:
                        print(f"    t{event.tick}: {event.source} — {event.kind} {event.detail}")
            else:
                # Normal mode: show last 12 filtered events
                print(f"  Events ({len(filtered)}):")
                for event in filtered[-12:]:
                    print(f"    t{event.tick}: {event.source} — {event.kind} {event.detail}")
                if len(filtered) > 12:
                    print(f"    ... and {len(filtered) - 12} more")
        elif level != "minimal":
            # Show count of hidden events
            print(f"  Events: {len(colony.event_log)} (all routine/hidden)")

        colony.event_log.clear()
