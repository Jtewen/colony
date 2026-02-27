"""Player system — the voice in the tomb.

The player is NOT an agent. They're spatially bound (cryo pod, ancient computer,
sealed tomb). They can't walk, fight, or gather food. Their tools:

1. **Directives** — orders to faction members who visit. Compliance depends on
   awe (decaying mystique) and the follower's traits/loyalty.
2. **Psi vision** — visual observation of the colony from above. See who's
   talking to who, fights, work, raids. Can't hear conversations or read minds.
3. **Faction reports** — followers visit and tell the player things, filtered
   through their honesty, social skill, and personal agenda.

The Player dataclass duck-types with Agent for info.py compatibility: same
belief/credence/stance fields, so conduct_conversation, observe_public_stance,
update_stance_from_action, inject_belief, detect_contradiction all work directly.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from colony.agent import AXES

if TYPE_CHECKING:
    from colony.agent import Agent
    from colony.graph import SocialGraph
    from colony.world import Colony, Event


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class Directive:
    kind: str          # "befriend", "spy", "spread_rumor", "campaign_for", "recruit", "shift_role"
    target: str        # agent name to act on/about (or role name for shift_role)
    assignee: str      # follower who executes it
    issued_tick: int
    status: str = "active"    # "active", "completed", "failed", "refused", "twisted"
    result: str = ""


@dataclass
class Player:
    """The player — a disembodied influence with decaying awe."""

    name: str = "PLAYER"

    # --- Agent-compatible fields (duck typing for info.py) ---
    beliefs: dict[str, dict[str, float]] = field(default_factory=dict)
    credence: dict[str, float] = field(default_factory=dict)
    believed_stances: dict[str, float] = field(default_factory=dict)
    stance_credence: dict[str, float] = field(default_factory=dict)
    relationships: dict[str, float] = field(default_factory=dict)
    disclosed_stances: dict[str, float] = field(default_factory=dict)
    satisfaction: dict[str, float] = field(default_factory=lambda: {
        "immediate": 0.0, "social": 0.0, "positional": 0.0,
        "factional": 0.0, "regime": 0.0,
    })
    virtues: dict[str, float] = field(default_factory=lambda: {
        a: 0.0 for a in AXES
    })
    traits: set[str] = field(default_factory=set)  # empty — no distortion

    # --- Player-specific ---
    awe: float = 0.8
    awe_decay: float = 0.004    # ~200 ticks from 0.8 to 0
    followers: set[str] = field(default_factory=set)
    active_directives: list[Directive] = field(default_factory=list)
    discovery_tick: int = 0

    # Tracking for awe refresh
    _follower_sat_snapshot: dict[str, float] = field(default_factory=dict)


def create_player(
    virtues: dict[str, float] | None = None,
    awe: float = 0.8,
    discovery_tick: int = 0,
) -> Player:
    """Create a player with optional virtue overrides."""
    v = {a: 0.0 for a in AXES}
    if virtues:
        v.update(virtues)
    return Player(virtues=v, awe=awe, discovery_tick=discovery_tick)


# ---------------------------------------------------------------------------
# Awe
# ---------------------------------------------------------------------------

def decay_awe(player: Player) -> None:
    player.awe = max(0.0, player.awe - player.awe_decay)


def refresh_awe(player: Player, colony: Colony) -> None:
    """Check if followers are better off since last snapshot. Refresh awe."""
    agents_map = colony.agents_map
    for name in player.followers:
        agent = agents_map.get(name)
        if not agent or not agent.alive:
            continue
        current = agent.overall_satisfaction
        previous = player._follower_sat_snapshot.get(name, 0.0)
        if current > previous + 0.05:
            player.awe = min(1.0, player.awe + 0.015)
        player._follower_sat_snapshot[name] = current

    # Bonus: player's candidate is the leader
    if colony.leader in player.followers:
        player.awe = min(1.0, player.awe + 0.003)


# ---------------------------------------------------------------------------
# Compliance
# ---------------------------------------------------------------------------

DISHONEST_DIRECTIVES = {"spread_rumor", "sabotage"}


def resolve_compliance(
    player: Player,
    directive: Directive,
    assignee: Agent,
    rng: random.Random,
) -> str:
    """Determine if the assignee complies, twists, or refuses. Returns outcome."""
    # Hard refusals based on trait-directive conflict
    if "honest" in assignee.traits and directive.kind in DISHONEST_DIRECTIVES:
        return "refuse"
    if "pacifist" in assignee.traits and directive.kind == "sabotage":
        return "refuse"

    loyalty = assignee.relationships.get("PLAYER", 0.0)
    base = player.awe * 0.5 + max(0.0, loyalty) * 0.3

    if "loyalist" in assignee.traits:
        base += 0.2
    if "paranoid" in assignee.traits:
        base -= 0.15
    if "content" in assignee.traits and directive.kind == "campaign_for":
        base -= 0.2

    roll = rng.random()
    if roll < base:
        # Comply — but schemers may twist
        if "schemer" in assignee.traits and rng.random() < 0.4:
            return "twist"
        return "comply"
    elif roll < base + 0.25:
        return "twist"
    else:
        return "refuse"


# ---------------------------------------------------------------------------
# Directive execution
# ---------------------------------------------------------------------------


def execute_directives(
    player: Player,
    colony: Colony,
    graph: SocialGraph,
    rng: random.Random,
) -> list[Event]:
    """Execute all active directives. Returns generated events."""
    from colony.info import (
        conduct_conversation, detect_contradiction, distort_info,
        inject_belief, observe_public_stance,
    )
    from colony.world import Event

    events: list[Event] = []
    agents_map = colony.agents_map

    for directive in player.active_directives:
        if directive.status != "active":
            continue

        assignee = agents_map.get(directive.assignee)
        if not assignee or not assignee.alive or assignee.imprisoned:
            directive.status = "failed"
            directive.result = f"{directive.assignee} unavailable"
            continue

        outcome = resolve_compliance(player, directive, assignee, rng)

        if outcome == "refuse":
            directive.status = "refused"
            directive.result = f"{assignee.name} refuses"
            events.append(Event(
                colony.tick, assignee.name, f"directive_refused:{directive.kind}",
                "social", f"refuses player directive: {directive.kind} {directive.target}"
            ))
            continue

        twisted = outcome == "twist"
        target_agent = agents_map.get(directive.target)

        if directive.kind == "befriend" and target_agent:
            _exec_befriend(assignee, target_agent, graph, colony, rng, twisted)
            directive.status = "twisted" if twisted else "completed"
            directive.result = f"{assignee.name} {'partially' if twisted else ''} befriends {directive.target}"
            events.append(Event(
                colony.tick, assignee.name, "directive:befriend",
                "social", directive.result
            ))

        elif directive.kind == "spy" and target_agent:
            _exec_spy(assignee, target_agent, colony)
            directive.status = "completed"
            directive.result = f"{assignee.name} observes {directive.target}"
            events.append(Event(
                colony.tick, assignee.name, "directive:spy",
                "social", directive.result
            ))

        elif directive.kind == "spread_rumor" and target_agent:
            _exec_spread_rumor(assignee, target_agent, colony, rng, twisted)
            directive.status = "twisted" if twisted else "completed"
            directive.result = f"{assignee.name} spreads rumor about {directive.target}"
            events.append(Event(
                colony.tick, assignee.name, "directive:spread_rumor",
                "regime", directive.result
            ))

        elif directive.kind == "campaign_for":
            _exec_campaign(assignee, directive.target, colony, rng, twisted)
            directive.status = "twisted" if twisted else "completed"
            directive.result = f"{assignee.name} campaigns for {directive.target}"
            events.append(Event(
                colony.tick, assignee.name, "directive:campaign_for",
                "regime", directive.result
            ))

        elif directive.kind == "recruit" and target_agent:
            recruited = _exec_recruit(assignee, target_agent, player, graph, colony, rng, twisted)
            directive.status = "completed" if recruited else "failed"
            directive.result = f"{'recruited' if recruited else 'failed to recruit'} {directive.target}"
            events.append(Event(
                colony.tick, assignee.name, "directive:recruit",
                "social", directive.result
            ))

        elif directive.kind == "shift_role":
            old_role = assignee.role
            assignee.role = directive.target  # target is the role name
            directive.status = "completed"
            directive.result = f"{assignee.name} {old_role} -> {directive.target}"
            events.append(Event(
                colony.tick, assignee.name, f"job_change:{directive.target}",
                "positional", directive.result
            ))

        else:
            directive.status = "failed"
            directive.result = f"unknown kind or missing target"

    # Clean completed directives — keep for awe refresh, discard old ones
    player.active_directives = [
        d for d in player.active_directives
        if d.status == "active"
    ]

    return events


def _exec_befriend(
    assignee: Agent, target: Agent, graph: SocialGraph,
    colony: Colony, rng: random.Random, twisted: bool,
) -> None:
    from colony.info import conduct_conversation
    conduct_conversation(assignee, target)
    # Extra trust boost from directed effort
    boost = 0.08 if not twisted else 0.03
    old = target.relationships.get(assignee.name, 0.0)
    target.relationships[assignee.name] = min(1.0, old + boost)
    graph.update_relationship(target.name, assignee.name, old + boost, colony.tick)
    target.dirty_contexts.add("social")


def _exec_spy(assignee: Agent, target: Agent, colony: Colony) -> None:
    from colony.info import observe_public_stance, detect_contradiction
    observe_public_stance(assignee, target)
    detect_contradiction(assignee, target)
    # Assignee now has updated beliefs about target — these flow to player
    # when the assignee next visits (faction report)


def _exec_spread_rumor(
    assignee: Agent, target: Agent,
    colony: Colony, rng: random.Random, twisted: bool,
) -> None:
    from colony.info import distort_info, inject_belief
    # Negative rumor about target
    signal = {
        "honesty_deception": -0.5,
        "ambition": 0.6,
        "individual_collective": -0.4,
        "trust_radius": -0.3,
    }
    if twisted:
        # Schemer redirects: weaken the signal or change the target bias
        trust_of_player = assignee.relationships.get("PLAYER", 0.0)
        signal = distort_info(assignee, signal, trust_of_recipient=trust_of_player)

    # Spread to non-faction agents near the assignee
    agents_map = colony.agents_map
    for agent in colony.population:
        if not agent.alive or agent.name == assignee.name or agent.name == target.name:
            continue
        # Only spread to people the assignee knows
        familiarity = assignee.relationships.get(agent.name, 0.0)
        if familiarity < -0.2:
            continue
        social_skill = assignee.skills.get("social", 0.0) / 20.0
        if rng.random() < social_skill * 0.5:
            inject_belief(agent, target.name, signal)
            agent.dirty_contexts.add("regime")


def _exec_campaign(
    assignee: Agent, candidate_name: str,
    colony: Colony, rng: random.Random, twisted: bool,
) -> None:
    """Campaign for a specific candidate. Same mechanic as faction campaign strategy."""
    agents_map = colony.agents_map
    candidate = agents_map.get(candidate_name)
    if not candidate:
        return

    actual_candidate = candidate_name
    if twisted:
        # Schemer campaigns for themselves instead
        actual_candidate = assignee.name

    social_skill = assignee.skills.get("social", 0.0) / 20.0
    for agent in colony.population:
        if not agent.alive or agent.name == assignee.name:
            continue
        old_rel = agent.relationships.get(actual_candidate, 0.0)
        boost = social_skill * 0.04
        if "schemer" in assignee.traits:
            boost *= 1.5
        agent.relationships[actual_candidate] = min(1.0, old_rel + boost)
        agent.dirty_contexts.add("regime")


def _exec_recruit(
    assignee: Agent, target: Agent, player: Player,
    graph: SocialGraph, colony: Colony,
    rng: random.Random, twisted: bool,
) -> bool:
    """Try to recruit target into player's followers."""
    from colony.info import conduct_conversation
    # Build trust
    conduct_conversation(assignee, target)
    boost = 0.06 if not twisted else 0.02
    old = target.relationships.get(assignee.name, 0.0)
    target.relationships[assignee.name] = min(1.0, old + boost)
    graph.update_relationship(target.name, assignee.name, old + boost, colony.tick)

    # Check if target trusts the assignee enough AND is unaligned
    trust = target.relationships.get(assignee.name, 0.0)
    if trust > 0.35 and target.faction_id is None and player.awe > 0.3:
        player.followers.add(target.name)
        target.relationships["PLAYER"] = 0.3 + player.awe * 0.2
        target.dirty_contexts.add("social")
        return True
    return False


