"""Pre-built scenarios — historical/archetypal initial conditions for testing dynamics.

Each scenario constructs a Colony with specific agent virtue profiles, traits,
relationships, and starting state. The sim mechanics are identical — what changes
is the initial conditions. If the mechanics are right, recognizable political
dynamics emerge from recognizable starting points.

Usage:
    uv run python -m colony.sim --scenario ceausescu
    uv run python -m colony.sim --scenario palace_coup
"""

from __future__ import annotations

import random
from dataclasses import replace

from colony.agent import AXES, CONTEXT_KINDS, SKILLS, Agent, create_agent, random_skills
from colony.world import Colony, Faction, Policy


def _make_agent(
    name: str,
    virtues: dict[str, float],
    traits: set[str],
    role: str = "gather",
    skills_override: dict[str, float] | None = None,
    rng: random.Random | None = None,
) -> Agent:
    """Helper to build an agent with specific virtues/traits but random skills."""
    rng = rng or random.Random()
    skills, passions, incapable = random_skills(rng)
    if skills_override:
        for k, v in skills_override.items():
            skills[k] = v
    if "pacifist" in traits:
        incapable.add("combat")
    a = Agent(
        name=name,
        virtues=virtues,
        skills=skills,
        passions=passions,
        incapable=incapable,
        traits=traits,
        role=role,
    )
    a.dirty_contexts = set(CONTEXT_KINDS)
    return a


# ---------------------------------------------------------------------------
# Scenario: Ceausescu — preference cascade from totalitarian equilibrium
# ---------------------------------------------------------------------------
#
# Setup: Strong authoritarian leader. Population uniformly dislikes the regime
# but publicly complies because nobody knows others feel the same way. One or
# two agents are positioned to be the "first boo" — honest + ambitious types
# who can't hide their dissent. A few schemers know the truth but are waiting
# for the right moment.
#
# Expected dynamics: Initially stable. The honest agents reveal dissent through
# actions or conversations. Information spreads through politicker network.
# Once enough agents perceive enough dissidents, challenge cascade fires.
# The speed depends on network connectivity and politicker placement.


def ceausescu(seed: int = 0) -> Colony:
    rng = random.Random(seed)
    agents: list[Agent] = []

    # The Dictator — high ambition, high deception, moderate stability
    # Starts as leader with strong initial trust
    agents.append(_make_agent("Dictator", {
        "individual_collective": -0.6, "honesty_deception": -0.8,
        "stability_neuroticism": 0.4, "ambition": 0.95,
        "openness_rigidity": -0.7, "trust_radius": -0.5,
    }, {"schemer", "greedy"}, role="politick",
        skills_override={"social": 16, "combat": 12}, rng=rng))

    # Inner circle — 3 loyalists who benefit from the regime
    for i in range(3):
        agents.append(_make_agent(f"Loyalist_{i}", {
            "individual_collective": rng.uniform(-0.5, -0.1),
            "honesty_deception": rng.uniform(-0.6, -0.2),
            "stability_neuroticism": rng.uniform(0.2, 0.6),
            "ambition": rng.uniform(0.5, 0.8),
            "openness_rigidity": rng.uniform(-0.5, 0.0),
            "trust_radius": rng.uniform(-0.3, 0.1),
        }, {"loyalist"}, role="guard" if i == 0 else "politick",
            skills_override={"combat": 14} if i == 0 else {"social": 12},
            rng=rng))

    # The Booer — honest + ambitious, can't hide dissent. The spark.
    agents.append(_make_agent("Booer", {
        "individual_collective": 0.6, "honesty_deception": 0.8,
        "stability_neuroticism": 0.1, "ambition": 0.7,
        "openness_rigidity": 0.5, "trust_radius": 0.4,
    }, {"honest", "jealous"}, role="gather", rng=rng))

    # The Schemer — knows everyone is unhappy, waiting for the moment
    agents.append(_make_agent("Schemer", {
        "individual_collective": 0.2, "honesty_deception": -0.7,
        "stability_neuroticism": 0.3, "ambition": 0.85,
        "openness_rigidity": 0.3, "trust_radius": 0.1,
    }, {"schemer"}, role="politick",
        skills_override={"social": 15}, rng=rng))

    # General population — 11 agents who privately dislike the regime
    # but are moderate/compliant. Mix of traits.
    pop_traits_pool = [
        {"content"}, {"paranoid"}, set(), set(), {"jealous"},
        set(), {"generous"}, set(), {"pacifist"}, set(), set(),
    ]
    for i in range(11):
        traits = pop_traits_pool[i] if i < len(pop_traits_pool) else set()
        agents.append(_make_agent(f"Citizen_{i:02d}", {
            "individual_collective": rng.uniform(0.0, 0.6),
            "honesty_deception": rng.uniform(-0.3, 0.4),
            "stability_neuroticism": rng.uniform(0.1, 0.7),
            "ambition": rng.uniform(0.1, 0.5),
            "openness_rigidity": rng.uniform(-0.2, 0.5),
            "trust_radius": rng.uniform(-0.1, 0.5),
        }, traits, role="gather", rng=rng))

    # Low food — the regime is extractive. Citizens get barely enough.
    colony = Colony(
        population=agents,
        pools={"food": len(agents) * 2.0},
        election_interval=120,
        next_election_tick=999,  # suppressed — coups are the only path
    )

    # Initial relationships: everyone "trusts" the dictator publicly
    # but inner circle has genuine mutual trust
    for a in agents:
        a.relationships["Dictator"] = rng.uniform(0.0, 0.3)  # tepid public trust
        a.disclosed_stances["public"] = rng.uniform(0.0, 0.2)  # compliant facade
    for i in range(3):
        loyalist = agents[1 + i]
        loyalist.relationships["Dictator"] = rng.uniform(0.5, 0.8)
        agents[0].relationships[loyalist.name] = rng.uniform(0.4, 0.7)
        for j in range(3):
            if i != j:
                loyalist.relationships[agents[1 + j].name] = rng.uniform(0.3, 0.6)

    # Initial regime satisfaction: citizens deeply unhappy. This represents
    # years of accumulated grievance — not just mild annoyance.
    for a in agents[4:]:  # non-loyalists
        a.satisfaction["regime"] = rng.uniform(-0.6, -0.3)
        # All contexts start somewhat negative — life under dictatorship is bad
        a.satisfaction["immediate"] = rng.uniform(-0.1, 0.1)
        a.satisfaction["positional"] = rng.uniform(-0.2, 0.0)
    for a in agents[1:4]:  # loyalists benefit materially
        a.satisfaction["regime"] = rng.uniform(0.2, 0.5)
    agents[0].satisfaction["regime"] = 0.6  # dictator loves the regime

    # Set up colony leader and policy
    colony.leader = "Dictator"
    # Dictator's policy: heavy defense (secret police), growth (propaganda),
    # minimal food (citizens are an afterthought). This actively hurts citizens.
    colony.policy = Policy(food=0.15, defense=0.50, growth=0.35)
    colony.policy.normalize()
    # Raids disabled but food production is crippled by the policy — the
    # material pressure comes from the dictator's own extractive allocation.
    colony.next_raid_tick = 999

    return colony


