"""Economy — production, distribution, spoilage, needs, skill growth.

Everything that moves resources around or ticks agent physiological state.
No combat, no politics, no social interaction.
"""

from __future__ import annotations

import random as _random
from typing import TYPE_CHECKING

from colony.agent import Agent, ROLE_SKILLS, PASSION_MINOR, PASSION_MAJOR
from colony.types import Colony, Event, Transfer, build_pools_map

if TYPE_CHECKING:
    from colony.config import EconomyConfig

# ---------------------------------------------------------------------------
# Backward-compat constants (use config instead)
# ---------------------------------------------------------------------------

ROLE_ENERGY_COST = {"gather": 0.08, "guard": 0.05, "politick": 0.02, "doctor": 0.04}
SPOILAGE_RATES: dict[str, float] = {"food": 0.02, "medicine": 0.03, "salvage": 0.01, "luxury": 0.04}
WEAPONS_DECAY = 0.005
SKILL_XP_PER_TICK = 0.02


# ---------------------------------------------------------------------------
# Needs / spoilage
# ---------------------------------------------------------------------------

def advance_needs(colony: Colony, cfg: EconomyConfig | None = None) -> None:
    """Tick hunger, energy, health, mood. Food is scarce, energy is role-dependent."""
    # Use config or fall back to module constants
    spoilage = cfg.spoilage_rates if cfg else SPOILAGE_RATES
    weapons_decay = cfg.weapons_decay if cfg else WEAPONS_DECAY
    energy_cost = cfg.role_energy_cost if cfg else ROLE_ENERGY_COST
    hunger_rate = cfg.hunger_rate if cfg else 0.04
    energy_recovery = cfg.energy_recovery if cfg else 0.07
    health_regen = cfg.health_regen if cfg else 0.008
    full_portion = cfg.full_portion if cfg else 0.12

    pop = len([a for a in colony.population if a.alive])

    # Spoilage: all resources decay each tick (colony + agent pools)
    for resource, rate in spoilage.items():
        amt = colony.pools.get(resource, 0.0)
        if amt > 0:
            colony.pools[resource] = amt * (1.0 - rate)
    for agent in colony.population:
        for resource, rate in spoilage.items():
            amt = agent.pools.get(resource, 0.0)
            if amt > 0:
                agent.pools[resource] = amt * (1.0 - rate)
        # Weapons stat decays without maintenance
        if agent.weapons > 0:
            agent.weapons = max(0.0, agent.weapons - weapons_decay)

    for agent in colony.population:
        if not agent.alive or agent.imprisoned:
            continue

        # --- Hunger ---
        agent.hunger = min(1.0, agent.hunger + hunger_rate)
        eaten = 0.0
        # Eat from personal pool only - creates trade pressure
        personal_food = agent.pools.get("food", 0.0)
        if personal_food > 0.001:
            from_personal = min(full_portion, personal_food)
            agent.pools["food"] = personal_food - from_personal
            eaten += from_personal
        # Colony pool is emergency reserve, only when starving
        remaining_need = full_portion - eaten
        colony_food = colony.pools.get("food", 0.0)
        if remaining_need > 0.001 and colony_food > 0.5 and agent.hunger > 0.7:
            # Only desperate agents draw from commons, and only a small amount
            from_colony = min(remaining_need * 0.3, colony_food / max(pop, 1))
            colony.pools["food"] = colony.pools.get("food", 0.0) - from_colony
            eaten += from_colony
        if eaten > 0:
            satiation = eaten / full_portion
            agent.hunger = max(0.0, agent.hunger - satiation * 0.08)

        # --- Energy ---
        cost = energy_cost.get(agent.role or "gather", 0.05)
        agent.energy = max(0.0, agent.energy - cost)
        recovery = energy_recovery * max(0.15, 1.0 - agent.hunger)
        agent.energy = min(1.0, agent.energy + recovery)

        # --- Health ---
        if agent.health < 1.0 and agent.hunger < 0.5 and agent.energy > 0.2:
            agent.health = min(1.0, agent.health + health_regen)
        if agent.hunger > 0.9 and agent.energy < 0.1:
            agent.health = max(0.0, agent.health - 0.005)

        # --- Medicine consumption ---
        if agent.health < 0.9:
            personal_med = agent.pools.get("medicine", 0.0)
            if personal_med > 0.01:
                dose = min(0.1, personal_med)
                agent.pools["medicine"] = personal_med - dose
                agent.health = min(1.0, agent.health + dose * 0.5)

        # --- Luxury consumption ---
        personal_lux = agent.pools.get("luxury", 0.0)
        luxury_mood_boost = 0.0
        if personal_lux > 0.01:
            dose = min(0.05, personal_lux)
            agent.pools["luxury"] = personal_lux - dose
            luxury_mood_boost = dose * 2.0 * max(0.2, 1.0 - agent.mood)

        # --- Mood ---
        needs_mood = (1.0 - agent.hunger) * 0.3 + agent.energy * 0.2 + agent.health * 0.2
        sat_mood = (agent.overall_satisfaction + 1.0) / 2.0 * 0.3
        agent.mood = max(0.0, min(1.0, needs_mood + sat_mood + luxury_mood_boost))

        if agent.break_cooldown > 0:
            agent.break_cooldown -= 1

        # --- Skill growth ---
        _grow_skills(agent, cfg)

        # --- Dirty thresholds ---
        if agent.hunger > 0.4:
            agent.dirty_contexts.add("immediate")
        if agent.hunger > 0.6:
            agent.dirty_contexts.add("positional")
        if agent.hunger > 0.8:
            agent.dirty_contexts.update({"social", "factional", "regime"})
        if agent.energy < 0.3:
            agent.dirty_contexts.add("positional")
            agent.dirty_contexts.add("regime")
        if agent.health < 0.5:
            agent.dirty_contexts.update({"immediate", "positional", "regime"})


