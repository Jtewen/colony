"""Unified evaluation function and context builders.

One function for all decisions. A Context carries stakes (relevance of each axis)
and situation (how well current state serves that axis direction). The evaluation
is a weighted dot product: virtues * situation, filtered by stakes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from colony.agent import AXES

if TYPE_CHECKING:
    from colony.agent import Agent, Debt
    from colony.graph import SocialGraph
    from colony.world import Colony, Faction


@dataclass
class Context:
    kind: str  # "immediate", "social", "positional", "factional", "regime"
    stakes: dict[str, float]  # axis -> relevance (0 to 1)
    situation: dict[str, float]  # axis -> how well state serves this direction (-1 to 1)
    material: float = 0.0  # non-ideological component, bypasses dot product. [-1, 1]
    material_weight: float = 0.0  # how much the material component matters (0 to 1)


def evaluate(agent_or_virtues: Agent | dict[str, float], ctx: Context) -> float:
    """Weighted dot product of virtue weights and situation, filtered by stakes.

    Works at any scope: pass an Agent for individual eval, or a raw virtue
    dict (e.g. faction centroid) for group-level eval. Same formula, same
    axes, different "self."

    The `material` field on Context bypasses the dot product entirely — it
    represents non-ideological reality (hunger hurts everyone, injury hurts
    everyone). A chaos-lover doesn't enjoy starving. The ideological component
    still matters (scarcity can validate individualist worldviews) but it's
    blended with material reality.

    Returns satisfaction in [-1, 1].
    """
    if isinstance(agent_or_virtues, dict):
        virtues = agent_or_virtues
    else:
        virtues = agent_or_virtues.virtues

    # Ideological component: dot product
    total = 0.0
    weight_sum = 0.0
    for axis in AXES:
        relevance = ctx.stakes.get(axis, 0.0)
        alignment = virtues.get(axis, 0.0) * ctx.situation.get(axis, 0.0)
        total += relevance * alignment
        weight_sum += relevance
    ideological = total / max(weight_sum, 0.001)

    # Blend ideological with material
    mw = ctx.material_weight
    result = (1.0 - mw) * ideological + mw * ctx.material
    return max(-1.0, min(1.0, result))


# ---------------------------------------------------------------------------
# Context builders — translate world state into stakes/situation shape
# ---------------------------------------------------------------------------


def _clamp(v: float) -> float:
    return max(-1.0, min(1.0, v))


def build_immediate_context(agent: Agent, colony: Colony) -> Context:
    """Hunger, resource availability, personal safety.

    The material component (hunger + health) bypasses the dot product because
    starvation hurts everyone regardless of ideology. The ideological component
    captures how scarcity affects worldview (selfish agents feel validated by
    scarcity, collective agents feel betrayed).
    """
    food_per_capita = colony.food / max(len(colony.population), 1)
    food_security = _clamp(food_per_capita / 5.0 - 1.0)

    # Material reality: how physically well-off is this agent? Not ideological.
    # Good health is baseline (zero contribution). Only injury/hunger hurt.
    personal_food = agent.pools.get("food", 0.0)
    material = _clamp(
        (1.0 - agent.hunger * 1.5)  # hunger dominates
        - max(0.0, 0.8 - agent.health) * 1.5  # only injury hurts, full health = 0
        + agent.energy * 0.3  # energy matters a bit
        + min(0.2, personal_food * 0.3)  # having reserves = safety
    )

    return Context(
        kind="immediate",
        stakes={
            "individual_collective": 0.6,
            "honesty_deception": 0.1,
            "stability_neuroticism": 0.5,
            "ambition": 0.1,
            "openness_rigidity": 0.1,
            "trust_radius": 0.3,
        },
        situation={
            "individual_collective": food_security,  # ideological: scarcity validates selfishness
            "honesty_deception": 0.0,
            "stability_neuroticism": _clamp(food_security * 0.5),  # instability signal
            "ambition": 0.0,
            "openness_rigidity": 0.0,
            "trust_radius": food_security * 0.3,
        },
        material=material,
        material_weight=0.7,  # immediate context is 70% material reality
    )


def build_social_context(agent: Agent, other: Agent, graph: SocialGraph) -> Context:
    """Trust and relationship quality with a specific other agent."""
    trust = agent.relationships.get(other.name, 0.0)
    # How similar are our believed virtues?
    believed = agent.beliefs.get(other.name, {})
    similarity = 0.0
    count = 0
    for axis in AXES:
        if axis in believed:
            similarity += 1.0 - abs(agent.virtues[axis] - believed[axis]) / 2.0
            count += 1
    similarity = similarity / max(count, 1)  # 0 to 1

    return Context(
        kind="social",
        stakes={
            "individual_collective": 0.3,
            "honesty_deception": 0.7,
            "stability_neuroticism": 0.4,
            "ambition": 0.3,
            "openness_rigidity": 0.5,
            "trust_radius": 0.9,
        },
        situation={
            "individual_collective": _clamp(trust),
            "honesty_deception": _clamp(similarity - 0.5),  # similar = honest signal
            "stability_neuroticism": _clamp(trust * 0.5),  # trust = stability
            "ambition": 0.0,
            "openness_rigidity": _clamp(similarity * 2 - 1),  # similar = validates worldview
            "trust_radius": _clamp(trust),
        },
    )


def build_positional_context(agent: Agent, role: str, colony: Colony) -> Context:
    """Evaluating a job/role assignment.

    Now factors in skill competence: agents prefer roles they're good at.
    A skilled combat agent gravitates toward guarding. A skilled laborer
    prefers gathering. Competence creates pride (stability bonus) and
    incompetence creates frustration. This is what makes agents non-fungible.
    """
    # Can't do a role you're incapable of — return maximally negative
    if not agent.can_do_role(role):
        return Context(
            kind="positional",
            stakes={a: 0.9 for a in AXES},
            situation={a: -1.0 for a in AXES},
        )

    food_per_capita = colony.food / max(len(colony.population), 1)
    scarcity = _clamp(1.0 - food_per_capita / 4.0)

    # Base role signatures
    role_ambition = {"gather": -0.7, "guard": 0.0, "politick": 0.9, "doctor": 0.3}
    role_collective = {"gather": 0.7, "guard": 0.8, "politick": -0.6, "doctor": 0.9}
    role_stability = {"gather": 0.5, "guard": 0.7, "politick": -0.5, "doctor": 0.6}

    stability_mod = {"gather": scarcity * 0.4, "guard": 0.0, "politick": -scarcity * 0.3, "doctor": 0.0}

    # Skill competence: being good at your job feels satisfying (stability bonus),
    # being bad at it is frustrating (stability penalty). This is the key force
    # that makes agents self-sort toward their strengths.
    effectiveness = agent.role_effectiveness(role)
    competence_bonus = _clamp((effectiveness - 0.3) * 2.0)  # -0.6 at floor, +1.4 at max

    # Exhaustion
    from colony.world import ROLE_ENERGY_COST
    role_cost = ROLE_ENERGY_COST.get(role, 0.05)
    exhaustion = _clamp((0.4 - agent.energy) * 2.0)
    exhaustion_stability = -exhaustion * role_cost * 10
    exhaustion_ambition = -exhaustion * 0.3

    # Material component: competence and energy are non-ideological
    material = _clamp(competence_bonus * 0.6 - exhaustion * 0.4)

    return Context(
        kind="positional",
        stakes={
            "individual_collective": 0.7,
            "honesty_deception": 0.1,
            "stability_neuroticism": 0.5,
            "ambition": 0.9,
            "openness_rigidity": 0.3,
            "trust_radius": 0.2,
        },
        situation={
            "individual_collective": role_collective.get(role, 0.0),
            "honesty_deception": 0.0,
            "stability_neuroticism": _clamp(
                role_stability.get(role, 0.0) + stability_mod.get(role, 0.0)
            ),
            "ambition": _clamp(role_ambition.get(role, 0.0)),
            "openness_rigidity": 0.0,
            "trust_radius": 0.0,
        },
        material=material,
        material_weight=0.4,  # positional is 40% material (how capable you feel)
    )


def build_factional_context(agent: Agent, faction: Faction, colony: Colony) -> Context:
    """Evaluating membership in a specific faction."""
    centroid = faction.virtue_centroid({a.name: a for a in colony.population})
    # How aligned is this faction with my virtues?
    alignment = {}
    for axis in AXES:
        alignment[axis] = _clamp(1.0 - abs(agent.virtues[axis] - centroid.get(axis, 0.0)))

    faction_size_ratio = len(faction.members) / max(len(colony.population), 1)

    return Context(
        kind="factional",
        stakes={
            "individual_collective": 0.6,
            "honesty_deception": 0.4,
            "stability_neuroticism": 0.5,
            "ambition": 0.6,
            "openness_rigidity": 0.7,
            "trust_radius": 0.8,
        },
        situation={
            "individual_collective": _clamp(alignment["individual_collective"] - 0.3),
            "honesty_deception": _clamp(alignment["honesty_deception"] - 0.3),
            "stability_neuroticism": _clamp(faction.coherence - 0.5),  # coherent = stable
            "ambition": _clamp(faction_size_ratio * 2 - 0.5),  # bigger faction = more power
            "openness_rigidity": _clamp(alignment["openness_rigidity"] - 0.3),
            "trust_radius": _clamp(faction_size_ratio - 0.3),  # join = trust many
        },
    )


def build_regime_context(agent: Agent, colony: Colony) -> Context:
    """How this agent feels about the current regime.

    Three components:
    1. Ideological: does the policy direction match my values?
    2. Material: am I being fed? Am I being punished? Am I benefiting from patronage?
    3. Relational: do I trust the leader? Do they trust me?

    The material component is critical — it's what makes leadership REAL.
    A regime that taxes you, punishes dissidents, and feeds loyalists creates
    concrete material incentives that override abstract ideological alignment.
    """
    bias = colony.policy.ideological_bias()

    # Trust in leader — bidirectional
    leader_trust = 0.0
    leader_trusts_me = 0.0
    if colony.leader:
        leader_trust = agent.relationships.get(colony.leader, 0.0)
        leader_agent = colony.agents_map.get(colony.leader)
        if leader_agent:
            leader_trusts_me = leader_agent.relationships.get(agent.name, 0.0)

    situation = {}
    for axis in AXES:
        base = bias.get(axis, 0.0)
        base += leader_trust * 0.15
        situation[axis] = _clamp(base)

    # Material component: are you personally benefiting or suffering?
    # Hunger is the primary driver — a hungry population blames leadership.
    # Health only matters when injured. Personal food reserves signal patronage.
    # Being distrusted by the leader = danger.
    #
    # Neutral point: hunger < 0.2 and health > 0.8 → material ~0
    # Positive: patronage food reserves, well-fed
    # Negative: hungry (even if healthy), injured, distrusted
    hunger_pain = -max(0.0, agent.hunger - 0.2) * 2.5  # kicks in at 0.2, strong
    health_pain = -max(0.0, 0.8 - agent.health) * 1.5  # only when injured
    personal_food = agent.pools.get("food", 0.0)
    patronage_benefit = min(0.3, personal_food * 0.6)
    persecution_risk = max(0.0, -leader_trusts_me) * 0.4
    material = _clamp(hunger_pain + health_pain + patronage_benefit - persecution_risk)

    return Context(
        kind="regime",
        stakes={
            "individual_collective": 0.8,
            "honesty_deception": 0.3,
            "stability_neuroticism": 0.8,
            "ambition": 0.9,
            "openness_rigidity": 0.7,
            "trust_radius": 0.5,
        },
        situation=situation,
        material=material,
        material_weight=0.4,  # 40% material — leadership has real consequences
    )


# ---------------------------------------------------------------------------
# Faction-scope evaluation — same eval, faction centroid as "self"
# ---------------------------------------------------------------------------

# Strategic options a faction can pursue. Each maps to a situation vector
# describing what that strategy "looks like" on the virtue axes + a material
# component reflecting practical benefit/risk.
#
# The faction centroid evaluates each option. An ambitious faction scores
# "challenge_leader" highly. A deceptive faction scores "smear" highly.
# The winning option becomes the faction's directive.

STRATEGIC_OPTIONS: dict[str, dict] = {
    "do_nothing": {
        "situation": {
            "individual_collective": 0.0, "honesty_deception": 0.1,
            "stability_neuroticism": 0.5, "ambition": -0.5,
            "openness_rigidity": -0.2, "trust_radius": 0.2,
        },
        "stakes": {
            "individual_collective": 0.3, "honesty_deception": 0.1,
            "stability_neuroticism": 0.6, "ambition": 0.7,
            "openness_rigidity": 0.2, "trust_radius": 0.3,
        },
        "material": 0.0,
        "material_weight": 0.0,
    },
    "smear_leader": {
        "situation": {
            "individual_collective": -0.3, "honesty_deception": -0.7,
            "stability_neuroticism": -0.4, "ambition": 0.6,
            "openness_rigidity": 0.0, "trust_radius": -0.3,
        },
        "stakes": {
            "individual_collective": 0.4, "honesty_deception": 0.8,
            "stability_neuroticism": 0.5, "ambition": 0.8,
            "openness_rigidity": 0.2, "trust_radius": 0.5,
        },
        "material": 0.0,  # filled dynamically based on faction political position
        "material_weight": 0.3,
    },
    "coup": {
        "situation": {
            "individual_collective": -0.2, "honesty_deception": -0.3,
            "stability_neuroticism": -0.8, "ambition": 0.9,
            "openness_rigidity": 0.3, "trust_radius": -0.3,
        },
        "stakes": {
            "individual_collective": 0.5, "honesty_deception": 0.5,
            "stability_neuroticism": 0.8, "ambition": 0.9,
            "openness_rigidity": 0.4, "trust_radius": 0.5,
        },
        "material": 0.0,
        "material_weight": 0.5,
    },
    "campaign": {
        "situation": {
            "individual_collective": 0.3, "honesty_deception": 0.3,
            "stability_neuroticism": 0.2, "ambition": 0.7,
            "openness_rigidity": 0.4, "trust_radius": 0.5,
        },
        "stakes": {
            "individual_collective": 0.5, "honesty_deception": 0.4,
            "stability_neuroticism": 0.3, "ambition": 0.8,
            "openness_rigidity": 0.5, "trust_radius": 0.7,
        },
        "material": 0.0,
        "material_weight": 0.4,
    },
    "build_coalition": {
        "situation": {
            "individual_collective": 0.5, "honesty_deception": 0.3,
            "stability_neuroticism": 0.3, "ambition": 0.3,
            "openness_rigidity": 0.5, "trust_radius": 0.7,
        },
        "stakes": {
            "individual_collective": 0.6, "honesty_deception": 0.4,
            "stability_neuroticism": 0.4, "ambition": 0.5,
            "openness_rigidity": 0.6, "trust_radius": 0.9,
        },
        "material": 0.0,
        "material_weight": 0.2,
    },
    "hoard_resources": {
        "situation": {
            "individual_collective": -0.7, "honesty_deception": -0.4,
            "stability_neuroticism": 0.2, "ambition": 0.4,
            "openness_rigidity": -0.3, "trust_radius": -0.5,
        },
        "stakes": {
            "individual_collective": 0.9, "honesty_deception": 0.5,
            "stability_neuroticism": 0.3, "ambition": 0.6,
            "openness_rigidity": 0.3, "trust_radius": 0.6,
        },
        "material": 0.0,
        "material_weight": 0.5,
    },
}


def build_strategic_context(
    option: str,
    faction: Faction,
    colony: Colony,
) -> Context:
    """Build a context for a faction evaluating a strategic option.

    Same Context structure, but the situation and stakes describe what the
    strategy means on the virtue axes. Material component is filled
    dynamically based on the faction's current political position.
    """
    template = STRATEGIC_OPTIONS[option]
    situation = dict(template["situation"])
    stakes = dict(template["stakes"])
    material = template["material"]
    material_weight = template["material_weight"]

    # --- Dynamic material component ---
    # Material reality: is this strategy likely to succeed / help us?
    agents_map = colony.agents_map
    faction_size = len(faction.members)
    pop = max(len(colony.population), 1)
    faction_ratio = faction_size / pop

    # Is the faction in power? (has the leader)
    in_power = colony.leader in faction.members

    # Average member regime satisfaction
    avg_regime_sat = 0.0
    for name in faction.members:
        if name in agents_map:
            avg_regime_sat += agents_map[name].satisfaction.get("regime", 0.0)
    avg_regime_sat /= max(faction_size, 1)

    # Time-to-election factor: 0.0 = election imminent, 1.0 = election far away
    ticks_until_election = max(0, colony.next_election_tick - colony.tick)
    election_proximity = ticks_until_election / max(colony.election_interval, 1)
    election_proximity = min(1.0, election_proximity)

    if option == "do_nothing":
        # Good when in power and things are fine, bad when losing
        material = _clamp(avg_regime_sat * 0.5 + (0.3 if in_power else -0.3))
    elif option == "smear_leader":
        # Better when not in power and regime satisfaction is low
        material = _clamp(-avg_regime_sat * 0.3 + (-0.5 if in_power else 0.3))
    elif option == "coup":
        # Only attractive when election is far away, faction has military muscle,
        # and regime satisfaction is terrible. Heavily penalized near elections.
        backing = faction_ratio * 2.0 - 0.5
        # Has guards in faction?
        has_guards = any(
            agents_map[n].role == "guard" for n in faction.members if n in agents_map
        )
        guard_bonus = 0.3 if has_guards else -0.5
        # election_proximity: 1.0 = far away (coup good), 0.0 = imminent (coup bad)
        time_factor = election_proximity * 0.6 - 0.3  # ranges -0.3 to +0.3
        material = _clamp(
            backing * 0.3 + guard_bonus + time_factor
            + (-0.8 if in_power else 0.2)
            - avg_regime_sat * 0.4
        )
    elif option == "campaign":
        # Better when election is approaching, not in power, and have social skill.
        # Inverse of coup timing — campaigns peak near elections.
        time_factor = (1.0 - election_proximity) * 0.5 - 0.1  # high near election
        material = _clamp(
            time_factor + (-0.3 if in_power else 0.3)
            + faction_ratio * 0.3
        )
    elif option == "build_coalition":
        # Better when small, neutral when large (diminishing returns)
        material = _clamp(0.3 - faction_ratio + (0.1 if not in_power else -0.1))
    elif option == "hoard_resources":
        # Better when hungry and not in power (starve the regime)
        avg_hunger = sum(
            agents_map[n].hunger for n in faction.members if n in agents_map
        ) / max(faction_size, 1)
        material = _clamp(avg_hunger * 0.5 + (-0.4 if in_power else 0.2))

    return Context(
        kind="strategic",
        stakes=stakes,
        situation=situation,
        material=material,
        material_weight=material_weight,
    )


def evaluate_faction_strategy(faction: Faction, colony: Colony) -> tuple[str, float]:
    """Faction evaluates all strategic options using its virtue centroid.

    Returns (best_option_name, score). This IS the faction's decision-making —
    same eval function, faction scope.
    """
    agents_map = colony.agents_map
    centroid = faction.virtue_centroid(agents_map)

    best_option = "do_nothing"
    best_score = -2.0

    for option_name in STRATEGIC_OPTIONS:
        ctx = build_strategic_context(option_name, faction, colony)
        score = evaluate(centroid, ctx)
        if score > best_score:
            best_score = score
            best_option = option_name

    return best_option, best_score


def bleed_material_into_regime(agent: Agent) -> None:
    """Cross-context bleed: material suffering drags regime satisfaction down.

    Called after all contexts are evaluated. An agent who is ideologically
    thrilled with expansion but physically starving will have their regime
    satisfaction pulled toward their immediate/positional misery. The worse
    off they are materially, the more they blame leadership — regardless of
    whether they agree with the direction ideologically.

    This is what creates the political cycle: expansion → food drops →
    immediate satisfaction tanks → regime satisfaction gets dragged down →
    opposition forms → challenge fires → new leader picks sustenance →
    ambitious agents ideologically unhappy → cycle continues.
    """
    immediate = agent.satisfaction.get("immediate", 0.0)
    positional = agent.satisfaction.get("positional", 0.0)

    # Only bleed negative material conditions into regime. Doing well
    # materially doesn't make you like the regime more (that's ideological).
    # But doing badly makes you blame whoever's in charge.
    #
    # Use a "pull toward" model, not additive. This prevents unbounded
    # accumulation while still creating steady downward pressure. The worse
    # conditions are, the harder the pull toward blaming leadership.
    material_drag = min(0.0, immediate) * 0.5 + min(0.0, positional) * 0.3

    if material_drag < -0.01:
        # Target: regime satisfaction should approach material_drag if conditions persist
        target = max(-1.0, material_drag)
        current = agent.satisfaction.get("regime", 0.0)
        if current > target:
            # Pull toward target with strength proportional to gap
            pull = (current - target) * 0.05
            agent.satisfaction["regime"] = max(target, current - pull)


# ---------------------------------------------------------------------------
# Debt evaluation contexts
# ---------------------------------------------------------------------------


def build_call_debt_context(
    creditor: Agent,
    debt: Debt,
    colony: Colony,
) -> Context:
    """Context for creditor deciding whether to call a debt now.

    High ambition + upcoming election → call vote debts
    Low trust of debtor + high magnitude → call now before they welch
    High honesty → reluctant to pressure (calling feels coercive)
    """
    # Election proximity: 0 = just happened, 1 = imminent
    ticks_to_election = colony.next_election_tick - colony.tick
    election_proximity = max(0.0, 1.0 - ticks_to_election / colony.election_interval)

    # Relationship with debtor
    trust = creditor.relationships.get(debt.debtor, 0.0)

    # Stale debts: older than 200 ticks, calling looks petty
    age = colony.tick - debt.created_tick
    staleness = min(1.0, max(0.0, (age - 200) / 100))  # 0 at 200, 1 at 300+

    return Context(
        kind="call_debt",
        stakes={
            "individual_collective": 0.4,  # calling is self-interested
            "honesty_deception": 0.3,  # honest agents feel bad about leverage
            "stability_neuroticism": 0.2,
            "ambition": 0.8,  # ambitious agents want to use leverage
            "openness_rigidity": 0.2,
            "trust_radius": 0.5,  # low trust → call before they welch
        },
        situation={
            "individual_collective": _clamp(-0.3 + debt.magnitude * 0.5),  # big debt = more individual gain
            "honesty_deception": _clamp(-0.3 - staleness * 0.4),  # stale debts feel dishonest
            "stability_neuroticism": _clamp(trust * 0.3),
            "ambition": _clamp(election_proximity * 0.8 + debt.magnitude * 0.4),  # call near elections
            "openness_rigidity": 0.0,
            "trust_radius": _clamp(-trust),  # low trust → call now
        },
        material=0.0,
        material_weight=0.0,
    )


def build_honor_debt_context(
    debtor: Agent,
    debt: Debt,
    colony: Colony,
) -> Context:
    """Context for debtor deciding whether to honor a called debt.

    Honest agents honor. Deceptive agents welch if they can get away with it.
    Relationship with creditor matters. Big debts are harder to honor.
    """
    trust = debtor.relationships.get(debt.creditor, 0.0)

    return Context(
        kind="honor_debt",
        stakes={
            "individual_collective": 0.5,  # welching is self-interested
            "honesty_deception": 0.7,  # honesty axis is primary driver
            "stability_neuroticism": 0.3,  # stable agents honor commitments
            "ambition": 0.4,  # ambitious agents might welch to preserve options
            "openness_rigidity": 0.2,
            "trust_radius": 0.5,  # trust of creditor matters
        },
        situation={
            "individual_collective": _clamp(-debt.magnitude * 0.6),  # big debt = big cost to honor
            "honesty_deception": _clamp(0.5 - debt.magnitude * 0.2),  # honest = honor, magnitude reduces
            "stability_neuroticism": _clamp(0.3 + trust * 0.3),  # stable + trusting = honor
            "ambition": _clamp(-debt.magnitude * 0.4),  # big debts hurt ambitious plans
            "openness_rigidity": 0.0,
            "trust_radius": _clamp(trust),  # honor debts to trusted people
        },
        material=0.0,
        material_weight=0.0,
    )


# ---------------------------------------------------------------------------
# Concern evaluation — local contexts that compete with global satisfaction
# ---------------------------------------------------------------------------


def get_active_concerns(agent: Agent, tick: int) -> list:
    """Return agent's concerns sorted by urgency, pruning expired ones.

    Also applies trait modifiers: grudge_holders have concerns last longer,
    forgiving agents have them decay faster.
    """
    from colony.agent import Concern

    # Prune expired concerns
    agent.concerns = [c for c in agent.concerns if not c.is_expired(tick)]

    # Sort by urgency
    return sorted(agent.concerns, key=lambda c: c.urgency(tick), reverse=True)


def build_concern_context(
    agent: Agent,
    concern,  # Concern type
    colony: Colony,
) -> Context:
    """Turn a concern into an evaluable Context.

    Same structure as other contexts — stakes, situation, material. The
    concern kind determines the shape. A grievance creates pressure toward
    retaliation; gratitude creates loyalty pressure; threats create
    defensive pressure.
    """
    if concern.kind == "grievance":
        return _build_grievance_context(agent, concern, colony)
    elif concern.kind == "gratitude":
        return _build_gratitude_context(agent, concern, colony)
    elif concern.kind == "threat":
        return _build_threat_context(agent, concern, colony)
    elif concern.kind == "opportunity":
        return _build_opportunity_context(agent, concern, colony)
    else:
        # Generic concern — mild pressure
        return Context(
            kind=f"concern_{concern.kind}",
            stakes={a: 0.3 for a in AXES},
            situation={a: 0.0 for a in AXES},
            material=-concern.magnitude * 0.2,
            material_weight=0.3,
        )


def _build_grievance_context(agent: Agent, concern, colony: Colony) -> Context:
    """Grievance: someone wronged me, I want to retaliate.

    High stakes on trust (betrayal), ambition (revenge is a form of assertion),
    and honesty (hypocrites let it slide, honest agents confront).
    """
    # Relationship with the target (usually negative after the wrong)
    trust = agent.relationships.get(concern.target, 0.0) if concern.target else 0.0

    # How much power do I have to retaliate?
    power = 0.0
    if agent.role == "guard":
        power += 0.3
    if agent.weapons > 0.5:
        power += 0.2
    if colony.leader == agent.name:
        power += 0.4

    return Context(
        kind="grievance",
        stakes={
            "individual_collective": 0.4,   # revenge is self-focused
            "honesty_deception": 0.5,       # confront vs scheme
            "stability_neuroticism": 0.6,   # neurotic = obsess over it
            "ambition": 0.7,                # revenge as assertion of self
            "openness_rigidity": 0.2,
            "trust_radius": 0.8,            # betrayal is the core wound
        },
        situation={
            "individual_collective": _clamp(-0.3),  # grievance is personal
            "honesty_deception": _clamp(-trust * 0.3),  # low trust = deceptive response feels right
            "stability_neuroticism": _clamp(-concern.magnitude * 0.6),  # big wrong = instability
            "ambition": _clamp(power * 0.5 + concern.magnitude * 0.3),  # power + wrong = act
            "openness_rigidity": 0.0,
            "trust_radius": _clamp(-0.5 - concern.magnitude * 0.3),  # betrayal contracts trust
        },
        material=-concern.magnitude * 0.3,  # grievances hurt
        material_weight=0.2,
    )


def _build_gratitude_context(agent: Agent, concern, colony: Colony) -> Context:
    """Gratitude: someone helped me, I want to reciprocate.

    Creates loyalty pressure. Honest agents feel obligated, ambitious agents
    see alliance opportunity, trusting agents feel bonded.
    """
    trust = agent.relationships.get(concern.target, 0.0) if concern.target else 0.0

    return Context(
        kind="gratitude",
        stakes={
            "individual_collective": 0.5,   # reciprocity is social
            "honesty_deception": 0.6,       # honest = honor the debt
            "stability_neuroticism": 0.3,   # gratitude is stabilizing
            "ambition": 0.4,                # alliance = power
            "openness_rigidity": 0.3,
            "trust_radius": 0.7,            # gratitude expands trust
        },
        situation={
            "individual_collective": _clamp(0.4),  # reciprocity is collective
            "honesty_deception": _clamp(0.5),      # grateful = honest response
            "stability_neuroticism": _clamp(0.3),  # gratitude is calming
            "ambition": _clamp(concern.magnitude * 0.4),  # big favor = big ally
            "openness_rigidity": _clamp(0.2),
            "trust_radius": _clamp(0.4 + trust * 0.3),  # grateful = trusting
        },
        material=concern.magnitude * 0.2,  # gratitude feels good
        material_weight=0.2,
    )


def _build_threat_context(agent: Agent, concern, colony: Colony) -> Context:
    """Threat: danger is coming, I need to prepare or flee.

    High stakes on stability (threats are destabilizing), trust (who can I
    rely on?), and ambition (fight or flight).
    """
    return Context(
        kind="threat",
        stakes={
            "individual_collective": 0.5,
            "honesty_deception": 0.3,
            "stability_neuroticism": 0.9,   # threats hit stability hard
            "ambition": 0.6,                # fight or flight
            "openness_rigidity": 0.4,
            "trust_radius": 0.7,            # who to trust in crisis
        },
        situation={
            "individual_collective": _clamp(-0.2),  # threats make us selfish
            "honesty_deception": 0.0,
            "stability_neuroticism": _clamp(-concern.magnitude * 0.8),  # big threat = panic
            "ambition": _clamp(-concern.magnitude * 0.3),  # threat suppresses ambition
            "openness_rigidity": _clamp(-0.3),  # threats close us off
            "trust_radius": _clamp(-concern.magnitude * 0.4),  # threats contract trust
        },
        material=-concern.magnitude * 0.5,  # threats are materially bad
        material_weight=0.4,
    )


def _build_opportunity_context(agent: Agent, concern, colony: Colony) -> Context:
    """Opportunity: a chance to advance, seize power, gain resources.

    High stakes on ambition and openness. Drives proactive behavior.
    """
    return Context(
        kind="opportunity",
        stakes={
            "individual_collective": 0.4,
            "honesty_deception": 0.3,
            "stability_neuroticism": 0.4,
            "ambition": 0.9,                # opportunity is for the ambitious
            "openness_rigidity": 0.7,       # open = seize opportunities
            "trust_radius": 0.3,
        },
        situation={
            "individual_collective": _clamp(-0.2),  # seizing is individual
            "honesty_deception": 0.0,
            "stability_neuroticism": _clamp(concern.magnitude * 0.3),  # opportunity is exciting
            "ambition": _clamp(concern.magnitude * 0.8),  # big opportunity = act
            "openness_rigidity": _clamp(0.5),  # openness to new
            "trust_radius": 0.0,
        },
        material=concern.magnitude * 0.4,  # opportunity is gain
        material_weight=0.3,
    )


# ---------------------------------------------------------------------------
# Concern ACTION contexts — what to DO about a concern
# ---------------------------------------------------------------------------

# Grievance response options
GRIEVANCE_ACTIONS = ["gossip", "denounce", "ostracize", "demand_punishment", "attack"]

# Gratitude response options
GRATITUDE_ACTIONS = ["praise", "pledge_loyalty", "gift", "cover"]


def build_grievance_action_context(
    agent: Agent,
    action: str,
    concern,  # Concern
    target: Agent | None,
    colony: Colony,
) -> Context:
    """Context for deciding whether to take a specific grievance response action.

    Each action has different virtue alignments:
    - gossip: indirect, deceptive, low risk
    - denounce: direct, honest, high social cost
    - ostracize: passive, trust-contracting
    - demand_punishment: uses authority, requires standing
    - attack: violent, requires desperation or bloodlust
    """
    magnitude = concern.magnitude
    trust = agent.relationships.get(concern.target, 0.0) if concern.target else 0.0

    # Target's relative power (affects risk calculation)
    target_power = 0.0
    if target:
        if target.role == "guard":
            target_power += 0.3
        if target.weapons > 0.5:
            target_power += 0.2
        if colony.leader == target.name:
            target_power += 0.4

    # My power
    my_power = 0.0
    if agent.role == "guard":
        my_power += 0.3
    if agent.weapons > 0.5:
        my_power += 0.2
    if colony.leader == agent.name:
        my_power += 0.4

    power_diff = my_power - target_power  # positive = I'm stronger

    if action == "gossip":
        # Indirect, deceptive, low risk — schemers love it, honest agents hate it
        return Context(
            kind="grievance_action:gossip",
            stakes={
                "individual_collective": 0.3,
                "honesty_deception": 0.8,  # primary axis
                "stability_neuroticism": 0.4,
                "ambition": 0.5,
                "openness_rigidity": 0.2,
                "trust_radius": 0.4,
            },
            situation={
                "individual_collective": -0.2,
                "honesty_deception": -0.6,  # gossip is deceptive
                "stability_neuroticism": 0.2,  # low risk, satisfies need to act
                "ambition": _clamp(magnitude * 0.3),
                "openness_rigidity": 0.0,
                "trust_radius": -0.3,
            },
            material=magnitude * 0.2,  # some satisfaction from acting
            material_weight=0.2,
        )

    elif action == "denounce":
        # Direct, public, honest — brave but costly to self
        return Context(
            kind="grievance_action:denounce",
            stakes={
                "individual_collective": 0.4,
                "honesty_deception": 0.7,
                "stability_neuroticism": 0.6,
                "ambition": 0.6,
                "openness_rigidity": 0.3,
                "trust_radius": 0.5,
            },
            situation={
                "individual_collective": -0.1,
                "honesty_deception": 0.6,  # denouncing is honest/brave
                "stability_neuroticism": _clamp(-0.4 - target_power * 0.3),  # risky
                "ambition": _clamp(magnitude * 0.4 + power_diff * 0.2),
                "openness_rigidity": 0.2,
                "trust_radius": -0.2,
            },
            material=magnitude * 0.3 - target_power * 0.2,
            material_weight=0.3,
        )

    elif action == "ostracize":
        # Passive, non-confrontational, trust-contracting
        return Context(
            kind="grievance_action:ostracize",
            stakes={
                "individual_collective": 0.5,
                "honesty_deception": 0.3,
                "stability_neuroticism": 0.5,
                "ambition": 0.3,
                "openness_rigidity": 0.4,
                "trust_radius": 0.7,  # primary axis
            },
            situation={
                "individual_collective": -0.3,  # cutting ties is individual
                "honesty_deception": 0.1,  # mildly honest (not hiding feelings)
                "stability_neuroticism": 0.3,  # safe, non-escalating
                "ambition": 0.0,
                "openness_rigidity": -0.4,  # rigid, closed off
                "trust_radius": -0.6,  # contracting trust circle
            },
            material=magnitude * 0.15,
            material_weight=0.2,
        )

    elif action == "demand_punishment":
        # Uses authority, requires some standing, appeals to power
        has_standing = colony.leader != concern.target  # can't demand leader punished
        standing_bonus = 0.3 if has_standing else -0.8

        return Context(
            kind="grievance_action:demand_punishment",
            stakes={
                "individual_collective": 0.5,
                "honesty_deception": 0.5,
                "stability_neuroticism": 0.4,
                "ambition": 0.7,
                "openness_rigidity": 0.3,
                "trust_radius": 0.4,
            },
            situation={
                "individual_collective": 0.2,  # using collective mechanisms
                "honesty_deception": 0.3,  # going through proper channels
                "stability_neuroticism": 0.1,
                "ambition": _clamp(magnitude * 0.5 + standing_bonus),
                "openness_rigidity": -0.2,
                "trust_radius": 0.1,
            },
            material=standing_bonus + magnitude * 0.2,
            material_weight=0.4,
        )

    elif action == "attack":
        # Violence — armed agents with serious grievances will consider it
        # Key factors: weapons advantage, grievance severity, desperation
        desperation = max(0, agent.hunger - 0.5) + max(0, 0.3 - agent.health)
        weapons_ready = min(1.0, agent.weapons * 2)  # armed = more willing
        serious_grievance = magnitude > 0.6  # killed_cousin, betrayed_deal

        # Base volatility shifts based on circumstances
        volatility_shift = 0.0
        if serious_grievance:
            volatility_shift += 0.4  # serious wrongs push toward violence
        if weapons_ready > 0.5:
            volatility_shift += 0.3  # armed agents more willing
        volatility_shift += desperation * 0.3

        return Context(
            kind="grievance_action:attack",
            stakes={
                "individual_collective": 0.5,
                "honesty_deception": 0.3,
                "stability_neuroticism": 0.8,  # still primary axis
                "ambition": 0.6,
                "openness_rigidity": 0.3,
                "trust_radius": 0.6,
            },
            situation={
                "individual_collective": -0.3,
                "honesty_deception": -0.1,
                "stability_neuroticism": _clamp(-0.5 + volatility_shift),  # less punishing
                "ambition": _clamp(magnitude * 0.4 + power_diff * 0.5),
                "openness_rigidity": -0.2,
                "trust_radius": _clamp(-0.4 - magnitude * 0.2),  # betrayal = distrust
            },
            material=_clamp(power_diff * 0.4 + weapons_ready * 0.2 - 0.2),
            material_weight=0.4,
        )

    # Default: no action
    return Context(
        kind="grievance_action:none",
        stakes={a: 0.1 for a in AXES},
        situation={a: 0.0 for a in AXES},
    )


def build_gratitude_action_context(
    agent: Agent,
    action: str,
    concern,  # Concern
    target: Agent | None,
    colony: Colony,
) -> Context:
    """Context for deciding whether to take a specific gratitude response action.

    - praise: public endorsement, boosts target's reputation
    - pledge_loyalty: commit to supporting target (votes, defense)
    - gift: transfer resources
    - cover: lie to protect target
    """
    magnitude = concern.magnitude
    trust = agent.relationships.get(concern.target, 0.0) if concern.target else 0.0

    if action == "praise":
        # Public, honest, collective-minded
        return Context(
            kind="gratitude_action:praise",
            stakes={
                "individual_collective": 0.6,
                "honesty_deception": 0.5,
                "stability_neuroticism": 0.3,
                "ambition": 0.3,
                "openness_rigidity": 0.4,
                "trust_radius": 0.5,
            },
            situation={
                "individual_collective": 0.5,  # public praise is collective
                "honesty_deception": 0.4,  # honest expression
                "stability_neuroticism": 0.3,  # stabilizing
                "ambition": 0.1,
                "openness_rigidity": 0.3,
                "trust_radius": 0.4,
            },
            material=magnitude * 0.2,
            material_weight=0.2,
        )

    elif action == "pledge_loyalty":
        # Commits to alliance, trust-expanding
        return Context(
            kind="gratitude_action:pledge_loyalty",
            stakes={
                "individual_collective": 0.5,
                "honesty_deception": 0.6,
                "stability_neuroticism": 0.4,
                "ambition": 0.5,
                "openness_rigidity": 0.3,
                "trust_radius": 0.8,  # primary axis
            },
            situation={
                "individual_collective": 0.3,
                "honesty_deception": 0.5,  # loyalty is honest
                "stability_neuroticism": 0.4,  # loyalty is stabilizing
                "ambition": _clamp(magnitude * 0.3 + trust * 0.2),  # ally = power
                "openness_rigidity": 0.1,
                "trust_radius": 0.6,  # expanding trust
            },
            material=magnitude * 0.25 + trust * 0.15,
            material_weight=0.3,
        )

    elif action == "gift":
        # Transfers resources, collective, costs self
        has_resources = sum(agent.pools.values()) > 0.5

        return Context(
            kind="gratitude_action:gift",
            stakes={
                "individual_collective": 0.8,  # primary axis
                "honesty_deception": 0.3,
                "stability_neuroticism": 0.3,
                "ambition": 0.2,
                "openness_rigidity": 0.2,
                "trust_radius": 0.5,
            },
            situation={
                "individual_collective": 0.7,  # gifting is collective
                "honesty_deception": 0.3,
                "stability_neuroticism": 0.2,
                "ambition": -0.1,  # costs resources
                "openness_rigidity": 0.2,
                "trust_radius": 0.4,
            },
            material=0.3 if has_resources else -0.4,  # can't gift what you don't have
            material_weight=0.4,
        )

    elif action == "cover":
        # Lie to protect — deceptive but loyal
        return Context(
            kind="gratitude_action:cover",
            stakes={
                "individual_collective": 0.4,
                "honesty_deception": 0.8,  # primary axis
                "stability_neuroticism": 0.4,
                "ambition": 0.3,
                "openness_rigidity": 0.3,
                "trust_radius": 0.6,
            },
            situation={
                "individual_collective": 0.1,
                "honesty_deception": -0.5,  # covering is deceptive
                "stability_neuroticism": -0.2,  # risky
                "ambition": 0.1,
                "openness_rigidity": -0.2,
                "trust_radius": _clamp(trust * 0.5),  # only cover trusted people
            },
            material=magnitude * 0.1 + trust * 0.2,
            material_weight=0.3,
        )

    # Default: no action
    return Context(
        kind="gratitude_action:none",
        stakes={a: 0.1 for a in AXES},
        situation={a: 0.0 for a in AXES},
    )


def evaluate_concern_actions(
    agent: Agent,
    concern,  # Concern
    colony: Colony,
) -> tuple[str | None, float]:
    """Evaluate all possible actions for a concern, return best one.

    Returns (action_name, score) or (None, score) if no action beats threshold.
    Applies trait modifiers after base evaluation.
    """
    if concern.kind == "grievance":
        actions = GRIEVANCE_ACTIONS
        build_fn = build_grievance_action_context
    elif concern.kind == "gratitude":
        actions = GRATITUDE_ACTIONS
        build_fn = build_gratitude_action_context
    else:
        return None, -1.0

    target = colony.agents_map.get(concern.target) if concern.target else None

    best_action = None
    best_score = -1.0

    for action in actions:
        ctx = build_fn(agent, action, concern, target, colony)
        score = evaluate(agent, ctx)

        # Apply trait modifiers
        score = _apply_action_trait_modifiers(agent, action, score)

        if score > best_score:
            best_score = score
            best_action = action

    return best_action, best_score


def _apply_action_trait_modifiers(agent: Agent, action: str, score: float) -> float:
    """Apply trait-based hard modifiers to action scores."""
    traits = agent.traits

    # Grievance actions
    if action == "gossip":
        if "schemer" in traits:
            score += 0.3
        if "honest" in traits:
            score -= 0.5
    elif action == "denounce":
        if "honest" in traits:
            score += 0.3
        if "schemer" in traits:
            score -= 0.3
    elif action == "attack":
        if "pacifist" in traits:
            score -= 1.0  # effectively impossible
        if "bloodlust" in traits:
            score += 0.6  # violence-seeking
        if "grudge_holder" in traits:
            score += 0.4  # never forgets, seeks revenge
    elif action == "demand_punishment":
        if "loyalist" in traits:
            score += 0.2  # believes in authority

    # Gratitude actions
    elif action == "praise":
        if "honest" in traits:
            score += 0.2
    elif action == "cover":
        if "honest" in traits:
            score -= 0.6  # can't lie
        if "schemer" in traits:
            score += 0.2
        if "loyalist" in traits:
            score += 0.3  # loyal to allies
    elif action == "gift":
        if "generous" in traits:
            score += 0.4
        if "greedy" in traits:
            score -= 0.5

    return score
