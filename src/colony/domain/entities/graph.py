"""Social graph — relationships, trust propagation, cluster detection."""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from colony.agent import Agent


@dataclass
class Relationship:
    trust: float = 0.0  # -1 to 1 (directed: A's trust of B)
    familiarity: float = 0.0  # 0 to 1 (undirected, stored on both)
    last_interaction: int = 0
    interaction_count: int = 0


class SocialGraph:
    """Directed trust graph. Keyed by (from_name, to_name)."""

    def __init__(self) -> None:
        self.edges: dict[tuple[str, str], Relationship] = {}

    def get_rel(self, a_name: str, b_name: str) -> Relationship:
        key = (a_name, b_name)
        if key not in self.edges:
            self.edges[key] = Relationship()
        return self.edges[key]

    def trust_between(self, a_name: str, b_name: str) -> float:
        return self.get_rel(a_name, b_name).trust

    def mutual_trust(self, a_name: str, b_name: str) -> float:
        return min(self.trust_between(a_name, b_name), self.trust_between(b_name, a_name))

    def neighbors(self, agent_name: str, threshold: float = 0.1) -> list[str]:
        """Agents this agent has familiarity with above threshold."""
        result = []
        for (a, b), rel in self.edges.items():
            if a == agent_name and rel.familiarity > threshold:
                result.append(b)
        return result

    def neighbors_by_distance(self, agent_name: str, max_dist: int = 3) -> list[tuple[str, int]]:
        """BFS from agent, returns (name, distance) pairs."""
        visited = {agent_name}
        queue: deque[tuple[str, int]] = deque()
        result = []
        for n in self.neighbors(agent_name):
            if n not in visited:
                queue.append((n, 1))
                visited.add(n)
        while queue:
            name, dist = queue.popleft()
            result.append((name, dist))
            if dist < max_dist:
                for n in self.neighbors(name):
                    if n not in visited:
                        queue.append((n, dist + 1))
                        visited.add(n)
        return result

    def update_relationship(self, a_name: str, b_name: str, approval: float, tick: int) -> None:
        """Adjust trust from a->b based on observed approval, bump familiarity."""
        rel = self.get_rel(a_name, b_name)
        rel.trust = 0.8 * rel.trust + 0.2 * approval
        rel.trust = max(-1.0, min(1.0, rel.trust))
        rel.familiarity = min(1.0, rel.familiarity + 0.05)
        rel.last_interaction = tick
        rel.interaction_count += 1

    def remove_agent(self, name: str) -> None:
        """Remove all edges involving an agent."""
        to_remove = [k for k in self.edges if name in k]
        for k in to_remove:
            del self.edges[k]

    def cluster_by_trust(self, agent_names: list[str], threshold: float = 0.3) -> list[list[str]]:
        """Cluster agents by mutual high trust.

        An agent can only join a cluster if their AVERAGE mutual trust with
        existing cluster members exceeds threshold. This prevents mega-blobs
        where transitive connections bridge dissimilar agents.
        """
        # Sort agents by their max trust with anyone — most trusting agents seed clusters first
        agent_max_trust = []
        for name in agent_names:
            max_t = max(
                (self.mutual_trust(name, other) for other in agent_names if other != name),
                default=0.0,
            )
            agent_max_trust.append((name, max_t))
        agent_max_trust.sort(key=lambda x: -x[1])

        clusters: list[list[str]] = []
        assigned: set[str] = set()

        for name, _ in agent_max_trust:
            if name in assigned:
                continue
            # Try to join an existing cluster
            best_cluster = None
            best_avg = -1.0
            for i, cluster in enumerate(clusters):
                avg_trust = sum(self.mutual_trust(name, m) for m in cluster) / len(cluster)
                if avg_trust >= threshold and avg_trust > best_avg:
                    best_avg = avg_trust
                    best_cluster = i
            if best_cluster is not None:
                clusters[best_cluster].append(name)
                assigned.add(name)
            else:
                # Start a new cluster
                clusters.append([name])
                assigned.add(name)

        return clusters


def bootstrap_relationships(agents: list[Agent], graph: SocialGraph, rng: random.Random) -> None:
    """Give each agent 3-5 initial relationships with small random trust."""
    for agent in agents:
        others = [a for a in agents if a.name != agent.name]
        num_contacts = min(rng.randint(3, 5), len(others))
        contacts = rng.sample(others, num_contacts)
        for other in contacts:
            trust = rng.uniform(-0.2, 0.4)
            familiarity = rng.uniform(0.1, 0.3)
            for a, b in [(agent.name, other.name), (other.name, agent.name)]:
                rel = graph.get_rel(a, b)
                if rel.interaction_count == 0:  # don't overwrite existing
                    rel.trust = trust + rng.uniform(-0.1, 0.1)
                    rel.familiarity = familiarity
                    rel.interaction_count = 1