def _grow_skills(agent: Agent, cfg: EconomyConfig | None = None) -> None:
    """Agents gain XP in skills related to their current role."""
    xp_rate = cfg.skill_xp_per_tick if cfg else SKILL_XP_PER_TICK
    role_skills = ROLE_SKILLS.get(agent.role or "gather", {})
    for skill, weight in role_skills.items():
        if skill in agent.incapable:
            continue
        passion = agent.passions.get(skill, 0)
        rate = xp_rate * weight
        if passion == PASSION_MINOR:
            rate *= 1.5
        elif passion == PASSION_MAJOR:
            rate *= 3.0
        current = agent.skills.get(skill, 0.0)
        rate *= max(0.1, 1.0 - current / 25.0)
        agent.skills[skill] = min(20.0, current + rate)


# ---------------------------------------------------------------------------
# Production
# ---------------------------------------------------------------------------

def produce(colony: Colony, cfg: EconomyConfig | None = None) -> list[Transfer]:
    """Jobs produce resources to personal pools. Trade required for specialization."""
    multipliers = colony.policy.production_multipliers()
    # Production base rates from config
    gather_food = cfg.gather_food if cfg else 0.5
    guard_salvage = cfg.guard_salvage if cfg else 0.15
    doctor_medicine = cfg.doctor_medicine if cfg else 0.15
    politick_luxury = cfg.politick_luxury if cfg else 0.20

    for agent in colony.population:
        if not agent.alive:
            continue
        energy_factor = 0.4 + 0.6 * agent.energy
        skill_factor = agent.role_effectiveness(agent.role or "gather")
        if agent.role == "gather":
            produced = gather_food * multipliers["gather"] * energy_factor * skill_factor
            agent.pools["food"] = agent.pools.get("food", 0.0) + produced
        elif agent.role == "guard":
            produced = guard_salvage * multipliers["guard"] * energy_factor * skill_factor
            agent.pools["salvage"] = agent.pools.get("salvage", 0.0) + produced
            agent.weapons = min(2.0, agent.weapons + 0.02 * skill_factor)
        elif agent.role == "politick":
            produced = politick_luxury * multipliers["politick"] * energy_factor * skill_factor
            agent.pools["luxury"] = agent.pools.get("luxury", 0.0) + produced
        elif agent.role == "doctor":
            produced = doctor_medicine * multipliers["doctor"] * energy_factor * skill_factor
            agent.pools["medicine"] = agent.pools.get("medicine", 0.0) + produced
            _doctor_work(agent, colony)
    return []


