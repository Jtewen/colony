"""Politics — factions, elections, coups, leader actions, faction strategies.

Everything about who's in charge, who wants to be, and how power is exercised.
"""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from colony.agent import AXES, Agent
from colony.evaluate import Context, evaluate, evaluate_faction_strategy
from colony.graph import SocialGraph
from colony.info import inject_belief
from colony.types import Colony, Event, Faction, Policy, Transfer, build_pools_map, compute_leader_policy

if TYPE_CHECKING:
    from colony.config import PoliticsConfig

# ---------------------------------------------------------------------------
# Backward-compat constants (use config instead)
# ---------------------------------------------------------------------------

FACTION_TRUST_THRESHOLD = 0.35
FACTION_MIN_SIZE = 3
FACTION_STRATEGY_INTERVAL = 15
COUP_COOLDOWN = 50
COUP_PREP_TIME = 15


# ---------------------------------------------------------------------------
# Faction detection and maintenance
# ---------------------------------------------------------------------------

_next_faction_id = 0


def _gen_faction_id() -> str:
    global _next_faction_id
    _next_faction_id += 1
    return f"F{_next_faction_id}"


def update_factions(colony: Colony, graph: SocialGraph, cfg: PoliticsConfig | None = None) -> None:
    """Detect clusters, create/update/dissolve factions."""
    trust_threshold = cfg.faction_trust_threshold if cfg else FACTION_TRUST_THRESHOLD
    min_size = cfg.faction_min_size if cfg else FACTION_MIN_SIZE

    agents_map = colony.agents_map
    names = [a.name for a in colony.population]
    clusters = graph.cluster_by_trust(names, threshold=trust_threshold)

    claimed: set[str] = set()
    new_factions: list[Faction] = []

    for cluster in clusters:
        if len(cluster) < min_size:
            continue

        best_overlap_faction = None
        best_overlap = 0
        for f in colony.factions:
            overlap = len(set(cluster) & set(f.members))
            if overlap > best_overlap:
                best_overlap = overlap
                best_overlap_faction = f

        if best_overlap_faction and best_overlap >= len(cluster) * 0.5:
            best_overlap_faction.members = cluster
            best_overlap_faction.coherence = best_overlap_faction.compute_coherence(agents_map)
            new_factions.append(best_overlap_faction)
        else:
            f = Faction(id=_gen_faction_id(), members=cluster)
            f.coherence = f.compute_coherence(agents_map)
            new_factions.append(f)

        claimed.update(cluster)

    for f in new_factions:
        _elect_faction_leader(f, agents_map, graph)

    old_membership = {a.name: a.faction_id for a in colony.population}

    for agent in colony.population:
        agent.faction_id = None
    for f in new_factions:
        for name in f.members:
            if name in agents_map:
                agents_map[name].faction_id = f.id
                if old_membership.get(name) != f.id:
                    agents_map[name].faction_joined_tick = colony.tick

    old_ids = {f.id for f in colony.factions}
    new_ids = {f.id for f in new_factions}
    for agent in colony.population:
        old_fid = old_membership.get(agent.name)
        new_fid = agent.faction_id
        if old_fid != new_fid:
            agent.dirty_contexts.add("regime")
        elif old_ids != new_ids:
            agent.dirty_contexts.add("regime")

    new_factions = [f for f in new_factions if f.members]
    colony.factions = new_factions


def _elect_faction_leader(faction: Faction, agents_map: dict[str, Agent], graph: SocialGraph) -> None:
    """Leader = highest (ambition * average trust from members)."""
    best_name = None
    best_score = -999.0
    for name in faction.members:
        if name not in agents_map:
            continue
        a = agents_map[name]
        avg_trust = 0.0
        count = 0
        for other_name in faction.members:
            if other_name != name:
                avg_trust += graph.trust_between(other_name, name)
                count += 1
        avg_trust = avg_trust / max(count, 1)
        score = a.virtues["ambition"] * 0.6 + avg_trust * 0.4
        if score > best_score:
            best_score = score
            best_name = name
    faction.leader = best_name