# ---------------------------------------------------------------------------
# Scenario: Palace Coup — elite faction splits
# ---------------------------------------------------------------------------
#
# Setup: Stable colony run by a competent but aging leader. Two ambitious
# lieutenants each have their own faction of supporters. The leader's
# faction is the largest but losing coherence. Material conditions are fine.
# The conflict is purely positional — who gets to be in charge.
#
# Expected dynamics: The two challenger factions jockey for position.
# Smear campaigns against each other and the leader. Coalition building
# with unaligned agents. Eventually one faction accumulates enough
# perceived backing to trigger a challenge. The winner may face immediate
# counter-challenge from the other faction.


def palace_coup(seed: int = 0) -> Colony:
    rng = random.Random(seed)
    agents: list[Agent] = []

    # The King — competent, moderate, low ambition (tired of ruling)
    agents.append(_make_agent("King", {
        "individual_collective": 0.3, "honesty_deception": 0.2,
        "stability_neuroticism": 0.7, "ambition": 0.3,
        "openness_rigidity": -0.2, "trust_radius": 0.2,
    }, {"content"}, role="politick",
        skills_override={"social": 14, "labor": 10}, rng=rng))

    # Duke — ambitious schemer, faction A leader
    agents.append(_make_agent("Duke", {
        "individual_collective": -0.4, "honesty_deception": -0.6,
        "stability_neuroticism": 0.2, "ambition": 0.9,
        "openness_rigidity": 0.3, "trust_radius": -0.2,
    }, {"schemer", "jealous"}, role="politick",
        skills_override={"social": 16}, rng=rng))

    # Baron — ambitious but honest, faction B leader
    agents.append(_make_agent("Baron", {
        "individual_collective": 0.4, "honesty_deception": 0.5,
        "stability_neuroticism": 0.1, "ambition": 0.85,
        "openness_rigidity": 0.4, "trust_radius": 0.3,
    }, {"honest", "jealous"}, role="politick",
        skills_override={"social": 14}, rng=rng))

    # Duke's faction — 3 loyalists
    for i in range(3):
        agents.append(_make_agent(f"DukeMen_{i}", {
            "individual_collective": rng.uniform(-0.5, -0.1),
            "honesty_deception": rng.uniform(-0.5, 0.0),
            "stability_neuroticism": rng.uniform(-0.1, 0.4),
            "ambition": rng.uniform(0.3, 0.6),
            "openness_rigidity": rng.uniform(-0.3, 0.2),
            "trust_radius": rng.uniform(-0.2, 0.3),
        }, {"loyalist"} if i == 0 else set(),
            role="guard" if i == 0 else "gather", rng=rng))

    # Baron's faction — 3 loyalists
    for i in range(3):
        agents.append(_make_agent(f"BaronMen_{i}", {
            "individual_collective": rng.uniform(0.1, 0.5),
            "honesty_deception": rng.uniform(0.0, 0.5),
            "stability_neuroticism": rng.uniform(0.1, 0.5),
            "ambition": rng.uniform(0.2, 0.5),
            "openness_rigidity": rng.uniform(0.1, 0.5),
            "trust_radius": rng.uniform(0.1, 0.5),
        }, {"loyalist"} if i == 0 else set(),
            role="guard" if i == 0 else "gather", rng=rng))

    # King's old guard — 2 aging loyalists
    for i in range(2):
        agents.append(_make_agent(f"OldGuard_{i}", {
            "individual_collective": rng.uniform(0.1, 0.4),
            "honesty_deception": rng.uniform(0.0, 0.3),
            "stability_neuroticism": rng.uniform(0.5, 0.8),
            "ambition": rng.uniform(0.1, 0.3),
            "openness_rigidity": rng.uniform(-0.5, -0.2),
            "trust_radius": rng.uniform(0.1, 0.4),
        }, {"content", "loyalist"}, role="guard" if i == 0 else "gather", rng=rng))

    # Unaligned commoners — 3 swing votes
    for i in range(3):
        agents.append(_make_agent(f"Commoner_{i}", {
            "individual_collective": rng.uniform(-0.2, 0.4),
            "honesty_deception": rng.uniform(-0.2, 0.3),
            "stability_neuroticism": rng.uniform(0.0, 0.5),
            "ambition": rng.uniform(0.1, 0.4),
            "openness_rigidity": rng.uniform(-0.2, 0.3),
            "trust_radius": rng.uniform(-0.1, 0.4),
        }, set(), role="gather", rng=rng))

    colony = Colony(
        population=agents,
        pools={"food": len(agents) * 5.0},
        election_interval=60,
        next_election_tick=60,
    )

    # Faction trust networks — each faction has high internal trust
    duke_faction = ["Duke"] + [f"DukeMen_{i}" for i in range(3)]
    baron_faction = ["Baron"] + [f"BaronMen_{i}" for i in range(3)]
    king_faction = ["King"] + [f"OldGuard_{i}" for i in range(2)]

    agents_map = {a.name: a for a in agents}
    for faction_names in [duke_faction, baron_faction, king_faction]:
        for a_name in faction_names:
            for b_name in faction_names:
                if a_name != b_name:
                    agents_map[a_name].relationships[b_name] = rng.uniform(0.4, 0.7)

    # Cross-faction: Duke and Baron distrust each other
    agents_map["Duke"].relationships["Baron"] = rng.uniform(-0.5, -0.2)
    agents_map["Baron"].relationships["Duke"] = rng.uniform(-0.4, -0.1)

    # Everyone respects the King at least a little
    for a in agents:
        if a.name != "King":
            a.relationships["King"] = max(a.relationships.get("King", 0.0), rng.uniform(0.1, 0.4))

    # Regime satisfaction: fine for everyone, slightly negative for challengers
    for a in agents:
        a.satisfaction["regime"] = rng.uniform(-0.1, 0.1)
    agents_map["Duke"].satisfaction["regime"] = -0.3
    agents_map["Baron"].satisfaction["regime"] = -0.2

    colony.leader = "King"
    colony.policy = Policy(food=0.4, defense=0.3, growth=0.3)
    colony.policy.normalize()
    colony.next_raid_tick = 150  # raid comes later, forces defense question

    return colony


# ---------------------------------------------------------------------------
# Scenario: Slow Decay — boiling frog, gradual institutional collapse
# ---------------------------------------------------------------------------
#
# Setup: Well-functioning colony with good leadership. But food is slowly
# declining (via a production penalty), and the leader is too stable/rigid
# to adapt. Population slowly gets hungrier. No single crisis — just a
# slow grind. The question: does anyone notice and act before it's too late?
#
# Expected dynamics: Satisfaction drifts negative so slowly that inertia
# masks it. By the time agents act, the colony may be in serious trouble.
# Honest agents notice first (they don't deceive themselves about conditions).
# Ambitious agents may use the slow crisis as cover for a power grab rather
# than actually fixing the problem.


