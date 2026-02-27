"""Event propagation — dirty contexts for observers, delayed propagation."""

from __future__ import annotations

from typing import TYPE_CHECKING

from colony.domain.systems.information import update_belief, update_stance_from_action

if TYPE_CHECKING:
    from colony.domain.entities import Colony
    from colony.domain.entities.types import Event
    from colony.domain.entities.graph import SocialGraph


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
