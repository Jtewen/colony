"""Simulation package — main tick cycle, action selection, event propagation.

This package contains the core simulation loop and its subsystems:
- context: Context building and satisfaction updates
- actions: Action selection logic
- concerns: Concern-driven action handling (grievances, gratitude, etc.)
- propagation: Event propagation and dirty context handling
- interactions: Social interactions, trade, conversations
- init: Colony initialization
- perturbations: Player awakening, scripted directives, agent death
- tick: Main tick orchestration
- main: Entry points (run, run_oracle_mode, main)
"""

# Re-export from submodules
from .context import build_context, update_satisfaction, INERTIA
from .propagation import propagate_event, process_pending_dirty
from .interactions import run_interactions
from .init import initialize_colony
from .perturbations import awaken_player, inject_scripted_directives, kill_agent, SCRIPTED_DIRECTIVES

# Import remaining from the legacy module until fully migrated
# These will be moved to their own submodules
from colony.domain.simulation_legacy import (
    # Action selection
    choose_action,
    # Concern handling
    check_concern_action,
    # Tick orchestration
    _tick,
    _run_single_tick,
    # Entry points
    run,
    run_oracle_mode,
    main,
    # Constants
    ACTION_THRESHOLD,
    FACTION_CHECK_INTERVAL,
    INTERACTION_INTERVAL,
    COUP_CHECK_INTERVAL,
    RAID_BASE_INTERVAL,
    RAID_STRENGTH_BASE,
)

# Re-export produce from economy (used by oracle/fork.py)
from colony.domain.systems.economy import produce

__all__ = [
    # Context
    "build_context",
    "update_satisfaction",
    "INERTIA",
    # Propagation
    "propagate_event",
    "process_pending_dirty",
    # Interactions
    "run_interactions",
    # Init
    "initialize_colony",
    # Perturbations
    "awaken_player",
    "inject_scripted_directives",
    "kill_agent",
    "SCRIPTED_DIRECTIVES",
    # Action selection (from legacy)
    "choose_action",
    # Concern handling (from legacy)
    "check_concern_action",
    # Tick (from legacy)
    "_tick",
    "_run_single_tick",
    # Entry points (from legacy)
    "run",
    "run_oracle_mode",
    "main",
    # Constants
    "ACTION_THRESHOLD",
    "FACTION_CHECK_INTERVAL",
    "INTERACTION_INTERVAL",
    "COUP_CHECK_INTERVAL",
    "RAID_BASE_INTERVAL",
    "RAID_STRENGTH_BASE",
    # Economy (re-exported for oracle/fork.py)
    "produce",
]