# ---------------------------------------------------------------------------
# Faction strategies
# ---------------------------------------------------------------------------

def tick_faction_strategies(colony: Colony, rng: random.Random, cfg: PoliticsConfig | None = None) -> list[Event]:
    """Each faction evaluates strategic options and executes its directive."""
    strategy_interval = cfg.faction_strategy_interval if cfg else FACTION_STRATEGY_INTERVAL

    events: list[Event] = []
    agents_map = colony.agents_map

    for faction in colony.factions:
        if len(faction.members) < 2:
            continue
        if colony.tick - faction.last_eval_tick < strategy_interval:
            continue

        faction.last_eval_tick = colony.tick
        strategy, score = evaluate_faction_strategy(faction, colony)
        # Only update directive_tick if strategy changed (preserve prep time)
        if strategy != faction.directive:
            faction.directive = strategy
            faction.directive_tick = colony.tick

        if strategy == "do_nothing":
            continue

        leader_agent = agents_map.get(faction.leader) if faction.leader else None

        if strategy == "smear_leader" and colony.leader and colony.leader not in faction.members:
            target_name = colony.leader
            smear_signal = {
                "ambition": 0.8,
                "honesty_deception": -0.7,
                "individual_collective": -0.6,
                "stability_neuroticism": -0.5,
            }
            for member_name in faction.members:
                member = agents_map.get(member_name)
                if not member or not member.alive:
                    continue
                social_skill = member.skills.get("social", 0.0) / 20.0
                schemer_bonus = 0.3 if "schemer" in member.traits else 0.0
                effectiveness = min(1.0, social_skill * 0.7 + schemer_bonus)
                if effectiveness < 0.15:
                    continue
                if "honest" in member.traits:
                    continue

                for agent in colony.population:
                    if not agent.alive or agent.name in faction.members:
                        continue
                    if agent.credence.get(target_name, 0.0) > 0.6:
                        continue
                    scaled_signal = {
                        k: v * effectiveness for k, v in smear_signal.items()
                    }
                    inject_belief(agent, target_name, scaled_signal)
                    agent.dirty_contexts.add("regime")

            events.append(Event(
                colony.tick, faction.id, "faction_strategy:smear",
                "regime", f"smear campaign against {target_name}"
            ))

        elif strategy == "coup" and colony.leader and colony.leader not in faction.members:
            for member_name in faction.members:
                member = agents_map.get(member_name)
                if not member or not member.alive:
                    continue
                if "content" in member.traits:
                    continue
                member.satisfaction["regime"] -= 0.15
                member.dirty_contexts.update({"regime", "factional"})

            events.append(Event(
                colony.tick, faction.id, "faction_strategy:coup_prep",
                "regime", f"preparing coup against {colony.leader}"
            ))

        elif strategy == "campaign" and colony.leader:
            candidate = faction.leader or faction.members[0]
            for member_name in faction.members:
                member = agents_map.get(member_name)
                if not member or not member.alive:
                    continue
                social_skill = member.skills.get("social", 0.0) / 20.0
                for agent in colony.population:
                    if not agent.alive or agent.name in faction.members:
                        continue
                    old_rel = agent.relationships.get(candidate, 0.0)
                    boost = social_skill * 0.04
                    if "schemer" in member.traits:
                        boost *= 1.5
                    if "honest" in member.traits:
                        boost *= 0.7
                        agent.stance_credence[candidate] = min(
                            1.0, agent.stance_credence.get(candidate, 0.0) + 0.01
                        )
                    agent.relationships[candidate] = min(1.0, old_rel + boost)
                    agent.dirty_contexts.add("regime")

            events.append(Event(
                colony.tick, faction.id, "faction_strategy:campaign",
                "regime", f"campaigning for {candidate}"
            ))

        elif strategy == "build_coalition":
            for member_name in faction.members:
                member = agents_map.get(member_name)
                if not member or not member.alive:
                    continue
                member.dirty_contexts.add("social")
                for agent in colony.population:
                    if agent.alive and agent.faction_id is None and agent.name != member_name:
                        old_trust = member.relationships.get(agent.name, 0.0)
                        social_bonus = member.skills.get("social", 0.0) / 20.0 * 0.05
                        member.relationships[agent.name] = min(1.0, old_trust + social_bonus)

            events.append(Event(
                colony.tick, faction.id, "faction_strategy:coalition",
                "social", "building coalition"
            ))

        elif strategy == "hoard_resources":
            for member_name in faction.members:
                member = agents_map.get(member_name)
                if not member or not member.alive:
                    continue
                if "generous" in member.traits:
                    continue
                member.satisfaction["immediate"] += 0.05
                member.dirty_contexts.add("immediate")

            events.append(Event(
                colony.tick, faction.id, "faction_strategy:hoard",
                "immediate", "hoarding resources"
            ))

    return events


