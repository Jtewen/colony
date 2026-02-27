"""Simulation loop — the main tick cycle, action selection, event propagation."""

from __future__ import annotations

import argparse
import random
from typing import TYPE_CHECKING

from colony.agent import AXES, CONTEXT_KINDS, Agent, Concern, create_agent, HORIZON_SHORT, HORIZON_MEDIUM
from colony.combat import check_mental_breaks, resolve_raid
from colony.economy import advance_needs, distribute_resources, produce, remove_dead
from colony.evaluate import (
    Context,
    bleed_material_into_regime,
    build_factional_context,
    build_immediate_context,
    build_positional_context,
    build_regime_context,
    build_social_context,
    evaluate,
    evaluate_concern_actions,
    get_active_concerns,
)
from colony.graph import SocialGraph, bootstrap_relationships
from colony.info import (
    conduct_conversation, detect_contradiction,
    distort_info, observe_public_stance, update_belief, update_disclosed_stances,
    update_stance_from_action, have_conversation, share_witnessed_event, Message,
)
from colony.log import log_tick
from colony.player import (
    Player, Directive, create_player, decay_awe, refresh_awe,
    execute_directives, psi_vision, faction_reports, log_player_state,
    PSI_VISION_INTERVAL,
)
from colony.politics import (
    attempt_coup, elect_initial_leader, hold_election,
    tick_faction_strategies, leader_actions, update_factions, update_policy,
)
from colony.trade import attempt_trade, attempt_debt_calls
from colony.types import Colony, Event, Faction, Policy

if TYPE_CHECKING:
    from colony.config import GameConfig

# ---------------------------------------------------------------------------
# Backward-compat constants (use config instead)
# ---------------------------------------------------------------------------

INERTIA = 0.5
ACTION_THRESHOLD = 0.06
FACTION_CHECK_INTERVAL = 8
INTERACTION_INTERVAL = 2
COUP_CHECK_INTERVAL = 10
RAID_BASE_INTERVAL = 60
RAID_STRENGTH_BASE = 1.5


# ---------------------------------------------------------------------------
# Satisfaction update
# ---------------------------------------------------------------------------


def update_satisfaction(agent: Agent, ctx_kind: str, new_value: float, inertia: float = INERTIA) -> float:
    """Move satisfaction toward new_value with inertia. Returns delta."""
    old = agent.satisfaction[ctx_kind]
    agent.satisfaction[ctx_kind] = inertia * old + (1 - inertia) * new_value
    delta = agent.satisfaction[ctx_kind] - old
    agent.satisfaction_momentum[ctx_kind] = delta
    return delta


# ---------------------------------------------------------------------------
# Context building dispatch
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Action selection and execution
# ---------------------------------------------------------------------------


def choose_action(agent: Agent, ctx_kind: str, colony: Colony, graph: SocialGraph, rng: random.Random) -> Event | None:
    """Pick an action based on which context shifted. Returns an Event or None."""
    if ctx_kind == "immediate":
        return _choose_immediate_action(agent, colony, graph, rng)
    elif ctx_kind == "positional":
        return _choose_job_action(agent, colony, rng)
    elif ctx_kind == "factional":
        return _choose_faction_action(agent, colony, graph, rng)
    elif ctx_kind == "social":
        return _choose_social_action(agent, colony, graph, rng)
    elif ctx_kind == "regime":
        regime_sat = agent.satisfaction.get("regime", 0.0)
        if regime_sat < -0.1:
            agent.dirty_contexts.add("factional")
        if regime_sat < -0.2:
            agent.dirty_contexts.add("positional")
        if regime_sat < -0.3:
            agent.dirty_contexts.add("social")
        return None
    return None


def _choose_immediate_action(agent: Agent, colony: Colony, graph: SocialGraph, rng: random.Random) -> Event | None:
    """Hungry agent decides whether to share or hoard."""
    if agent.hunger < 0.5:
        return None
    share_sit = {"individual_collective": 0.5, "trust_radius": 0.4, "stability_neuroticism": -0.2, "honesty_deception": 0.2, "ambition": 0.1, "openness_rigidity": 0.0}
    hoard_sit = {"individual_collective": -0.5, "trust_radius": -0.3, "stability_neuroticism": 0.3, "honesty_deception": -0.1, "ambition": 0.2, "openness_rigidity": 0.0}
    share_ctx = Context(kind="immediate", stakes=build_immediate_context(agent, colony).stakes, situation=share_sit)
    hoard_ctx = Context(kind="immediate", stakes=build_immediate_context(agent, colony).stakes, situation=hoard_sit)
    share_score = evaluate(agent, share_ctx)
    hoard_score = evaluate(agent, hoard_ctx)
    if share_score > hoard_score:
        return Event(tick=colony.tick, source=agent.name, kind="share_food", context_kind="social", detail="shares food")
    else:
        return Event(tick=colony.tick, source=agent.name, kind="hoard_food", context_kind="social", detail="hoards food")


def _choose_job_action(agent: Agent, colony: Colony, rng: random.Random) -> Event | None:
    """Pick the best job from roles the agent is capable of."""
    best_role = agent.role or "gather"
    best_score = -2.0
    for role in ["gather", "guard", "politick", "doctor"]:
        if not agent.can_do_role(role):
            continue
        ctx = build_positional_context(agent, role, colony)
        score = evaluate(agent, ctx)
        if score > best_score:
            best_score = score
            best_role = role
    if best_role != agent.role:
        old = agent.role
        agent.role = best_role
        return Event(
            tick=colony.tick,
            source=agent.name,
            kind=f"job_change:{best_role}",
            context_kind="positional",
            detail=f"{old} -> {best_role}",
        )
    return None


