"""Combat — raids, mental breaks, prisoner creation.

Everything that involves violence or breakdown. Raids test colony defense,
mental breaks are agents snapping under stress.
"""

from __future__ import annotations

import random as _random

from colony.agent import Agent, create_agent
from colony.types import Colony, Event


# ---------------------------------------------------------------------------
# Raids — external threat that tests colony defense
# ---------------------------------------------------------------------------

def resolve_raid(colony: Colony, raid_strength: float, rng: _random.Random) -> list[Event]:
    """Resolve a raid against the colony.

    Guards contribute combat skill * energy to defense. If defense < raid_strength,
    the colony takes casualties and loses food.
    """
    events: list[Event] = []

    # Calculate colony defense from guards (weapons stat boosts defense)
    defense = 0.0
    guards = [a for a in colony.population if a.role == "guard" and a.alive]
    for guard in guards:
        weapon_bonus = min(0.5, guard.weapons * 0.4)
        defense += guard.role_effectiveness("guard") * (0.3 + 0.7 * guard.energy) + weapon_bonus
        # Combat degrades weapons (wear and tear)
        guard.weapons = max(0.0, guard.weapons - 0.05)

    # Non-guards contribute a tiny bit — armed civilians help more
    for agent in colony.population:
        if agent.role != "guard" and agent.alive:
            defense += 0.05 * agent.energy + min(0.1, agent.weapons * 0.15)

    priority_mult = colony.policy.production_multipliers().get("guard", 1.0)
    defense *= priority_mult

    margin = defense - raid_strength

    from colony.agent import Concern, HORIZON_IMMEDIATE, HORIZON_SHORT, HORIZON_MEDIUM

    if margin >= 0:
        events.append(Event(
            colony.tick, "RAID", "raid_repelled", "immediate",
            f"raid repelled (def={defense:.1f} vs str={raid_strength:.1f})"
        ))
        if rng.random() < min(0.6, margin * 0.3):
            prisoner = _create_prisoner(colony, rng)
            colony.population.append(prisoner)
            events.append(Event(
                colony.tick, prisoner.name, "prisoner_captured", "social",
                f"captured {prisoner.name} ({prisoner.best_skill()[0]} {prisoner.best_skill()[1]:.0f})"
            ))
    else:
        events.append(Event(
            colony.tick, "RAID", "raid_breached", "immediate",
            f"raid breached! (def={defense:.1f} vs str={raid_strength:.1f})"
        ))

        # Everyone gets a THREAT concern from the breach
        breach_severity = min(1.0, abs(margin) * 0.3)
        for agent in colony.population:
            if agent.alive:
                agent.concerns.append(Concern(
                    kind="threat",
                    target=None,  # external threat
                    magnitude=breach_severity,
                    created_tick=colony.tick,
                    horizon=HORIZON_SHORT,
                    source_event="raid_breached",
                ))

        killed_names: list[str] = []

        for guard in guards:
            damage = rng.uniform(0.1, 0.4) * abs(margin)
            guard.health = max(0.0, guard.health - damage)
            if not guard.alive:
                killed_names.append(guard.name)
                events.append(Event(
                    colony.tick, guard.name, "killed_in_raid", "social",
                    f"{guard.name} killed defending"
                ))

        civilians = [a for a in colony.population if a.role != "guard" and a.alive]
        num_civilian_injured = min(len(civilians), int(abs(margin) * 2))
        for civ in rng.sample(civilians, num_civilian_injured) if num_civilian_injured > 0 else []:
            damage = rng.uniform(0.05, 0.25)
            civ.health = max(0.0, civ.health - damage)
            if not civ.alive:
                killed_names.append(civ.name)
                events.append(Event(
                    colony.tick, civ.name, "killed_in_raid", "social",
                    f"{civ.name} killed in raid"
                ))

        # Friends of the killed gain GRIEVANCES against the regime (for failing to protect)
        for dead_name in killed_names:
            for agent in colony.population:
                if not agent.alive:
                    continue
                rel = agent.relationships.get(dead_name, 0.0)
                if rel > 0.2:  # they were friends
                    # Grievance against the leader for failing to protect
                    if colony.leader and colony.leader != agent.name:
                        agent.concerns.append(Concern(
                            kind="grievance",
                            target=colony.leader,
                            magnitude=rel * 0.5,  # proportional to friendship
                            created_tick=colony.tick,
                            horizon=HORIZON_MEDIUM,
                            source_event=f"friend_killed:{dead_name}",
                        ))

        stolen = colony.food * rng.uniform(0.1, 0.3)
        colony.food -= stolen
        events.append(Event(
            colony.tick, "RAID", "food_stolen", "immediate",
            f"{stolen:.1f} food stolen"
        ))

    # Everyone re-evaluates after a raid
    for a in colony.population:
        if a.alive:
            a.dirty_contexts.update({"immediate", "positional", "regime"})

    return events


