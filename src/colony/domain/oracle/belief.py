"""Belief and prayer system for the oracle.

Agents can become believers through:
- Witnessing answered prayers / miracles
- Investigating the artifact (cold start)
- Being converted by other believers

Believers generate prayers based on their concerns, needs, and personality.
Answering prayers strengthens faith and generates points.
Ignoring prayers weakens faith over time.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from colony.domain.entities import Agent, Colony
    from colony.domain.entities.graph import SocialGraph


class PrayerType(Enum):
    PROTECTION = "protection"      # Keep me safe from X
    VENGEANCE = "vengeance"        # Punish X for wronging me
    AMBITION = "ambition"          # Help me gain power/status
    PROVISION = "provision"        # I need food/healing
    GUIDANCE = "guidance"          # What should I do?
    GRATITUDE = "gratitude"        # Thank you (free points)
    CURIOSITY = "curiosity"        # Are you real? (cold start)


@dataclass
class Prayer:
    """A prayer from a believer (or curious agent)."""
    agent: str                     # who is praying
    type: PrayerType
    target: str | None = None      # relevant agent (enemy, rival, etc.)
    detail: str = ""               # human-readable description
    intensity: float = 0.5         # 0-1, how desperately they want this
    tick_created: int = 0
    answered: bool = False
    ignored_ticks: int = 0         # how long it's been waiting


@dataclass
class BeliefState:
    """Tracks belief levels and prayers for all agents."""

    # Agent name -> belief level (0-1)
    # 0 = skeptic, 0.3 = curious, 0.6 = believer, 0.9 = devout
    belief: dict[str, float] = field(default_factory=dict)

    # Active prayers waiting for response
    pending_prayers: list[Prayer] = field(default_factory=list)

    # Answered prayers (for history/narrative)
    answered_prayers: list[Prayer] = field(default_factory=list)

    # Artifact state
    artifact_discovered: bool = False
    artifact_discoverer: str | None = None

    # Point generation
    base_regen: float = 0.1        # from artifact alone

    def get_belief(self, agent_name: str) -> float:
        return self.belief.get(agent_name, 0.0)

    def set_belief(self, agent_name: str, value: float) -> None:
        self.belief[agent_name] = max(0.0, min(1.0, value))

    def adjust_belief(self, agent_name: str, delta: float) -> None:
        current = self.get_belief(agent_name)
        self.set_belief(agent_name, current + delta)

    def is_curious(self, agent_name: str) -> bool:
        return self.get_belief(agent_name) >= 0.3

    def is_believer(self, agent_name: str) -> bool:
        return self.get_belief(agent_name) >= 0.6

    def is_devout(self, agent_name: str) -> bool:
        return self.get_belief(agent_name) >= 0.9

    def believers(self) -> list[str]:
        return [name for name, b in self.belief.items() if b >= 0.6]

    def devout(self) -> list[str]:
        return [name for name, b in self.belief.items() if b >= 0.9]

    def point_regen(self) -> float:
        """Calculate point regeneration from believers."""
        regen = self.base_regen
        for name, b in self.belief.items():
            if b >= 0.9:
                regen += 0.5
            elif b >= 0.6:
                regen += 0.3
            elif b >= 0.3:
                regen += 0.1
        return regen


def generate_prayers(colony: Colony, belief_state: BeliefState, rng: random.Random) -> list[Prayer]:
    """Generate prayers from believers based on their state.

    Called each tick. Believers pray based on:
    - Their concerns (grievances -> vengeance/protection)
    - Their needs (hunger -> provision, injury -> provision)
    - Their ambitions (high ambition -> ambition prayers)
    - Random spiritual moments
    """
    prayers = []

    for agent in colony.population:
        if not agent.alive:
            continue

        belief = belief_state.get_belief(agent.name)

        # Skeptics don't pray
        if belief < 0.3:
            continue

        # Prayer probability scales with belief
        pray_chance = belief * 0.3  # 30% at max belief per tick

        if rng.random() > pray_chance:
            continue

        # Determine prayer type based on agent state
        prayer = _generate_prayer_for_agent(agent, colony, belief_state, rng)
        if prayer:
            prayer.tick_created = colony.tick
            prayers.append(prayer)

    return prayers


def _generate_prayer_for_agent(
    agent: Agent,
    colony: Colony,
    belief_state: BeliefState,
    rng: random.Random
) -> Prayer | None:
    """Generate a prayer based on agent's current state and concerns."""

    belief = belief_state.get_belief(agent.name)
    options: list[tuple[float, Prayer]] = []  # (weight, prayer)

    # Check concerns for grievances -> vengeance prayers
    for concern in agent.concerns:
        if concern.kind == "grievance" and concern.target:
            weight = concern.magnitude * 2.0
            options.append((weight, Prayer(
                agent=agent.name,
                type=PrayerType.VENGEANCE,
                target=concern.target,
                detail=f"Punish {concern.target} for {concern.source_event}",
                intensity=concern.magnitude,
            )))
            # Also might pray for protection from the enemy
            options.append((weight * 0.5, Prayer(
                agent=agent.name,
                type=PrayerType.PROTECTION,
                target=concern.target,
                detail=f"Protect me from {concern.target}",
                intensity=concern.magnitude * 0.7,
            )))

        elif concern.kind == "threat" and concern.target:
            weight = concern.magnitude * 1.5
            options.append((weight, Prayer(
                agent=agent.name,
                type=PrayerType.PROTECTION,
                target=concern.target,
                detail=f"Shield me from {concern.target}",
                intensity=concern.magnitude,
            )))

    # Check needs
    if agent.hunger > 0.6:
        weight = agent.hunger
        options.append((weight, Prayer(
            agent=agent.name,
            type=PrayerType.PROVISION,
            detail="I hunger, please provide",
            intensity=agent.hunger,
        )))

    if agent.health < 0.5:
        weight = (1 - agent.health) * 1.5
        options.append((weight, Prayer(
            agent=agent.name,
            type=PrayerType.PROVISION,
            detail="I am wounded, please heal me",
            intensity=1 - agent.health,
        )))

    # Check ambition
    ambition = agent.virtues.get("ambition", 0)
    if ambition > 0.6 and agent.name != colony.leader:
        weight = ambition
        options.append((weight, Prayer(
            agent=agent.name,
            type=PrayerType.AMBITION,
            detail="Grant me power and influence",
            intensity=ambition,
        )))

    # Gratitude if things are going well
    if agent.overall_satisfaction > 0.3 and belief > 0.6:
        options.append((0.3, Prayer(
            agent=agent.name,
            type=PrayerType.GRATITUDE,
            detail="Thank you for your blessings",
            intensity=0.3,
        )))

    # Guidance for uncertain situations
    if agent.overall_satisfaction < -0.2:
        options.append((0.4, Prayer(
            agent=agent.name,
            type=PrayerType.GUIDANCE,
            detail="I am lost, show me the way",
            intensity=0.5,
        )))

    # Curious agents (low belief) send test prayers
    if 0.3 <= belief < 0.6:
        options.append((0.5, Prayer(
            agent=agent.name,
            type=PrayerType.CURIOSITY,
            detail="Are you there? Can you hear me?",
            intensity=0.3,
        )))

    if not options:
        return None

    # Weighted random selection
    total = sum(w for w, _ in options)
    r = rng.random() * total
    cumulative = 0
    for weight, prayer in options:
        cumulative += weight
        if r <= cumulative:
            return prayer

    return options[-1][1]