def _choose_faction_action(agent: Agent, colony: Colony, graph: SocialGraph, rng: random.Random) -> Event | None:
    """Join, leave, or stay in current faction."""
    current = colony.faction_of(agent.name)

    if current:
        if colony.tick - agent.faction_joined_tick < FACTION_CHECK_INTERVAL * 2:
            return None
        ctx = build_factional_context(agent, current, colony)
        stay_score = evaluate(agent, ctx)
        if stay_score < -0.25:
            current.members.remove(agent.name)
            agent.faction_id = None
            agent.faction_joined_tick = -100
            return Event(
                tick=colony.tick,
                source=agent.name,
                kind="faction_leave",
                context_kind="factional",
                detail=f"left {current.id}",
            )
        return None

    # Unaligned — evaluate joining each faction
    best_faction = None
    best_score = 0.1
    for f in colony.factions:
        ctx = build_factional_context(agent, f, colony)
        score = evaluate(agent, ctx)
        if score > best_score:
            best_score = score
            best_faction = f
    if best_faction:
        best_faction.members.append(agent.name)
        agent.faction_id = best_faction.id
        return Event(
            tick=colony.tick,
            source=agent.name,
            kind="faction_join",
            context_kind="factional",
            detail=f"joined {best_faction.id}",
        )
    return None


def _choose_social_action(agent: Agent, colony: Colony, graph: SocialGraph, rng: random.Random) -> Event | None:
    """Social dissatisfaction might cause the agent to re-evaluate relationships."""
    if agent.satisfaction["social"] < -0.2:
        agent.dirty_contexts.add("factional")
    return None


# ---------------------------------------------------------------------------
# Concern-driven actions
# ---------------------------------------------------------------------------


def check_concern_action(
    agent: Agent,
    colony: Colony,
    graph: SocialGraph,
    rng: random.Random,
) -> Event | None:
    """Check if any concern is urgent enough to drive action.

    Returns an event if the agent acts on a concern, None otherwise.
    Concerns compete with global satisfaction — a high-urgency grievance
    can override normal behavior.
    """
    from colony.evaluate import get_active_concerns, build_concern_context

    concerns = get_active_concerns(agent, colony.tick)
    if not concerns:
        return None

    # Check top 2 concerns
    for concern in concerns[:2]:
        urgency = concern.urgency(colony.tick)
        if urgency < 0.05:
            continue

        ctx = build_concern_context(agent, concern, colony)
        score = evaluate(agent, ctx)

        # Concern drives action if urgency is high enough
        # Base threshold is negative (allows slightly negative scores)
        # High urgency lowers threshold further (more likely to act)
        score_threshold = -0.1 - urgency * 0.3
        if score > score_threshold:
            return _execute_concern_action(agent, concern, colony, graph, rng)

    return None


def _execute_concern_action(
    agent: Agent,
    concern,
    colony: Colony,
    graph: SocialGraph,
    rng: random.Random,
) -> Event | None:
    """Execute an action driven by a concern.

    Different concern types lead to different actions:
    - Grievance: spread rumors, refuse cooperation, confront, or plot revenge
    - Gratitude: publicly support, offer help, strengthen alliance
    - Threat: flee, prepare defenses, seek allies
    - Opportunity: position for power, make moves
    """
    from colony.types import Event

    if concern.kind == "grievance":
        return _act_on_grievance(agent, concern, colony, graph, rng)
    elif concern.kind == "gratitude":
        return _act_on_gratitude(agent, concern, colony, rng)
    elif concern.kind == "threat":
        return _act_on_threat(agent, concern, colony, rng)
    elif concern.kind == "opportunity":
        return _act_on_opportunity(agent, concern, colony, rng)
    return None


def _act_on_grievance(
    agent: Agent,
    concern,
    colony: Colony,
    graph: SocialGraph,
    rng: random.Random,
) -> Event | None:
    """Act on a grievance using eval-based action selection."""
    from colony.types import Event

    target_name = concern.target
    if not target_name or target_name == agent.name:
        # No target or self-targeting grievance - remove and skip
        if concern in agent.concerns:
            agent.concerns.remove(concern)
        return None

    agents_map = colony.agents_map
    target = agents_map.get(target_name)
    if not target or not target.alive:
        if concern in agent.concerns:
            agent.concerns.remove(concern)
        return None

    # Evaluate best action using the eval system
    action, score = evaluate_concern_actions(agent, concern, colony)

    # If no action scores positive, fall back to passive response
    if not action or score < -0.3:
        # Still sour the relationship (cold shoulder)
        old_rel = agent.relationships.get(target_name, 0.0)
        agent.relationships[target_name] = max(-1.0, old_rel - 0.05)
        concern.magnitude *= 0.9  # slight relief
        return Event(
            colony.tick, agent.name, "cold_shoulder", "social",
            f"{agent.name} distances from {target_name}"
        )

    # Execute the chosen action
    if action == "gossip":
        return _execute_gossip(agent, target, concern, colony, graph, rng)
    elif action == "denounce":
        return _execute_denounce(agent, target, concern, colony, graph, rng)
    elif action == "ostracize":
        return _execute_ostracize(agent, target, concern, colony)
    elif action == "demand_punishment":
        return _execute_demand_punishment(agent, target, concern, colony)
    elif action == "attack":
        return _execute_attack(agent, target, concern, colony, graph, rng)

    return None


def _execute_gossip(
    agent: Agent, target: Agent, concern, colony: Colony,
    graph: SocialGraph, rng: random.Random
) -> Event | None:
    """Queue gossip about target for next conversations."""
    from colony.types import Event

    # Add to gossip queue - will be sent during conversations
    agent.gossip_queue.append({
        "target": target.name,
        "reason": concern.source_event,
        "magnitude": concern.magnitude,
    })

    # Partial satisfaction from deciding to act
    concern.magnitude *= 0.8

    return Event(
        colony.tick, agent.name, "plan_gossip", "social",
        f"{agent.name} plans to spread word about {target.name}'s {concern.source_event}"
    )


