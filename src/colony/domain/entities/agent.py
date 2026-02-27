"""Agent dataclass — virtue weights, skills, satisfaction gradient, dirty context tracking."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

AXES = [
    "individual_collective",
    "honesty_deception",
    "stability_neuroticism",
    "ambition",
    "openness_rigidity",
    "trust_radius",
]

CONTEXT_KINDS = ["immediate", "social", "positional", "factional", "regime"]

# Skills: 0-20 scale. Each maps to one or more roles.
# combat: guard effectiveness, raid defense
# labor: gathering speed, construction
# medicine: treating injuries, surgery success
# social: politicking effectiveness, recruitment, conversion
# craft: quality of produced goods (future), repair
SKILLS = ["combat", "labor", "medicine", "social", "craft"]

# Passion levels: 0 = no interest, 1 = minor (1.5x learning), 2 = major (3x learning)
PASSION_NONE = 0
PASSION_MINOR = 1
PASSION_MAJOR = 2

# Which skills matter for which roles. Value = weight of that skill for the role.
ROLE_SKILLS: dict[str, dict[str, float]] = {
    "gather": {"labor": 0.8, "craft": 0.2},
    "guard": {"combat": 0.9, "labor": 0.1},
    "politick": {"social": 0.8, "craft": 0.2},
    "doctor": {"medicine": 0.9, "social": 0.1},
}

# Skill-to-role mapping for "incapable" checks (skill 0 = can't do the role at all)
ROLE_PRIMARY_SKILL: dict[str, str] = {
    "gather": "labor",
    "guard": "combat",
    "politick": "social",
    "doctor": "medicine",
}

# Traits: hard behavioral constraints that bypass eval. Each trait has a
# virtue affinity (agents with certain virtue leanings are more likely to
# get the trait) and a mechanical effect. ~2-3 traits per agent.
TRAIT_DEFS: dict[str, dict] = {
    "greedy":       {"virtue": "individual_collective", "dir": -1, "desc": "always hoards, never shares"},
    "generous":     {"virtue": "individual_collective", "dir": +1, "desc": "always shares when able"},
    "loyalist":     {"virtue": "trust_radius",          "dir": +1, "desc": "won't betray faction leader"},
    "paranoid":     {"virtue": "trust_radius",          "dir": -1, "desc": "suspects everyone, resists factions"},
    "pacifist":     {"virtue": "stability_neuroticism", "dir": +1, "desc": "refuses combat, mood penalty from violence"},
    "bloodlust":    {"virtue": "stability_neuroticism", "dir": -1, "desc": "seeks combat, mood boost from raids"},
    "jealous":      {"virtue": "ambition",              "dir": +1, "desc": "opposes anyone with higher status"},
    "content":      {"virtue": "ambition",              "dir": -1, "desc": "never challenges, happy with any role"},
    "honest":       {"virtue": "honesty_deception",     "dir": +1, "desc": "can't deceive, beliefs always accurate"},
    "schemer":      {"virtue": "honesty_deception",     "dir": -1, "desc": "distorts info heavily, good at smears"},
    "grudge_holder": {"virtue": "stability_neuroticism", "dir": -1, "desc": "grievances last longer, never forgets"},
    "forgiving":    {"virtue": "stability_neuroticism", "dir": +1, "desc": "grievances decay faster, lets things go"},
}


# ---------------------------------------------------------------------------
# Debt — deferred obligation from favors
# ---------------------------------------------------------------------------


@dataclass
class Debt:
    """A deferred obligation between agents.

    When A helps B in need (trade, protection, info), B incurs a debt to A.
    Magnitude scales with B's desperation at the time. A can call the debt
    later, asking for a favor (vote, support, silence). B's honesty axis
    determines whether they honor or welch. Welching damages reputation.
    """

    creditor: str  # who is owed
    debtor: str  # who owes
    magnitude: float  # 0-1, based on desperation at creation
    created_tick: int  # when created
    context: str  # "trade_food", "trade_medicine", etc.
    called: bool = False  # has this debt been called?
    ask: str | None = None  # what was asked for ("vote", "support", "silence")


# Fibonacci-ish horizons for temporal layering of concerns
HORIZON_IMMEDIATE = 2    # react NOW
HORIZON_SHORT = 8        # this week
HORIZON_MEDIUM = 21      # this season
HORIZON_LONG = 55        # this year+


@dataclass
class Concern:
    """A time-bound pressure on an agent's decision-making.

    Concerns are local contexts: specific events that demand attention.
    They compete with global satisfaction for action priority. A grievance
    against someone who wronged you, gratitude toward a savior, or awareness
    of an upcoming threat.

    Horizons follow fibonacci-ish pattern for temporal layering:
    - Immediate (2): "just happened, react now"
    - Short (8): "recent, still fresh"
    - Medium (21): "ongoing situation"
    - Long (55): "deep grudge or life goal"
    """

    kind: str              # "grievance", "gratitude", "goal", "threat", "opportunity"
    target: str | None     # agent name, faction id, or None for general
    magnitude: float       # intensity 0-1
    created_tick: int      # when this concern arose
    horizon: int           # decay horizon in ticks (2, 8, 21, 55)
    source_event: str      # what caused this: "welched_debt", "saved_life", etc.

    def urgency(self, current_tick: int) -> float:
        """How pressing is this concern right now?

        Shorter horizons = more urgent. Decays as it ages past horizon.
        Returns 0 when fully expired (age > horizon * 2).
        """
        age = current_tick - self.created_tick
        if age > self.horizon * 2:
            return 0.0  # expired

        # Freshness: 1.0 when new, 0.0 when expired
        freshness = 1.0 - (age / (self.horizon * 2))

        # Shorter horizon = higher base urgency (sqrt scaling)
        horizon_urgency = 1.0 / (self.horizon ** 0.3)

        return freshness * horizon_urgency * self.magnitude

    def is_expired(self, current_tick: int) -> bool:
        return current_tick - self.created_tick > self.horizon * 2


@dataclass
class Agent:
    name: str
    virtues: dict[str, float]  # 6 axes, static at creation

    # Skills — 0-20, improve with use
    skills: dict[str, float] = field(default_factory=lambda: {s: 0.0 for s in SKILLS})
    passions: dict[str, int] = field(default_factory=lambda: {s: 0 for s in SKILLS})
    incapable: set[str] = field(default_factory=set)  # skill names this agent refuses/can't do

    # Persistent satisfaction gradient — one slot per context kind
    satisfaction: dict[str, float] = field(default_factory=lambda: {k: 0.0 for k in CONTEXT_KINDS})
    satisfaction_momentum: dict[str, float] = field(default_factory=lambda: {k: 0.0 for k in CONTEXT_KINDS})
    dirty_contexts: set[str] = field(default_factory=set)

    # Social state
    relationships: dict[str, float] = field(default_factory=dict)  # agent_name -> trust
    beliefs: dict[str, dict[str, float]] = field(default_factory=dict)  # agent_name -> believed virtues
    credence: dict[str, float] = field(default_factory=dict)  # agent_name -> confidence in beliefs (0-1)
    faction_id: str | None = None
    role: str | None = None  # current job: "gather", "guard", "politick", "doctor"

    # Disclosed stances — what this agent has TOLD specific audiences about
    # their regime satisfaction. Not binary public/private — audience-specific.
    # An agent might tell their faction allies they hate the regime, tell
    # the public they're neutral, and tell the leader they're loyal.
    # audience_key -> disclosed stance (-1 to +1)
    # Keys: "public" (what everyone sees), faction_id, agent_name (private 1:1)
    disclosed_stances: dict[str, float] = field(default_factory=dict)

    # Believed stances of others — what I think each agent's REAL position is.
    # Built from what they told me directly, what I observed, what others
    # relayed to me, and contradictions I've noticed. Each agent's actual
    # satisfaction["regime"] is the ground truth — this is my estimate of it.
    # agent_name -> believed real stance (-1 to +1)
    believed_stances: dict[str, float] = field(default_factory=dict)
    # agent_name -> confidence in my stance belief (0 to 1)
    stance_credence: dict[str, float] = field(default_factory=dict)

    # Traits — hard behavioral overrides. Not on a spectrum. These bypass
    # the eval function and create non-negotiable constraints that make agents
    # unpredictable. Generated at creation, immutable.
    traits: set[str] = field(default_factory=set)

    # Debts — deferred obligations from favors (trades, protection, info).
    # debts_owed: what I owe to others (I am the debtor)
    # debts_held: what others owe to me (I am the creditor)
    debts_owed: list[Debt] = field(default_factory=list)
    debts_held: list[Debt] = field(default_factory=list)

    # Vote pledges — when a vote debt is honored, debtor pledges to vote for creditor.
    # Maps candidate_name → pledge_magnitude. Cleared after each election.
    vote_pledges: dict[str, float] = field(default_factory=dict)

    # Concerns — time-bound local pressures that compete with global satisfaction.
    # Grievances, gratitudes, goals, threats. Evaluated through same system.
    concerns: list[Concern] = field(default_factory=list)

    # Witnessed events — things this agent saw that they may gossip about.
    # Each entry: {"event_type": str, "subject": str, "tick": int, "detail": str}
    # Used for spreading information through conversation chains.
    witnessed_events: list[dict] = field(default_factory=list)

    # Gossip queue — grievance targets to badmouth in next conversations.
    # Set by concern action system, consumed by choose_messages.
    # Each entry: {"target": str, "reason": str, "magnitude": float}
    gossip_queue: list[dict] = field(default_factory=list)

    # Refusing trade — agents we won't trade with (ostracize action).
    # Maps target_name -> tick when ostracism expires
    refusing_trade: dict[str, int] = field(default_factory=dict)

    # Loyalty pledges — agents we've pledged to support (gratitude action).
    # Maps target_name -> pledge strength (0-1)
    loyalty_pledges: dict[str, float] = field(default_factory=dict)

    # Resource pools — generic typed quantities. Same structure as faction/colony pools.
    # Personal stockpile. Agents may hold food, medicine, luxury, etc.
    pools: dict[str, float] = field(default_factory=dict)

    # Violence capacity — not a tradeable resource. Represents arms, armor,
    # training readiness. Guards build this through work. Factors into raid
    # defense, coup combat, punishment enforcement, and arrest resistance.
    # 0 = unarmed, 1+ = well-armed. Decays slowly (maintenance cost).
    weapons: float = 0.0

    # Needs
    hunger: float = 0.3  # 0 to 1, rises over time
    energy: float = 0.8  # 0 to 1, depletes from work, recovers from food
    health: float = 1.0  # 0 to 1, injuries reduce this. 0 = dead.
    faction_joined_tick: int = -100  # when agent joined current faction

    # Mental state
    mood: float = 0.5  # 0 to 1, derived from satisfactions + needs
    break_cooldown: int = 0  # ticks until agent can have another mental break
    imprisoned: bool = False  # can't act, eat, vote, or be elected

    # Spatial — stored for future map rendering, not used in sim yet
    x: float = 0.0
    y: float = 0.0

    @property
    def overall_satisfaction(self) -> float:
        return sum(self.satisfaction.values()) / len(self.satisfaction)

    def role_effectiveness(self, role: str) -> float:
        """How effective this agent is at a given role, 0.0 to 1.0.

        Based on weighted skill levels for the role. An agent with skill 20
        in the primary skill gets ~1.0. Skill 0 gets ~0.05 (floor).
        """
        weights = ROLE_SKILLS.get(role, {})
        if not weights:
            return 0.3
        total = 0.0
        w_sum = 0.0
        for skill, weight in weights.items():
            total += (self.skills.get(skill, 0.0) / 20.0) * weight
            w_sum += weight
        raw = total / max(w_sum, 0.01)
        return 0.05 + 0.95 * raw  # floor at 5%

    def can_do_role(self, role: str) -> bool:
        """Check if agent is capable of a role (not incapable of its primary skill)."""
        primary = ROLE_PRIMARY_SKILL.get(role)
        if primary and primary in self.incapable:
            return False
        return True

    def best_skill(self) -> tuple[str, float]:
        """Return the skill name and level this agent is best at."""
        return max(self.skills.items(), key=lambda x: x[1])

    @property
    def alive(self) -> bool:
        return self.health > 0


def random_virtues(rng: random.Random) -> dict[str, float]:
    """Generate random virtue weights. Most axes are -1 to 1, ambition is 0 to 1."""
    return {
        "individual_collective": rng.uniform(-1, 1),
        "honesty_deception": rng.uniform(-1, 1),
        "stability_neuroticism": rng.uniform(-1, 1),
        "ambition": rng.uniform(0, 1),
        "openness_rigidity": rng.uniform(-1, 1),
        "trust_radius": rng.uniform(-1, 1),
    }


def random_skills(rng: random.Random) -> tuple[dict[str, float], dict[str, int], set[str]]:
    """Generate skills, passions, and incapabilities.

    Each agent gets 1-2 strong skills (8-16), rest are weak (0-6).
    1-2 passions distributed among strong skills.
    ~20% chance of one incapable skill (from weak skills only).
    """
    skills = {}
    passions = {s: PASSION_NONE for s in SKILLS}
    incapable: set[str] = set()

    # Pick 1-2 strong skills
    num_strong = rng.choice([1, 1, 2])  # bias toward 1 strong skill
    strong_skills = rng.sample(SKILLS, num_strong)

    for skill in SKILLS:
        if skill in strong_skills:
            skills[skill] = rng.uniform(8, 16)
            # Strong skills likely have passion
            if rng.random() < 0.6:
                passions[skill] = rng.choice([PASSION_MINOR, PASSION_MAJOR])
        else:
            skills[skill] = rng.uniform(0, 6)

    # Incapable: ~20% chance, only from weak skills
    weak_skills = [s for s in SKILLS if s not in strong_skills]
    if weak_skills and rng.random() < 0.2:
        incapable.add(rng.choice(weak_skills))

    return skills, passions, incapable


def random_traits(virtues: dict[str, float], rng: random.Random) -> set[str]:
    """Generate 1-3 traits biased by virtue affinity.

    An agent with ambition=0.9 is more likely to get 'jealous' than 'content'.
    Conflicting traits are excluded (can't be greedy AND generous).
    """
    conflicts = [("greedy", "generous"), ("loyalist", "paranoid"),
                 ("pacifist", "bloodlust"), ("jealous", "content"),
                 ("honest", "schemer"), ("grudge_holder", "forgiving")]
    conflict_map: dict[str, str] = {}
    for a, b in conflicts:
        conflict_map[a] = b
        conflict_map[b] = a

    # Score each trait by affinity to this agent's virtues
    candidates: list[tuple[str, float]] = []
    for trait_name, tdef in TRAIT_DEFS.items():
        virtue_val = virtues.get(tdef["virtue"], 0.0)
        # Affinity: how well this agent's virtue matches the trait direction
        affinity = virtue_val * tdef["dir"]  # high when aligned
        # Convert to probability weight: range ~0.05 to ~0.5
        weight = max(0.05, 0.15 + affinity * 0.2)
        candidates.append((trait_name, weight))

    traits: set[str] = set()
    num_traits = rng.choices([1, 2, 3], weights=[3, 5, 2])[0]
    for _ in range(num_traits):
        if not candidates:
            break
        names, weights = zip(*candidates)
        chosen = rng.choices(names, weights=weights)[0]
        traits.add(chosen)
        # Remove chosen and its conflict
        conflict = conflict_map.get(chosen)
        candidates = [(n, w) for n, w in candidates
                      if n != chosen and n != conflict]

    return traits


def create_agent(name: str, rng: random.Random) -> Agent:
    skills, passions, incapable = random_skills(rng)
    virtues = random_virtues(rng)
    traits = random_traits(virtues, rng)
    # Trait 'pacifist' implies incapable combat
    if "pacifist" in traits:
        incapable.add("combat")
    return Agent(
        name=name,
        virtues=virtues,
        skills=skills,
        passions=passions,
        incapable=incapable,
        traits=traits,
    )