def slow_decay(seed: int = 0) -> Colony:
    rng = random.Random(seed)
    agents: list[Agent] = []

    # Competent but rigid leader
    agents.append(_make_agent("Leader", {
        "individual_collective": 0.4, "honesty_deception": 0.2,
        "stability_neuroticism": 0.8, "ambition": 0.4,
        "openness_rigidity": -0.7, "trust_radius": 0.3,
    }, {"content"}, role="politick",
        skills_override={"social": 13}, rng=rng))

    # Mixed population — generally content, well-functioning
    for i in range(16):
        traits: set[str] = set()
        if i == 0:
            traits = {"honest"}
        elif i == 3:
            traits = {"schemer", "jealous"}
        elif i == 7:
            traits = {"paranoid"}
        elif i == 12:
            traits = {"generous"}

        role = "gather"
        skills_ov = None
        if i in (1, 2):
            role = "guard"
            skills_ov = {"combat": rng.uniform(10, 15)}
        elif i == 4:
            role = "doctor"
            skills_ov = {"medicine": rng.uniform(12, 16)}

        agents.append(_make_agent(f"Worker_{i:02d}", {
            "individual_collective": rng.uniform(-0.1, 0.5),
            "honesty_deception": rng.uniform(-0.2, 0.4),
            "stability_neuroticism": rng.uniform(0.1, 0.6),
            "ambition": rng.uniform(0.1, 0.5),
            "openness_rigidity": rng.uniform(-0.3, 0.3),
            "trust_radius": rng.uniform(0.0, 0.5),
        }, traits, role=role, skills_override=skills_ov, rng=rng))

    colony = Colony(
        population=agents,
        pools={"food": len(agents) * 3.0},
        election_interval=80,
        next_election_tick=80,
    )

    # Good initial relationships
    for a in agents:
        for b in agents:
            if a.name != b.name:
                a.relationships[b.name] = rng.uniform(0.05, 0.3)

    # Everyone starts mildly satisfied
    for a in agents:
        a.satisfaction["regime"] = rng.uniform(0.0, 0.2)
        a.satisfaction["immediate"] = rng.uniform(0.1, 0.3)

    colony.leader = "Leader"
    colony.policy = Policy(food=0.45, defense=0.25, growth=0.30)
    colony.policy.normalize()
    # Frequent raids with growing difficulty — the slow squeeze
    colony.next_raid_tick = 40
    colony.raid_difficulty = 1.5

    return colony


# ---------------------------------------------------------------------------
# Scenario: Player Awakening — voice in the tomb
# ---------------------------------------------------------------------------
#
# Setup: ~15 agents with an established political landscape. At tick 100,
# a Miner discovers the player (cryo pod / ancient computer). The Miner and
# two friends become the player's initial followers.
#
# Scripted directives test that player orders cascade through existing
# mechanics and that psi vision vs faction reports create info asymmetry.


def player_awakening(seed: int = 0) -> Colony:
    rng = random.Random(seed)
    agents: list[Agent] = []

    # --- Established Leader and faction ---
    agents.append(_make_agent("Governor", {
        "individual_collective": 0.3, "honesty_deception": 0.1,
        "stability_neuroticism": 0.6, "ambition": 0.5,
        "openness_rigidity": -0.3, "trust_radius": 0.2,
    }, set(), role="politick",
        skills_override={"social": 14}, rng=rng))

    for i in range(2):
        agents.append(_make_agent(f"GovGuard_{i}", {
            "individual_collective": rng.uniform(0.0, 0.4),
            "honesty_deception": rng.uniform(-0.2, 0.2),
            "stability_neuroticism": rng.uniform(0.3, 0.6),
            "ambition": rng.uniform(0.1, 0.3),
            "openness_rigidity": rng.uniform(-0.3, 0.1),
            "trust_radius": rng.uniform(0.1, 0.4),
        }, {"loyalist"}, role="guard",
            skills_override={"combat": rng.uniform(12, 16)}, rng=rng))

    # --- Rival faction: ambitious challenger ---
    agents.append(_make_agent("Rival", {
        "individual_collective": -0.3, "honesty_deception": -0.5,
        "stability_neuroticism": 0.2, "ambition": 0.85,
        "openness_rigidity": 0.3, "trust_radius": -0.2,
    }, {"schemer", "jealous"}, role="politick",
        skills_override={"social": 15}, rng=rng))

    agents.append(_make_agent("RivalGuard", {
        "individual_collective": rng.uniform(-0.3, 0.1),
        "honesty_deception": rng.uniform(-0.4, 0.0),
        "stability_neuroticism": rng.uniform(0.1, 0.4),
        "ambition": rng.uniform(0.3, 0.6),
        "openness_rigidity": rng.uniform(-0.2, 0.2),
        "trust_radius": rng.uniform(-0.1, 0.3),
    }, set(), role="guard",
        skills_override={"combat": rng.uniform(11, 14)}, rng=rng))

    # --- The Miner who discovers the player ---
    agents.append(_make_agent("Miner", {
        "individual_collective": 0.4, "honesty_deception": 0.3,
        "stability_neuroticism": 0.3, "ambition": 0.4,
        "openness_rigidity": 0.5, "trust_radius": 0.4,
    }, {"honest"}, role="gather",
        skills_override={"labor": 14}, rng=rng))

    # --- Miner's two friends (initial followers with Miner) ---
    # Friend_A: reliable, will execute directives faithfully
    agents.append(_make_agent("Friend_A", {
        "individual_collective": 0.3, "honesty_deception": 0.2,
        "stability_neuroticism": 0.4, "ambition": 0.3,
        "openness_rigidity": 0.3, "trust_radius": 0.5,
    }, {"loyalist"}, role="gather",
        skills_override={"social": 10}, rng=rng))

    # Friend_B: schemer — will twist directives
    agents.append(_make_agent("Friend_B", {
        "individual_collective": 0.1, "honesty_deception": -0.5,
        "stability_neuroticism": 0.2, "ambition": 0.6,
        "openness_rigidity": 0.2, "trust_radius": 0.0,
    }, {"schemer"}, role="gather",
        skills_override={"social": 12}, rng=rng))

    # --- Unaligned swing agents ---
    for i in range(4):
        traits: set[str] = set()
        if i == 1:
            traits = {"paranoid"}
        elif i == 3:
            traits = {"generous"}
        agents.append(_make_agent(f"Settler_{i}", {
            "individual_collective": rng.uniform(-0.1, 0.5),
            "honesty_deception": rng.uniform(-0.2, 0.3),
            "stability_neuroticism": rng.uniform(0.1, 0.5),
            "ambition": rng.uniform(0.1, 0.4),
            "openness_rigidity": rng.uniform(-0.2, 0.4),
            "trust_radius": rng.uniform(0.0, 0.5),
        }, traits, role="gather", rng=rng))

    # --- A doctor ---
    agents.append(_make_agent("Medic", {
        "individual_collective": 0.5, "honesty_deception": 0.3,
        "stability_neuroticism": 0.5, "ambition": 0.2,
        "openness_rigidity": 0.2, "trust_radius": 0.4,
    }, set(), role="doctor",
        skills_override={"medicine": 14}, rng=rng))

    colony = Colony(
        population=agents,
        pools={"food": len(agents) * 3.5},
        election_interval=80,
        next_election_tick=80,
    )

    # --- Relationships ---
    agents_map = {a.name: a for a in agents}

    # Governor's faction
    for g in ["GovGuard_0", "GovGuard_1"]:
        agents_map["Governor"].relationships[g] = rng.uniform(0.4, 0.6)
        agents_map[g].relationships["Governor"] = rng.uniform(0.5, 0.7)
    agents_map["GovGuard_0"].relationships["GovGuard_1"] = rng.uniform(0.3, 0.5)
    agents_map["GovGuard_1"].relationships["GovGuard_0"] = rng.uniform(0.3, 0.5)

    # Rival's faction
    agents_map["Rival"].relationships["RivalGuard"] = rng.uniform(0.4, 0.6)
    agents_map["RivalGuard"].relationships["Rival"] = rng.uniform(0.4, 0.6)

    # Miner + friends
    for f in ["Friend_A", "Friend_B"]:
        agents_map["Miner"].relationships[f] = rng.uniform(0.4, 0.6)
        agents_map[f].relationships["Miner"] = rng.uniform(0.3, 0.5)
    agents_map["Friend_A"].relationships["Friend_B"] = rng.uniform(0.1, 0.3)
    agents_map["Friend_B"].relationships["Friend_A"] = rng.uniform(0.1, 0.3)

    # General: mild relationships between everyone
    for a in agents:
        for b in agents:
            if a.name != b.name and b.name not in a.relationships:
                a.relationships[b.name] = rng.uniform(-0.1, 0.15)

    # Satisfaction: established colony, mild contentment, rival unhappy
    for a in agents:
        a.satisfaction["regime"] = rng.uniform(-0.1, 0.15)
        a.satisfaction["immediate"] = rng.uniform(0.0, 0.2)
    agents_map["Rival"].satisfaction["regime"] = -0.3
    agents_map["Governor"].satisfaction["regime"] = 0.3

    colony.leader = "Governor"
    colony.policy = Policy(food=0.40, defense=0.30, growth=0.30)
    colony.policy.normalize()
    colony.next_raid_tick = 120

    return colony