def _execute_denounce(
    agent: Agent, target: Agent, concern, colony: Colony,
    graph: SocialGraph, rng: random.Random
) -> Event | None:
    """Public accusation - damages target but also actor's reputation."""
    from colony.types import Event
    from colony.info import inject_belief

    agents_map = colony.agents_map

    # Everyone hears the denunciation
    for a in colony.population:
        if a.name == agent.name or not a.alive:
            continue

        # Beliefs about target shift negative
        target_signal = {"honesty_deception": -0.3, "trust_radius": -0.2}
        if "welch" in concern.source_event:
            target_signal = {"honesty_deception": -0.4, "trust_radius": -0.3}
        inject_belief(a, target.name, target_signal)

        # Beliefs about accuser: brave but aggressive
        accuser_signal = {"stability_neuroticism": -0.15, "ambition": 0.1}
        inject_belief(a, agent.name, accuser_signal)

    # Target gets grievance against accuser
    target.concerns.append(Concern(
        kind="grievance",
        target=agent.name,
        magnitude=0.6,
        created_tick=colony.tick,
        horizon=HORIZON_MEDIUM,
        source_event="denounced_me",
    ))

    # Target's friends get friend_harmed concerns
    for friend_name, trust in target.relationships.items():
        if trust > 0.3:
            friend = agents_map.get(friend_name)
            if friend and friend.alive and friend.name != agent.name:
                friend.concerns.append(Concern(
                    kind="grievance",
                    target=agent.name,
                    magnitude=0.3,
                    created_tick=colony.tick,
                    horizon=HORIZON_SHORT,
                    source_event=f"denounced_friend:{target.name}",
                ))

    # Denouncing largely resolves the grievance
    concern.magnitude *= 0.3

    return Event(
        colony.tick, agent.name, "denounce", "social",
        f"{agent.name} publicly denounces {target.name} for {concern.source_event}"
    )


def _execute_ostracize(
    agent: Agent, target: Agent, concern, colony: Colony
) -> Event | None:
    """Refuse to trade with or help target for a period."""
    from colony.types import Event

    # Set ostracism to last 50 ticks
    agent.refusing_trade[target.name] = colony.tick + 50

    # Relationship damage
    old_rel = agent.relationships.get(target.name, 0.0)
    agent.relationships[target.name] = max(-1.0, old_rel - 0.1)

    # Partial resolution
    concern.magnitude *= 0.7

    return Event(
        colony.tick, agent.name, "ostracize", "social",
        f"{agent.name} refuses to deal with {target.name}"
    )


def _execute_demand_punishment(
    agent: Agent, target: Agent, concern, colony: Colony
) -> Event | None:
    """Petition the leader to punish the target."""
    from colony.types import Event

    # Can't demand punishment of the leader
    if colony.leader == target.name:
        return None

    leader = colony.agents_map.get(colony.leader) if colony.leader else None
    if not leader or not leader.alive:
        return None

    # Create a "punishment_demanded" event that leader_actions can process
    # For now, just log it and let leader decide next tick
    # Store the demand on the colony for leader to see
    if not hasattr(colony, 'punishment_demands'):
        colony.punishment_demands = []
    colony.punishment_demands.append({
        "demander": agent.name,
        "target": target.name,
        "reason": concern.source_event,
        "tick": colony.tick,
    })

    concern.magnitude *= 0.6

    return Event(
        colony.tick, agent.name, "demand_punishment", "regime",
        f"{agent.name} demands {colony.leader} punish {target.name} for {concern.source_event}"
    )


def _execute_attack(
    agent: Agent, target: Agent, concern, colony: Colony,
    graph: SocialGraph, rng: random.Random
) -> Event | None:
    """Physical attack - violent, creates massive cascades."""
    from colony.types import Event

    # Combat resolution
    attacker_power = agent.role_effectiveness("guard") + agent.weapons * 0.3
    defender_power = target.role_effectiveness("guard") + target.weapons * 0.3

    attack_roll = attacker_power * rng.uniform(0.7, 1.3)
    defend_roll = defender_power * rng.uniform(0.7, 1.3)

    if attack_roll > defend_roll:
        # Attacker wins - target takes damage
        damage = rng.uniform(0.2, 0.5)
        target.health = max(0.0, target.health - damage)
        outcome = f"injures {target.name} ({damage:.0%} damage)"
    else:
        # Defender wins or draw - attacker takes damage
        damage = rng.uniform(0.1, 0.3)
        agent.health = max(0.0, agent.health - damage)
        outcome = f"repelled by {target.name}, takes {damage:.0%} damage"

    # Massive reputation damage to attacker
    for a in colony.population:
        if a.name == agent.name or not a.alive:
            continue
        from colony.info import inject_belief
        inject_belief(a, agent.name, {
            "stability_neuroticism": -0.5,
            "trust_radius": -0.4,
            "honesty_deception": -0.2,
        })

    # Target and friends get grievances
    target.concerns.append(Concern(
        kind="grievance",
        target=agent.name,
        magnitude=0.9,
        created_tick=colony.tick,
        horizon=HORIZON_MEDIUM * 2,  # long-lasting
        source_event="attacked_me",
    ))

    for friend_name, trust in target.relationships.items():
        if trust > 0.2:
            friend = colony.agents_map.get(friend_name)
            if friend and friend.alive and friend.name != agent.name:
                friend.concerns.append(Concern(
                    kind="grievance",
                    target=agent.name,
                    magnitude=0.5,
                    created_tick=colony.tick,
                    horizon=HORIZON_MEDIUM,
                    source_event=f"attacked_friend:{target.name}",
                ))

    # Grievance fully resolved (violently)
    concern.magnitude = 0.0

    return Event(
        colony.tick, agent.name, "attack", "social",
        f"{agent.name} attacks {target.name} — {outcome}"
    )


def _act_on_gratitude(
    agent: Agent,
    concern,
    colony: Colony,
    rng: random.Random,
) -> Event | None:
    """Act on gratitude using eval-based action selection."""
    from colony.types import Event

    target_name = concern.target
    if not target_name or target_name == agent.name:
        # No target or self-targeting gratitude - remove and skip
        if concern in agent.concerns:
            agent.concerns.remove(concern)
        return None

    agents_map = colony.agents_map
    target = agents_map.get(target_name)
    if not target or not target.alive:
        if concern in agent.concerns:
            agent.concerns.remove(concern)
        return None

    # Evaluate best action using the eval system
    action, score = evaluate_concern_actions(agent, concern, colony)

    # Need a positive score to act
    if not action or score < 0.0:
        return None

    # Execute the chosen action
    if action == "praise":
        return _execute_praise(agent, target, concern, colony)
    elif action == "pledge_loyalty":
        return _execute_pledge_loyalty(agent, target, concern, colony)
    elif action == "gift":
        return _execute_gift(agent, target, concern, colony, rng)
    elif action == "cover":
        return _execute_cover(agent, target, concern, colony)

    return None


