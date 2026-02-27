"""Async oracle interface for LLM playtesters and scripted interaction.

Usage:
    # Run with JSON I/O (reads commands from stdin, writes state to stdout)
    python -m colony.adapters.cli.oracle_async --seed 42

    # Run a pre-built scenario
    python -m colony.adapters.cli.oracle_async --scenario mafia_war --seed 42

    # Or pipe commands
    echo '{"cmd": "preview", "ticks": 50}' | python -m colony.adapters.cli.oracle_async --scenario mafia_war

Commands (JSON on stdin):
    {"cmd": "status"}                    - Get current state
    {"cmd": "preview", "ticks": 50}      - Preview future
    {"cmd": "agents"}                    - List all agents
    {"cmd": "step", "ticks": 10}         - Advance simulation
    {"cmd": "intervene", "kind": "whisper", "target": "Agent_00", "params": {"axis": "honesty_deception", "delta": 0.5}}
    {"cmd": "quit"}                      - Exit

Output (JSON on stdout):
    {"type": "state", "tick": 0, "population": 12, ...}
    {"type": "preview", "deaths": [...], "coups": [...], ...}
    {"type": "error", "message": "..."}
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import asdict
from typing import Any

from colony.config import DEFAULT
from colony.domain.simulation import initialize_colony, _run_single_tick, elect_initial_leader
from colony.graph import SocialGraph, bootstrap_relationships
from colony.domain.oracle import (
    OracleState,
    Intervention,
    InterventionKind,
    InterventionScope,
    preview,
    apply_intervention,
    calculate_cost,
)
from colony.domain.oracle.belief import (
    BeliefState,
    Prayer,
    PrayerType,
    generate_prayers,
    check_artifact_discovery,
    process_ignored_prayers,
    answer_prayer,
    witness_miracle,
    intervention_cost_multiplier,
)


def get_state(colony, graph, oracle, belief: BeliefState | None = None) -> dict[str, Any]:
    """Return current simulation state as dict."""
    agents = []
    for a in colony.population:
        faction = colony.faction_of(a.name)
        agent_data = {
            "name": a.name,
            "role": a.role,
            "health": round(a.health, 2),
            "mood": round(a.mood, 2),
            "hunger": round(a.hunger, 2),
            "satisfaction": {k: round(v, 2) for k, v in a.satisfaction.items()},
            "virtues": {k: round(v, 2) for k, v in a.virtues.items()},
            "faction": faction.id if faction else None,
            "is_leader": a.name == colony.leader,
        }
        if belief:
            agent_data["belief"] = round(belief.get_belief(a.name), 2)
        agents.append(agent_data)

    factions = []
    for f in colony.factions:
        factions.append({
            "id": f.id,
            "leader": f.leader,
            "members": list(f.members),
            "directive": f.directive,
        })

    recent_events = []
    for e in colony.event_log[-20:]:
        recent_events.append({
            "tick": e.tick,
            "source": e.source,
            "kind": e.kind,
            "detail": e.detail,
        })

    result = {
        "type": "state",
        "tick": colony.tick,
        "population": len(colony.population),
        "food": round(colony.food, 1),
        "leader": colony.leader,
        "next_raid": colony.next_raid_tick,
        "next_election": colony.next_election_tick,
        "oracle_points": oracle.points,
        "agents": agents,
        "factions": factions,
        "recent_events": recent_events,
    }

    if belief:
        result["believers"] = belief.believers()
        result["point_regen"] = round(belief.point_regen(), 2)
        result["pending_prayers"] = len(belief.pending_prayers)

    return result


def get_preview(colony, graph, ticks: int, config, seed: int = 0, oracle=None) -> dict[str, Any]:
    """Return preview of future as dict."""
    # Use seed + tick to get reproducible but varying preview seeds
    result = preview(colony, graph, ticks=ticks, seed=seed + colony.tick, config=config, oracle=oracle)
    return {
        "type": "preview",
        "ticks": ticks,
        "deaths": [{"tick": t, "name": name} for t, name in result.deaths],
        "leader_changes": [(t, old, new) for t, old, new in result.leader_changes],
        "coups": [(t, src) for t, src in result.coups],
        "raids": [(t, repelled) for t, repelled in result.raids],
        "satisfaction_delta": round(result.avg_satisfaction_delta, 3),
        "food_delta": round(result.food_delta, 1),
        "population_delta": result.population_delta,
    }


def get_concerns(colony) -> dict[str, Any]:
    """List all active concerns (grievances, gratitude, etc.) in the colony."""
    concerns = []
    for agent in colony.population:
        for c in agent.concerns:
            concerns.append({
                "agent": agent.name,
                "kind": c.kind,
                "target": c.target,
                "magnitude": round(c.magnitude, 2),
                "source": c.source_event,
                "age": colony.tick - c.created_tick,
            })
    # Sort by magnitude descending
    concerns.sort(key=lambda x: -x["magnitude"])
    return {
        "type": "concerns",
        "count": len(concerns),
        "concerns": concerns,
    }


def trace_death(colony, graph, target: str, ticks: int, config, seed: int, oracle) -> dict[str, Any]:
    """Trace the causal chain leading to an agent's death."""
    # Run preview to get event log
    from colony.domain.oracle.fork import fork_colony, fork_graph, preview

    forked = fork_colony(colony)
    forked_graph = fork_graph(graph)
    rng = random.Random(seed + colony.tick)

    # Simulate and collect full event log
    from colony.domain.simulation import _tick, produce
    from colony.domain.oracle.interventions import get_effective_virtues

    modifiers = oracle.active_modifiers if oracle else []
    events = []
    death_tick = None

    for t in range(ticks):
        tick = colony.tick + t + 1
        forked.tick = tick

        if not forked.population:
            break

        # Apply modifiers
        original_virtues = {}
        if modifiers:
            for agent in forked.population:
                original_virtues[agent.name] = dict(agent.virtues)
                agent.virtues = get_effective_virtues(agent, modifiers, tick)

        log_start = len(forked.event_log)
        try:
            _tick(forked, forked_graph, rng, config)
        finally:
            for name, virtues in original_virtues.items():
                agent = forked.agents_map.get(name)
                if agent:
                    agent.virtues = virtues

        produce(forked, config.economy)

        # Collect events from this tick
        for ev in forked.event_log[log_start:]:
            events.append({
                "tick": ev.tick,
                "source": ev.source,
                "kind": ev.kind,
                "detail": ev.detail,
            })
            # Check if this is our target's death
            if ev.kind == "death" and ev.source == target:
                death_tick = tick
            if ev.kind == "execution" and target in ev.detail:
                death_tick = tick

        if death_tick:
            break

    if not death_tick:
        return {"type": "trace_death", "target": target, "found": False, "message": f"{target} doesn't die in {ticks} ticks"}

    # Build causal chain backward from death
    chain = []
    chain.append({"tick": death_tick, "event": f"{target} dies"})

    # Find attacks on target leading up to death
    attackers = set()
    for ev in reversed(events):
        if ev["tick"] > death_tick:
            continue
        # Attacks on target
        if ev["kind"] == "attack" and target in ev["detail"] and ev["source"] != target:
            chain.append({
                "tick": ev["tick"],
                "event": ev["detail"],
                "actor": ev["source"],
            })
            attackers.add(ev["source"])

    # Find what motivated the attackers (their grievances or attacks on them)
    motivations = []
    for attacker in attackers:
        for ev in events:
            if ev["tick"] >= death_tick:
                continue
            # Attacks on the attacker (creating grievance)
            if ev["kind"] == "attack" and attacker in ev["detail"] and ev["source"] != attacker:
                motivations.append({
                    "tick": ev["tick"],
                    "event": f"{ev['source']} attacked {attacker}",
                    "creates_grievance_for": attacker,
                })

    chain.reverse()
    return {
        "type": "trace_death",
        "target": target,
        "found": True,
        "death_tick": death_tick,
        "chain": chain,
        "attacker_motivations": motivations,
    }