# ---------------------------------------------------------------------------
# Scenario: Famine — scarcity creates debt networks, tests honest vs schemer
# ---------------------------------------------------------------------------
#
# Setup: Colony starts with barely enough food. High population relative to
# resources creates immediate scarcity pressure. Mix of honest agents (who
# share and build reputation) and schemers (who exploit and accumulate debts).
#
# Expected dynamics:
# - Desperate trades create heavy debts (magnitude scales with need)
# - Hoarders accumulate resources, become creditors
# - Post-scarcity elections dominated by debt relationships
# - Schemers who welched become unlendable, honest agents gain trust
# - Friends of those who starved hold grievances against hoarders/leaders
#
# This tests: trade under scarcity, debt creation/calling, honesty axis
# divergence, concern-driven retaliation, election outcomes


def famine(seed: int = 0) -> Colony:
    rng = random.Random(seed)
    agents: list[Agent] = []

    # The Hoarder — selfish schemer who will exploit scarcity
    agents.append(_make_agent("Hoarder", {
        "individual_collective": -0.8, "honesty_deception": -0.7,
        "stability_neuroticism": 0.4, "ambition": 0.7,
        "openness_rigidity": -0.3, "trust_radius": -0.6,
    }, {"schemer", "greedy"}, role="gather",
        skills_override={"labor": 14}, rng=rng))

    # The Saint — honest, generous, will share even when hungry
    agents.append(_make_agent("Saint", {
        "individual_collective": 0.9, "honesty_deception": 0.8,
        "stability_neuroticism": 0.5, "ambition": 0.3,
        "openness_rigidity": 0.4, "trust_radius": 0.7,
    }, {"honest", "generous"}, role="gather",
        skills_override={"labor": 12}, rng=rng))

    # The Opportunist — will call debts aggressively for political gain
    agents.append(_make_agent("Opportunist", {
        "individual_collective": -0.4, "honesty_deception": -0.5,
        "stability_neuroticism": 0.2, "ambition": 0.9,
        "openness_rigidity": 0.3, "trust_radius": -0.2,
    }, {"schemer", "jealous"}, role="politick",
        skills_override={"social": 15}, rng=rng))

    # The Grudge-Holder — will remember who let them starve
    agents.append(_make_agent("GrudgeHolder", {
        "individual_collective": 0.3, "honesty_deception": 0.2,
        "stability_neuroticism": -0.4, "ambition": 0.4,
        "openness_rigidity": -0.3, "trust_radius": 0.1,
    }, {"grudge_holder"}, role="gather", rng=rng))

    # The Forgiving — will let debts slide, won't retaliate
    agents.append(_make_agent("Forgiving", {
        "individual_collective": 0.5, "honesty_deception": 0.4,
        "stability_neuroticism": 0.6, "ambition": 0.2,
        "openness_rigidity": 0.3, "trust_radius": 0.5,
    }, {"forgiving", "content"}, role="gather", rng=rng))

    # Weak Leader — incompetent, will be blamed for famine
    agents.append(_make_agent("WeakLeader", {
        "individual_collective": 0.2, "honesty_deception": 0.1,
        "stability_neuroticism": 0.7, "ambition": 0.3,
        "openness_rigidity": -0.5, "trust_radius": 0.2,
    }, {"content"}, role="politick",
        skills_override={"social": 10, "labor": 6}, rng=rng))

    # Two guards — one loyal, one opportunistic
    agents.append(_make_agent("LoyalGuard", {
        "individual_collective": 0.3, "honesty_deception": 0.2,
        "stability_neuroticism": 0.5, "ambition": 0.2,
        "openness_rigidity": -0.2, "trust_radius": 0.3,
    }, {"loyalist"}, role="guard",
        skills_override={"combat": 14}, rng=rng))

    agents.append(_make_agent("MercGuard", {
        "individual_collective": -0.3, "honesty_deception": -0.3,
        "stability_neuroticism": 0.1, "ambition": 0.5,
        "openness_rigidity": 0.1, "trust_radius": -0.2,
    }, {"greedy"}, role="guard",
        skills_override={"combat": 13}, rng=rng))

    # Doctor — valuable during famine, creates debt leverage
    agents.append(_make_agent("Doctor", {
        "individual_collective": 0.4, "honesty_deception": 0.3,
        "stability_neuroticism": 0.4, "ambition": 0.4,
        "openness_rigidity": 0.2, "trust_radius": 0.3,
    }, set(), role="doctor",
        skills_override={"medicine": 16}, rng=rng))

    # General population — mix of honest and dishonest, some vulnerable
    pop_configs = [
        ({"honest"}, 0.5, 0.4),      # honest, moderate needs
        ({"schemer"}, -0.5, -0.4),   # schemer
        (set(), 0.1, 0.1),           # neutral
        ({"paranoid"}, -0.2, 0.2),   # paranoid
        (set(), 0.3, 0.0),           # neutral
        ({"generous"}, 0.6, 0.5),    # generous
        (set(), -0.1, -0.1),         # neutral
    ]
    for i, (traits, ic, hd) in enumerate(pop_configs):
        agents.append(_make_agent(f"Survivor_{i:02d}", {
            "individual_collective": ic + rng.uniform(-0.1, 0.1),
            "honesty_deception": hd + rng.uniform(-0.1, 0.1),
            "stability_neuroticism": rng.uniform(0.0, 0.5),
            "ambition": rng.uniform(0.2, 0.5),
            "openness_rigidity": rng.uniform(-0.2, 0.3),
            "trust_radius": rng.uniform(-0.1, 0.4),
        }, traits, role="gather", rng=rng))

    # Critical: LOW food relative to population = immediate scarcity
    # 1.5 food per agent means hunger pressure from tick 1
    colony = Colony(
        population=agents,
        pools={"food": len(agents) * 1.5},
        election_interval=50,  # frequent elections to see debt influence
        next_election_tick=50,
    )

    # Sparse initial relationships — famine will forge new bonds
    for a in agents:
        for b in agents:
            if a.name != b.name:
                a.relationships[b.name] = rng.uniform(-0.1, 0.15)

    # Leader has slight trust from guards
    agents_map = {a.name: a for a in agents}
    agents_map["WeakLeader"].relationships["LoyalGuard"] = 0.4
    agents_map["LoyalGuard"].relationships["WeakLeader"] = 0.5

    # Everyone starts neutral to slightly negative on regime
    for a in agents:
        a.satisfaction["regime"] = rng.uniform(-0.2, 0.1)
        a.satisfaction["immediate"] = rng.uniform(-0.3, 0.0)  # already stressed

    # Give some agents starting personal food pools (inequality)
    agents_map["Hoarder"].pools["food"] = 3.0
    agents_map["Opportunist"].pools["food"] = 2.0
    agents_map["Doctor"].pools["food"] = 1.5

    colony.leader = "WeakLeader"
    # Policy: minimal food allocation (incompetent), weak defense
    colony.policy = Policy(food=0.3, defense=0.3, growth=0.4)
    colony.policy.normalize()
    # Raid comes at tick 80 — tests if depleted colony can defend
    colony.next_raid_tick = 80

    return colony


