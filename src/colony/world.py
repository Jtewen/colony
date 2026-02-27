"""Colony state — backward-compat re-export layer.

All real logic lives in types.py, economy.py, combat.py, politics.py.
This module re-exports everything so existing ``from colony.world import ...``
statements continue to work.
"""

# --- Pure data types ---
from colony.types import (  # noqa: F401
    Transfer,
    build_pools_map,
    Policy,
    compute_leader_policy,
    Faction,
    Event,
    Colony,
)

# --- Economy ---
from colony.economy import (  # noqa: F401
    ROLE_ENERGY_COST,
    SPOILAGE_RATES,
    WEAPONS_DECAY,
    SKILL_XP_PER_TICK,
    advance_needs,
    produce,
    distribute_resources,
    remove_dead,
)

# --- Combat ---
from colony.combat import (  # noqa: F401
    resolve_raid,
    check_mental_breaks,
)

# --- Politics ---
from colony.politics import (  # noqa: F401
    tick_faction_strategies,
    leader_actions,
)