def _execute_praise(
    agent: Agent, target: Agent, concern, colony: Colony
) -> Event | None:
    """Publicly praise target, boosting their reputation."""
    from colony.types import Event
    from colony.info import inject_belief

    # Everyone hears the praise
    for a in colony.population:
        if a.name == agent.name or not a.alive:
            continue

        # Beliefs about target shift positive
        trust_of_praiser = a.relationships.get(agent.name, 0.0)
        effect = max(0.1, (trust_of_praiser + 1.0) / 2.0) * 0.5

        inject_belief(a, target.name, {
            "honesty_deception": 0.15 * effect,
            "trust_radius": 0.1 * effect,
        })

    # Strengthen relationship
    old_rel = agent.relationships.get(target.name, 0.0)
    agent.relationships[target.name] = min(1.0, old_rel + 0.1)

    # Target gets gratitude toward praiser
    target.concerns.append(Concern(
        kind="gratitude",
        target=agent.name,
        magnitude=0.3,
        created_tick=colony.tick,
        horizon=HORIZON_SHORT,
        source_event="praised_me",
    ))

    concern.magnitude *= 0.5

    return Event(
        colony.tick, agent.name, "praise", "social",
        f"{agent.name} publicly praises {target.name}"
    )


def _execute_pledge_loyalty(
    agent: Agent, target: Agent, concern, colony: Colony
) -> Event | None:
    """Commit to supporting target in votes and defense."""
    from colony.types import Event

    # Add or strengthen loyalty pledge
    current = agent.loyalty_pledges.get(target.name, 0.0)
    agent.loyalty_pledges[target.name] = min(1.0, current + concern.magnitude * 0.5)

    # Strengthen relationship
    old_rel = agent.relationships.get(target.name, 0.0)
    agent.relationships[target.name] = min(1.0, old_rel + 0.15)

    concern.magnitude *= 0.4

    return Event(
        colony.tick, agent.name, "pledge_loyalty", "social",
        f"{agent.name} pledges loyalty to {target.name}"
    )


def _execute_gift(
    agent: Agent, target: Agent, concern, colony: Colony, rng: random.Random
) -> Event | None:
    """Transfer resources to target."""
    from colony.types import Event

    # Find a resource to gift
    giftable = [(r, amt) for r, amt in agent.pools.items() if amt > 0.1]
    if not giftable:
        return None

    resource, amount = rng.choice(giftable)
    gift_amount = min(amount * 0.5, amount)  # Gift up to half

    agent.pools[resource] -= gift_amount
    target.pools[resource] = target.pools.get(resource, 0.0) + gift_amount

    # Strengthen relationship
    old_rel = agent.relationships.get(target.name, 0.0)
    agent.relationships[target.name] = min(1.0, old_rel + 0.1)

    # Target gets gratitude
    target.concerns.append(Concern(
        kind="gratitude",
        target=agent.name,
        magnitude=gift_amount * 0.5,
        created_tick=colony.tick,
        horizon=HORIZON_SHORT,
        source_event="gave_gift",
    ))

    concern.magnitude *= 0.5

    return Event(
        colony.tick, agent.name, "gift", "social",
        f"{agent.name} gifts {gift_amount:.2f} {resource} to {target.name}"
    )


def _execute_cover(
    agent: Agent, target: Agent, concern, colony: Colony
) -> Event | None:
    """Mark willingness to lie to protect target."""
    from colony.types import Event

    # Add to loyalty pledges with "cover" flag
    # This affects how agent responds when asked about target
    current = agent.loyalty_pledges.get(target.name, 0.0)
    agent.loyalty_pledges[target.name] = min(1.0, current + 0.3)

    # Also add to a "will cover" set if needed
    if not hasattr(agent, 'covering_for'):
        agent.covering_for = set()
    agent.covering_for.add(target.name)

    concern.magnitude *= 0.6

    return Event(
        colony.tick, agent.name, "offer_cover", "social",
        f"{agent.name} offers to cover for {target.name}"
    )


def _act_on_threat(
    agent: Agent,
    concern,
    colony: Colony,
    rng: random.Random,
) -> Event | None:
    """Act on threat: seek protection, prepare defenses."""
    from colony.types import Event

    # Threatened agents might change job to guard if capable
    if agent.can_do_role("guard") and agent.role != "guard":
        if agent.virtues["stability_neuroticism"] < 0:  # neurotic = defensive
            old_role = agent.role
            agent.role = "guard"
            concern.magnitude *= 0.7
            return Event(
                colony.tick, agent.name, "job_change:guard", "positional",
                f"{old_role} -> guard (responding to threat)"
            )

    # Otherwise, just mark as nervous (affects future decisions)
    agent.dirty_contexts.add("regime")
    return None


def _act_on_opportunity(
    agent: Agent,
    concern,
    colony: Colony,
    rng: random.Random,
) -> Event | None:
    """Act on opportunity: position for power."""
    from colony.types import Event

    # Ambitious agents might switch to politick
    if agent.virtues["ambition"] > 0.5 and agent.can_do_role("politick"):
        if agent.role != "politick":
            old_role = agent.role
            agent.role = "politick"
            concern.magnitude *= 0.5
            return Event(
                colony.tick, agent.name, "job_change:politick", "positional",
                f"{old_role} -> politick (seizing opportunity)"
            )

    return None


# ---------------------------------------------------------------------------
# Event propagation
# ---------------------------------------------------------------------------


def propagate_event(event: Event, colony: Colony, graph: SocialGraph) -> None:
    """Dirty contexts for agents who observe this event."""
    agents_map = colony.agents_map
    for name, distance in graph.neighbors_by_distance(event.source, max_dist=3):
        if name not in agents_map:
            continue
        if distance == 1:
            agents_map[name].dirty_contexts.add(event.context_kind)
            familiarity = graph.get_rel(name, event.source).familiarity
            update_belief(agents_map[name], event.source, event.kind, familiarity)
            update_stance_from_action(agents_map[name], event.source, event.kind)
        elif distance == 2:
            colony.pending_dirty.append((name, event.context_kind, colony.tick + 1))
        else:
            colony.pending_dirty.append((name, event.context_kind, colony.tick + 2))


def process_pending_dirty(colony: Colony) -> None:
    """Apply delayed context dirtying."""
    remaining = []
    agents_map = colony.agents_map
    for agent_name, ctx_kind, at_tick in colony.pending_dirty:
        if colony.tick >= at_tick:
            if agent_name in agents_map:
                agents_map[agent_name].dirty_contexts.add(ctx_kind)
        else:
            remaining.append((agent_name, ctx_kind, at_tick))
    colony.pending_dirty = remaining