# ---------------------------------------------------------------------------
# Leader actions — surveillance + coercion
# ---------------------------------------------------------------------------

def leader_actions(colony: Colony, rng: random.Random) -> list[Event]:
    """Leader exercises power: informants relay info, punishment via confiscation."""
    events: list[Event] = []
    if not colony.leader:
        return events

    agents_map = colony.agents_map
    leader = agents_map.get(colony.leader)
    if not leader:
        return events

    authority = colony.policy.defense * 2.0
    paranoia = max(0.0, -leader.virtues["trust_radius"])
    authority = authority * 0.5 + paranoia * 0.3 + leader.virtues["ambition"] * 0.2

    # === INFORMANTS ===
    for agent in colony.population:
        if not agent.alive or agent.name == colony.leader:
            continue
        loyalty = agent.relationships.get(colony.leader, 0.0)
        if loyalty < 0.2:
            continue
        inform_chance = loyalty * 0.15
        if "schemer" in agent.traits:
            inform_chance *= 2.0
        if "honest" in agent.traits and agent.satisfaction.get("regime", 0.0) < -0.1:
            inform_chance = 0.0

        if rng.random() > inform_chance:
            continue

        for name, stance in agent.believed_stances.items():
            if stance < -0.1 and name != colony.leader and name in agents_map:
                cred = agent.stance_credence.get(name, 0.0)
                if cred < 0.1:
                    continue
                old = leader.believed_stances.get(name, 0.0)
                old_cred = leader.stance_credence.get(name, 0.0)
                weight = (1.0 - old_cred) * 0.1 * loyalty * cred
                leader.believed_stances[name] = max(-1.0, min(1.0,
                    (1.0 - weight) * old + weight * stance))
                leader.stance_credence[name] = min(0.8, old_cred + 0.02 * loyalty)

    # === PUNISHMENT ===
    if authority < 0.2:
        return events

    pools_map = build_pools_map(colony)

    for agent in colony.population:
        if not agent.alive or agent.name == colony.leader:
            continue

        believed_stance = leader.believed_stances.get(agent.name, 0.0)
        leader_cred = leader.stance_credence.get(agent.name, 0.0)

        if believed_stance > -0.15 or leader_cred < 0.15:
            continue

        punish_prob = authority * leader_cred * abs(believed_stance) * 0.1
        if rng.random() > punish_prob:
            continue

        has_enforcer = any(
            g.role == "guard" and g.alive and g.name != agent.name
            and g.relationships.get(colony.leader, 0.0) > 0
            and g.weapons > agent.weapons
            for g in colony.population
        )
        if not has_enforcer:
            continue

        confiscated = 0.0
        agent_food = agent.pools.get("food", 0.0)
        if agent_food > 0.01:
            t = Transfer("food", agent_food * 0.5, agent.name, colony.leader, kind="confiscate")
            confiscated = t.execute(pools_map)

        damage = min(0.15, authority * 0.05)
        agent.health = max(0.01, agent.health - damage)
        agent.mood = max(0.0, agent.mood - 0.1)
        agent.energy = max(0.0, agent.energy - 0.1)

        agent.dirty_contexts.update({"immediate", "social", "regime", "positional"})
        for other in colony.population:
            if other.alive and other.name != agent.name:
                other.dirty_contexts.add("regime")

        detail = f"{colony.leader} punishes {agent.name} (stance {believed_stance:+.2f}"
        if confiscated > 0.01:
            detail += f", confiscated {confiscated:.2f} food"
        detail += ")"
        events.append(Event(colony.tick, colony.leader, "punish_dissident", "regime", detail))

        agent.relationships[colony.leader] = max(-1.0,
            agent.relationships.get(colony.leader, 0.0) - 0.15)
        for other in colony.population:
            if not other.alive or other.name in (agent.name, colony.leader):
                continue
            if other.virtues["trust_radius"] < -0.2:
                other.relationships[colony.leader] = min(1.0,
                    other.relationships.get(colony.leader, 0.0) + 0.02)
            else:
                other.relationships[colony.leader] = max(-1.0,
                    other.relationships.get(colony.leader, 0.0) - 0.03)
                other.relationships[agent.name] = min(1.0,
                    other.relationships.get(agent.name, 0.0) + 0.02)

    return events


