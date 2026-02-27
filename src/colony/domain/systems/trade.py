"""Bilateral trade — propose, evaluate, execute resource exchanges.

No prices, no market. Each agent evaluates a proposed exchange using the same
eval function as everything else. The "price" is implicit in what both sides
find acceptable. Trade happens during social interactions: if two agents are
already talking, they might also exchange resources.

Trait overrides:
  greedy  -> never proposes, never accepts
  generous -> accepts if affordable and not suicidal
  honest  -> proposes fair (1:1 need-ratio) trades
  schemer -> proposes skewed trades, asks more, offers less
  paranoid -> requires high trust to trade at all
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from colony.evaluate import Context, evaluate, build_call_debt_context, build_honor_debt_context

if TYPE_CHECKING:
    import random
    from colony.agent import Agent, Debt
    from colony.world import Colony, Event


TRADE_RESOURCES = ["food", "medicine", "salvage", "luxury"]

# Role -> resource they're most likely to have surplus of
ROLE_RESOURCE: dict[str, str] = {
    "gather": "food",
    "guard": "salvage",
    "doctor": "medicine",
    "politick": "luxury",
}


@dataclass
class TradeProposal:
    proposer: str          # agent name
    responder: str         # agent name
    offer_resource: str
    offer_amount: float
    ask_resource: str
    ask_amount: float
    tick: int


# ---------------------------------------------------------------------------
# Need / surplus helpers
# ---------------------------------------------------------------------------

def _resource_need(agent: Agent, resource: str, colony: Colony) -> float:
    """How badly does this agent need this resource? Higher = more desperate.

    Food = hunger. Medicine = injury severity. Salvage = general material
    need (tools, supplies). Luxury = mood deficit.
    """
    if resource == "food":
        return agent.hunger
    elif resource == "medicine":
        return max(0.0, 1.0 - agent.health)
    elif resource == "salvage":
        # General-purpose materials — everyone wants some, gatherers and
        # doctors especially (tools, supplies). Low baseline need, rises
        # when you don't have any.
        held = agent.pools.get("salvage", 0.0)
        base = 0.2
        if agent.role in ("gather", "doctor"):
            base = 0.3  # they use materials for tools/supplies
        return max(0.0, base - held * 0.3)
    elif resource == "luxury":
        return max(0.0, 0.6 - agent.mood)
    return 0.0


def _resource_surplus(agent: Agent, resource: str, colony: Colony) -> float:
    """How much can agent spare? Holdings minus a reserve proportional to need."""
    held = agent.pools.get(resource, 0.0)
    need = _resource_need(agent, resource, colony)
    reserve = held * min(1.0, need * 1.5)  # keep more if you need it
    return max(0.0, held - reserve)


# ---------------------------------------------------------------------------
# Propose
# ---------------------------------------------------------------------------

def propose_trade(
    proposer: Agent,
    responder: Agent,
    colony: Colony,
    rng: random.Random,
) -> TradeProposal | None:
    """Proposer tries to construct a trade with responder.

    Returns None if no viable trade exists or trait gates block it.
    """
    # Trait gates
    if "greedy" in proposer.traits:
        return None
    trust = proposer.relationships.get(responder.name, 0.0)
    if trust < -0.1:
        return None
    if "paranoid" in proposer.traits and trust < 0.3:
        return None

    # Find worst need (highest resource_need)
    needs = [(r, _resource_need(proposer, r, colony)) for r in TRADE_RESOURCES]
    needs.sort(key=lambda x: -x[1])
    ask_resource, ask_need = needs[0]
    if ask_need < 0.03:
        return None  # not desperate enough to trade

    # Find best surplus (excluding the needed resource)
    surpluses = [
        (r, _resource_surplus(proposer, r, colony))
        for r in TRADE_RESOURCES if r != ask_resource
    ]
    surpluses.sort(key=lambda x: -x[1])
    if not surpluses or surpluses[0][1] < 0.01:
        return None  # nothing to offer

    offer_resource, offer_surplus = surpluses[0]

    # Heuristic: does the responder plausibly have what we need?
    # Use role as a proxy (not omniscient)
    responder_role_resource = ROLE_RESOURCE.get(responder.role or "gather", "food")
    if responder_role_resource != ask_resource:
        # Still possible, just less likely — 60% chance to try anyway
        if rng.random() > 0.6:
            return None

    # Set amounts
    offer_amount = offer_surplus * min(1.0, ask_need * 1.5)
    ask_amount = offer_amount  # start at 1:1

    # Trait adjustments
    if "honest" in proposer.traits:
        pass  # keep 1:1
    elif "schemer" in proposer.traits:
        # Ask more, offer less
        ask_amount *= 1.4
        offer_amount *= 0.7
    else:
        # Slight self-interest bias
        ask_amount *= 1.1
        offer_amount *= 0.9

    if offer_amount < 0.01 or ask_amount < 0.01:
        return None

    return TradeProposal(
        proposer=proposer.name,
        responder=responder.name,
        offer_resource=offer_resource,
        offer_amount=offer_amount,
        ask_resource=ask_resource,
        ask_amount=ask_amount,
        tick=colony.tick,
    )


# ---------------------------------------------------------------------------
# Evaluate (responder side)
# ---------------------------------------------------------------------------

def _clamp(v: float) -> float:
    return max(-1.0, min(1.0, v))


def build_trade_context(
    responder: Agent,
    proposal: TradeProposal,
    colony: Colony,
) -> Context:
    """Build a Context for the responder to evaluate a trade proposal.

    Material component (60% weight): net resource benefit.
    Ideological: trust on trust_radius, fairness on honesty_deception,
    self-interest on individual_collective.
    """
    # Material: how much does this trade help me?
    gain_need = _resource_need(responder, proposal.offer_resource, colony)
    loss_need = _resource_need(responder, proposal.ask_resource, colony)
    # Net benefit: gaining something I need vs losing something I need
    net_benefit = _clamp(
        gain_need * proposal.offer_amount * 3.0
        - loss_need * proposal.ask_amount * 3.0
    )

    # Fairness: ratio of offer to ask. 1:1 = fair. Skewed = unfair.
    ratio = proposal.offer_amount / max(proposal.ask_amount, 0.001)
    fairness = _clamp(ratio - 1.0)  # positive = generous, negative = exploitative

    trust = responder.relationships.get(proposal.proposer, 0.0)

    return Context(
        kind="trade",
        stakes={
            "individual_collective": 0.5,
            "honesty_deception": 0.4,
            "stability_neuroticism": 0.2,
            "ambition": 0.3,
            "openness_rigidity": 0.3,
            "trust_radius": 0.7,
        },
        situation={
            "individual_collective": _clamp(-fairness * 0.5),  # unfair = individualist happy
            "honesty_deception": fairness,  # fair trade = honest signal
            "stability_neuroticism": _clamp(trust * 0.3),
            "ambition": _clamp(net_benefit * 0.3),
            "openness_rigidity": 0.2,  # trading = openness
            "trust_radius": _clamp(trust),
        },
        material=net_benefit,
        material_weight=0.6,
    )


def evaluate_trade(
    responder: Agent,
    proposal: TradeProposal,
    colony: Colony,
) -> tuple[bool, float]:
    """Responder evaluates a trade proposal. Returns (accept, score)."""
    # Trait gates
    if "greedy" in responder.traits:
        return False, -1.0

    # Can afford it?
    available = responder.pools.get(proposal.ask_resource, 0.0)
    if available < proposal.ask_amount:
        return False, -1.0

    # Generous trait: accept if affordable and not suicidal (wouldn't starve)
    if "generous" in responder.traits:
        if proposal.ask_resource == "food" and responder.hunger > 0.7:
            return False, -1.0
        return True, 0.5

    # Trust gate
    trust = responder.relationships.get(proposal.proposer, 0.0)
    if trust < -0.2:
        return False, -1.0

    # Build context and evaluate
    ctx = build_trade_context(responder, proposal, colony)
    score = evaluate(responder, ctx)
    return score > 0.0, score  # accept break-even trades


# ---------------------------------------------------------------------------
# Execute
# ---------------------------------------------------------------------------

def execute_trade(
    proposal: TradeProposal,
    colony: Colony,
) -> list[Event]:
    """Execute a trade: two Transfers, emit events, check for exploitation."""
    from colony.world import Transfer, Event, build_pools_map

    events: list[Event] = []
    pools_map = build_pools_map(colony)
    agents_map = colony.agents_map

    # Proposer gives offer_resource to responder
    t1 = Transfer(
        proposal.offer_resource, proposal.offer_amount,
        proposal.proposer, proposal.responder, kind="trade",
    )
    actual_give = t1.execute(pools_map)

    # Responder gives ask_resource to proposer
    t2 = Transfer(
        proposal.ask_resource, proposal.ask_amount,
        proposal.responder, proposal.proposer, kind="trade",
    )
    actual_receive = t2.execute(pools_map)

    if actual_give < 0.001 and actual_receive < 0.001:
        return events  # nothing moved

    detail = (
        f"{proposal.proposer} trades {actual_give:.2f} {proposal.offer_resource} "
        f"for {actual_receive:.2f} {proposal.ask_resource} from {proposal.responder}"
    )
    events.append(Event(
        proposal.tick, proposal.proposer, "trade", "social", detail,
    ))

    # Check for exploitation: ratio skewed > 2.5x
    if actual_receive > 0.001 and actual_give > 0.001:
        ratio = max(actual_give, actual_receive) / min(actual_give, actual_receive)
        if ratio > 2.5:
            # Who benefits? The one who gave less relative to what they got
            exploiter = proposal.proposer if actual_give < actual_receive else proposal.responder
            events.append(Event(
                proposal.tick, exploiter, "trade_exploit", "social",
                f"exploitative trade (ratio {ratio:.1f}x)",
            ))

    # Small trust boost for both parties
    proposer = agents_map.get(proposal.proposer)
    responder = agents_map.get(proposal.responder)
    if proposer and responder:
        old_p = proposer.relationships.get(proposal.responder, 0.0)
        proposer.relationships[proposal.responder] = min(1.0, old_p + 0.03)
        old_r = responder.relationships.get(proposal.proposer, 0.0)
        responder.relationships[proposal.proposer] = min(1.0, old_r + 0.03)

        # Create debt: responder owes proposer, scaled by responder's need
        # for the resource they received (the offer_resource)
        need = _resource_need(responder, proposal.offer_resource, colony)
        if need > 0.05:  # only create debt if there was real need
            from colony.agent import Debt, Concern, HORIZON_SHORT, HORIZON_MEDIUM

            debt = Debt(
                creditor=proposal.proposer,
                debtor=proposal.responder,
                magnitude=need,
                created_tick=proposal.tick,
                context=f"trade_{proposal.offer_resource}",
            )
            responder.debts_owed.append(debt)
            proposer.debts_held.append(debt)
            events.append(Event(
                proposal.tick,
                proposal.proposer,
                "debt_created",
                "social",
                f"{proposal.responder} owes {proposal.proposer} (mag={need:.2f}, {debt.context})",
            ))

            # High-need trades create GRATITUDE — they saved me
            if need > 0.5:
                responder.concerns.append(Concern(
                    kind="gratitude",
                    target=proposal.proposer,
                    magnitude=need,
                    created_tick=proposal.tick,
                    horizon=HORIZON_MEDIUM,
                    source_event=f"saved_by_trade_{proposal.offer_resource}",
                ))

    return events


# ---------------------------------------------------------------------------
# Top-level: attempt trade between two agents (both directions)
# ---------------------------------------------------------------------------

def attempt_trade(
    agent: Agent,
    target: Agent,
    colony: Colony,
    rng: random.Random,
) -> list[Event]:
    """Try bilateral trade between two agents. Both get a chance to propose."""
    events: list[Event] = []

    # Check if either agent is refusing to trade with the other (ostracize)
    if target.name in agent.refusing_trade:
        if colony.tick < agent.refusing_trade[target.name]:
            return events  # Still ostracizing
        else:
            del agent.refusing_trade[target.name]  # Ostracism expired

    if agent.name in target.refusing_trade:
        if colony.tick < target.refusing_trade[agent.name]:
            return events  # Target is ostracizing us
        else:
            del target.refusing_trade[agent.name]

    # Agent proposes to target
    proposal = propose_trade(agent, target, colony, rng)
    if proposal:
        accept, _ = evaluate_trade(target, proposal, colony)
        if accept:
            events.extend(execute_trade(proposal, colony))

    # Target proposes to agent (only if first trade didn't happen)
    if not events:
        proposal = propose_trade(target, agent, colony, rng)
        if proposal:
            accept, _ = evaluate_trade(agent, proposal, colony)
            if accept:
                events.extend(execute_trade(proposal, colony))

    return events


# ---------------------------------------------------------------------------
# Debt calling and honoring
# ---------------------------------------------------------------------------

DEBT_ASKS = ["vote", "support", "silence"]


def _should_call_debt(
    creditor: Agent,
    debt: Debt,
    colony: Colony,
    rng: random.Random,
) -> tuple[bool, str | None]:
    """Creditor evaluates whether to call a debt now. Returns (call, ask_type)."""
    from colony.agent import Debt

    # Already called?
    if debt.called:
        return False, None

    # Debt too fresh? Give it time to accumulate leverage.
    debt_age = colony.tick - debt.created_tick
    if debt_age < 10:  # minimum 10 ticks before calling
        return False, None

    # Relationship soured? Can't call.
    trust = creditor.relationships.get(debt.debtor, 0.0)
    if trust < -0.3:
        return False, None

    # Evaluate
    ctx = build_call_debt_context(creditor, debt, colony)
    score = evaluate(creditor, ctx)

    if score < 0.0:  # call any debt with positive evaluation
        return False, None

    # Choose ask type based on context
    # Near election → vote, otherwise support or silence
    ticks_to_election = colony.next_election_tick - colony.tick
    if ticks_to_election < 30:
        ask = "vote"
    elif creditor.virtues["honesty_deception"] < -0.3:
        # Schemers want silence (cover for their activities)
        ask = "silence"
    else:
        ask = "support"

    return True, ask


def _honor_probability(debtor: Agent, debt: Debt) -> float:
    """Calculate probability debtor honors the debt."""
    base = 0.5
    honesty_bonus = debtor.virtues["honesty_deception"] * 0.4
    magnitude_penalty = -debt.magnitude * 0.2
    trust = debtor.relationships.get(debt.creditor, 0.0)
    trust_bonus = trust * 0.2

    prob = base + honesty_bonus + magnitude_penalty + trust_bonus

    # Trait overrides
    if "honest" in debtor.traits:
        prob = 1.0
    elif "schemer" in debtor.traits:
        prob = min(prob, 0.5)  # schemers cap at 50%

    return max(0.0, min(1.0, prob))


def _honor_debt(
    creditor: Agent,
    debtor: Agent,
    debt: Debt,
    colony: Colony,
) -> list[Event]:
    """Debtor honors the called debt. Execute the favor, clear debt."""
    from colony.world import Event

    events: list[Event] = []

    # Mark debt as honored and remove
    if debt in debtor.debts_owed:
        debtor.debts_owed.remove(debt)
    if debt in creditor.debts_held:
        creditor.debts_held.remove(debt)

    # Execute the favor based on ask type
    if debt.ask == "vote":
        # Debtor pledges to vote for creditor in next election
        old_pledge = debtor.vote_pledges.get(creditor.name, 0.0)
        debtor.vote_pledges[creditor.name] = old_pledge + debt.magnitude

    # Small trust boost
    old = creditor.relationships.get(debtor.name, 0.0)
    creditor.relationships[debtor.name] = min(1.0, old + 0.05)

    events.append(Event(
        colony.tick,
        debtor.name,
        "debt_honored",
        "social",
        f"{debtor.name} honored {debt.ask} debt to {creditor.name} (mag={debt.magnitude:.2f})",
    ))

    return events


def _welch_debt(
    creditor: Agent,
    debtor: Agent,
    debt: Debt,
    colony: Colony,
) -> list[Event]:
    """Debtor welches on the called debt. Reputation damage + grievance.

    The creditor:
    1. Loses trust in debtor
    2. Updates beliefs about debtor's honesty
    3. Gains a grievance (which they may spread through gossip)
    """
    from colony.agent import Concern, HORIZON_MEDIUM, HORIZON_LONG, AXES
    from colony.world import Event

    events: list[Event] = []

    # Mark debt as welched and remove
    if debt in debtor.debts_owed:
        debtor.debts_owed.remove(debt)
    if debt in creditor.debts_held:
        creditor.debts_held.remove(debt)

    # Creditor's trust in debtor drops sharply
    old = creditor.relationships.get(debtor.name, 0.0)
    creditor.relationships[debtor.name] = max(-1.0, old - 0.3)

    # Creditor updates BELIEFS about debtor's character (direct observation)
    # This is high-credence: they WITNESSED the welching
    if debtor.name not in creditor.beliefs:
        creditor.beliefs[debtor.name] = {a: 0.0 for a in AXES}

    # Strong signal: welching = dishonest and untrustworthy
    old_honesty = creditor.beliefs[debtor.name].get("honesty_deception", 0.0)
    old_trust = creditor.beliefs[debtor.name].get("trust_radius", 0.0)
    old_collective = creditor.beliefs[debtor.name].get("individual_collective", 0.0)

    # Direct observation: strong belief update
    creditor.beliefs[debtor.name]["honesty_deception"] = max(-1.0, old_honesty - 0.4)
    creditor.beliefs[debtor.name]["trust_radius"] = max(-1.0, old_trust - 0.3)
    creditor.beliefs[debtor.name]["individual_collective"] = max(-1.0, old_collective - 0.2)

    # High credence for direct observation
    old_cred = creditor.credence.get(debtor.name, 0.0)
    creditor.credence[debtor.name] = min(1.0, old_cred + 0.25)

    # Store witnessed event for later gossip
    if not hasattr(creditor, "witnessed_events"):
        creditor.witnessed_events = []
    creditor.witnessed_events.append({
        "event_type": "debt_welched",
        "subject": debtor.name,
        "tick": colony.tick,
        "detail": f"welched on {debt.ask} debt (mag={debt.magnitude:.2f})",
    })
    # Keep only recent events (last 50 ticks)
    creditor.witnessed_events = [
        e for e in creditor.witnessed_events
        if colony.tick - e["tick"] < 50
    ]

    # Creditor gains a GRIEVANCE — they were betrayed
    # Grudge holders remember longer
    horizon = HORIZON_LONG if "grudge_holder" in creditor.traits else HORIZON_MEDIUM
    # Forgiving agents get shorter grievances
    if "forgiving" in creditor.traits:
        horizon = HORIZON_MEDIUM // 2

    creditor.concerns.append(Concern(
        kind="grievance",
        target=debtor.name,
        magnitude=debt.magnitude,
        created_tick=colony.tick,
        horizon=horizon,
        source_event="welched_debt",
    ))

    events.append(Event(
        colony.tick,
        debtor.name,
        "debt_welched",
        "social",
        f"{debtor.name} welched on {debt.ask} debt to {creditor.name} (mag={debt.magnitude:.2f})",
    ))

    return events


def attempt_debt_calls(
    agent: Agent,
    target: Agent,
    colony: Colony,
    rng: random.Random,
) -> list[Event]:
    """During interaction, check if either party wants to call a debt.

    Returns events from calling/honoring/welching.
    """
    from colony.agent import Debt
    from colony.world import Event

    events: list[Event] = []

    # Agent as creditor: check debts held from target
    for debt in list(agent.debts_held):
        if debt.debtor != target.name or debt.called:
            continue

        should_call, ask = _should_call_debt(agent, debt, colony, rng)
        if not should_call:
            continue

        # Mark as called
        debt.called = True
        debt.ask = ask

        events.append(Event(
            colony.tick,
            agent.name,
            "debt_called",
            "social",
            f"{agent.name} called {ask} debt from {target.name} (mag={debt.magnitude:.2f})",
        ))

        # Target decides honor or welch
        honor_prob = _honor_probability(target, debt)
        if rng.random() < honor_prob:
            events.extend(_honor_debt(agent, target, debt, colony))
        else:
            events.extend(_welch_debt(agent, target, debt, colony))

    # Target as creditor: check debts held from agent
    for debt in list(target.debts_held):
        if debt.debtor != agent.name or debt.called:
            continue

        should_call, ask = _should_call_debt(target, debt, colony, rng)
        if not should_call:
            continue

        debt.called = True
        debt.ask = ask

        events.append(Event(
            colony.tick,
            target.name,
            "debt_called",
            "social",
            f"{target.name} called {ask} debt from {agent.name} (mag={debt.magnitude:.2f})",
        ))

        honor_prob = _honor_probability(agent, debt)
        if rng.random() < honor_prob:
            events.extend(_honor_debt(target, agent, debt, colony))
        else:
            events.extend(_welch_debt(target, agent, debt, colony))

    return events
