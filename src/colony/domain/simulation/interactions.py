"""Social interactions — trust updates, conversations, trade, debt."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from colony.domain.entities import AXES
from colony.domain.systems.information import (
    detect_contradiction,
    have_conversation,
    observe_public_stance,
    share_witnessed_event,
    update_disclosed_stances,
)
from colony.domain.systems.trade import attempt_debt_calls, attempt_trade

if TYPE_CHECKING:
    from colony.domain.entities import Agent, Colony
    from colony.domain.entities.types import Event
    from colony.domain.entities.graph import SocialGraph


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

            # Use expressive conversation system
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