# ---------------------------------------------------------------------------
# Elections
# ---------------------------------------------------------------------------

def elect_initial_leader(colony: Colony, graph: SocialGraph) -> None:
    """Pick the first leader — highest ambition * broad trust."""
    best = None
    best_score = -999.0
    for agent in colony.population:
        if not agent.alive:
            continue
        avg_trust = 0.0
        count = 0
        for other in colony.population:
            if other.name != agent.name and other.alive:
                avg_trust += graph.trust_between(other.name, agent.name)
                count += 1
        avg_trust /= max(count, 1)
        score = agent.virtues["ambition"] * 0.6 + avg_trust * 0.4
        if score > best_score:
            best_score = score
            best = agent
    if best:
        colony.leader = best.name
        colony.policy = Policy()
        colony.leader_tenure = 0


def update_policy(colony: Colony) -> None:
    """Leader adjusts policy allocation based on conditions."""
    if not colony.leader:
        return
    agents_map = colony.agents_map
    leader = agents_map.get(colony.leader)
    if not leader:
        return
    old_policy = colony.policy
    colony.policy = compute_leader_policy(leader, colony, old_policy)


def hold_election(colony: Colony, graph: SocialGraph, rng: random.Random) -> None:
    """Periodic election. Each agent votes for a candidate."""
    if not colony.population:
        return

    agents_map = colony.agents_map

    candidates: set[str] = set()
    if colony.leader and colony.leader in agents_map:
        leader = agents_map[colony.leader]
        if not leader.imprisoned:
            candidates.add(colony.leader)
    for f in colony.factions:
        if f.leader and f.leader in agents_map and not agents_map[f.leader].imprisoned:
            candidates.add(f.leader)
    for a in colony.population:
        if a.alive and not a.imprisoned and a.virtues["ambition"] > 0.6:
            candidates.add(a.name)

    if not candidates:
        colony.next_election_tick = colony.tick + colony.election_interval
        return

    votes: dict[str, float] = {c: 0.0 for c in candidates}
    for voter in colony.population:
        if not voter.alive or voter.imprisoned:
            continue
        regime_sat = voter.satisfaction.get("regime", 0.0)
        for candidate_name in candidates:
            candidate = agents_map[candidate_name]
            rel = voter.relationships.get(candidate_name, 0.0)
            alignment = 0.0
            for axis in AXES:
                alignment += 1.0 - abs(voter.virtues[axis] - candidate.virtues[axis]) / 2.0
            alignment /= len(AXES)

            incumbent_factor = 0.0
            if candidate_name == colony.leader:
                incumbent_factor = regime_sat * 0.3

            # Vote pledge bonus: if voter pledged to vote for this candidate
            pledge_bonus = voter.vote_pledges.get(candidate_name, 0.0) * 0.5

            score = rel * 0.4 + alignment * 0.3 + incumbent_factor + pledge_bonus
            votes[candidate_name] += score

    winner = max(votes, key=votes.get)
    old_leader = colony.leader
    vote_detail = ", ".join(f"{n}:{v:.1f}" for n, v in sorted(votes.items(), key=lambda x: -x[1])[:4])

    if winner != old_leader:
        colony.leader = winner
        colony.leader_tenure = 0
        colony.event_log.append(Event(
            colony.tick, winner, "election_won",
            "regime",
            f"{winner} elected (was {old_leader}). Votes: [{vote_detail}]"
        ))
    else:
        colony.leader_tenure += colony.election_interval
        colony.event_log.append(Event(
            colony.tick, winner, "election_incumbent",
            "regime",
            f"{winner} re-elected. Votes: [{vote_detail}]"
        ))

    colony.next_election_tick = colony.tick + colony.election_interval

    for a in colony.population:
        if a.alive:
            a.dirty_contexts.update({"regime", "positional", "factional"})
            # Clear vote pledges after election
            a.vote_pledges.clear()


