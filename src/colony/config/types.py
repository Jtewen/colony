"""Configuration dataclasses — all tunable parameters in one place.

Frozen dataclasses for immutability. Import DEFAULT from config.default for standard values.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EconomyConfig:
    """Production, consumption, and resource dynamics."""
    role_energy_cost: dict[str, float]
    spoilage_rates: dict[str, float]
    weapons_decay: float
    skill_xp_per_tick: float
    # Production base rates per tick
    gather_food: float
    guard_salvage: float
    doctor_medicine: float
    politick_luxury: float
    # Needs advancement
    hunger_rate: float
    energy_recovery: float
    health_regen: float
    full_portion: float


@dataclass(frozen=True)
class PoliticsConfig:
    """Faction formation, elections, coups."""
    faction_trust_threshold: float
    faction_min_size: int
    faction_strategy_interval: int
    coup_cooldown: int
    coup_prep_time: int
    election_interval: int
    policy_inertia_base: float


@dataclass(frozen=True)
class SimConfig:
    """Main loop timing and thresholds."""
    inertia: float
    action_threshold: float
    faction_check_interval: int
    interaction_interval: int
    coup_check_interval: int
    raid_base_interval: int
    raid_strength_base: float


@dataclass(frozen=True)
class EvaluationConfig:
    """Stakes and material weights for each context type."""
    # Stakes: dict[context_kind, dict[axis, relevance]]
    stakes: dict[str, dict[str, float]]
    # Material weight per context (how much non-ideological reality matters)
    material_weights: dict[str, float]


@dataclass(frozen=True)
class InfoConfig:
    """Information propagation and belief formation."""
    credence_direct: float
    credence_relay: float
    credence_smear: float
    credence_decay: float


@dataclass(frozen=True)
class PlayerConfig:
    """Player (oracle) mechanics."""
    awe_decay: float
    psi_vision_interval: int
    visit_base_chance: float


@dataclass(frozen=True)
class GameConfig:
    """Top-level config containing all subsystems."""
    economy: EconomyConfig
    politics: PoliticsConfig
    sim: SimConfig
    evaluation: EvaluationConfig
    info: InfoConfig
    player: PlayerConfig
