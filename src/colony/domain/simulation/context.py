"""Context building and satisfaction update."""

from __future__ import annotations

from typing import TYPE_CHECKING

from colony.domain.systems.evaluation import (
    Context,
    build_factional_context,
    build_immediate_context,
    build_positional_context,
    build_regime_context,
    build_social_context,
    evaluate,
)

if TYPE_CHECKING:
    from colony.domain.entities import Agent, Colony
    from colony.domain.entities.graph import SocialGraph

# Satisfaction inertia — how much old value persists
INERTIA = 0.5


def update_satisfaction(agent: Agent, ctx_kind: str, new_value: float, inertia: float = INERTIA) -> float:
    """Move satisfaction toward new_value with inertia. Returns delta."""
    old = agent.satisfaction[ctx_kind]
    agent.satisfaction[ctx_kind] = inertia * old + (1 - inertia) * new_value
    delta = agent.satisfaction[ctx_kind] - old
    agent.satisfaction_momentum[ctx_kind] = delta
    return delta


def build_context(ctx_kind: str, agent: Agent, colony: Colony, graph: SocialGraph) -> Context:
    """Build the appropriate context for re-evaluation."""
    if ctx_kind == "immediate":
        return build_immediate_context(agent, colony)
    elif ctx_kind == "regime":
        return build_regime_context(agent, colony)
    elif ctx_kind == "positional":
        return build_positional_context(agent, agent.role or "gather", colony)
    elif ctx_kind == "factional":
        faction = colony.faction_of(agent.name)
        if faction:
            return build_factional_context(agent, faction, colony)
        # Evaluate best available faction
        best_ctx = None
        best_score = -2.0
        for f in colony.factions:
            ctx = build_factional_context(agent, f, colony)
            score = evaluate(agent, ctx)
            if score > best_score:
                best_score = score
                best_ctx = ctx
        if best_ctx:
            return best_ctx
        # No factions exist — return neutral
        return Context(kind="factional", stakes={a: 0.5 for a in agent.virtues}, situation={a: 0.0 for a in agent.virtues})
    elif ctx_kind == "social":
        # Average across known contacts
        neighbors = graph.neighbors(agent.name)
        if not neighbors:
            return Context(kind="social", stakes={a: 0.5 for a in agent.virtues}, situation={a: 0.0 for a in agent.virtues})
        agents_map = colony.agents_map
        avg_situation: dict[str, float] = {a: 0.0 for a in agent.virtues}
        count = 0
        for n_name in neighbors:
            if n_name in agents_map:
                ctx = build_social_context(agent, agents_map[n_name], graph)
                for axis in avg_situation:
                    avg_situation[axis] += ctx.situation.get(axis, 0.0)
                count += 1
        if count > 0:
            for axis in avg_situation:
                avg_situation[axis] /= count
        return Context(kind="social", stakes=build_social_context(agent, agent, graph).stakes, situation=avg_situation)
    raise ValueError(f"Unknown context kind: {ctx_kind}")