def _create_prisoner(colony: Colony, rng: _random.Random) -> Agent:
    """Create a captured raider as a new agent with hostile relationships."""
    idx = len(colony.population) + rng.randint(0, 99)
    prisoner = create_agent(f"Prisoner_{idx:02d}", rng)
    prisoner.role = "gather"
    prisoner.hunger = 0.5
    prisoner.energy = 0.4
    for a in colony.population:
        prisoner.relationships[a.name] = rng.uniform(-0.8, -0.3)
        a.relationships[prisoner.name] = rng.uniform(-0.6, -0.1)
    prisoner.dirty_contexts = set(["immediate", "social", "positional", "factional", "regime"])
    return prisoner


# ---------------------------------------------------------------------------
# Mental breaks — when mood bottoms out, agents act unpredictably
# ---------------------------------------------------------------------------

def check_mental_breaks(colony: Colony, rng: _random.Random) -> list[Event]:
    """Low mood agents may snap. Returns events for any breaks that fire."""
    events = []
    for agent in colony.population:
        if not agent.alive or agent.break_cooldown > 0:
            continue
        if agent.mood > 0.2:
            continue
        break_chance = (0.2 - agent.mood) * 0.5
        if rng.random() > break_chance:
            continue

        agent.break_cooldown = 30

        if agent.virtues["individual_collective"] < -0.3:
            stolen = min(colony.food * 0.05, 2.0)
            colony.food -= stolen
            agent.hunger = max(0.0, agent.hunger - 0.3)
            events.append(Event(
                colony.tick, agent.name, "mental_break:theft", "social",
                f"stole {stolen:.1f} food"
            ))
        elif agent.virtues["stability_neuroticism"] < -0.3:
            targets = [a for a in colony.population if a.alive and a.name != agent.name]
            if targets:
                from colony.agent import Concern, HORIZON_MEDIUM, HORIZON_LONG

                victim = rng.choice(targets)
                damage = rng.uniform(0.1, 0.3)
                victim.health = max(0.0, victim.health - damage)
                agent.relationships[victim.name] = agent.relationships.get(victim.name, 0.0) - 0.5
                victim.relationships[agent.name] = victim.relationships.get(agent.name, 0.0) - 0.5

                # Victim gains a GRIEVANCE — they were attacked
                horizon = HORIZON_LONG if "grudge_holder" in victim.traits else HORIZON_MEDIUM
                if "forgiving" in victim.traits:
                    horizon = HORIZON_MEDIUM // 2
                victim.concerns.append(Concern(
                    kind="grievance",
                    target=agent.name,
                    magnitude=damage * 2,  # attacks create strong grievances
                    created_tick=colony.tick,
                    horizon=horizon,
                    source_event="attacked_by",
                ))

                events.append(Event(
                    colony.tick, agent.name, "mental_break:berserk", "social",
                    f"attacked {victim.name} ({damage:.2f} damage)"
                ))
        elif agent.virtues["trust_radius"] < -0.3:
            colony.food *= 0.9
            events.append(Event(
                colony.tick, agent.name, "mental_break:sabotage", "immediate",
                "destroyed food stores"
            ))
        else:
            agent.role = None
            agent.energy = max(0.0, agent.energy - 0.2)
            events.append(Event(
                colony.tick, agent.name, "mental_break:wander", "positional",
                "wandering in a daze"
            ))

        for a in colony.population:
            if a.alive:
                a.dirty_contexts.add("social")

    return events