# ---------------------------------------------------------------------------
# Coups
# ---------------------------------------------------------------------------

def attempt_coup(colony: Colony, graph: SocialGraph, rng: random.Random, cfg: PoliticsConfig | None = None) -> None:
    """A faction with 'coup' directive attempts to seize power by force."""
    coup_cooldown = cfg.coup_cooldown if cfg else COUP_COOLDOWN
    coup_prep_time = cfg.coup_prep_time if cfg else COUP_PREP_TIME

    if colony.tick - colony.last_coup_tick < coup_cooldown:
        return
    if not colony.leader:
        return

    agents_map = colony.agents_map
    leader = agents_map.get(colony.leader)
    if not leader:
        return

    coup_faction = None
    for f in colony.factions:
        if f.directive != "coup":
            continue
        # Must have been preparing for coup_prep_time ticks
        if colony.tick - f.directive_tick < coup_prep_time:
            continue
        if colony.leader in f.members:
            continue
        if not f.leader or f.leader not in agents_map:
            continue
        faction_leader = agents_map[f.leader]
        if faction_leader.virtues["ambition"] < 0.5:
            continue
        has_guard = any(
            agents_map[n].role == "guard" and agents_map[n].alive
            for n in f.members if n in agents_map
        )
        if not has_guard:
            continue
        coup_faction = f
        break

    if not coup_faction:
        return

    # --- Combat resolution ---
    coup_power = 0.0
    coup_guards: list[Agent] = []
    for name in coup_faction.members:
        a = agents_map.get(name)
        if not a or not a.alive or a.role != "guard":
            continue
        loyalty = a.relationships.get(coup_faction.leader, 0.0)
        weapon_bonus = min(0.4, a.weapons * 0.3)
        coup_power += a.role_effectiveness("guard") * (0.3 + 0.7 * max(0, loyalty)) + weapon_bonus
        coup_guards.append(a)

    defense_power = 0.0
    defense_guards: list[Agent] = []
    for a in colony.population:
        if not a.alive or a.role != "guard" or a.name in coup_faction.members:
            continue
        loyalty = a.relationships.get(colony.leader, 0.0)
        # Guards defend status quo even without loving the leader (base 0.3)
        # Only fully defect if actively hostile (loyalty < -0.3)
        if loyalty > -0.3:
            weapon_bonus = min(0.4, a.weapons * 0.3)
            defense_power += a.role_effectiveness("guard") * (0.3 + 0.7 * max(0, loyalty)) + weapon_bonus
            defense_guards.append(a)

    coup_roll = coup_power * rng.uniform(0.7, 1.3)
    defense_roll = defense_power * rng.uniform(0.7, 1.3)

    colony.last_coup_tick = colony.tick

    if coup_roll > defense_roll:
        _resolve_successful_coup(colony, graph, rng, coup_faction, defense_guards)
    else:
        _resolve_failed_coup(colony, graph, rng, coup_faction, coup_guards)