# ---------------------------------------------------------------------------
# Social interactions
# ---------------------------------------------------------------------------


def run_interactions(colony: Colony, graph: SocialGraph, rng: random.Random) -> list[Event]:
    """Each agent interacts with 1-2 neighbors: trust updates + conversations."""
    events: list[Event] = []
    agents_map = colony.agents_map

    for agent in colony.population:
        if not agent.alive or agent.imprisoned:
            continue

        update_disclosed_stances(agent)

        neighbors = graph.neighbors(agent.name, threshold=0.05)
        if not neighbors:
            others = [a.name for a in colony.population if a.name != agent.name]
            if others:
                neighbors = [rng.choice(others)]

        num_targets = rng.randint(1, 2)
        if agent.role == "politick":
            num_targets = rng.randint(2, 4)

        # Coworker interaction bias: 60% chance to include a coworker if available
        coworkers = [a.name for a in colony.population
                     if a.name != agent.name and a.alive and a.role == agent.role]
        if coworkers and rng.random() < 0.6:
            # Add a coworker to potential targets
            coworker = rng.choice(coworkers)
            if coworker not in neighbors:
                neighbors = neighbors + [coworker]

        targets = rng.sample(neighbors, min(num_targets, len(neighbors)))
        for target_name in targets:
            if target_name not in agents_map:
                continue
            target = agents_map[target_name]

            # Trust update from virtue similarity
            similarity = _virtue_similarity(agent, target)
            noise = rng.gauss(0, 0.1)
            approval = max(-1.0, min(1.0, similarity + noise))
            graph.update_relationship(agent.name, target_name, approval, colony.tick)

            similarity2 = _virtue_similarity(target, agent)
            approval2 = max(-1.0, min(1.0, similarity2 + rng.gauss(0, 0.1)))
            graph.update_relationship(target_name, agent.name, approval2, colony.tick)

            # Coworker bond: same role = trust boost from working together
            if agent.role and agent.role == target.role:
                current_trust = graph.trust_between(agent.name, target_name)
                # Diminishing boost as trust grows (cap at 0.06 per interaction)
                coworker_boost = min(0.06, (1.0 - current_trust) * 0.10)
                boosted = min(1.0, current_trust + coworker_boost)
                graph.update_relationship(agent.name, target_name, boosted, colony.tick)
                graph.update_relationship(target_name, agent.name, boosted, colony.tick)
                # Also boost agent relationships directly
                agent.relationships[target_name] = min(1.0, agent.relationships.get(target_name, 0.0) + coworker_boost * 0.5)
                target.relationships[agent.name] = min(1.0, target.relationships.get(agent.name, 0.0) + coworker_boost * 0.5)

            # NEW: Use expressive conversation system
            # Both parties have a conversation (select and send messages)
            have_conversation(agent, target, rng)
            have_conversation(target, agent, rng)

            # Share witnessed events (gossip about things you saw)
            # Agents share recent witnessed events during conversations
            if agent.witnessed_events and rng.random() < 0.4:
                # Pick a recent event to share
                recent = [e for e in agent.witnessed_events if colony.tick - e["tick"] < 30]
                if recent:
                    event_to_share = rng.choice(recent)
                    share_witnessed_event(
                        agent, target,
                        event_to_share["event_type"],
                        event_to_share["subject"],
                        event_to_share.get("detail", ""),
                    )

            if target.witnessed_events and rng.random() < 0.4:
                recent = [e for e in target.witnessed_events if colony.tick - e["tick"] < 30]
                if recent:
                    event_to_share = rng.choice(recent)
                    share_witnessed_event(
                        target, agent,
                        event_to_share["event_type"],
                        event_to_share["subject"],
                        event_to_share.get("detail", ""),
                    )

            # Contradiction detection
            contradiction = detect_contradiction(agent, target)
            if contradiction > 0.4:
                agent.stance_credence[target.name] = max(
                    0.0, agent.stance_credence.get(target.name, 0.0) - 0.05
                )
                old_trust = agent.relationships.get(target.name, 0.0)
                agent.relationships[target.name] = max(-1.0, old_trust - 0.02)

            # Observe public stances
            observe_public_stance(agent, target)
            observe_public_stance(target, agent)

            # Trade
            trade_events = attempt_trade(agent, target, colony, rng)
            if trade_events:
                events.extend(trade_events)

            # Debt calling — creditors may call in favors
            debt_events = attempt_debt_calls(agent, target, colony, rng)
            if debt_events:
                events.extend(debt_events)

            # Dirty social contexts
            agent.dirty_contexts.add("social")
            target.dirty_contexts.add("social")

    return events


def _virtue_similarity(a: Agent, b: Agent) -> float:
    """How similar two agents' virtues are, mapped to [-1, 1]."""
    total_diff = sum(abs(a.virtues[ax] - b.virtues[ax]) for ax in AXES)
    max_diff = len(AXES) * 2.0
    normalized = total_diff / max_diff
    return 1.0 - 2.0 * normalized


# ---------------------------------------------------------------------------
# Main simulation loop
# ---------------------------------------------------------------------------


def initialize_colony(num_agents: int, rng: random.Random) -> Colony:
    agents = [create_agent(f"Agent_{i:02d}", rng) for i in range(num_agents)]
    from colony.agent import ROLE_PRIMARY_SKILL
    skill_to_role = {v: k for k, v in ROLE_PRIMARY_SKILL.items()}
    num_gather = 0
    min_gatherers = int(num_agents * 0.6)
    for a in agents:
        best_skill, _ = a.best_skill()
        natural_role = skill_to_role.get(best_skill, "gather")
        if natural_role != "gather" and num_gather < min_gatherers:
            a.role = "gather"
        elif a.can_do_role(natural_role):
            a.role = natural_role
        else:
            a.role = "gather"
        if a.role == "gather":
            num_gather += 1
        a.dirty_contexts = set(CONTEXT_KINDS)
    return Colony(population=agents, pools={"food": num_agents * 3.0})