# ---------------------------------------------------------------------------
# Psi vision — reliable, shallow
# ---------------------------------------------------------------------------

PSI_VISION_INTERVAL = 5


def psi_vision(player: Player, colony: Colony) -> dict:
    """Player observes the colony. Updates beliefs from visible behavior.

    Returns a snapshot dict for logging.
    """
    from colony.info import observe_public_stance, update_stance_from_action

    snapshot: dict = {
        "tick": colony.tick,
        "population": len(colony.population),
        "food_level": "scarce" if colony.food < len(colony.population) * 1.5
                      else "adequate" if colony.food < len(colony.population) * 4
                      else "abundant",
        "leader": colony.leader,
        "agents": [],
    }

    for agent in colony.population:
        if not agent.alive:
            continue
        info = {
            "name": agent.name,
            "role": agent.role,
            "health": "injured" if agent.health < 0.7 else "fine",
            "hunger": "starving" if agent.hunger > 0.7
                     else "hungry" if agent.hunger > 0.4
                     else "fed",
            "imprisoned": agent.imprisoned,
            "faction": agent.faction_id,
        }
        snapshot["agents"].append(info)
        observe_public_stance(player, agent)

    # Visible events since last psi tick
    visible_events = []
    for event in colony.event_log:
        if event.tick < colony.tick - PSI_VISION_INTERVAL:
            continue
        if event.kind in ("tax_collected", "faction_strategy:coalition",
                          "faction_strategy:campaign"):
            continue  # quiet events, not visible
        update_stance_from_action(player, event.source, event.kind)
        visible_events.append(f"t{event.tick}: {event.source} {event.kind}")

    snapshot["visible_events"] = visible_events[-10:]  # cap for readability
    return snapshot