def _choose_fate(faction: Faction, agents_map: dict[str, Agent]) -> str:
    """Faction centroid decides what to do with the loser."""
    centroid = faction.virtue_centroid(agents_map)
    fates = {
        "imprison": {"honesty_deception": 0.0, "trust_radius": -0.2, "stability_neuroticism": 0.3,
                      "ambition": 0.3, "individual_collective": 0.0, "openness_rigidity": -0.2},
        "execute":  {"honesty_deception": -0.6, "trust_radius": -0.7, "stability_neuroticism": -0.4,
                      "ambition": 0.5, "individual_collective": -0.3, "openness_rigidity": -0.5},
        "exile":    {"honesty_deception": 0.3, "trust_radius": 0.1, "stability_neuroticism": 0.4,
                      "ambition": 0.1, "individual_collective": 0.3, "openness_rigidity": 0.2},
    }
    best_fate = "imprison"
    best_score = -999.0
    for fate, situation in fates.items():
        ctx = Context(kind="strategic", stakes={a: 0.7 for a in AXES}, situation=situation)
        score = evaluate(centroid, ctx)
        if score > best_score:
            best_score = score
            best_fate = fate
    return best_fate


def _apply_fate(target: Agent, fate: str, colony: Colony, graph: SocialGraph, executor: str) -> Event:
    """Apply imprisonment, execution, or exile to a target agent.

    Friends of the victim gain grievances against the executor.
    """
    from colony.agent import Concern, HORIZON_MEDIUM, HORIZON_LONG

    # Collect friends before removing target
    friends_of_victim: list[tuple[Agent, float]] = []
    for a in colony.population:
        if a.alive and a.name != target.name:
            rel = a.relationships.get(target.name, 0.0)
            if rel > 0.15:  # they were friends
                friends_of_victim.append((a, rel))

    if fate == "execute":
        target.health = 0.0
        colony.population.remove(target)
        graph.remove_agent(target.name)
        for f in colony.factions:
            if target.name in f.members:
                f.members.remove(target.name)
        for a in colony.population:
            if a.alive:
                trust_penalty = 0.08
                if a.virtues["honesty_deception"] > 0.3:
                    trust_penalty = 0.15
                a.relationships[executor] = max(-1.0,
                    a.relationships.get(executor, 0.0) - trust_penalty)

        # Friends of victim gain GRIEVANCE against executor
        for friend, rel in friends_of_victim:
            horizon = HORIZON_LONG if "grudge_holder" in friend.traits else HORIZON_MEDIUM
            if "forgiving" in friend.traits:
                horizon = HORIZON_MEDIUM // 2
            friend.concerns.append(Concern(
                kind="grievance",
                target=executor,
                magnitude=min(1.0, rel + 0.3),  # execution = severe
                created_tick=colony.tick,
                horizon=horizon,
                source_event=f"executed_friend:{target.name}",
            ))

        return Event(colony.tick, executor, "execution", "regime",
                     f"{executor} executes {target.name}")
    elif fate == "exile":
        colony.population.remove(target)
        graph.remove_agent(target.name)
        for f in colony.factions:
            if target.name in f.members:
                f.members.remove(target.name)
        for a in colony.population:
            if a.alive:
                a.relationships[executor] = max(-1.0,
                    a.relationships.get(executor, 0.0) - 0.04)

        # Friends gain milder grievance for exile
        for friend, rel in friends_of_victim:
            horizon = HORIZON_MEDIUM if "grudge_holder" in friend.traits else HORIZON_MEDIUM // 2
            friend.concerns.append(Concern(
                kind="grievance",
                target=executor,
                magnitude=rel * 0.5,  # exile = less severe than execution
                created_tick=colony.tick,
                horizon=horizon,
                source_event=f"exiled_friend:{target.name}",
            ))

        return Event(colony.tick, executor, "exile", "regime",
                     f"{executor} exiles {target.name}")
    else:  # imprison
        target.imprisoned = True
        target.role = None
        colony.prisoners.append(target)
        for f in colony.factions:
            if target.name in f.members:
                f.members.remove(target.name)
        target.faction_id = None

        # Friends gain grievance for imprisonment
        for friend, rel in friends_of_victim:
            friend.concerns.append(Concern(
                kind="grievance",
                target=executor,
                magnitude=rel * 0.3,  # imprisonment = mildest
                created_tick=colony.tick,
                horizon=HORIZON_MEDIUM // 2,
                source_event=f"imprisoned_friend:{target.name}",
            ))

        return Event(colony.tick, executor, "imprisonment", "regime",
                     f"{executor} imprisons {target.name}")