def run(
    num_agents: int = 17,
    max_ticks: int = 500,
    seed: int | None = None,
    kill_at: tuple[str, int] | None = None,
    famine_at: int | None = None,
    newcomer_at: int | None = None,
    log_every: int = 10,
    scenario: str | None = None,
    view: str = "none",
    log_level: str = "normal",
    hide_events: list[str] | None = None,
    config: GameConfig | None = None,
) -> Colony:
    # Load config or use defaults
    if config is None:
        from colony.config import DEFAULT
        config = DEFAULT

    # Extract frequently used config values
    sim_cfg = config.sim
    econ_cfg = config.economy
    pol_cfg = config.politics

    rng = random.Random(seed)

    if scenario:
        from colony.scenarios import build_scenario
        colony = build_scenario(scenario, seed=seed or 0)
    else:
        colony = initialize_colony(num_agents, rng)

    graph = SocialGraph()
    bootstrap_relationships(colony.population, graph, rng)

    # Elect first leader (scenario may have already set one)
    if not colony.leader:
        elect_initial_leader(colony, graph)

    # Player state — set up by awakening perturbation
    player: Player | None = None
    is_player_scenario = scenario == "player_awakening"
    accumulated_reports: list[dict] = []

    print(f"Colony initialized: {len(colony.population)} agents, seed={seed}")
    print(f"Leader: {colony.leader}, policy: {colony.policy.label}")
    print(f"Agents: {', '.join(a.name for a in colony.population)}")

    for tick in range(max_ticks):
        colony.tick = tick

        # Bail if everyone's dead
        if not colony.population:
            print(f"\n  COLONY EXTINCT at tick {tick}")
            break

        # --- Perturbations ---
        if kill_at and tick == kill_at[1]:
            _kill_agent(kill_at[0], colony, graph)
        if famine_at and tick == famine_at:
            colony.food *= 0.1
            colony.event_log.append(Event(tick, "WORLD", "famine", "immediate", "food dropped to 10%"))
            for a in colony.population:
                a.dirty_contexts.update({"immediate", "regime"})
        if newcomer_at and tick == newcomer_at:
            new_agent = create_agent(f"Agent_{len(colony.population):02d}", rng)
            new_agent.role = "gather"
            new_agent.dirty_contexts = set(CONTEXT_KINDS)
            colony.population.append(new_agent)
            bootstrap_relationships([new_agent], graph, rng)
            colony.event_log.append(Event(tick, new_agent.name, "arrival", "social", "new agent arrived"))

        # Player awakening
        if is_player_scenario and tick == 100 and player is None:
            player = _awaken_player(colony)
        if player is not None:
            _inject_scripted_directives(player, tick)

        # Core tick logic (shared with oracle mode)
        _tick(colony, graph, rng, config)

        # Phase 5c: Player — psi vision, directives, faction reports, awe
        psi_snap = None
        if player is not None:
            decay_awe(player)
            if tick % config.player.psi_vision_interval == 0:
                psi_snap = psi_vision(player, colony)
            if tick % sim_cfg.interaction_interval == 0:
                accumulated_reports.extend(
                    faction_reports(player, colony, graph, rng)
                )
            directive_events = execute_directives(player, colony, graph, rng)
            colony.event_log.extend(directive_events)
            for ev in directive_events:
                propagate_event(ev, colony, graph)
            refresh_awe(player, colony)

        # Phase 6: Production
        produce(colony, econ_cfg)

        # Phase 7: Log
        log_tick(tick, colony, graph, every=log_every, level=log_level, hide=hide_events or [])
        if player is not None and tick % log_every == 0:
            if view == "player":
                from colony.view import render_player_view
                render_player_view(player, colony, psi_snap, accumulated_reports)
            elif view == "dev":
                from colony.view import render_dev_view
                render_dev_view(player, colony, psi_snap, accumulated_reports)
            else:
                log_player_state(player, colony, psi_snap, accumulated_reports)
            accumulated_reports = []

    # Final summary
    print(f"\n{'=' * 65}")
    print(f"SIMULATION COMPLETE — {max_ticks} ticks")
    print(f"{'=' * 65}")
    print(f"Final pop: {len(colony.population)}  Food: {colony.food:.1f}  Factions: {len(colony.factions)}")
    print(f"Leader: {colony.leader}  Policy: [{colony.policy.label}]  Tenure: {colony.leader_tenure}")
    for f in colony.factions:
        print(f"  [{f.id}] {len(f.members)} members, leader={f.leader}, coherence={f.coherence:.2f}")

    return colony


# ---------------------------------------------------------------------------
# Player awakening + scripted directives
# ---------------------------------------------------------------------------


def _awaken_player(colony: Colony) -> Player:
    """Create and attach the player at discovery time."""
    player = create_player(
        virtues={
            "individual_collective": 0.3, "honesty_deception": 0.2,
            "stability_neuroticism": 0.3, "ambition": 0.5,
            "openness_rigidity": 0.4, "trust_radius": 0.3,
        },
        awe=0.8,
        discovery_tick=colony.tick,
    )
    agents_map = colony.agents_map
    for name in ["Miner", "Friend_A", "Friend_B"]:
        player.followers.add(name)
        agent = agents_map.get(name)
        if agent:
            agent.relationships["PLAYER"] = 0.5
            player.relationships[name] = 0.4
    colony.event_log.append(Event(
        colony.tick, "Miner", "player_discovered", "social",
        "Miner discovers the player in a sealed chamber"
    ))
    print(f"\n  *** PLAYER AWAKENED at tick {colony.tick} ***")
    print(f"  Followers: {sorted(player.followers)}")
    return player


SCRIPTED_DIRECTIVES: list[tuple[int, str, str, str]] = [
    # (tick, kind, target, assignee)
    (105, "spy", "Governor", "Miner"),
    (115, "befriend", "Settler_0", "Friend_A"),
    (130, "spread_rumor", "Rival", "Friend_B"),
    (150, "campaign_for", "Miner", "Friend_A"),
    (170, "recruit", "Settler_2", "Friend_B"),
]


def _inject_scripted_directives(player: Player, tick: int) -> None:
    for d_tick, kind, target, assignee in SCRIPTED_DIRECTIVES:
        if d_tick == tick:
            player.active_directives.append(
                Directive(kind=kind, target=target, assignee=assignee, issued_tick=tick)
            )
            print(f"  DIRECTIVE issued: {kind} {target} via {assignee}")