def _doctor_work(doctor: Agent, colony: Colony) -> None:
    """Doctor heals the most injured alive agent each tick."""
    injured = [a for a in colony.population if a.alive and a.health < 1.0 and a.name != doctor.name]
    if not injured:
        return
    patient = min(injured, key=lambda a: a.health)
    skill_factor = doctor.role_effectiveness("doctor")
    heal_amount = 0.03 * skill_factor
    patient.health = min(1.0, patient.health + heal_amount)


# ---------------------------------------------------------------------------
# Distribution — leader controls resource flow
# ---------------------------------------------------------------------------

def distribute_resources(colony: Colony, rng: _random.Random) -> list[Event]:
    """Leader controls resource distribution. This is what makes power real."""
    events: list[Event] = []
    if not colony.leader:
        return events

    agents_map = colony.agents_map
    leader = agents_map.get(colony.leader)
    if not leader:
        return events

    pools_map = build_pools_map(colony)

    # --- Phase 1: Taxation from agent pools ---
    # Leader taxes a portion of each agent's personal food stockpile
    tax_rate = 0.08 + colony.policy.defense * 0.2
    total_taxed = 0.0
    for agent in colony.population:
        if not agent.alive or agent.name == colony.leader:
            continue
        agent_food = agent.pools.get("food", 0.0)
        if agent_food > 0.1:  # only tax if they have a buffer
            tax_amount = agent_food * tax_rate
            t = Transfer("food", tax_amount, agent.name, colony.leader, kind="tax")
            actual = t.execute(pools_map)
            total_taxed += actual
    if total_taxed > 0.01:
        events.append(Event(
            colony.tick, colony.leader, "tax_collected", "regime",
            f"taxed {total_taxed:.2f} food from agents"
        ))

    # --- Phase 2: Patronage ---
    leader_food = leader.pools.get("food", 0.0)
    if leader_food > 0.01:
        living = [a for a in colony.population if a.alive and a.name != colony.leader]
        by_loyalty = sorted(
            living,
            key=lambda a: a.relationships.get(colony.leader, 0.0),
            reverse=True,
        )
        portion_per = 0.08
        for agent in by_loyalty:
            if leader.pools.get("food", 0.0) < 0.01:
                break
            loyalty = agent.relationships.get(colony.leader, 0.0)
            if loyalty <= 0:
                break
            give = min(portion_per * loyalty, leader.pools.get("food", 0.0))
            if give > 0.001:
                t = Transfer("food", give, colony.leader, agent.name, kind="patronage")
                t.execute(pools_map)

        # Leader eats from own stash too
        leader_eats = min(0.12, leader.pools.get("food", 0.0))
        if leader_eats > 0:
            leader.hunger = max(0.0, leader.hunger - leader_eats * 0.7)
            leader.pools["food"] = leader.pools.get("food", 0.0) - leader_eats

        # Remainder from leader pool goes back to colony (regime is wasteful)
        leftover = leader.pools.get("food", 0.0)
        if leftover > 0.01:
            t = Transfer("food", leftover * 0.5, colony.leader, "colony", kind="regime_waste")
            t.execute(pools_map)
            leader.pools["food"] = leader.pools.get("food", 0.0) * 0.5

    return events


# ---------------------------------------------------------------------------
# Dead removal
# ---------------------------------------------------------------------------

def remove_dead(colony: Colony) -> list[Event]:
    """Remove dead agents, return death events."""
    events = []
    dead = [a for a in colony.population if not a.alive]
    for agent in dead:
        colony.population.remove(agent)
        for f in colony.factions:
            if agent.name in f.members:
                f.members.remove(agent.name)
        events.append(Event(
            colony.tick, agent.name, "death", "social",
            f"{agent.name} died (was {agent.role})"
        ))
        for other in colony.population:
            if agent.name in other.relationships:
                other.dirty_contexts.update({"social", "factional", "regime"})
    return events