# ---------------------------------------------------------------------------
# Faction reports — deep, unreliable
# ---------------------------------------------------------------------------

VISIT_BASE_CHANCE = 0.12


def faction_reports(
    player: Player,
    colony: Colony,
    graph: SocialGraph,
    rng: random.Random,
) -> list[dict]:
    """Followers visit and report. Filtered through their traits."""
    from colony.info import conduct_conversation

    reports: list[dict] = []
    agents_map = colony.agents_map

    for name in list(player.followers):
        agent = agents_map.get(name)
        if not agent or not agent.alive or agent.imprisoned:
            continue

        visit_chance = VISIT_BASE_CHANCE + player.awe * 0.15
        loyalty = agent.relationships.get("PLAYER", 0.0)
        visit_chance += max(0.0, loyalty) * 0.1
        if agent.role == "politick":
            visit_chance += 0.15

        if rng.random() > visit_chance:
            continue

        # Follower speaks to player — filtered through their traits
        result = conduct_conversation(agent, player)
        report: dict = {
            "visitor": name,
            "own_stance": result.get("disclosed_stance", 0.0),
            "relayed": [],
        }

        # Relay beliefs about others (up to 3)
        known = [
            n for n in agent.believed_stances
            if n != "PLAYER" and n != agent.name
            and agent.stance_credence.get(n, 0.0) > 0.1
            and n in agents_map
        ]
        rng.shuffle(known)
        for subject_name in known[:3]:
            subject = agents_map[subject_name]
            relay_result = conduct_conversation(agent, player, subject)
            report["relayed"].append({
                "about": subject_name,
                "disclosed": relay_result.get("disclosed_stance", 0.0),
            })

        reports.append(report)

    return reports