def _kill_agent(name: str, colony: Colony, graph: SocialGraph) -> None:
    agent = colony.agents_map.get(name)
    if not agent:
        matches = [a for a in colony.population if name in a.name]
        if matches:
            agent = matches[0]
    if not agent:
        print(f"  WARNING: cannot kill '{name}' — not found")
        return
    colony.population.remove(agent)
    graph.remove_agent(agent.name)
    for f in colony.factions:
        if agent.name in f.members:
            f.members.remove(agent.name)
    colony.event_log.append(Event(colony.tick, agent.name, "death", "social", f"{agent.name} died"))
    for a in colony.population:
        if agent.name in a.relationships:
            a.dirty_contexts.update({"social", "factional", "regime"})


# ---------------------------------------------------------------------------
# Oracle mode
# ---------------------------------------------------------------------------


def run_oracle_mode(
    num_agents: int = 17,
    max_ticks: int = 300,
    seed: int | None = None,
    scenario: str | None = None,
    oracle_interval: int = 20,
    log_level: str = "minimal",
) -> None:
    """Run simulation with oracle pauses for preview and intervention."""
    from colony.config import DEFAULT
    from colony.domain.oracle import OracleState
    from colony.adapters.cli.oracle import oracle_repl, print_preview, preview

    config = DEFAULT
    rng = random.Random(seed)

    if scenario:
        from colony.scenarios import build_scenario
        colony = build_scenario(scenario, seed=seed or 0)
    else:
        colony = initialize_colony(num_agents, rng)

    graph = SocialGraph()
    bootstrap_relationships(colony.population, rng=rng, graph=graph)

    if not colony.leader:
        elect_initial_leader(colony, graph)

    oracle = OracleState()

    print(f"\n{'='*60}")
    print("ORACLE MODE")
    print(f"{'='*60}")
    print(f"Colony: {len(colony.population)} agents, seed={seed}")
    print(f"Leader: {colony.leader}")
    print(f"Oracle pauses every {oracle_interval} ticks")
    print("\nStarting simulation. You will be prompted to intervene periodically.")

    # Initial preview
    print("\n--- INITIAL PREVIEW (what happens if you do nothing) ---")
    initial_preview = preview(colony, graph, ticks=100, seed=seed or 0, config=config)
    print_preview(initial_preview, "100 TICK FORECAST")

    tick = 0
    while tick < max_ticks and colony.population:
        # Run simulation batch
        batch_end = min(tick + oracle_interval, max_ticks)

        for t in range(tick, batch_end):
            colony.tick = t
            _run_single_tick(colony, graph, rng, config, oracle)

        tick = batch_end

        # Oracle pause
        if tick < max_ticks and colony.population:
            # Tick oracle state
            oracle.tick(colony.tick)

            # Log summary
            print(f"\n{'='*60}")
            print(f"TICK {tick}  |  Pop: {len(colony.population)}  |  Food: {colony.food:.1f}  |  Leader: {colony.leader}")
            print(f"{'='*60}")

            # REPL
            result = oracle_repl(colony, graph, oracle, config)
            if result == "quit":
                break

    # Final summary
    print(f"\n{'='*60}")
    print("SIMULATION COMPLETE")
    print(f"{'='*60}")
    print(f"Final tick: {colony.tick}")
    print(f"Population: {len(colony.population)}")
    print(f"Leader: {colony.leader}")
    print(f"Oracle interventions: {len(oracle.interventions)}")
    print(f"Points remaining: {oracle.points}")


def _tick(
    colony: Colony,
    graph: SocialGraph,
    rng: random.Random,
    config: GameConfig,
) -> None:
    """Run a single simulation tick. Core logic shared by run() and oracle mode."""
    sim_cfg = config.sim
    econ_cfg = config.economy
    pol_cfg = config.politics
    tick = colony.tick

    # Phase 0: Raids
    if tick >= colony.next_raid_tick:
        pop = len(colony.population)
        strength = sim_cfg.raid_strength_base * colony.raid_difficulty * (0.5 + pop * 0.1)
        strength *= rng.uniform(0.6, 1.4)
        raid_events = resolve_raid(colony, strength, rng)
        colony.event_log.extend(raid_events)
        for ev in raid_events:
            propagate_event(ev, colony, graph)
        colony.next_raid_tick = tick + int(sim_cfg.raid_base_interval * rng.uniform(0.6, 1.4))
        colony.raid_difficulty += 0.1

    # Phase 0b: Remove dead, handle mental breaks
    death_events = remove_dead(colony)
    colony.event_log.extend(death_events)
    for ev in death_events:
        propagate_event(ev, colony, graph)
        graph.remove_agent(ev.source)
        if colony.leader == ev.source:
            colony.leader = None

    break_events = check_mental_breaks(colony, rng)
    colony.event_log.extend(break_events)
    for ev in break_events:
        propagate_event(ev, colony, graph)

    # Re-elect leader if current one died
    if colony.leader is None and colony.population:
        elect_initial_leader(colony, graph)

    # Phase 1: Distribution, advance needs, update policy
    dist_events = distribute_resources(colony, rng)
    colony.event_log.extend(dist_events)
    for ev in dist_events:
        propagate_event(ev, colony, graph)
    advance_needs(colony, econ_cfg)
    update_policy(colony)
    process_pending_dirty(colony)

    # Phase 1b: Leader exercises power
    power_events = leader_actions(colony, rng)
    colony.event_log.extend(power_events)
    for ev in power_events:
        propagate_event(ev, colony, graph)

    # Phase 1c: Periodic heartbeat — everyone re-evaluates ambient conditions
    if tick % 20 == 0 and tick > 0:
        for a in colony.population:
            a.dirty_contexts.update({"regime", "positional"})

    # Phase 2: Social interactions
    if tick % sim_cfg.interaction_interval == 0:
        interaction_events = run_interactions(colony, graph, rng)
        colony.event_log.extend(interaction_events)
        for ev in interaction_events:
            propagate_event(ev, colony, graph)

    # Phase 3: Re-evaluate dirty agents, collect actions (batched)
    actions: list[tuple[Agent, Event]] = []
    for agent in colony.population:
        if not agent.alive or agent.imprisoned or not agent.dirty_contexts:
            continue
        max_delta = 0.0
        max_ctx_kind = ""
        for ctx_kind in list(agent.dirty_contexts):
            ctx = build_context(ctx_kind, agent, colony, graph)
            new_sat = evaluate(agent, ctx)
            delta = update_satisfaction(agent, ctx_kind, new_sat, sim_cfg.inertia)
            if abs(delta) > abs(max_delta):
                max_delta = delta
                max_ctx_kind = ctx_kind
        agent.dirty_contexts.clear()
        if max_ctx_kind == "positional" and agent.satisfaction.get("positional", 0.0) < -0.1:
            job_event = _choose_job_action(agent, colony, rng)
            if job_event:
                actions.append((agent, job_event))
        if abs(max_delta) > sim_cfg.action_threshold and max_ctx_kind:
            event = choose_action(agent, max_ctx_kind, colony, graph, rng)
            if event:
                actions.append((agent, event))

    # Phase 3a: Concern-driven actions
    for agent in colony.population:
        if not agent.alive or agent.imprisoned:
            continue
        concern_event = check_concern_action(agent, colony, graph, rng)
        if concern_event:
            actions.append((agent, concern_event))

    # Phase 3b: Cross-context bleed
    for agent in colony.population:
        bleed_material_into_regime(agent)

    # Phase 4: Execute actions, propagate events
    for agent, event in actions:
        colony.event_log.append(event)
        propagate_event(event, colony, graph)

    # Phase 5: Faction detection
    if tick % sim_cfg.faction_check_interval == 0 and tick > 0:
        update_factions(colony, graph, pol_cfg)

    # Phase 5a: Faction strategies
    if colony.factions:
        strat_events = tick_faction_strategies(colony, rng, pol_cfg)
        colony.event_log.extend(strat_events)
        for ev in strat_events:
            propagate_event(ev, colony, graph)

    # Phase 5b: Elections and coups
    if tick >= colony.next_election_tick:
        hold_election(colony, graph, rng)
    if tick % sim_cfg.coup_check_interval == 0 and tick > 0:
        attempt_coup(colony, graph, rng, pol_cfg)


