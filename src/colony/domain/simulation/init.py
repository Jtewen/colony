"""Colony initialization."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from colony.domain.entities import CONTEXT_KINDS, ROLE_PRIMARY_SKILL, create_agent
from colony.domain.entities.types import Colony

if TYPE_CHECKING:
    pass


def initialize_colony(num_agents: int, rng: random.Random) -> Colony:
    """Create a new colony with the given number of agents."""
    agents = [create_agent(f"Agent_{i:02d}", rng) for i in range(num_agents)]
    skill_to_role = {v: k for k, v in ROLE_PRIMARY_SKILL.items()}
    num_gather = 0
    min_gatherers = int(num_agents * 0.6)
    for a in agents:
        best_skill, _ = a.best_skill()
        natural_role = skill_to_role.get(best_skill, "gather")
        if natural_role != "gather" and num_gather < min_gatherers:
            a.role = "gather"
        elif a.can_do_role(natural_role):
            a.role = natural_role
        else:
            a.role = "gather"
        if a.role == "gather":
            num_gather += 1
        a.dirty_contexts = set(CONTEXT_KINDS)
    return Colony(population=agents, pools={"food": num_agents * 3.0})