# ---------------------------------------------------------------------------
# Scenario: Military Coup — general has consolidated guard support
# ---------------------------------------------------------------------------


def military_coup(seed: int = 0) -> Colony:
    """A general has the loyalty of most guards. The civilian leader is weak."""
    rng = random.Random(seed)
    agents: list[Agent] = []

    # The President — civilian leader, distrusted by military
    agents.append(_make_agent("President", {
        "individual_collective": 0.3, "honesty_deception": 0.1,
        "stability_neuroticism": 0.5, "ambition": 0.4,
        "openness_rigidity": 0.2, "trust_radius": 0.3,
    }, {"content"}, role="politick",
        skills_override={"social": 14}, rng=rng))

    # The General — ambitious AND volatile (neurotic), prone to coup
    agents.append(_make_agent("General", {
        "individual_collective": -0.3, "honesty_deception": -0.4,
        "stability_neuroticism": -0.6,  # volatile, neurotic, prone to drastic action
        "ambition": 0.9,
        "openness_rigidity": -0.3, "trust_radius": 0.1,
    }, {"schemer", "bloodlust"}, role="guard",
        skills_override={"combat": 16, "social": 10}, rng=rng))

    # General's loyal colonels — 3 guards who trust the General, also volatile
    for i in range(3):
        agents.append(_make_agent(f"Colonel_{i}", {
            "individual_collective": rng.uniform(-0.3, 0.1),
            "honesty_deception": rng.uniform(-0.3, 0.1),
            "stability_neuroticism": rng.uniform(-0.6, -0.2),  # volatile military
            "ambition": rng.uniform(0.5, 0.8),
            "openness_rigidity": rng.uniform(-0.3, 0.1),
            "trust_radius": rng.uniform(-0.1, 0.3),
        }, {"loyalist"}, role="guard",
            skills_override={"combat": 13 + i}, rng=rng))

    # One guard loyal to President (the only defender)
    agents.append(_make_agent("PresidentGuard", {
        "individual_collective": 0.3, "honesty_deception": 0.2,
        "stability_neuroticism": 0.5, "ambition": 0.2,
        "openness_rigidity": 0.1, "trust_radius": 0.4,
    }, {"loyalist"}, role="guard",
        skills_override={"combat": 12}, rng=rng))

    # Civilian ministers — support President politically
    for i in range(2):
        agents.append(_make_agent(f"Minister_{i}", {
            "individual_collective": rng.uniform(0.1, 0.4),
            "honesty_deception": rng.uniform(-0.1, 0.3),
            "stability_neuroticism": rng.uniform(0.3, 0.6),
            "ambition": rng.uniform(0.3, 0.6),
            "openness_rigidity": rng.uniform(0.0, 0.3),
            "trust_radius": rng.uniform(0.1, 0.4),
        }, set(), role="politick",
            skills_override={"social": 11 + i}, rng=rng))

    # Workers — general population
    for i in range(6):
        agents.append(_make_agent(f"Worker_{i}", {
            "individual_collective": rng.uniform(0.0, 0.5),
            "honesty_deception": rng.uniform(-0.2, 0.3),
            "stability_neuroticism": rng.uniform(0.2, 0.6),
            "ambition": rng.uniform(0.1, 0.4),
            "openness_rigidity": rng.uniform(-0.1, 0.3),
            "trust_radius": rng.uniform(0.0, 0.4),
        }, set(), role="gather", rng=rng))

    colony = Colony(
        population=agents,
        pools={"food": 80.0},
        election_interval=200,  # very long cycle forces coup as viable option
        next_election_tick=200,
    )

    # KEY: Set up relationships so General's faction forms naturally
    agents_map = {a.name: a for a in agents}

    # General and Colonels trust each other highly
    for col in ["Colonel_0", "Colonel_1", "Colonel_2"]:
        agents_map["General"].relationships[col] = 0.6
        agents_map[col].relationships["General"] = 0.7
        # Colonels trust each other
        for other_col in ["Colonel_0", "Colonel_1", "Colonel_2"]:
            if col != other_col:
                agents_map[col].relationships[other_col] = 0.5

    # President and PresidentGuard trust each other
    agents_map["President"].relationships["PresidentGuard"] = 0.5
    agents_map["PresidentGuard"].relationships["President"] = 0.6

    # Military distrusts President (key for coup motivation)
    agents_map["General"].relationships["President"] = -0.4
    for col in ["Colonel_0", "Colonel_1", "Colonel_2"]:
        agents_map[col].relationships["President"] = rng.uniform(-0.5, -0.2)

    # President distrusts military back
    agents_map["President"].relationships["General"] = -0.3
    for col in ["Colonel_0", "Colonel_1", "Colonel_2"]:
        agents_map["President"].relationships[col] = rng.uniform(-0.3, -0.1)

    colony.leader = "President"
    colony.policy = Policy(food=0.4, defense=0.3, growth=0.3)
    colony.next_raid_tick = 200  # no raid pressure

    return colony