def _run_single_tick(
    colony: Colony,
    graph: SocialGraph,
    rng: random.Random,
    config: GameConfig,
    oracle: OracleState,
) -> None:
    """Run a single simulation tick (for oracle mode). Delegates to _tick().

    Applies oracle modifiers to agent virtues during the tick, then restores
    original values. This allows interventions to affect evaluation without
    permanently mutating agent state.
    """
    from colony.domain.oracle.interventions import get_effective_virtues
    from colony.domain.oracle.belief import (
        generate_prayers,
        process_ignored_prayers,
        check_artifact_discovery,
    )

    # Store original virtues and apply modifiers
    original_virtues: dict[str, dict[str, float]] = {}
    if oracle.active_modifiers:
        for agent in colony.population:
            original_virtues[agent.name] = dict(agent.virtues)
            agent.virtues = get_effective_virtues(agent, oracle.active_modifiers, colony.tick)

    try:
        _tick(colony, graph, rng, config)
    finally:
        # Restore original virtues
        for name, virtues in original_virtues.items():
            agent = colony.agents_map.get(name)
            if agent:
                agent.virtues = virtues

    # Production (after _tick, no player logic in oracle mode)
    produce(colony, config.economy)

    # Belief/prayer system processing
    # Cold start: artifact discovery (once per game)
    if not oracle.belief.artifact_discovered:
        discoverer = check_artifact_discovery(colony, oracle.belief, rng)
        if discoverer:
            colony.event_log.append(Event(
                colony.tick, discoverer, "artifact_discovered", "social",
                f"{discoverer} discovers a strange artifact"
            ))

    # Generate prayers from believers
    new_prayers = generate_prayers(colony, oracle.belief, rng)
    oracle.belief.pending_prayers.extend(new_prayers)

    # Faith decay for ignored prayers
    process_ignored_prayers(oracle.belief, colony.tick)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Colony simulation")
    parser.add_argument("-n", "--agents", type=int, default=17, help="Number of agents")
    parser.add_argument("-t", "--ticks", type=int, default=300, help="Max ticks")
    parser.add_argument("-s", "--seed", type=int, default=None, help="Random seed")
    parser.add_argument("--kill", type=str, help="Kill agent at tick, format: name:tick")
    parser.add_argument("--famine", type=int, help="Reduce food to 10%% at tick N")
    parser.add_argument("--newcomer", type=int, help="Add random agent at tick N")
    parser.add_argument("--log-every", type=int, default=10, help="Log every N ticks")
    parser.add_argument("--scenario", type=str, default=None,
                        help="Named scenario (ceausescu, palace_coup, slow_decay)")
    parser.add_argument("--view", type=str, default="none",
                        choices=["player", "dev", "none"],
                        help="Player view mode: player (no truth), dev (with gaps), none (raw log)")
    parser.add_argument("--log-level", type=str, default="normal",
                        choices=["minimal", "normal", "drama", "all"],
                        help="Log verbosity: minimal (summary only), normal (default), drama (hide routine), all (everything)")
    parser.add_argument("--hide", type=str, default="",
                        help="Comma-separated event types to hide (e.g., 'tax_collected,job_change')")
    parser.add_argument("--oracle", action="store_true",
                        help="Enable oracle mode - pause periodically to preview and intervene")
    parser.add_argument("--oracle-interval", type=int, default=20,
                        help="Ticks between oracle pauses (default: 20)")
    args = parser.parse_args()

    kill_at = None
    if args.kill:
        parts = args.kill.split(":")
        kill_at = (parts[0], int(parts[1]))

    if args.oracle:
        run_oracle_mode(
            num_agents=args.agents,
            max_ticks=args.ticks,
            seed=args.seed,
            scenario=args.scenario,
            oracle_interval=args.oracle_interval,
            log_level=args.log_level,
        )
    else:
        run(
            num_agents=args.agents,
            max_ticks=args.ticks,
            seed=args.seed,
            kill_at=kill_at,
            famine_at=args.famine,
            newcomer_at=args.newcomer,
            log_every=args.log_every,
            scenario=args.scenario,
            view=args.view,
            log_level=args.log_level,
            hide_events=args.hide.split(",") if args.hide else [],
        )


if __name__ == "__main__":
    main()