def check_artifact_discovery(colony: Colony, belief_state: BeliefState, rng: random.Random) -> str | None:
    """Check if an agent discovers the artifact (cold start mechanism).

    Agents with high openness might investigate the artifact.
    Returns the discoverer's name if discovery happens.
    """
    if belief_state.artifact_discovered:
        return None

    # Small chance each tick for curious agents to find it
    for agent in colony.population:
        if not agent.alive:
            continue

        # Already a believer? Skip
        if belief_state.get_belief(agent.name) >= 0.3:
            continue

        openness = agent.virtues.get("openness_rigidity", 0)
        # Higher openness = more likely to investigate strange things
        discover_chance = 0.01 * (1 + openness)  # 0.5% to 2% per tick

        if rng.random() < discover_chance:
            belief_state.artifact_discovered = True
            belief_state.artifact_discoverer = agent.name
            # Discoverer becomes curious
            belief_state.set_belief(agent.name, 0.35)
            return agent.name

    return None


def process_ignored_prayers(belief_state: BeliefState, current_tick: int) -> list[str]:
    """Decay faith for ignored prayers. Returns agents who lost faith."""
    lost_faith = []

    for prayer in belief_state.pending_prayers:
        if prayer.answered:
            continue

        prayer.ignored_ticks = current_tick - prayer.tick_created

        # Faith decay for waiting
        if prayer.ignored_ticks > 5:
            decay = 0.02 * (prayer.ignored_ticks - 5) * prayer.intensity
            old_belief = belief_state.get_belief(prayer.agent)
            belief_state.adjust_belief(prayer.agent, -decay)
            new_belief = belief_state.get_belief(prayer.agent)

            # Track if they dropped below believer threshold
            if old_belief >= 0.6 and new_belief < 0.6:
                lost_faith.append(prayer.agent)

    # Remove very old prayers
    belief_state.pending_prayers = [
        p for p in belief_state.pending_prayers
        if not p.answered and p.ignored_ticks < 30
    ]

    return lost_faith


def answer_prayer(
    prayer: Prayer,
    belief_state: BeliefState,
    success: bool = True,
) -> tuple[float, float]:
    """Mark a prayer as answered and adjust faith.

    Returns (faith_delta, point_bonus).
    """
    prayer.answered = True

    # Move to answered list
    if prayer in belief_state.pending_prayers:
        belief_state.pending_prayers.remove(prayer)
    belief_state.answered_prayers.append(prayer)

    if success:
        # Faith boost based on prayer intensity
        faith_delta = 0.1 + (prayer.intensity * 0.2)
        belief_state.adjust_belief(prayer.agent, faith_delta)

        # Point bonus
        point_bonus = 5 + (prayer.intensity * 15)

        return faith_delta, point_bonus
    else:
        # Failed attempt still shows you tried
        faith_delta = 0.02
        belief_state.adjust_belief(prayer.agent, faith_delta)
        return faith_delta, 2


def witness_miracle(
    witnesses: list[str],
    belief_state: BeliefState,
    miracle_intensity: float = 0.5,
) -> dict[str, float]:
    """Agents who witness a miracle gain faith.

    Returns dict of agent -> faith gained.
    """
    gains = {}
    for name in witnesses:
        delta = 0.1 + (miracle_intensity * 0.15)
        belief_state.adjust_belief(name, delta)
        gains[name] = delta
    return gains


def intervention_cost_multiplier(agent_name: str, belief_state: BeliefState) -> float:
    """Get cost multiplier for interventions targeting an agent.

    Believers are cheaper to influence.
    """
    belief = belief_state.get_belief(agent_name)

    if belief >= 0.9:  # Devout
        return 0.4
    elif belief >= 0.6:  # Believer
        return 0.6
    elif belief >= 0.3:  # Curious
        return 0.8
    else:  # Skeptic
        return 1.0