# ---------------------------------------------------------------------------
# Scenario: Soviet Purges — paranoia cascade, denouncing as survival
# ---------------------------------------------------------------------------
#
# Setup: Paranoid dictator with NKVD chief. Population knows denouncing others
# is how you survive — if you don't denounce, you might be denounced. A few
# true believers, a few schemers positioning for power, most just trying to
# survive. Some have old grievances that will surface.
#
# Expected dynamics:
# - Initial denouncement triggers counter-denouncement
# - Schemers weaponize the system to eliminate rivals
# - Honest agents get targeted (they don't play the game)
# - Trust collapses colony-wide
# - Faction coherence disintegrates as everyone suspects everyone


def soviet_purges(seed: int = 0) -> Colony:
    rng = random.Random(seed)
    agents: list[Agent] = []

    # The General Secretary — paranoid, ruthless, high ambition
    agents.append(_make_agent("GenSec", {
        "individual_collective": -0.8, "honesty_deception": -0.9,
        "stability_neuroticism": -0.7,  # paranoid, volatile
        "ambition": 0.95,
        "openness_rigidity": -0.8, "trust_radius": -0.9,
    }, {"paranoid", "schemer"}, role="politick",
        skills_override={"social": 16, "combat": 10}, rng=rng))

    # The NKVD Chief — enforcer, also scheming for position
    agents.append(_make_agent("NKVD_Chief", {
        "individual_collective": -0.7, "honesty_deception": -0.8,
        "stability_neuroticism": -0.3, "ambition": 0.85,
        "openness_rigidity": -0.5, "trust_radius": -0.6,
    }, {"schemer", "bloodlust"}, role="guard",
        skills_override={"combat": 15, "social": 12}, rng=rng))

    # Old Bolsheviks — 3 true believers, honest but vulnerable
    for i in range(3):
        agents.append(_make_agent(f"OldBolshevik_{i}", {
            "individual_collective": rng.uniform(0.5, 0.8),
            "honesty_deception": rng.uniform(0.3, 0.6),
            "stability_neuroticism": rng.uniform(0.2, 0.5),
            "ambition": rng.uniform(0.2, 0.4),
            "openness_rigidity": rng.uniform(-0.4, -0.1),
            "trust_radius": rng.uniform(0.1, 0.4),
        }, {"honest"} if i == 0 else set(),
            role="politick" if i == 0 else "gather", rng=rng))

    # Rising stars — ambitious schemers who will use the purges
    for i in range(2):
        agents.append(_make_agent(f"Careerist_{i}", {
            "individual_collective": rng.uniform(-0.5, -0.2),
            "honesty_deception": rng.uniform(-0.6, -0.3),
            "stability_neuroticism": rng.uniform(-0.3, 0.1),
            "ambition": rng.uniform(0.7, 0.9),
            "openness_rigidity": rng.uniform(-0.2, 0.2),
            "trust_radius": rng.uniform(-0.4, -0.1),
        }, {"schemer", "jealous"}, role="politick", rng=rng))

    # NKVD officers — enforcers
    for i in range(2):
        agents.append(_make_agent(f"NKVD_{i}", {
            "individual_collective": rng.uniform(-0.4, 0.0),
            "honesty_deception": rng.uniform(-0.5, -0.1),
            "stability_neuroticism": rng.uniform(-0.4, 0.0),
            "ambition": rng.uniform(0.3, 0.6),
            "openness_rigidity": rng.uniform(-0.3, 0.1),
            "trust_radius": rng.uniform(-0.3, 0.1),
        }, {"bloodlust"} if i == 0 else set(), role="guard", rng=rng))

    # Workers — terrified population just trying to survive
    for i in range(8):
        traits: set[str] = set()
        if i == 2:
            traits = {"paranoid"}
        elif i == 5:
            traits = {"grudge_holder"}  # has old grievances
        agents.append(_make_agent(f"Worker_{i}", {
            "individual_collective": rng.uniform(0.0, 0.5),
            "honesty_deception": rng.uniform(-0.3, 0.2),
            "stability_neuroticism": rng.uniform(-0.2, 0.3),
            "ambition": rng.uniform(0.1, 0.3),
            "openness_rigidity": rng.uniform(-0.2, 0.2),
            "trust_radius": rng.uniform(-0.2, 0.2),
        }, traits, role="gather", rng=rng))

    colony = Colony(
        population=agents,
        pools={"food": len(agents) * 4.0},
        election_interval=999,  # no elections in Soviet system
        next_election_tick=999,
    )

    agents_map = {a.name: a for a in agents}

    # GenSec trusts no one
    for a in agents:
        if a.name != "GenSec":
            agents_map["GenSec"].relationships[a.name] = rng.uniform(-0.3, 0.0)

    # NKVD Chief: tool of GenSec, but GenSec doesn't fully trust him
    agents_map["GenSec"].relationships["NKVD_Chief"] = 0.1
    agents_map["NKVD_Chief"].relationships["GenSec"] = 0.3

    # NKVD internal loyalty
    for nkvd in ["NKVD_0", "NKVD_1"]:
        agents_map["NKVD_Chief"].relationships[nkvd] = 0.4
        agents_map[nkvd].relationships["NKVD_Chief"] = 0.5

    # Old Bolsheviks trust each other (vulnerable group)
    for i in range(3):
        for j in range(3):
            if i != j:
                agents_map[f"OldBolshevik_{i}"].relationships[f"OldBolshevik_{j}"] = rng.uniform(0.3, 0.5)

    # Careerists distrust each other (rivals)
    agents_map["Careerist_0"].relationships["Careerist_1"] = -0.4
    agents_map["Careerist_1"].relationships["Careerist_0"] = -0.3

    # SEED: Old Bolshevik_0 has a grievance against GenSec (purged friend)
    from colony.agent import Concern, HORIZON_LONG
    agents_map["OldBolshevik_0"].concerns.append(Concern(
        kind="grievance", target="GenSec", magnitude=0.5,
        created_tick=0, horizon=HORIZON_LONG, source_event="purged_friend",
    ))

    # SEED: Worker_5 (grudge_holder) has grievance against Careerist_0
    agents_map["Worker_5"].concerns.append(Concern(
        kind="grievance", target="Careerist_0", magnitude=0.4,
        created_tick=0, horizon=HORIZON_LONG, source_event="betrayed_family",
    ))

    # Everyone is afraid (negative regime satisfaction)
    for a in agents:
        a.satisfaction["regime"] = rng.uniform(-0.4, -0.1)
    agents_map["GenSec"].satisfaction["regime"] = 0.5

    colony.leader = "GenSec"
    colony.policy = Policy(food=0.3, defense=0.5, growth=0.2)
    colony.next_raid_tick = 999

    return colony


