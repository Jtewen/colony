"""Core data types — Transfer, Policy, Faction, Event, Colony.

Pure data and small helpers. No simulation logic, no imports from other colony
modules except agent.py. Everything else imports from here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .agent import AXES, Agent, Debt


# ---------------------------------------------------------------------------
# Transfer — the universal economic action
# ---------------------------------------------------------------------------
# Every economic interaction is a transfer between pools. Taxation, patronage,
# punishment (confiscation), bribery, trade, theft, sharing — all the same
# primitive. The source and target are any entity with a `pools` dict (Agent,
# Faction, Colony). Adding a new resource type means nothing changes here.

@dataclass
class Transfer:
    """Move a quantity of a resource between two pool-holders."""
    resource: str           # "food", "weapons", "medicine", etc.
    amount: float           # how much to move (clamped to available)
    source: str             # name/id of source entity
    target: str             # name/id of target entity
    kind: str = "transfer"  # "tax", "patronage", "theft", "share", "trade", etc.

    def execute(self, pools_map: dict[str, dict[str, float]]) -> float:
        """Execute the transfer. Returns actual amount moved.

        pools_map: maps entity name/id to their pools dict.
        Source must have enough of the resource; amount is clamped.
        """
        src = pools_map.get(self.source)
        tgt = pools_map.get(self.target)
        if src is None or tgt is None:
            return 0.0
        available = src.get(self.resource, 0.0)
        actual = min(self.amount, available)
        if actual <= 0:
            return 0.0
        src[self.resource] = src.get(self.resource, 0.0) - actual
        tgt[self.resource] = tgt.get(self.resource, 0.0) + actual
        return actual


def build_pools_map(colony: Colony) -> dict[str, dict[str, float]]:
    """Build a name→pools dict for all entities in the colony.

    Used by Transfer.execute(). Keys are agent names, faction ids,
    and "colony" for the colony-level pool.
    """
    pm: dict[str, dict[str, float]] = {"colony": colony.pools}
    for a in colony.population:
        pm[a.name] = a.pools
    for f in colony.factions:
        pm[f.id] = f.pools
    return pm


# ---------------------------------------------------------------------------
# Policy — continuous allocation, not discrete modes
# ---------------------------------------------------------------------------

@dataclass
class Policy:
    """Continuous resource allocation. Each dimension 0-1, sum to 1.

    food: emphasis on food production (gatherer effectiveness bonus)
    defense: emphasis on military (guard effectiveness bonus)
    growth: emphasis on expansion/politics (social influence bonus)

    The leader adjusts these each tick based on their ideology vs material
    pressure vs coalition demands. Politics is in the tradeoffs.
    """
    food: float = 0.5
    defense: float = 0.3
    growth: float = 0.2

    def normalize(self) -> None:
        """Ensure allocations sum to 1."""
        total = self.food + self.defense + self.growth
        if total > 0:
            self.food /= total
            self.defense /= total
            self.growth /= total
        else:
            self.food = 0.34
            self.defense = 0.33
            self.growth = 0.33

    def production_multipliers(self) -> dict[str, float]:
        """Convert allocation to role effectiveness multipliers.

        Each dimension maps 0.0→0.5x, 0.33→1.0x, 0.66→1.5x, 1.0→2.0x.
        So "balanced" (0.33 each) gives everyone 1.0x. Leaning hard into
        food (0.7) gives gatherers 1.6x but tanks the others.
        """
        def _mult(v: float) -> float:
            return 0.5 + v * 1.5  # 0→0.5, 0.33→1.0, 0.67→1.5, 1.0→2.0

        return {
            "gather": _mult(self.food),
            "guard": _mult(self.defense),
            "politick": _mult(self.growth),
            "doctor": 0.8 + self.food * 0.4,  # doctors benefit slightly from food emphasis
        }

    def ideological_bias(self) -> dict[str, float]:
        """Convert allocation to a virtue-axis situation vector for regime eval.

        Instead of 3 discrete bias tables, this interpolates. High food
        allocation serves collective/stable agents. High growth serves
        ambitious/open agents. High defense serves narrow-trust/stable agents.
        """
        return {
            "individual_collective": (self.food * 0.7 + self.defense * -0.3 + self.growth * -0.6),
            "honesty_deception": (self.food * 0.1 + self.defense * -0.4 + self.growth * 0.1),
            "stability_neuroticism": (self.food * 0.6 + self.defense * 0.6 + self.growth * -0.8),
            "ambition": (self.food * -0.8 + self.defense * -0.4 + self.growth * 0.9),
            "openness_rigidity": (self.food * -0.3 + self.defense * -0.6 + self.growth * 0.7),
            "trust_radius": (self.food * 0.3 + self.defense * -0.7 + self.growth * 0.4),
        }

    @property
    def label(self) -> str:
        """Human-readable summary of allocation emphasis."""
        parts = []
        if self.food > 0.4:
            parts.append(f"food:{self.food:.0%}")
        if self.defense > 0.4:
            parts.append(f"def:{self.defense:.0%}")
        if self.growth > 0.4:
            parts.append(f"grow:{self.growth:.0%}")
        if not parts:
            parts = [f"f:{self.food:.0%} d:{self.defense:.0%} g:{self.growth:.0%}"]
        return " ".join(parts)


def compute_leader_policy(
    leader: Agent,
    colony: Colony,
    old_policy: Policy,
) -> Policy:
    """Leader adjusts policy each tick based on ideology + material pressure + coalition."""
    # --- Ideological preference ---
    ambition = leader.virtues["ambition"]
    collective = leader.virtues["individual_collective"]
    stability = leader.virtues["stability_neuroticism"]
    trust = leader.virtues["trust_radius"]

    ideal_food = 0.33 + collective * 0.15 + stability * 0.1 - ambition * 0.1
    ideal_defense = 0.33 - trust * 0.1 + stability * 0.05 - ambition * 0.05
    ideal_growth = 0.33 + ambition * 0.2 - stability * 0.1 - collective * 0.1

    # --- Material pressure ---
    pop = max(len(colony.population), 1)
    food_per_cap = colony.food / pop
    avg_hunger = sum(a.hunger for a in colony.population) / pop
    avg_health = sum(a.health for a in colony.population) / pop

    resistance = 0.1 + ambition * 0.2
    food_pressure = max(0.0, avg_hunger - 0.3) * 1.5 * (1.0 - resistance)
    food_pressure += max(0.0, 1.0 - food_per_cap) * 0.4 * (1.0 - resistance)

    health_crisis = max(0.0, 0.7 - avg_health)
    defense_pressure = health_crisis * 0.5 * (1.0 - resistance * 0.5)
    ticks_since_raid = colony.tick - (colony.next_raid_tick - 60)
    if ticks_since_raid < 20:
        defense_pressure += 0.15

    # --- Blend ideology with pressure ---
    target_food = max(0.05, ideal_food + food_pressure)
    target_defense = max(0.05, ideal_defense + defense_pressure)
    target_growth = max(0.05, ideal_growth)

    total = target_food + target_defense + target_growth
    target_food /= total
    target_defense /= total
    target_growth /= total

    # --- Inertia ---
    inertia = 0.85 - food_pressure * 0.3 - defense_pressure * 0.2
    inertia = max(0.5, min(0.95, inertia))

    new_food = inertia * old_policy.food + (1 - inertia) * target_food
    new_defense = inertia * old_policy.defense + (1 - inertia) * target_defense
    new_growth = inertia * old_policy.growth + (1 - inertia) * target_growth

    result = Policy(food=new_food, defense=new_defense, growth=new_growth)
    result.normalize()
    return result


@dataclass
class Faction:
    id: str
    members: list[str]  # agent names
    leader: str | None = None
    coherence: float = 1.0
    directive: str = "do_nothing"  # current strategic directive
    directive_tick: int = -100  # when the directive was last set
    last_eval_tick: int = -100  # when we last evaluated strategy
    pools: dict[str, float] = field(default_factory=dict)  # faction stockpile

    def virtue_centroid(self, agents_map: dict[str, Agent]) -> dict[str, float]:
        present = [agents_map[n] for n in self.members if n in agents_map]
        if not present:
            return {a: 0.0 for a in AXES}
        return {
            axis: sum(a.virtues[axis] for a in present) / len(present)
            for axis in AXES
        }

    def compute_coherence(self, agents_map: dict[str, Agent]) -> float:
        """How similar members' virtues are. 1 = identical, 0 = maximally spread."""
        centroid = self.virtue_centroid(agents_map)
        present = [agents_map[n] for n in self.members if n in agents_map]
        if len(present) < 2:
            return 1.0
        avg_dist = 0.0
        for agent in present:
            dist = sum(abs(agent.virtues[a] - centroid[a]) for a in AXES) / len(AXES)
            avg_dist += dist
        avg_dist /= len(present)
        return max(0.0, 1.0 - avg_dist)