def trace_first_attack(colony, graph, ticks: int, config, seed: int, oracle) -> dict[str, Any]:
    """Find the first attack and trace why it happened."""
    from colony.domain.oracle.fork import fork_colony, fork_graph
    from colony.domain.simulation import _tick, produce
    from colony.domain.oracle.interventions import get_effective_virtues

    forked = fork_colony(colony)
    forked_graph = fork_graph(graph)
    rng = random.Random(seed + colony.tick)
    modifiers = oracle.active_modifiers if oracle else []

    for t in range(ticks):
        tick = colony.tick + t + 1
        forked.tick = tick

        if not forked.population:
            break

        original_virtues = {}
        if modifiers:
            for agent in forked.population:
                original_virtues[agent.name] = dict(agent.virtues)
                agent.virtues = get_effective_virtues(agent, modifiers, tick)

        log_start = len(forked.event_log)
        try:
            _tick(forked, forked_graph, rng, config)
        finally:
            for name, virtues in original_virtues.items():
                agent = forked.agents_map.get(name)
                if agent:
                    agent.virtues = virtues

        produce(forked, config.economy)

        # Check for first attack
        for ev in forked.event_log[log_start:]:
            if ev.kind == "attack":
                # Found first attack - now explain why
                attacker = ev.source
                attacker_agent = forked.agents_map.get(attacker)

                # Get attacker's concerns at start
                original_agent = colony.agents_map.get(attacker)
                concerns = []
                if original_agent:
                    for c in original_agent.concerns:
                        concerns.append({
                            "kind": c.kind,
                            "target": c.target,
                            "magnitude": round(c.magnitude, 2),
                            "source": c.source_event,
                        })

                # Get attacker's stability
                stability = original_agent.virtues.get("stability_neuroticism", 0) if original_agent else 0

                return {
                    "type": "trace_first_attack",
                    "found": True,
                    "tick": tick,
                    "attacker": attacker,
                    "detail": ev.detail,
                    "attacker_stability": round(stability, 2),
                    "attacker_concerns": concerns,
                    "explanation": f"{attacker} (stability {stability:.2f}) attacked first" +
                                   (f" driven by: {concerns[0]['kind']} against {concerns[0]['target']}" if concerns else " due to general hostility"),
                }

    return {"type": "trace_first_attack", "found": False, "message": f"No attacks in {ticks} ticks"}