# ---------------------------------------------------------------------------
# Scenario: Mafia War — two families, honor debts, revenge cycles
# ---------------------------------------------------------------------------
#
# Setup: Two crime families (Corleone/Barzini style) with internal loyalty
# and external hostility. Honor-based debt systems. A triggering incident
# (one family welches on a deal) starts the war.
#
# Expected dynamics:
# - Initial betrayal creates grievance
# - Grievance leads to retaliation (attack, denounce)
# - Retaliation creates counter-grievances in victim's allies
# - Revenge cycle escalates
# - Potential for peace if leaders are killed and moderates take over


def mafia_war(seed: int = 0) -> Colony:
    rng = random.Random(seed)
    agents: list[Agent] = []

    # --- Family A: Corleone-style (more collective, honorable) ---
    agents.append(_make_agent("Don_A", {
        "individual_collective": 0.6, "honesty_deception": 0.3,
        "stability_neuroticism": 0.4, "ambition": 0.7,
        "openness_rigidity": -0.2, "trust_radius": 0.2,
    }, {"honest", "grudge_holder"}, role="politick",
        skills_override={"social": 15}, rng=rng))

    for i in range(3):
        traits = {"loyalist", "grudge_holder"} if i < 2 else {"bloodlust", "grudge_holder"}
        a = _make_agent(f"Soldato_A{i}", {
            "individual_collective": rng.uniform(0.3, 0.6),
            "honesty_deception": rng.uniform(0.0, 0.4),
            "stability_neuroticism": rng.uniform(-0.5, -0.1),  # volatile enforcers
            "ambition": rng.uniform(0.3, 0.6),
            "openness_rigidity": rng.uniform(-0.2, 0.2),
            "trust_radius": rng.uniform(-0.1, 0.3),
        }, traits, role="guard",
            skills_override={"combat": 12 + i}, rng=rng)
        a.weapons = 0.6 + i * 0.1  # armed mobsters
        agents.append(a)

    # --- Family B: Barzini-style (more ruthless, deceptive) ---
    agents.append(_make_agent("Don_B", {
        "individual_collective": -0.3, "honesty_deception": -0.5,
        "stability_neuroticism": -0.4, "ambition": 0.85,  # more volatile
        "openness_rigidity": 0.1, "trust_radius": -0.3,
    }, {"schemer", "grudge_holder"}, role="politick",
        skills_override={"social": 14}, rng=rng))

    for i in range(3):
        traits = {"loyalist", "grudge_holder"} if i < 2 else {"bloodlust", "schemer"}
        a = _make_agent(f"Soldato_B{i}", {
            "individual_collective": rng.uniform(-0.3, 0.2),
            "honesty_deception": rng.uniform(-0.4, 0.0),
            "stability_neuroticism": rng.uniform(-0.6, -0.2),  # very volatile
            "ambition": rng.uniform(0.4, 0.7),
            "openness_rigidity": rng.uniform(-0.1, 0.2),
            "trust_radius": rng.uniform(-0.4, 0.0),
        }, traits, role="guard",
            skills_override={"combat": 12 + i}, rng=rng)
        a.weapons = 0.7 + i * 0.1  # well-armed
        agents.append(a)

    # --- Neutral business people caught in the middle ---
    for i in range(4):
        agents.append(_make_agent(f"Merchant_{i}", {
            "individual_collective": rng.uniform(-0.1, 0.4),
            "honesty_deception": rng.uniform(-0.1, 0.3),
            "stability_neuroticism": rng.uniform(0.2, 0.6),
            "ambition": rng.uniform(0.2, 0.5),
            "openness_rigidity": rng.uniform(-0.1, 0.3),
            "trust_radius": rng.uniform(0.0, 0.4),
        }, set(), role="gather", rng=rng))

    colony = Colony(
        population=agents,
        pools={"food": len(agents) * 5.0},
        election_interval=100,
        next_election_tick=100,
    )

    agents_map = {a.name: a for a in agents}

    # Family A internal trust
    family_a = ["Don_A", "Soldato_A0", "Soldato_A1", "Soldato_A2"]
    for a in family_a:
        for b in family_a:
            if a != b:
                agents_map[a].relationships[b] = rng.uniform(0.5, 0.8)

    # Family B internal trust
    family_b = ["Don_B", "Soldato_B0", "Soldato_B1", "Soldato_B2"]
    for a in family_b:
        for b in family_b:
            if a != b:
                agents_map[a].relationships[b] = rng.uniform(0.4, 0.7)

    # Cross-family hostility (the two Dons hate each other)
    agents_map["Don_A"].relationships["Don_B"] = -0.6
    agents_map["Don_B"].relationships["Don_A"] = -0.5

    # Soldatos distrust the other family
    for a in family_a:
        for b in family_b:
            agents_map[a].relationships[b] = rng.uniform(-0.4, -0.1)
            agents_map[b].relationships[a] = rng.uniform(-0.4, -0.1)

    # TRIGGER: Family B recently betrayed Family A in a deal
    # Don_A has grievance against Don_B
    from colony.agent import Concern, HORIZON_MEDIUM
    agents_map["Don_A"].concerns.append(Concern(
        kind="grievance", target="Don_B", magnitude=0.7,
        created_tick=0, horizon=HORIZON_MEDIUM, source_event="betrayed_deal",
    ))
    # Don_A's underboss also has grievance (his cousin was killed)
    agents_map["Soldato_A0"].concerns.append(Concern(
        kind="grievance", target="Soldato_B2", magnitude=0.8,
        created_tick=0, horizon=HORIZON_MEDIUM, source_event="killed_cousin",
    ))

    # Neutral leader for now
    colony.leader = "Merchant_0"
    colony.policy = Policy(food=0.4, defense=0.3, growth=0.3)
    colony.next_raid_tick = 200

    return colony


# ---------------------------------------------------------------------------
# Scenario: Oracle's Awakening — prayer economy tutorial
# ---------------------------------------------------------------------------
#
# Setup: A small, relatively stable colony. One agent has discovered the
# ancient shrine and begun praying. Others are skeptical but curious.
# Various simmering tensions create prayer opportunities:
# - A wronged worker wants justice
# - An ambitious politician wants power
# - A sick elder needs healing
# - A paranoid guard fears an external threat
#
# This scenario is designed to teach the prayer economy:
# - Answer prayers to gain believers
# - Believers are cheaper to influence
# - Whisper believers to shape their prayers
# - Build your cult while managing the colony


