"""Colony forking and preview simulation.

Fork creates a deep copy of colony state. Preview runs the simulation
forward on the fork without affecting the real state.
"""

from __future__ import annotations

import copy
import random
from dataclasses import replace
from typing import TYPE_CHECKING

from .types import PreviewResult

if TYPE_CHECKING:
    from colony.domain.entities import Colony
    from colony.domain.entities.graph import SocialGraph
    from colony.config import GameConfig
    from .types import OracleState


def fork_colony(colony: Colony) -> Colony:
    """Create a deep copy of colony state for preview simulation.

    All agents, factions, pools, and event log are copied.
    The fork can be mutated without affecting the original.
    """
    return copy.deepcopy(colony)


def fork_graph(graph: SocialGraph) -> SocialGraph:
    """Create a deep copy of the social graph."""
    return copy.deepcopy(graph)


def preview(
    colony: Colony,
    graph: SocialGraph,
    ticks: int = 50,
    seed: int | None = None,
    config: GameConfig | None = None,
    oracle: "OracleState | None" = None,
) -> PreviewResult:
    """Run simulation forward on a fork, return summary of outcomes.

    This is the "see the future" mechanic. The player can see what
    happens if they do nothing, then decide where to intervene.

    If oracle is provided, its active_modifiers will be applied during
    evaluation so interventions affect the simulation.
    """
    from colony.domain.simulation import _tick, produce
    from .interventions import get_effective_virtues

    # Fork state
    forked_colony = fork_colony(colony)
    forked_graph = fork_graph(graph)

    start_tick = colony.tick
    result = PreviewResult(
        start_tick=start_tick,
        end_tick=start_tick + ticks,
    )

    # Track starting state for deltas
    start_pop = len(forked_colony.population)
    start_food = forked_colony.food
    start_satisfaction = _avg_satisfaction(forked_colony)
    start_leader = forked_colony.leader

    if config is None:
        from colony.config import DEFAULT
        config = DEFAULT

    rng = random.Random(seed if seed is not None else colony.tick)
    event_log_start = len(forked_colony.event_log)
    modifiers = oracle.active_modifiers if oracle else []

    for t in range(ticks):
        tick = start_tick + t + 1
        forked_colony.tick = tick
        old_leader = forked_colony.leader

        if not forked_colony.population:
            break

        # Apply oracle modifiers during tick
        original_virtues: dict[str, dict[str, float]] = {}
        if modifiers:
            for agent in forked_colony.population:
                original_virtues[agent.name] = dict(agent.virtues)
                agent.virtues = get_effective_virtues(agent, modifiers, tick)

        try:
            _tick(forked_colony, forked_graph, rng, config)
        finally:
            # Restore original virtues
            for name, virtues in original_virtues.items():
                agent = forked_colony.agents_map.get(name)
                if agent:
                    agent.virtues = virtues

        produce(forked_colony, config.economy)

        # Track leader changes and coups from new events
        new_leader = forked_colony.leader
        for ev in forked_colony.event_log[event_log_start:]:
            if ev.tick != tick:
                continue
            if ev.kind == "election_won":
                result.leader_changes.append((tick, old_leader or "none", new_leader or "none"))
            if ev.kind == "coup_success":
                result.coups.append((tick, ev.source))
                result.leader_changes.append((tick, old_leader or "none", new_leader or "none"))
            if "death" in ev.kind:
                result.deaths.append((tick, ev.source))
            if ev.kind == "execution":
                result.deaths.append((tick, ev.detail.split()[-1]))  # "Agent_00 executes Agent_03" -> Agent_03
            if ev.kind == "raid_repelled":
                result.raids.append((tick, True))
            if ev.kind == "raid_breached":
                result.raids.append((tick, False))

        event_log_start = len(forked_colony.event_log)

    # Calculate deltas
    end_satisfaction = _avg_satisfaction(forked_colony)
    result.avg_satisfaction_delta = end_satisfaction - start_satisfaction
    result.food_delta = forked_colony.food - start_food
    result.population_delta = len(forked_colony.population) - start_pop
    result.final_state = forked_colony

    return result


def _avg_satisfaction(colony: Colony) -> float:
    """Average overall satisfaction across living agents."""
    living = [a for a in colony.population if a.alive]
    if not living:
        return 0.0
    return sum(a.overall_satisfaction for a in living) / len(living)


def compare_futures(
    colony: Colony,
    graph: SocialGraph,
    intervention: "Intervention | None",
    ticks: int = 50,
    seed: int | None = None,
    config: GameConfig | None = None,
) -> tuple[PreviewResult, PreviewResult]:
    """Compare future with and without an intervention.

    Returns (baseline_future, intervention_future).
    """
    from .interventions import apply_intervention
    from .types import OracleState

    # Baseline - no intervention
    baseline = preview(colony, graph, ticks, seed, config)

    if intervention is None:
        return baseline, baseline

    # With intervention - fork, apply, then preview
    forked_colony = fork_colony(colony)
    forked_graph = fork_graph(graph)

    # Apply intervention to fork - modifiers go into the oracle
    intervention_oracle = OracleState()
    mods = apply_intervention(intervention, forked_colony, intervention_oracle, forked_graph)
    intervention_oracle.active_modifiers.extend(mods)

    # Preview from the intervened state with modifiers active
    with_intervention = preview(forked_colony, forked_graph, ticks, seed, config, oracle=intervention_oracle)

    return baseline, with_intervention