# ---------------------------------------------------------------------------
# Logging helpers — triple log for test scenarios
# ---------------------------------------------------------------------------


def log_player_state(
    player: Player, colony: Colony, snapshot: dict | None, reports: list[dict],
) -> None:
    """Log what the player SEES (psi + reports) vs ground truth.

    The player is a human — they don't have a beliefs dict. They read reports
    and watch the colony. The useful test output is: what did the reports say
    vs what's actually true? That gap is what the player has to navigate.
    """
    print(f"\n  --- PLAYER (awe={player.awe:.2f}, followers={len(player.followers)}) ---")

    if snapshot:
        print(f"  PSI: pop={snapshot['population']}, food={snapshot['food_level']}, leader={snapshot['leader']}")
        for ev in snapshot.get("visible_events", [])[:5]:
            print(f"    saw: {ev}")

    agents_map = colony.agents_map

    if reports:
        print(f"  REPORTS vs TRUTH:")
        for r in reports:
            visitor = agents_map.get(r["visitor"])
            real_stance = visitor.satisfaction.get("regime", 0.0) if visitor else 0.0
            reported = r["own_stance"]
            gap = abs(reported - real_stance)
            traits_str = ",".join(visitor.traits) if visitor and visitor.traits else "none"
            print(f"    {r['visitor']} [{traits_str}] says: {reported:+.2f}  real: {real_stance:+.2f}  gap: {gap:.2f}")
            for x in r["relayed"]:
                subject = agents_map.get(x["about"])
                real_sub = subject.satisfaction.get("regime", 0.0) if subject else 0.0
                sub_gap = abs(x["disclosed"] - real_sub)
                print(f"      relays {x['about']}: says {x['disclosed']:+.2f}  real: {real_sub:+.2f}  gap: {sub_gap:.2f}")
    else:
        print(f"  No visitors this tick.")

    # Directive outcomes
    recent = [d for d in player.active_directives if d.status != "active"]
    for d in recent[-3:]:
        print(f"  DIRECTIVE {d.kind} -> {d.status}: {d.result}")
    active = [d for d in player.active_directives if d.status == "active"]
    if active:
        print(f"  {len(active)} directive(s) pending")
