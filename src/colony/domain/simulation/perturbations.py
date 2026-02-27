"""Perturbations — player awakening, scripted directives, agent death."""

from __future__ import annotations

from typing import TYPE_CHECKING

from colony.domain.entities.types import Event
from colony.adapters.cli.player import Player, Directive, create_player

if TYPE_CHECKING:
    from colony.domain.entities import Colony
    from colony.domain.entities.graph import SocialGraph


def awaken_player(colony: Colony) -> Player:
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


def inject_scripted_directives(player: Player, tick: int) -> None:
    """Inject pre-scripted directives at specific ticks (for testing)."""
    for d_tick, kind, target, assignee in SCRIPTED_DIRECTIVES:
        if d_tick == tick:
            player.active_directives.append(
                Directive(kind=kind, target=target, assignee=assignee, issued_tick=tick)
            )
            print(f"  DIRECTIVE issued: {kind} {target} via {assignee}")


def kill_agent(name: str, colony: Colony, graph: SocialGraph) -> None:
    """Remove an agent from the simulation."""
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