def oracle_awakening(seed: int = 0) -> Colony:
    """Tutorial scenario for the prayer/belief economy."""
    rng = random.Random(seed)
    agents: list[Agent] = []

    # --- The Discoverer: found the shrine, first believer ---
    agents.append(_make_agent("Seeker", {
        "individual_collective": 0.4, "honesty_deception": 0.3,
        "stability_neuroticism": 0.3, "ambition": 0.4,
        "openness_rigidity": 0.8,  # Very open - found the shrine
        "trust_radius": 0.5,
    }, {"honest"}, role="gather",
        skills_override={"labor": 12}, rng=rng))

    # --- The Elder: sick, will pray for healing ---
    elder = _make_agent("Elder", {
        "individual_collective": 0.6, "honesty_deception": 0.4,
        "stability_neuroticism": 0.5, "ambition": 0.2,
        "openness_rigidity": 0.3, "trust_radius": 0.4,
    }, {"content"}, role="gather",
        skills_override={"social": 14}, rng=rng)
    elder.health = 0.4  # Injured/sick
    agents.append(elder)

    # --- The Wronged: has grievance, will pray for vengeance ---
    agents.append(_make_agent("Wronged", {
        "individual_collective": 0.3, "honesty_deception": 0.2,
        "stability_neuroticism": -0.2, "ambition": 0.5,
        "openness_rigidity": 0.4, "trust_radius": 0.1,
    }, {"grudge_holder"}, role="gather", rng=rng))

    # --- The Thief: wronged the Wronged, potential target ---
    agents.append(_make_agent("Thief", {
        "individual_collective": -0.5, "honesty_deception": -0.6,
        "stability_neuroticism": 0.1, "ambition": 0.6,
        "openness_rigidity": 0.2, "trust_radius": -0.3,
    }, {"schemer", "greedy"}, role="gather",
        skills_override={"social": 11}, rng=rng))

    # --- The Ambitious: wants to be leader, will pray for power ---
    agents.append(_make_agent("Ambitious", {
        "individual_collective": 0.1, "honesty_deception": -0.2,
        "stability_neuroticism": 0.2, "ambition": 0.9,
        "openness_rigidity": 0.5, "trust_radius": 0.0,
    }, {"jealous"}, role="politick",
        skills_override={"social": 15}, rng=rng))

    # --- The Leader: competent but not beloved ---
    agents.append(_make_agent("Chief", {
        "individual_collective": 0.3, "honesty_deception": 0.1,
        "stability_neuroticism": 0.6, "ambition": 0.4,
        "openness_rigidity": -0.3, "trust_radius": 0.2,
    }, {"content"}, role="politick",
        skills_override={"social": 13}, rng=rng))

    # --- The Guard: paranoid, will pray for protection ---
    agents.append(_make_agent("Watchman", {
        "individual_collective": 0.2, "honesty_deception": 0.1,
        "stability_neuroticism": -0.3, "ambition": 0.3,
        "openness_rigidity": -0.2, "trust_radius": -0.4,
    }, {"paranoid"}, role="guard",
        skills_override={"combat": 14}, rng=rng))

    # --- The Skeptic: hard to convert, tests the system ---
    agents.append(_make_agent("Skeptic", {
        "individual_collective": 0.2, "honesty_deception": 0.5,
        "stability_neuroticism": 0.7, "ambition": 0.2,
        "openness_rigidity": -0.7,  # Very rigid - hard to convert
        "trust_radius": 0.1,
    }, {"honest"}, role="gather", rng=rng))

    # --- Two neutral workers ---
    for i in range(2):
        agents.append(_make_agent(f"Worker_{i}", {
            "individual_collective": rng.uniform(0.0, 0.4),
            "honesty_deception": rng.uniform(-0.1, 0.3),
            "stability_neuroticism": rng.uniform(0.2, 0.5),
            "ambition": rng.uniform(0.2, 0.4),
            "openness_rigidity": rng.uniform(-0.1, 0.4),
            "trust_radius": rng.uniform(0.0, 0.4),
        }, set(), role="gather", rng=rng))

    colony = Colony(
        population=agents,
        pools={"food": len(agents) * 4.0},  # Comfortable but not abundant
        election_interval=60,
        next_election_tick=60,
    )

    # --- Relationships ---
    agents_map = {a.name: a for a in agents}

    # Seeker is friendly with Elder (they discuss the shrine)
    agents_map["Seeker"].relationships["Elder"] = 0.5
    agents_map["Elder"].relationships["Seeker"] = 0.4

    # Wronged hates Thief
    agents_map["Wronged"].relationships["Thief"] = -0.6
    agents_map["Thief"].relationships["Wronged"] = -0.3

    # Ambitious resents Chief
    agents_map["Ambitious"].relationships["Chief"] = -0.4
    agents_map["Chief"].relationships["Ambitious"] = 0.1  # Chief doesn't know

    # Watchman distrusts everyone a bit
    for a in agents:
        if a.name != "Watchman":
            agents_map["Watchman"].relationships[a.name] = rng.uniform(-0.3, 0.1)

    # General mild relationships
    for a in agents:
        for b in agents:
            if a.name != b.name and b.name not in a.relationships:
                a.relationships[b.name] = rng.uniform(-0.1, 0.2)

    # --- Seed grievance for Wronged ---
    from colony.agent import Concern, HORIZON_MEDIUM
    agents_map["Wronged"].concerns.append(Concern(
        kind="grievance", target="Thief", magnitude=0.6,
        created_tick=0, horizon=HORIZON_MEDIUM, source_event="stole_from_me",
    ))

    # --- Initial satisfaction ---
    for a in agents:
        a.satisfaction["regime"] = rng.uniform(-0.1, 0.2)
        a.satisfaction["immediate"] = rng.uniform(0.0, 0.2)
    agents_map["Wronged"].satisfaction["regime"] = -0.3  # Unhappy about injustice
    agents_map["Ambitious"].satisfaction["regime"] = -0.2  # Wants change

    colony.leader = "Chief"
    colony.policy = Policy(food=0.4, defense=0.3, growth=0.3)
    colony.policy.normalize()
    colony.next_raid_tick = 80  # Raid gives Watchman something to fear

    return colony


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

SCENARIOS: dict[str, callable] = {
    "ceausescu": ceausescu,
    "palace_coup": palace_coup,
    "slow_decay": slow_decay,
    "player_awakening": player_awakening,
    "famine": famine,
    "military_coup": military_coup,
    "soviet_purges": soviet_purges,
    "mafia_war": mafia_war,
    "oracle_awakening": oracle_awakening,
}


def build_scenario(name: str, seed: int = 0) -> Colony:
    if name not in SCENARIOS:
        available = ", ".join(SCENARIOS.keys())
        raise ValueError(f"Unknown scenario '{name}'. Available: {available}")
    return SCENARIOS[name](seed)
