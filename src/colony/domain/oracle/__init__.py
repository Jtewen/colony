"""Oracle system — divine intervention mechanics.

The player is an oracle with limited intervention currency.
They can preview futures and make subtle nudges to influence outcomes.
Believers generate prayers that the oracle can answer for points and faith.
"""

from .types import (
    Intervention,
    InterventionKind,
    InterventionScope,
    Modifier,
    OracleState,
    PreviewResult,
)
from .interventions import (
    apply_intervention,
    calculate_cost,
    get_effective_virtues,
)
from .fork import (
    fork_colony,
    fork_graph,
    preview,
    compare_futures,
)
from .belief import (
    BeliefState,
    Prayer,
    PrayerType,
    generate_prayers,
    process_ignored_prayers,
    check_artifact_discovery,
    answer_prayer,
    witness_miracle,
    intervention_cost_multiplier,
)

__all__ = [
    # Types
    "Intervention",
    "InterventionKind",
    "InterventionScope",
    "Modifier",
    "OracleState",
    "PreviewResult",
    # Interventions
    "apply_intervention",
    "calculate_cost",
    "get_effective_virtues",
    # Forking
    "fork_colony",
    "fork_graph",
    "preview",
    "compare_futures",
    # Belief/Prayer system
    "BeliefState",
    "Prayer",
    "PrayerType",
    "generate_prayers",
    "process_ignored_prayers",
    "check_artifact_discovery",
    "answer_prayer",
    "witness_miracle",
    "intervention_cost_multiplier",
]
