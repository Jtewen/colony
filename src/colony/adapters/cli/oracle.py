"""Interactive oracle CLI — preview futures and make interventions."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from colony.domain.oracle import (
    OracleState,
    Intervention,
    InterventionKind,
    InterventionScope,
    preview,
    compare_futures,
    apply_intervention,
    calculate_cost,
    answer_prayer,
)

if TYPE_CHECKING:
    from colony.domain.entities import Colony
    from colony.domain.entities.graph import SocialGraph
    from colony.config import GameConfig


def print_oracle_status(oracle: OracleState, colony: Colony) -> None:
    """Print current oracle state including belief/prayer info."""
    print(f"\n{'='*60}")
    print(f"ORACLE STATUS  |  Points: {oracle.points}/{oracle.points_max}  |  Tick: {colony.tick}")
    print(f"{'='*60}")

    # Belief summary
    belief = oracle.belief
    believers = belief.believers()
    devout = belief.devout()
    regen = belief.point_regen() if belief.artifact_discovered else oracle.regen_per_tick
    artifact_status = f"discovered by {belief.artifact_discoverer}" if belief.artifact_discovered else "undiscovered"
    print(f"Artifact: {artifact_status}")
    print(f"Faith: {len(believers)} believers, {len(devout)} devout | Regen: {regen:.1f}/tick")

    # Pending prayers summary
    if belief.pending_prayers:
        print(f"Prayers: {len(belief.pending_prayers)} pending (use 'prayers' for details)")

    # Active modifiers
    print(f"Modifiers: {len(oracle.active_modifiers)} active")
    for mod in oracle.active_modifiers[:3]:
        remaining = mod.duration - (colony.tick - mod.created_tick)
        print(f"  - {mod.target}: {mod.source} ({remaining} ticks left)")
    if len(oracle.active_modifiers) > 3:
        print(f"  ... and {len(oracle.active_modifiers) - 3} more")


def print_prayers(oracle: OracleState, colony: Colony) -> None:
    """Print pending prayers with details."""
    prayers = oracle.belief.pending_prayers
    if not prayers:
        print("\n--- NO PENDING PRAYERS ---")
        print("Waiting for artifact discovery or believers to pray...")
        return

    print(f"\n--- PENDING PRAYERS ({len(prayers)}) ---")
    for i, prayer in enumerate(prayers[:10], 1):
        age = colony.tick - prayer.tick_created
        intensity_bar = "#" * int(prayer.intensity * 5)
        target_info = f" re: {prayer.target}" if prayer.target else ""
        print(f"  {i}. [{prayer.type.value:10}] {prayer.agent}{target_info}")
        print(f"     \"{prayer.detail}\" (intensity: {intensity_bar} waiting: {age}t)")
    if len(prayers) > 10:
        print(f"  ... and {len(prayers) - 10} more")
    print("\nUse 'answer <#>' to answer a prayer and gain faith + points")


def print_believers(oracle: OracleState, colony: Colony) -> None:
    """Print faith levels for all known agents."""
    belief = oracle.belief
    agents_with_belief = sorted(
        [(name, belief.get_belief(name)) for name in belief.belief.keys()],
        key=lambda x: -x[1]
    )

    if not agents_with_belief:
        print("\n--- NO BELIEVERS YET ---")
        print("Waiting for artifact discovery...")
        return

    print(f"\n--- FAITH LEVELS ({len(agents_with_belief)} agents) ---")
    for name, faith in agents_with_belief[:15]:
        if faith >= 0.9:
            level = "DEVOUT"
        elif faith >= 0.6:
            level = "believer"
        elif faith >= 0.3:
            level = "curious"
        else:
            level = "skeptic"
        faith_bar = "#" * int(faith * 10)
        cost_mult = 0.4 if faith >= 0.9 else 0.6 if faith >= 0.6 else 0.8 if faith >= 0.3 else 1.0
        print(f"  {name}: {faith:.2f} [{level:8}] {faith_bar:10} (cost: {cost_mult:.0%})")
    if len(agents_with_belief) > 15:
        print(f"  ... and {len(agents_with_belief) - 15} more")


def print_preview(result, label: str = "PREVIEW") -> None:
    """Print a preview result summary."""
    print(f"\n--- {label} ({result.end_tick - result.start_tick} ticks) ---")
    print(f"Deaths: {result.deaths if result.deaths else 'none'}")
    print(f"Leader changes: {len(result.leader_changes)}")
    for tick, old, new in result.leader_changes[:3]:
        print(f"  t{tick}: {old} -> {new}")
    print(f"Coups: {len(result.coups)}")
    print(f"Raids: {len(result.raids)} ({sum(1 for _, r in result.raids if r)} repelled)")
    print(f"Satisfaction delta: {result.avg_satisfaction_delta:+.3f}")
    print(f"Food delta: {result.food_delta:+.1f}")
    print(f"Population delta: {result.population_delta:+d}")


def print_agents(colony: Colony, limit: int = 10) -> None:
    """Print agent summary for targeting."""
    print(f"\n--- AGENTS ({len(colony.population)} total) ---")
    agents = sorted(colony.population, key=lambda a: -a.overall_satisfaction)
    for i, agent in enumerate(agents[:limit]):
        leader_mark = " [L]" if agent.name == colony.leader else ""
        faction = colony.faction_of(agent.name)
        faction_mark = f" ({faction.id})" if faction else ""
        sat = agent.overall_satisfaction
        print(f"  {agent.name}{leader_mark}{faction_mark}: sat={sat:+.2f} mood={agent.mood:.2f} role={agent.role}")
    if len(agents) > limit:
        print(f"  ... and {len(agents) - limit} more")


def print_intervention_menu() -> None:
    """Print available interventions."""
    print("\n--- INTERVENTIONS ---")
    print("  whisper <agent> <axis> <delta>  - nudge a virtue temporarily")
    print("  doubt <agent> <about>           - reduce trust in someone")
    print("  inspire <agent>                 - boost mood/energy")
    print("  nudge_trust <agent> <other> <delta> - shift relationship")
    print("  smite <agent>                   - damage an agent")
    print("  miracle <agent>                 - heal and feed")
    print("\n--- BELIEF/PRAYER ---")
    print("  prayers            - show pending prayers from believers")
    print("  believers          - show faith levels (affects intervention cost)")
    print("  answer <#>         - answer a prayer (gain faith + points)")
    print("\n--- COMMANDS ---")
    print("  preview [ticks]    - see the future")
    print("  compare <int_num>  - compare baseline vs intervention")
    print("  agents             - list agents")
    print("  status             - oracle status")
    print("  apply <int_num>    - apply a planned intervention")
    print("  continue           - advance simulation")
    print("  quit               - exit oracle mode")


def parse_intervention(parts: list[str], colony: Colony) -> Intervention | None:
    """Parse an intervention command."""
    if not parts:
        return None

    cmd = parts[0].lower()

    if cmd == "whisper" and len(parts) >= 4:
        return Intervention(
            kind=InterventionKind.WHISPER,
            scope=InterventionScope.INDIVIDUAL,
            target=parts[1],
            params={"axis": parts[2], "delta": float(parts[3])},
        )

    elif cmd == "doubt" and len(parts) >= 3:
        return Intervention(
            kind=InterventionKind.DOUBT,
            scope=InterventionScope.INDIVIDUAL,
            target=parts[1],
            params={"about": parts[2], "delta": -0.3},
        )

    elif cmd == "inspire" and len(parts) >= 2:
        return Intervention(
            kind=InterventionKind.INSPIRE,
            scope=InterventionScope.INDIVIDUAL,
            target=parts[1],
            params={"boost": 0.2},
        )

    elif cmd == "nudge_trust" and len(parts) >= 4:
        return Intervention(
            kind=InterventionKind.NUDGE_TRUST,
            scope=InterventionScope.RELATIONSHIP,
            target=parts[1],
            params={"other": parts[2], "delta": float(parts[3])},
        )

    elif cmd == "smite" and len(parts) >= 2:
        return Intervention(
            kind=InterventionKind.SMITE,
            scope=InterventionScope.INDIVIDUAL,
            target=parts[1],
            params={"damage": 0.5},
        )

    elif cmd == "miracle" and len(parts) >= 2:
        return Intervention(
            kind=InterventionKind.MIRACLE,
            scope=InterventionScope.INDIVIDUAL,
            target=parts[1],
            params={"heal": 0.5, "food": 1.0},
        )

    return None


def oracle_repl(
    colony: Colony,
    graph: SocialGraph,
    oracle: OracleState,
    config: GameConfig | None = None,
) -> str:
    """Interactive oracle REPL. Returns 'continue' or 'quit'."""
    planned_interventions: list[Intervention] = []

    print_oracle_status(oracle, colony)
    print_intervention_menu()

    while True:
        try:
            line = input("\noracle> ").strip()
        except (EOFError, KeyboardInterrupt):
            return "quit"

        if not line:
            continue

        parts = line.split()
        cmd = parts[0].lower()

        if cmd == "quit" or cmd == "q":
            return "quit"

        elif cmd == "continue" or cmd == "c":
            return "continue"

        elif cmd == "status" or cmd == "s":
            print_oracle_status(oracle, colony)

        elif cmd == "agents" or cmd == "a":
            print_agents(colony)

        elif cmd == "help" or cmd == "h":
            print_intervention_menu()

        elif cmd == "prayers" or cmd == "pr":
            print_prayers(oracle, colony)

        elif cmd == "believers" or cmd == "b":
            print_believers(oracle, colony)

        elif cmd == "answer" and len(parts) > 1:
            try:
                idx = int(parts[1]) - 1
                prayers = oracle.belief.pending_prayers
                if 0 <= idx < len(prayers):
                    prayer = prayers[idx]
                    faith_delta, point_bonus = answer_prayer(prayer, oracle.belief, success=True)
                    oracle.points = min(oracle.points_max, oracle.points + int(point_bonus))
                    print(f"Prayer answered!")
                    print(f"  {prayer.agent}'s faith: +{faith_delta:.2f}")
                    print(f"  Points gained: +{int(point_bonus)}")
                    new_faith = oracle.belief.get_belief(prayer.agent)
                    level = "devout" if new_faith >= 0.9 else "believer" if new_faith >= 0.6 else "curious"
                    print(f"  {prayer.agent} is now {level} (faith: {new_faith:.2f})")
                else:
                    print(f"Prayer #{idx + 1} not found. Use 'prayers' to see pending prayers.")
            except ValueError:
                print("Usage: answer <prayer_number>")

        elif cmd == "preview" or cmd == "p":
            ticks = int(parts[1]) if len(parts) > 1 else 50
            print(f"\nPreviewing {ticks} ticks into the future...")
            result = preview(colony, graph, ticks=ticks, seed=colony.tick, config=config)
            print_preview(result)

        elif cmd == "compare" and len(parts) > 1:
            idx = int(parts[1]) - 1
            if 0 <= idx < len(planned_interventions):
                intervention = planned_interventions[idx]
                ticks = int(parts[2]) if len(parts) > 2 else 50
                print(f"\nComparing futures ({ticks} ticks)...")
                baseline, with_int = compare_futures(
                    colony, graph, intervention, ticks=ticks, seed=colony.tick, config=config
                )
                print_preview(baseline, "BASELINE (do nothing)")
                print_preview(with_int, "WITH INTERVENTION")
                delta = with_int.avg_satisfaction_delta - baseline.avg_satisfaction_delta
                print(f"\nNet impact: {delta:+.3f} satisfaction")
            else:
                print(f"No intervention #{idx + 1}")

        elif cmd == "apply" and len(parts) > 1:
            idx = int(parts[1]) - 1
            if 0 <= idx < len(planned_interventions):
                intervention = planned_interventions[idx]
                cost = calculate_cost(intervention, colony, oracle)
                if oracle.spend(cost):
                    mods = apply_intervention(intervention, colony, oracle, graph)
                    oracle.active_modifiers.extend(mods)
                    oracle.interventions.append(intervention)
                    print(f"Applied! Spent {cost} points. {len(mods)} modifiers active.")
                    planned_interventions.pop(idx)
                else:
                    print(f"Can't afford {cost} points (have {oracle.points})")
            else:
                print(f"No intervention #{idx + 1}")

        elif cmd == "plan":
            print("\n--- PLANNED INTERVENTIONS ---")
            for i, intv in enumerate(planned_interventions):
                cost = calculate_cost(intv, colony, oracle)
                print(f"  {i + 1}. {intv.kind.value} on {intv.target} - {cost} pts")

        else:
            # Try to parse as intervention
            intervention = parse_intervention(parts, colony)
            if intervention:
                cost = calculate_cost(intervention, colony, oracle)
                print(f"Planned: {intervention.kind.value} on {intervention.target}")
                print(f"Cost: {cost} points (you have {oracle.points})")
                planned_interventions.append(intervention)
                print(f"Use 'compare {len(planned_interventions)}' to see impact, 'apply {len(planned_interventions)}' to execute")
            else:
                print(f"Unknown command: {cmd}")
                print("Type 'help' for commands")
