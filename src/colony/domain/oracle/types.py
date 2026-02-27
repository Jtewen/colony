"""Oracle types — state, interventions, modifiers.

The oracle is not an agent. It observes and nudges from outside the simulation.
Interventions are priced by their impact on the evaluation landscape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from .belief import BeliefState

if TYPE_CHECKING:
    from colony.domain.entities import Colony


class InterventionScope(Enum):
    """How broad is the intervention's effect?"""
    INDIVIDUAL = "individual"   # one agent
    RELATIONSHIP = "relationship"  # between two agents
    FACTION = "faction"         # all members of a faction
    COLONY = "colony"           # everyone


class InterventionKind(Enum):
    """What does the intervention do?"""
    # Subtle (cheap, upstream)
    WHISPER = "whisper"              # plant a thought, nudge a virtue temporarily
    VISION = "vision"                # show agent a possible future (change beliefs)
    DOUBT = "doubt"                  # reduce trust in someone
    INSPIRE = "inspire"              # boost mood/energy temporarily

    # Moderate
    NUDGE_TRUST = "nudge_trust"      # shift relationship value
    NUDGE_VIRTUE = "nudge_virtue"    # shift virtue axis temporarily
    REVEAL_TRUTH = "reveal_truth"    # expose someone's true stance/beliefs
    RECONCILE = "reconcile"          # reduce/remove a grievance

    # Blunt (expensive, downstream)
    CAUSE_EVENT = "cause_event"      # trigger a raid, famine, etc
    SMITE = "smite"                  # damage/kill an agent
    MIRACLE = "miracle"              # heal, feed, resource injection


@dataclass
class Modifier:
    """A temporary change to an agent's evaluation landscape.

    Modifiers are how interventions take effect. They alter the stakes,
    situation, or virtues used in evaluation for a duration.
    """
    target: str                      # agent name
    axis: str | None = None          # virtue axis affected (or None for material)
    delta: float = 0.0               # how much to shift (-1 to 1)
    duration: int = 50               # ticks until expiry
    created_tick: int = 0
    source: str = "oracle"           # what created this modifier

    def is_expired(self, current_tick: int) -> bool:
        return current_tick - self.created_tick >= self.duration

    def strength(self, current_tick: int) -> float:
        """Modifiers decay linearly over their duration."""
        age = current_tick - self.created_tick
        if age >= self.duration:
            return 0.0
        return self.delta * (1.0 - age / self.duration)


@dataclass
class Intervention:
    """A player action that affects the simulation."""
    kind: InterventionKind
    scope: InterventionScope
    target: str                      # agent name, faction id, or "colony"
    params: dict = field(default_factory=dict)  # kind-specific parameters
    cost: int = 0                    # calculated from impact
    tick: int = 0                    # when it was applied

    # Result tracking
    applied: bool = False
    modifiers_created: list[Modifier] = field(default_factory=list)
    impact_delta: float = 0.0        # total satisfaction shift caused


@dataclass
class OracleState:
    """The player's oracle state — resources and powers."""
    # Intervention currency
    points: int = 100
    points_max: int = 100
    regen_per_tick: float = 0.5

    # Accumulated fractional points (for regen)
    _point_accumulator: float = 0.0

    # Belief/prayer system
    belief: BeliefState = field(default_factory=BeliefState)

    # History
    interventions: list[Intervention] = field(default_factory=list)
    active_modifiers: list[Modifier] = field(default_factory=list)

    # Unlocked powers (from tech tree, future)
    unlocked: set[str] = field(default_factory=lambda: {
        "whisper", "doubt", "inspire",  # base powers
        "preview_50",                    # base preview
    })

    # Preview state
    last_preview_tick: int = -100
    preview_cooldown: int = 20

    def tick(self, current_tick: int) -> None:
        """Regenerate points, expire modifiers."""
        # Regen - use belief-based regen if artifact discovered
        regen = self.belief.point_regen() if self.belief.artifact_discovered else self.regen_per_tick
        self._point_accumulator += regen
        if self._point_accumulator >= 1.0:
            gain = int(self._point_accumulator)
            self.points = min(self.points_max, self.points + gain)
            self._point_accumulator -= gain

        # Expire modifiers
        self.active_modifiers = [
            m for m in self.active_modifiers
            if not m.is_expired(current_tick)
        ]

    def can_afford(self, cost: int) -> bool:
        return self.points >= cost

    def spend(self, cost: int) -> bool:
        if not self.can_afford(cost):
            return False
        self.points -= cost
        return True

    def can_preview(self, current_tick: int) -> bool:
        return current_tick - self.last_preview_tick >= self.preview_cooldown


@dataclass
class PreviewResult:
    """What happens if you do nothing (or apply an intervention) for N ticks."""
    start_tick: int
    end_tick: int

    # Key outcomes
    deaths: list[tuple[int, str]] = field(default_factory=list)  # tick, name
    leader_changes: list[tuple[int, str, str]] = field(default_factory=list)  # tick, old, new
    coups: list[tuple[int, str]] = field(default_factory=list)  # tick, faction
    raids: list[tuple[int, bool]] = field(default_factory=list)  # tick, repelled?
    faction_changes: list[tuple[int, str, str]] = field(default_factory=list)  # tick, agent, joined/left

    # Aggregate shifts
    avg_satisfaction_delta: float = 0.0
    food_delta: float = 0.0
    population_delta: int = 0

    # The forked colony at end state (for deep inspection)
    final_state: Colony | None = None