def _resolve_successful_coup(
    colony: Colony, graph: SocialGraph, rng: random.Random,
    coup_faction: Faction, defense_guards: list[Agent],
) -> None:
    """Coup succeeded. New leader, old leader suffers consequences."""
    agents_map = colony.agents_map
    old_leader_name = colony.leader
    old_leader = agents_map.get(old_leader_name)
    new_leader_name = coup_faction.leader

    colony.leader = new_leader_name
    colony.leader_tenure = 0

    colony.event_log.append(Event(
        colony.tick, new_leader_name, "coup_success",
        "regime",
        f"{new_leader_name}'s faction seizes power from {old_leader_name}"
    ))

    for guard in defense_guards:
        damage = rng.uniform(0.15, 0.4)
        guard.health = max(0.0, guard.health - damage)
        if not guard.alive:
            colony.event_log.append(Event(
                colony.tick, guard.name, "killed_in_coup", "social",
                f"{guard.name} killed defending {old_leader_name}"
            ))

    if old_leader and old_leader.alive:
        fate = _choose_fate(coup_faction, agents_map)
        fate_event = _apply_fate(old_leader, fate, colony, graph, new_leader_name)
        colony.event_log.append(fate_event)

    for a in colony.population:
        if a.alive and a.name not in coup_faction.members and rng.random() < 0.15:
            a.health = max(0.0, a.health - rng.uniform(0.02, 0.1))

    for a in colony.population:
        if a.alive:
            a.dirty_contexts.update({"regime", "positional", "factional", "social"})


def _resolve_failed_coup(
    colony: Colony, graph: SocialGraph, rng: random.Random,
    coup_faction: Faction, coup_guards: list[Agent],
) -> None:
    """Coup failed. Coup participants are punished."""
    agents_map = colony.agents_map
    coup_leader_name = coup_faction.leader

    colony.event_log.append(Event(
        colony.tick, coup_leader_name, "coup_failed",
        "regime",
        f"{coup_leader_name}'s coup against {colony.leader} fails"
    ))

    for guard in coup_guards:
        damage = rng.uniform(0.15, 0.4)
        guard.health = max(0.0, guard.health - damage)

    coup_leader = agents_map.get(coup_leader_name)
    if coup_leader and coup_leader.alive:
        leader = agents_map.get(colony.leader)
        if leader:
            leader_faction = colony.faction_of(leader.name)
            if leader_faction:
                fate = _choose_fate(leader_faction, agents_map)
            else:
                fate = "imprison"
            fate_event = _apply_fate(coup_leader, fate, colony, graph, colony.leader)
            colony.event_log.append(fate_event)

    for a in colony.population:
        if a.alive:
            a.relationships[colony.leader] = max(-1.0,
                a.relationships.get(colony.leader, 0.0) - 0.02)

    colony.next_election_tick = min(colony.next_election_tick, colony.tick + 30)

    for a in colony.population:
        if a.alive:
            a.dirty_contexts.update({"regime", "positional", "factional", "social"})