def trace_agent(colony, graph, target: str) -> dict[str, Any]:
    """Get detailed info about an agent's motivations and relationships."""
    agent = colony.agents_map.get(target)
    if not agent:
        return {"type": "error", "message": f"Agent {target} not found"}

    # Concerns
    concerns = []
    for c in agent.concerns:
        concerns.append({
            "kind": c.kind,
            "target": c.target,
            "magnitude": round(c.magnitude, 2),
            "source": c.source_event,
        })

    # Key relationships (top positive and negative)
    relationships = []
    for name, trust in sorted(agent.relationships.items(), key=lambda x: -abs(x[1])):
        relationships.append({"agent": name, "trust": round(trust, 2)})

    # Volatility assessment
    stability = agent.virtues.get("stability_neuroticism", 0)
    if stability < -0.3:
        volatility = "HIGH - likely to act on grievances"
    elif stability < 0.1:
        volatility = "MODERATE - may act if provoked"
    else:
        volatility = "LOW - unlikely to initiate violence"

    return {
        "type": "trace_agent",
        "agent": target,
        "role": agent.role,
        "alive": agent.alive,
        "health": round(agent.health, 2),
        "stability": round(stability, 2),
        "volatility": volatility,
        "ambition": round(agent.virtues.get("ambition", 0), 2),
        "concerns": concerns,
        "top_relationships": relationships[:6],
    }


def do_intervene(cmd: dict, colony, graph, oracle, config, belief: BeliefState | None = None) -> dict[str, Any]:
    """Apply an intervention."""
    kind_str = cmd.get("kind", "").upper()
    try:
        kind = InterventionKind[kind_str]
    except KeyError:
        return {"type": "error", "message": f"Unknown intervention kind: {kind_str}"}

    target = cmd.get("target")
    if not target or target not in colony.agents_map:
        return {"type": "error", "message": f"Invalid target: {target}"}

    params = cmd.get("params", {})

    # Determine scope
    if kind in (InterventionKind.NUDGE_TRUST,):
        scope = InterventionScope.RELATIONSHIP
    else:
        scope = InterventionScope.INDIVIDUAL

    intervention = Intervention(kind=kind, scope=scope, target=target, params=params)
    base_cost = calculate_cost(intervention, colony, oracle)

    # Apply belief discount - believers are cheaper to influence
    if belief:
        multiplier = intervention_cost_multiplier(target, belief)
        cost = max(1, int(base_cost * multiplier))
    else:
        cost = base_cost
        multiplier = 1.0

    if not oracle.spend(cost):
        return {"type": "error", "message": f"Can't afford {cost} points (have {oracle.points})"}

    mods = apply_intervention(intervention, colony, oracle, graph)
    oracle.active_modifiers.extend(mods)
    oracle.interventions.append(intervention)

    result = {
        "type": "intervention_applied",
        "kind": kind.value,
        "target": target,
        "cost": cost,
        "points_remaining": oracle.points,
        "modifiers_created": len(mods),
    }

    # Show discount if applied
    if belief and multiplier < 1.0:
        result["belief_discount"] = f"{int((1-multiplier)*100)}% (believer)"
        result["base_cost"] = base_cost

    return result