@dataclass
class Event:
    tick: int
    source: str  # agent name
    kind: str  # "job_change", "faction_join", "faction_leave", "share_food", "hoard_food", etc.
    context_kind: str  # which context this dirties for observers
    detail: str = ""
    # Spatial — stored for future map rendering
    x: float = 0.0
    y: float = 0.0


@dataclass
class Colony:
    population: list[Agent]
    factions: list[Faction] = field(default_factory=list)
    tick: int = 0
    event_log: list[Event] = field(default_factory=list)
    pending_dirty: list[tuple[str, str, int]] = field(default_factory=list)

    # Resource pools — colony-level shared stores.
    pools: dict[str, float] = field(default_factory=lambda: {"food": 50.0})

    # Political state
    leader: str | None = None
    policy: Policy = field(default_factory=Policy)
    leader_tenure: int = 0

    # Election & coup state
    election_interval: int = 50  # more frequent elections make vote debts matter
    next_election_tick: int = 50
    last_coup_tick: int = -100
    prisoners: list[Agent] = field(default_factory=list)

    # Raid state
    next_raid_tick: int = 50
    raid_difficulty: float = 1.0

    @property
    def food(self) -> float:
        return self.pools.get("food", 0.0)

    @food.setter
    def food(self, value: float) -> None:
        self.pools["food"] = value

    @property
    def agents_map(self) -> dict[str, Agent]:
        return {a.name: a for a in self.population}

    def faction_of(self, agent_name: str) -> Faction | None:
        for f in self.factions:
            if agent_name in f.members:
                return f
        return None
