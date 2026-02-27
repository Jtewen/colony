"""Config module — import DEFAULT for standard game config."""

from .default import DEFAULT
from .types import (
    EconomyConfig,
    EvaluationConfig,
    GameConfig,
    InfoConfig,
    PlayerConfig,
    PoliticsConfig,
    SimConfig,
)

__all__ = [
    "DEFAULT",
    "EconomyConfig",
    "EvaluationConfig",
    "GameConfig",
    "InfoConfig",
    "PlayerConfig",
    "PoliticsConfig",
    "SimConfig",
]