def run_async_oracle(
    num_agents: int = 12,
    max_ticks: int = 100,
    seed: int = 42,
    scenario: str | None = None,
) -> None:
    """Run oracle in async mode - JSON in, JSON out."""
    config = DEFAULT
    rng = random.Random(seed)

    if scenario:
        from colony.scenarios import build_scenario
        colony = build_scenario(scenario, seed)
        # Scenarios come with pre-configured relationships, sync to graph
        graph = SocialGraph()
        for agent in colony.population:
            for other_name, trust in agent.relationships.items():
                graph.get_rel(agent.name, other_name).trust = trust
                graph.get_rel(agent.name, other_name).familiarity = 0.5
    else:
        colony = initialize_colony(num_agents, rng)
        graph = SocialGraph()
        bootstrap_relationships(colony.population, graph, rng)
        elect_initial_leader(colony, graph)

    oracle = OracleState()
    belief = BeliefState()

    # Cold start: artifact exists, waiting to be discovered
    # Or for scenarios, seed some initial believers
    if scenario:
        belief.artifact_discovered = True
        if scenario == "oracle_awakening":
            # Seeker found the shrine, is a full believer
            belief.set_belief("Seeker", 0.7)
            belief.artifact_discoverer = "Seeker"
            # Elder has been listening to Seeker's stories
            belief.set_belief("Elder", 0.4)
        else:
            # Generic scenario: random believer and curious
            believer = rng.choice(colony.population)
            belief.set_belief(believer.name, 0.65)
            belief.artifact_discoverer = believer.name
            others = [a for a in colony.population if a.name != believer.name]
            curious = rng.choice(others)
            belief.set_belief(curious.name, 0.35)

    def output(data: dict):
        print(json.dumps(data), flush=True)

    # Output initial state
    output(get_state(colony, graph, oracle, belief))

    # Read commands from stdin
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue

        try:
            cmd = json.loads(line)
        except json.JSONDecodeError as e:
            output({"type": "error", "message": f"Invalid JSON: {e}"})
            continue

        cmd_type = cmd.get("cmd", "").lower()

        if cmd_type == "quit":
            output({"type": "quit", "final_tick": colony.tick, "final_population": len(colony.population)})
            break

        elif cmd_type == "status":
            output(get_state(colony, graph, oracle, belief))

        elif cmd_type == "agents":
            agents = []
            for a in sorted(colony.population, key=lambda x: -x.overall_satisfaction):
                agents.append({
                    "name": a.name,
                    "satisfaction": round(a.overall_satisfaction, 2),
                    "role": a.role,
                    "faction": colony.faction_of(a.name).id if colony.faction_of(a.name) else None,
                    "is_leader": a.name == colony.leader,
                })
            output({"type": "agents", "agents": agents})

        elif cmd_type == "preview":
            ticks = cmd.get("ticks", 50)
            output(get_preview(colony, graph, ticks, config, seed, oracle))

        elif cmd_type == "step":
            ticks = cmd.get("ticks", 1)
            new_prayers = []
            for _ in range(ticks):
                if colony.tick >= max_ticks or not colony.population:
                    break
                _run_single_tick(colony, graph, rng, config, oracle)
                colony.tick += 1
                oracle.tick(colony.tick)

                # Check for artifact discovery (cold start)
                discoverer = check_artifact_discovery(colony, belief, rng)
                if discoverer:
                    output({"type": "artifact_discovered", "agent": discoverer})

                # Generate prayers from believers
                prayers = generate_prayers(colony, belief, rng)
                for p in prayers:
                    belief.pending_prayers.append(p)
                    new_prayers.append(p)

                # Process ignored prayers (faith decay)
                lost_faith = process_ignored_prayers(belief, colony.tick)
                for agent in lost_faith:
                    output({"type": "faith_lost", "agent": agent})

                # Update point regen based on believers
                oracle.regen_per_tick = belief.point_regen()

            state = get_state(colony, graph, oracle, belief)
            if new_prayers:
                state["new_prayers"] = [
                    {"agent": p.agent, "type": p.type.value, "detail": p.detail, "intensity": round(p.intensity, 2)}
                    for p in new_prayers
                ]
            output(state)

        elif cmd_type == "intervene":
            result = do_intervene(cmd, colony, graph, oracle, config, belief)
            output(result)

        elif cmd_type == "concerns":
            output(get_concerns(colony))

        elif cmd_type == "trace":
            trace_type = cmd.get("type", "").lower()
            if trace_type == "death":
                target = cmd.get("target")
                ticks = cmd.get("ticks", 100)
                output(trace_death(colony, graph, target, ticks, config, seed, oracle))
            elif trace_type == "first_attack":
                ticks = cmd.get("ticks", 100)
                output(trace_first_attack(colony, graph, ticks, config, seed, oracle))
            elif trace_type == "agent":
                target = cmd.get("target")
                output(trace_agent(colony, graph, target))
            else:
                output({"type": "error", "message": f"Unknown trace type: {trace_type}. Use: death, first_attack, agent"})

        elif cmd_type == "prayers":
            prayers_out = []
            for p in belief.pending_prayers:
                prayers_out.append({
                    "agent": p.agent,
                    "type": p.type.value,
                    "target": p.target,
                    "detail": p.detail,
                    "intensity": round(p.intensity, 2),
                    "waiting_ticks": colony.tick - p.tick_created,
                })
            output({
                "type": "prayers",
                "count": len(prayers_out),
                "prayers": prayers_out,
            })

        elif cmd_type == "believers":
            believers_out = []
            for name, b in sorted(belief.belief.items(), key=lambda x: -x[1]):
                if b > 0:
                    status = "devout" if b >= 0.9 else "believer" if b >= 0.6 else "curious" if b >= 0.3 else "skeptic"
                    believers_out.append({
                        "agent": name,
                        "belief": round(b, 2),
                        "status": status,
                        "cost_multiplier": intervention_cost_multiplier(name, belief),
                    })
            output({
                "type": "believers",
                "count": len([b for b in believers_out if b["status"] in ("believer", "devout")]),
                "total_known": len(believers_out),
                "point_regen": round(belief.point_regen(), 2),
                "believers": believers_out,
            })

        elif cmd_type == "answer":
            # Answer ALL matching pending prayers from an agent
            agent_name = cmd.get("agent")
            prayer_type = cmd.get("prayer_type")

            # Find ALL matching prayers
            matching = [
                p for p in belief.pending_prayers
                if p.agent == agent_name and (prayer_type is None or p.type.value == prayer_type)
            ]

            if not matching:
                output({"type": "error", "message": f"No pending prayer from {agent_name}"})
            else:
                total_faith = 0.0
                total_points = 0
                max_intensity = 0.0
                details = []

                for prayer in matching:
                    faith_delta, point_bonus = answer_prayer(prayer, belief, success=True)
                    total_faith += faith_delta
                    total_points += int(point_bonus)
                    max_intensity = max(max_intensity, prayer.intensity)
                    details.append(prayer.detail)

                # Add points from answered prayers
                oracle.points = min(oracle.points_max, oracle.points + total_points)

                # Witnesses gain faith (based on most intense prayer)
                witnesses = [a.name for a in colony.population if a.alive and a.name != agent_name][:3]
                witness_gains = witness_miracle(witnesses, belief, max_intensity * 0.5)

                output({
                    "type": "prayer_answered",
                    "agent": agent_name,
                    "prayers_answered": len(matching),
                    "prayer": matching[0].type.value,
                    "details": details,
                    "faith_gained": round(total_faith, 2),
                    "points_gained": total_points,
                    "witnesses_affected": witness_gains,
                    "hint": f"Use 'intervene' to fulfill: {details[0]}",
                })

        else:
            output({"type": "error", "message": f"Unknown command: {cmd_type}"})


def main():
    parser = argparse.ArgumentParser(description="Async oracle mode for LLM playtesters")
    parser.add_argument("-n", "--agents", type=int, default=12)
    parser.add_argument("-t", "--ticks", type=int, default=100)
    parser.add_argument("-s", "--seed", type=int, default=42)
    parser.add_argument("--scenario", type=str, default=None,
                        help="Use a pre-built scenario (ceausescu, palace_coup, mafia_war, etc.)")
    args = parser.parse_args()

    run_async_oracle(num_agents=args.agents, max_ticks=args.ticks, seed=args.seed, scenario=args.scenario)


if __name__ == "__main__":
    main()
