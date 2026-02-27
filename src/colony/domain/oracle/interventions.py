"""Intervention application and cost calculation.

Costs are calculated by simulating the intervention's impact on the evaluation
landscape. Big shifts = expensive. Subtle nudges = cheap.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from colony.domain.entities import AXES
from colony.domain.systems.evaluation import evaluate, build_immediate_context, build_regime_context

from .types import (
    Intervention,
    InterventionKind,
    InterventionScope,
    Modifier,
    OracleState,
)

if TYPE_CHECKING:
    from colony.domain.entities import Agent, Colony
    from colony.domain.entities.graph import SocialGraph


# Base costs by intervention kind (before impact multiplier)
BASE_COSTS: dict[InterventionKind, int] = {
    # Subtle
    InterventionKind.WHISPER: 5,
    InterventionKind.VISION: 8,
    InterventionKind.DOUBT: 6,
    InterventionKind.INSPIRE: 5,
    # Moderate
    InterventionKind.NUDGE_TRUST: 12,
    InterventionKind.NUDGE_VIRTUE: 15,
    InterventionKind.REVEAL_TRUTH: 10,
    InterventionKind.RECONCILE: 18,
    # Blunt
    InterventionKind.CAUSE_EVENT: 30,
    InterventionKind.SMITE: 50,
    InterventionKind.MIRACLE: 40,
}

# Scope multipliers
SCOPE_MULTIPLIERS: dict[InterventionScope, float] = {
    InterventionScope.INDIVIDUAL: 1.0,
    InterventionScope.RELATIONSHIP: 1.5,
    InterventionScope.FACTION: 3.0,
    InterventionScope.COLONY: 5.0,
}


def calculate_cost(
    intervention: Intervention,
    colony: Colony,
    oracle: OracleState,
) -> int:
    """Calculate intervention cost based on base + scope + impact + belief.

    The impact component uses the eval function to measure how much
    the intervention would shift satisfaction across affected agents.
    Believers are cheaper to influence (40-60% of base cost).
    """
    from .belief import intervention_cost_multiplier

    base = BASE_COSTS.get(intervention.kind, 10)
    scope_mult = SCOPE_MULTIPLIERS.get(intervention.scope, 1.0)

    # Estimate impact by measuring satisfaction delta
    impact = _estimate_impact(intervention, colony)
    impact_mult = 1.0 + abs(impact) * 2.0  # bigger shifts cost more

    # Belief discount: believers are cheaper to influence
    belief_mult = 1.0
    if intervention.scope == InterventionScope.INDIVIDUAL:
        belief_mult = intervention_cost_multiplier(intervention.target, oracle.belief)

    cost = int(base * scope_mult * impact_mult * belief_mult)

    # Discounts for unlocked powers (future tech tree)
    if f"{intervention.kind.value}_discount" in oracle.unlocked:
        cost = int(cost * 0.7)

    return max(1, cost)


def _estimate_impact(intervention: Intervention, colony: Colony) -> float:
    """Estimate satisfaction delta from intervention without applying it.

    This is a simplified estimate - actual impact may differ due to
    cascading effects, but it gives a reasonable cost basis.
    """
    agents_map = colony.agents_map
    target = agents_map.get(intervention.target)

    if intervention.kind == InterventionKind.WHISPER:
        if not target:
            return 0.0
        # Whisper shifts a virtue temporarily - estimate regime satisfaction change
        axis = intervention.params.get("axis", "trust_radius")
        delta = intervention.params.get("delta", 0.1)
        # Measure current vs hypothetical satisfaction
        ctx = build_regime_context(target, colony)
        current_sat = evaluate(target, ctx)
        # Simulate virtue shift
        old_val = target.virtues.get(axis, 0.0)
        shifted = {**target.virtues, axis: max(-1, min(1, old_val + delta))}
        shifted_sat = evaluate(shifted, ctx)
        return shifted_sat - current_sat

    elif intervention.kind == InterventionKind.NUDGE_TRUST:
        if not target:
            return 0.0
        other_name = intervention.params.get("other")
        delta = intervention.params.get("delta", 0.2)
        # Trust changes affect social satisfaction
        return abs(delta) * 0.3  # rough estimate

    elif intervention.kind == InterventionKind.INSPIRE:
        if not target:
            return 0.0
        # Inspire boosts mood/energy - affects immediate satisfaction
        return 0.15  # modest positive impact

    elif intervention.kind == InterventionKind.DOUBT:
        if not target:
            return 0.0
        # Doubt reduces trust - negative social impact
        return -0.2

    elif intervention.kind in (InterventionKind.SMITE, InterventionKind.CAUSE_EVENT):
        # Blunt interventions have large impacts
        return -0.5

    elif intervention.kind == InterventionKind.MIRACLE:
        return 0.4

    elif intervention.kind == InterventionKind.RECONCILE:
        if not target:
            return 0.0
        about = intervention.params.get("about")
        # Find matching grievances
        grievances = [c for c in target.concerns if c.kind == "grievance" and (about is None or c.target == about)]
        if not grievances:
            return 0.0
        # Impact proportional to grievance magnitude
        return sum(g.magnitude for g in grievances) * 0.3

    return 0.1  # default small impact


def apply_intervention(
    intervention: Intervention,
    colony: Colony,
    oracle: OracleState,
    graph: SocialGraph | None = None,
) -> list[Modifier]:
    """Apply an intervention, creating modifiers and direct effects.

    Returns the modifiers created. The caller should add these to
    oracle.active_modifiers.
    """
    agents_map = colony.agents_map
    modifiers: list[Modifier] = []

    if intervention.kind == InterventionKind.WHISPER:
        target = agents_map.get(intervention.target)
        if target:
            axis = intervention.params.get("axis", "trust_radius")
            delta = intervention.params.get("delta", 0.1)
            duration = intervention.params.get("duration", 50)
            mod = Modifier(
                target=intervention.target,
                axis=axis,
                delta=delta,
                duration=duration,
                created_tick=colony.tick,
                source=f"whisper:{axis}",
            )
            modifiers.append(mod)
            # Mark agent for re-evaluation
            target.dirty_contexts.update({"regime", "social", "factional"})

    elif intervention.kind == InterventionKind.DOUBT:
        target = agents_map.get(intervention.target)
        about = intervention.params.get("about")  # who to doubt
        if target and about:
            delta = intervention.params.get("delta", -0.2)
            # Direct trust reduction
            old_trust = target.relationships.get(about, 0.0)
            target.relationships[about] = max(-1.0, old_trust + delta)
            target.dirty_contexts.update({"social", "regime"})
            # Create a modifier to continue the doubt
            mod = Modifier(
                target=intervention.target,
                axis=None,  # affects relationship, not virtue
                delta=delta * 0.5,  # ongoing doubt is weaker
                duration=30,
                created_tick=colony.tick,
                source=f"doubt:{about}",
            )
            modifiers.append(mod)

    elif intervention.kind == InterventionKind.INSPIRE:
        target = agents_map.get(intervention.target)
        if target:
            boost = intervention.params.get("boost", 0.2)
            target.mood = min(1.0, target.mood + boost)
            target.energy = min(1.0, target.energy + boost * 0.5)
            target.dirty_contexts.add("immediate")
            # Temporary stability boost
            mod = Modifier(
                target=intervention.target,
                axis="stability_neuroticism",
                delta=0.2,
                duration=30,
                created_tick=colony.tick,
                source="inspire",
            )
            modifiers.append(mod)

    elif intervention.kind == InterventionKind.NUDGE_TRUST:
        target = agents_map.get(intervention.target)
        other_name = intervention.params.get("other")
        other = agents_map.get(other_name) if other_name else None
        if target and other:
            delta = intervention.params.get("delta", 0.2)
            old_trust = target.relationships.get(other_name, 0.0)
            target.relationships[other_name] = max(-1.0, min(1.0, old_trust + delta))
            target.dirty_contexts.update({"social", "factional"})
            # Reciprocal effect (weaker)
            if intervention.params.get("reciprocal", True):
                old_recip = other.relationships.get(intervention.target, 0.0)
                other.relationships[intervention.target] = max(-1.0, min(1.0, old_recip + delta * 0.3))
                other.dirty_contexts.add("social")

    elif intervention.kind == InterventionKind.NUDGE_VIRTUE:
        target = agents_map.get(intervention.target)
        if target:
            axis = intervention.params.get("axis", "ambition")
            delta = intervention.params.get("delta", 0.15)
            duration = intervention.params.get("duration", 100)
            mod = Modifier(
                target=intervention.target,
                axis=axis,
                delta=delta,
                duration=duration,
                created_tick=colony.tick,
                source=f"nudge_virtue:{axis}",
            )
            modifiers.append(mod)
            target.dirty_contexts.update({"regime", "positional", "factional"})

    elif intervention.kind == InterventionKind.RECONCILE:
        target = agents_map.get(intervention.target)
        if target:
            about = intervention.params.get("about")  # who the grievance is against (None = all)
            reduction = intervention.params.get("reduction", 0.6)  # how much to reduce magnitude
            removed = []
            kept = []
            for concern in target.concerns:
                if concern.kind == "grievance" and (about is None or concern.target == about):
                    concern.magnitude *= (1.0 - reduction)
                    if concern.magnitude < 0.1:
                        removed.append(concern)
                    else:
                        kept.append(concern)
                else:
                    kept.append(concern)
            target.concerns = kept
            target.dirty_contexts.update({"regime", "social"})
            # Log for feedback
            intervention.params["grievances_reduced"] = len(kept) - len([c for c in kept if c.kind != "grievance"])
            intervention.params["grievances_removed"] = len(removed)

    elif intervention.kind == InterventionKind.SMITE:
        target = agents_map.get(intervention.target)
        if target:
            damage = intervention.params.get("damage", 0.5)
            target.health = max(0.0, target.health - damage)
            target.dirty_contexts.update({"immediate", "regime"})
            # Witnesses get concerns
            from colony.domain.entities import Concern, HORIZON_MEDIUM
            for agent in colony.population:
                if agent.alive and agent.name != target.name:
                    rel = agent.relationships.get(target.name, 0.0)
                    if rel > 0.2:
                        agent.concerns.append(Concern(
                            kind="threat",
                            target=None,  # divine threat
                            magnitude=0.5,
                            created_tick=colony.tick,
                            horizon=HORIZON_MEDIUM,
                            source_event="divine_smite",
                        ))

    elif intervention.kind == InterventionKind.MIRACLE:
        target = agents_map.get(intervention.target)
        if target:
            heal = intervention.params.get("heal", 0.5)
            food = intervention.params.get("food", 1.0)
            target.health = min(1.0, target.health + heal)
            target.hunger = max(0.0, target.hunger - 0.3)
            target.pools["food"] = target.pools.get("food", 0.0) + food
            target.dirty_contexts.update({"immediate"})
            # Gratitude concern toward... the divine?
            from colony.domain.entities import Concern, HORIZON_MEDIUM
            target.concerns.append(Concern(
                kind="gratitude",
                target=None,  # divine gratitude
                magnitude=0.6,
                created_tick=colony.tick,
                horizon=HORIZON_MEDIUM,
                source_event="divine_miracle",
            ))

    intervention.applied = True
    intervention.modifiers_created = modifiers
    return modifiers


def get_effective_virtues(agent: Agent, modifiers: list[Modifier], current_tick: int) -> dict[str, float]:
    """Get agent's virtues with active modifiers applied.

    This is used by the evaluation system to factor in divine influence.
    """
    virtues = dict(agent.virtues)

    for mod in modifiers:
        if mod.target != agent.name:
            continue
        if mod.axis is None:
            continue
        if mod.axis not in AXES:
            continue

        strength = mod.strength(current_tick)
        virtues[mod.axis] = max(-1.0, min(1.0, virtues[mod.axis] + strength))

    return virtues
