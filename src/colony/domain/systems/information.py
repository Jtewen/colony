"""Information layer — belief tracking, credence, virtue inference, distortion.

Three layers of information:

1. **Virtue beliefs**: What I think someone's character is like (built from
   observing actions). Credence gates how resistant these are to change.

2. **Stance beliefs**: What I think someone's REAL position is on the regime
   (built from conversations, disclosed private state, observed contradictions).
   Different from their public stance — I might know they're faking loyalty.

3. **Conversations**: Agents communicate messages to each other. Messages can be:
   - Stance disclosures ("I'm unhappy with the regime")
   - Virtue beliefs about third parties ("X is dishonest")
   - Grievances ("X wronged me")
   - Events witnessed ("I saw X welch on Y")
   - Requests ("Vote for me", "Support me against X")

   The speaker's honesty gates distortion. The listener updates beliefs based
   on trust of speaker and existing knowledge. This is how coalitions form
   and reputations spread.

The cascade: one agent publicly dissents → observers update beliefs about that
agent AND about bystanders who didn't react negatively → risk calculation for
further dissent changes → more disclosures → cascade.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from colony.agent import AXES

if TYPE_CHECKING:
    from colony.agent import Agent, Concern


# ---------------------------------------------------------------------------
# Message — the unit of communication
# ---------------------------------------------------------------------------

@dataclass
class Message:
    """A piece of information one agent communicates to another.

    Kinds:
    - "stance": speaker's regime satisfaction (self-disclosure)
    - "virtue": belief about a third party's character
    - "grievance": sharing a concern/complaint about someone
    - "event": reporting something witnessed (welching, attack, etc.)
    - "request": asking for something (vote, support, silence)
    - "warning": alerting about a threat or danger
    """
    kind: str
    subject: str | None = None  # who it's about (None = self for stance)
    content: dict = field(default_factory=dict)  # payload varies by kind
    # For virtue: {"axis": "honesty_deception", "signal": -0.5}
    # For grievance: {"grievance_kind": "welched_debt", "magnitude": 0.7}
    # For event: {"event_type": "debt_welched", "detail": "..."}
    # For request: {"ask": "vote", "target": "me"}
    # For warning: {"threat_source": "Hoarder", "threat_kind": "exploiter"}


def _clamp(v: float) -> float:
    return max(-1.0, min(1.0, v))


# Maps action kinds to which virtue axes they signal, and in which direction.
ACTION_SIGNALS: dict[str, dict[str, float]] = {
    "share_food": {"individual_collective": 0.6, "trust_radius": 0.3},
    "hoard_food": {"individual_collective": -0.6, "trust_radius": -0.3},
    "job_change:gather": {"individual_collective": 0.3, "ambition": -0.2},
    "job_change:guard": {"stability_neuroticism": 0.3, "individual_collective": 0.3},
    "job_change:politick": {"ambition": 0.5, "individual_collective": -0.3},
    "job_change:doctor": {"individual_collective": 0.4, "stability_neuroticism": 0.2},
    "faction_join": {"trust_radius": 0.4, "openness_rigidity": 0.2},
    "faction_leave": {"trust_radius": -0.3, "openness_rigidity": -0.2},
    "leadership_challenge": {"ambition": 0.7, "stability_neuroticism": -0.4},
    "mental_break:theft": {"individual_collective": -0.8, "honesty_deception": -0.4},
    "mental_break:berserk": {"stability_neuroticism": -0.8, "trust_radius": -0.3},
    "mental_break:sabotage": {"trust_radius": -0.7, "stability_neuroticism": -0.5},
    "punish_dissident": {"ambition": 0.6, "trust_radius": -0.5, "stability_neuroticism": -0.3},
    # Player directive outcomes
    "directive:befriend": {"trust_radius": 0.3, "individual_collective": 0.2},
    "directive:spy": {"honesty_deception": -0.2, "trust_radius": -0.2},
    "directive:spread_rumor": {"honesty_deception": -0.5, "trust_radius": -0.3},
    "directive:campaign_for": {"ambition": 0.4, "individual_collective": 0.2},
    "directive:recruit": {"trust_radius": 0.3, "ambition": 0.2},
    "directive_refused:befriend": {},
    "directive_refused:spy": {},
    "directive_refused:spread_rumor": {"honesty_deception": 0.3},
    "directive_refused:recruit": {},
    # Trade signals
    "trade": {"trust_radius": 0.2, "openness_rigidity": 0.2},
    "trade_exploit": {"individual_collective": -0.5, "honesty_deception": -0.4, "trust_radius": -0.3},
    # Debt signals
    "debt_created": {"trust_radius": 0.1},
    "debt_honored": {"honesty_deception": 0.4, "trust_radius": 0.3},
    "debt_welched": {"honesty_deception": -0.6, "trust_radius": -0.5, "individual_collective": -0.3},
}


def infer_virtues_from_action(action_kind: str) -> dict[str, float]:
    """What virtue weights does this action signal?"""
    return ACTION_SIGNALS.get(action_kind, {})


# Actions that reveal regime stance. These are HIGH-CREDENCE reveals because
# you saw them DO it, not just say it. The boo in the crowd.
ACTION_STANCE_SIGNALS: dict[str, float] = {
    "leadership_challenge": -0.8,   # openly opposing the regime
    "faction_leave": -0.3,          # leaving = some dissent
    "faction_join": 0.2,            # joining = choosing sides
    "share_food": 0.2,              # cooperative = mild regime support
    "hoard_food": -0.3,             # selfish = mild regime opposition
    "mental_break:theft": -0.5,     # acting out against the system
    "mental_break:sabotage": -0.7,  # actively undermining
    "mental_break:berserk": -0.4,   # system failed this person
    "punish_dissident": 0.5,        # the PUNISHER is pro-regime (for the source)
    # Player directive outcomes — reveal the assignee's stance
    "directive:befriend": 0.1,
    "directive:campaign_for": -0.2,   # campaigning for someone = mild regime dissent
    "directive:spread_rumor": -0.3,   # spreading rumors = undermining
    "directive:recruit": -0.1,
    # Trade stance signals
    "trade": 0.1,              # trading = mild pro-system (cooperating within rules)
    "trade_exploit": -0.2,     # exploiting = antisocial
}


def update_stance_from_action(
    observer: Agent,
    actor_name: str,
    action_kind: str,
) -> None:
    """Observer updates belief about actor's REAL stance based on visible action.

    This is the high-credence channel. You SAW them challenge the leader.
    You SAW them hoard food. Actions can't be faked. This is what pushes
    stance_credence above the 0.7 cap that conversation alone can't breach.

    Also updates bystanders: if an agent publicly dissents and nobody
    stops them, observers infer that bystanders might also be sympathetic.
    """
    signal = ACTION_STANCE_SIGNALS.get(action_kind)
    if signal is None:
        return

    old_belief = observer.believed_stances.get(actor_name, 0.0)
    old_cred = observer.stance_credence.get(actor_name, 0.0)

    # Direct action observation: high credence. Can reach 1.0.
    weight = max(0.3, 1.0 - old_cred) * 0.4
    observer.believed_stances[actor_name] = _clamp(
        (1.0 - weight) * old_belief + weight * signal
    )
    observer.stance_credence[actor_name] = min(1.0, old_cred + 0.15)


# --- Credence constants ---
CREDENCE_DIRECT = 0.15       # credence gained per direct observation
CREDENCE_RELAY = 0.05        # credence gained from secondhand info
CREDENCE_SMEAR = 0.03        # credence from a smear (low — easily countered)
CREDENCE_DECAY = 0.001       # slow decay per tick for stale beliefs


def update_belief(
    observer: Agent,
    actor_name: str,
    action_kind: str,
    familiarity: float,
    *,
    is_direct: bool = True,
) -> None:
    """Observer updates beliefs about actor based on observed/relayed action.

    Credence gates how much new info shifts existing beliefs. High credence
    means the observer is confident — new info barely moves the needle.
    Low credence means they're uncertain — new info has outsized impact.

    Direct observation builds credence fast. Relayed info builds it slowly
    and is subject to distortion.
    """
    inferred = infer_virtues_from_action(action_kind)
    if not inferred:
        return

    if actor_name not in observer.beliefs:
        observer.beliefs[actor_name] = {a: 0.0 for a in AXES}

    old_credence = observer.credence.get(actor_name, 0.0)

    # How much this observation moves beliefs. High credence = resistant.
    # Familiarity amplifies direct observation (you know what you're seeing).
    if is_direct:
        credence_gain = CREDENCE_DIRECT * (0.5 + familiarity * 0.5)
        belief_weight = (1.0 - old_credence) * 0.3 * (0.5 + familiarity * 0.5)
    else:
        credence_gain = CREDENCE_RELAY * (0.5 + familiarity * 0.5)
        belief_weight = (1.0 - old_credence) * 0.15

    # 'honest' trait: beliefs always fully weighted by observation
    if "honest" in observer.traits:
        belief_weight = max(belief_weight, 0.3)

    for axis, signal in inferred.items():
        old = observer.beliefs[actor_name].get(axis, 0.0)
        observer.beliefs[actor_name][axis] = _clamp(
            (1 - belief_weight) * old + belief_weight * signal
        )

    # Build credence (caps at 1.0)
    observer.credence[actor_name] = min(1.0, old_credence + credence_gain)


def inject_belief(
    target: Agent,
    subject_name: str,
    belief_signal: dict[str, float],
    credence_amount: float = CREDENCE_SMEAR,
) -> None:
    """Inject a belief into target about subject (used by smear campaigns, rumors).

    Only effective when target has low credence about the subject. If the
    target already knows the subject well (high credence), the injection
    barely registers. This is why smear campaigns target people who don't
    know the victim personally.
    """
    if subject_name not in target.beliefs:
        target.beliefs[subject_name] = {a: 0.0 for a in AXES}

    existing_credence = target.credence.get(subject_name, 0.0)
    # Injection weight: inversely proportional to existing credence
    weight = (1.0 - existing_credence) * 0.25

    # 'paranoid' trait: more susceptible to negative info
    if "paranoid" in target.traits:
        weight *= 1.5

    for axis, signal in belief_signal.items():
        old = target.beliefs[subject_name].get(axis, 0.0)
        target.beliefs[subject_name][axis] = _clamp(
            (1 - weight) * old + weight * signal
        )

    target.credence[subject_name] = min(1.0, existing_credence + credence_amount)


def distort_info(
    relay: Agent,
    info: dict[str, float],
    trust_of_recipient: float = -1.0,
) -> dict[str, float]:
    """Deceptive agents shade relayed information toward their interests.

    Honest agents (positive honesty_deception) relay accurately.
    Deceptive agents (negative) bias info toward their own virtue direction.
    'schemer' trait: extra distortion, scaled by distrust of recipient.
    """
    honesty = relay.virtues["honesty_deception"]
    distortion_strength = max(0.0, -honesty) * 0.3
    if "schemer" in relay.traits:
        # Scale schemer bonus by distrust: 1x at full trust, 2x at full distrust
        distrust = 1.0 - (trust_of_recipient + 1.0) / 2.0
        distortion_strength *= 1.0 + distrust
    if "honest" in relay.traits:
        return dict(info)  # honest trait: perfect relay

    if distortion_strength < 0.01:
        return dict(info)

    distorted = {}
    for key, val in info.items():
        bias = distortion_strength * relay.virtues.get(key, 0.0)
        distorted[key] = _clamp(val + bias)
    return distorted


# ---------------------------------------------------------------------------
# Disclosure — audience-aware stance revelation
# ---------------------------------------------------------------------------


def choose_disclosed_stance(speaker: Agent, audience_key: str) -> float:
    """Decide what stance to show to this audience.

    The speaker's actual regime satisfaction is ground truth. What they
    disclose depends on:
    - honesty_deception virtue: honest agents disclose close to truth
    - trust of audience: higher trust → more truthful
    - ambition: ambitious agents may exaggerate dissent to recruit allies
    - 'honest' trait: always discloses true stance
    - 'schemer' trait: strategically distorts for maximum advantage

    Returns the disclosed stance value (-1 to +1).
    """
    true_stance = speaker.satisfaction.get("regime", 0.0)

    if "honest" in speaker.traits:
        return true_stance

    honesty = speaker.virtues["honesty_deception"]

    # How much can this agent deviate from truth?
    # Honest agents: ~0 deviation. Deceptive agents: up to 0.8 deviation.
    max_deviation = max(0.0, -honesty) * 0.6
    if "schemer" in speaker.traits:
        max_deviation = min(1.0, max_deviation + 0.4)

    # What does the speaker WANT the audience to think?
    # Depends on context:
    # - To faction allies: exaggerate shared dissent (recruit/solidify)
    # - To public: appear more moderate (safety)
    # - To leader's allies: appear loyal (avoid punishment)
    # - To potential recruits: show just enough dissent to test the waters
    #
    # Simple heuristic: pull toward whatever serves ambition.
    # Ambitious dissidents exaggerate dissent to allies, hide it from power.
    # Ambitious loyalists exaggerate loyalty to power, hide it from dissidents.
    ambition = speaker.virtues["ambition"]

    if audience_key == "public":
        # Public: pull toward 0 (moderate). The more deceptive, the more moderate.
        target = true_stance * (1.0 - max_deviation * 0.8)
    elif audience_key in (f.id if hasattr(f, 'id') else f for f in [audience_key]):
        # Default for named audiences: slightly more honest than public
        trust = speaker.relationships.get(audience_key, 0.0)
        openness = max(0.0, (trust + 1.0) / 2.0)  # 0 to 1 from trust
        target = true_stance * (1.0 - max_deviation * (1.0 - openness * 0.6))
    else:
        target = true_stance * (1.0 - max_deviation * 0.5)

    return _clamp(target)


def update_disclosed_stances(agent: Agent) -> None:
    """Refresh all disclosed stances based on current private state.

    Called each tick for agents whose regime context is dirty.
    """
    true_stance = agent.satisfaction.get("regime", 0.0)

    # Public stance
    agent.disclosed_stances["public"] = choose_disclosed_stance(agent, "public")

    # Faction stance (if in one)
    if agent.faction_id:
        agent.disclosed_stances[agent.faction_id] = choose_disclosed_stance(
            agent, agent.faction_id
        )


def observe_public_stance(observer: Agent, actor: Agent) -> None:
    """Observer sees actor's public stance. Low credence update — public
    stances are known to be potentially false."""
    public = actor.disclosed_stances.get("public", 0.0)
    old_belief = observer.believed_stances.get(actor.name, 0.0)
    old_cred = observer.stance_credence.get(actor.name, 0.0)

    # Public stances are low-credence info: everyone knows people fake it
    # Cap at 0.3 — you can't trust public displays much
    weight = (1.0 - old_cred) * 0.05
    observer.believed_stances[actor.name] = _clamp(
        (1.0 - weight) * old_belief + weight * public
    )
    observer.stance_credence[actor.name] = min(0.3, old_cred + 0.01)


# ---------------------------------------------------------------------------
# Conversations — the actual mechanic for information flow
# ---------------------------------------------------------------------------


def conduct_conversation(
    speaker: Agent,
    listener: Agent,
    subject: Agent | None = None,
) -> dict:
    """A speaker discloses stance info to a listener, optionally about a third party.

    Returns a dict describing what happened (for event logging).

    The conversation has three effects:
    1. Listener updates belief about speaker's real stance
    2. If subject mentioned: listener updates belief about subject's stance
    3. Both sides update trust based on perceived honesty of the exchange

    This is how coalitions form. A politicker talks to Agent_A: "I'm unhappy
    with the regime." If Agent_A is also unhappy, trust increases. Then the
    politicker talks to Agent_B: "Agent_A is unhappy too." Now B knows they're
    not alone. When enough agents believe enough others share their dissent,
    the cascade can fire.
    """
    result = {"speaker": speaker.name, "listener": listener.name}

    # --- Speaker discloses own stance to listener ---
    # What do they actually say? Depends on trust of listener.
    trust_of_listener = speaker.relationships.get(listener.name, 0.0)
    disclosed = _compute_disclosure(speaker, trust_of_listener)
    result["disclosed_stance"] = disclosed

    # Store this as the audience-specific disclosure
    speaker.disclosed_stances[listener.name] = disclosed

    # --- Listener updates belief about speaker's real stance ---
    _listener_updates_speaker_belief(listener, speaker, disclosed, trust_of_listener)

    # --- If subject mentioned, speaker relays their belief about subject ---
    if subject and subject.name != speaker.name and subject.name != listener.name:
        result["subject"] = subject.name
        _relay_subject_stance(speaker, listener, subject)

    # --- Trust adjustment based on perceived consistency ---
    _adjust_trust_from_conversation(speaker, listener, disclosed)

    return result


def _compute_disclosure(speaker: Agent, trust_of_listener: float) -> float:
    """What stance does the speaker actually tell this specific listener?

    Higher trust → more honest. Deceptive agents always shade it.
    The key mechanic: agents reveal more to people they trust, which is how
    private dissent networks form through trusted intermediaries.
    """
    true_stance = speaker.satisfaction.get("regime", 0.0)

    if "honest" in speaker.traits:
        return true_stance

    honesty = speaker.virtues["honesty_deception"]
    max_deviation = max(0.0, -honesty) * 0.6

    # Trust gates honesty: you reveal more to people you trust
    # trust -1 → reveal almost nothing real (pull toward 0)
    # trust +1 → reveal close to true stance
    trust_factor = (trust_of_listener + 1.0) / 2.0  # 0 to 1

    # Schemer bonus scales DOWN with trust — no reason to lie to allies
    if "schemer" in speaker.traits:
        schemer_bonus = 0.4 * (1.0 - trust_factor)
        max_deviation = min(1.0, max_deviation + schemer_bonus)

    concealment = max_deviation * (1.0 - trust_factor * 0.7)

    # Schemer twist: to people they actively distrust, show OPPOSITE of true stance
    if "schemer" in speaker.traits and trust_of_listener < -0.2:
        return _clamp(-true_stance * 0.5)

    return _clamp(true_stance * (1.0 - concealment))


def _listener_updates_speaker_belief(
    listener: Agent,
    speaker: Agent,
    disclosed: float,
    listener_trust_of_speaker: float,
) -> None:
    """Listener updates their belief about speaker's real stance.

    Credence of the update depends on:
    - Trust of speaker (do I believe what they're saying?)
    - Consistency with what I've observed (do their actions match their words?)
    - 'paranoid' trait: discounts everything
    """
    old_belief = listener.believed_stances.get(speaker.name, 0.0)
    old_cred = listener.stance_credence.get(speaker.name, 0.0)

    # Base weight: trust gates how much I believe what you tell me
    trust_factor = max(0.0, (listener_trust_of_speaker + 1.0) / 2.0)
    weight = (1.0 - old_cred) * 0.2 * trust_factor

    if "paranoid" in listener.traits:
        weight *= 0.5

    # Contradiction detection: if disclosed stance contradicts observed actions,
    # reduce credence of their words (they might be lying)
    # e.g., they say they're loyal but I saw them hoarding — suspicious
    believed_virtues = listener.beliefs.get(speaker.name, {})
    virtue_cred = listener.credence.get(speaker.name, 0.0)
    if virtue_cred > 0.3:
        # I have some idea of their character from observations
        # Check if their honesty virtue suggests they'd lie
        believed_honesty = believed_virtues.get("honesty_deception", 0.0)
        if believed_honesty < -0.3:
            weight *= 0.5  # I think they're a liar, discount their words

    listener.believed_stances[speaker.name] = _clamp(
        (1.0 - weight) * old_belief + weight * disclosed
    )
    # Stance credence builds slowly — you never fully trust someone's words.
    # Cap at 0.7 from conversation alone. Only direct observation of their
    # actions (voting, challenging, etc.) can push credence above 0.7.
    listener.stance_credence[speaker.name] = min(
        0.7, old_cred + 0.02 * trust_factor
    )


def _relay_subject_stance(
    speaker: Agent,
    listener: Agent,
    subject: Agent,
) -> None:
    """Speaker tells listener about a third party's stance.

    "Hey, Agent_05 told me they're unhappy too." This is the politicker's
    core move — connecting people. The info is filtered through the speaker's
    honesty and may be distorted.
    """
    # What does the speaker believe about the subject's stance?
    speakers_belief = speaker.believed_stances.get(subject.name, 0.0)
    speakers_cred = speaker.stance_credence.get(subject.name, 0.0)

    # Distort based on speaker's honesty and trust of listener
    if "honest" in speaker.traits:
        relayed = speakers_belief
    else:
        honesty = speaker.virtues["honesty_deception"]
        distortion = max(0.0, -honesty) * 0.4
        if "schemer" in speaker.traits:
            # Schemers distort more to people they don't trust
            trust_of_listener = speaker.relationships.get(listener.name, 0.0)
            distrust = 1.0 - (trust_of_listener + 1.0) / 2.0  # 0 (full trust) to 1 (full distrust)
            distortion *= 1.0 + distrust  # 1x at full trust, 2x at full distrust
        # Bias toward what the speaker WANTS the listener to believe
        # (usually: exaggerate dissent to recruit allies)
        bias = -0.3 * speaker.virtues["ambition"] if speakers_belief < 0 else 0.0
        relayed = _clamp(speakers_belief + distortion * bias)

    # Listener updates belief about subject — low credence (secondhand)
    old_belief = listener.believed_stances.get(subject.name, 0.0)
    old_cred = listener.stance_credence.get(subject.name, 0.0)

    # Weight: trust of speaker * speaker's credence about subject
    trust_of_speaker = max(0.0, (listener.relationships.get(speaker.name, 0.0) + 1.0) / 2.0)
    weight = (1.0 - old_cred) * 0.1 * trust_of_speaker * speakers_cred

    if "paranoid" in listener.traits:
        weight *= 0.5

    listener.believed_stances[subject.name] = _clamp(
        (1.0 - weight) * old_belief + weight * relayed
    )
    # Secondhand stance info: even lower cap (0.5). You're hearing gossip.
    listener.stance_credence[subject.name] = min(
        0.5, old_cred + 0.01 * trust_of_speaker
    )


def _adjust_trust_from_conversation(
    speaker: Agent,
    listener: Agent,
    disclosed: float,
) -> None:
    """Trust shifts when stance alignment is revealed.

    If I'm unhappy and you tell me you're also unhappy — trust goes up.
    If I'm unhappy and you tell me you love the regime — trust goes down
    (or at least doesn't go up). This is the mechanism that clusters
    dissidents together through conversation.
    """
    listener_real = listener.satisfaction.get("regime", 0.0)
    # Alignment: both negative = aligned, one positive one negative = misaligned
    alignment = 1.0 - abs(listener_real - disclosed)  # 0 to 2, centered at 1
    alignment = (alignment - 1.0)  # -1 to +1

    # Small trust adjustment
    old_trust = listener.relationships.get(speaker.name, 0.0)
    trust_delta = alignment * 0.03
    listener.relationships[speaker.name] = _clamp(old_trust + trust_delta)


def detect_contradiction(observer: Agent, actor: Agent) -> float:
    """How much does what I've seen this person DO contradict what they've SAID?

    High contradiction = I think they're lying about their stance. This
    erodes trust and increases credence that their OBSERVED behavior is
    more truthful than their words.

    Returns contradiction score 0 to 1 (0 = consistent, 1 = blatant liar).
    """
    # What did they tell me (or publicly)?
    disclosed_to_me = actor.disclosed_stances.get(observer.name)
    if disclosed_to_me is None:
        disclosed_to_me = actor.disclosed_stances.get("public", 0.0)

    # What do their observed actions suggest about their regime stance?
    # Virtue beliefs give us hints: if I've seen them hoard, challenge, etc.
    believed_virtues = observer.beliefs.get(actor.name, {})
    virtue_cred = observer.credence.get(actor.name, 0.0)

    if virtue_cred < 0.1:
        return 0.0  # I don't know them well enough to detect lies

    # Heuristic: regime-relevant virtues that contradict disclosed loyalty
    # If they say loyal (+) but I've seen them act selfish/ambitious/dishonest
    # that's suspicious
    inferred_stance = (
        believed_virtues.get("individual_collective", 0.0) * 0.3
        + believed_virtues.get("ambition", 0.0) * -0.3  # ambitious ≠ loyal
        + believed_virtues.get("honesty_deception", 0.0) * 0.2
        + believed_virtues.get("stability_neuroticism", 0.0) * 0.2
    )

    contradiction = abs(disclosed_to_me - inferred_stance)
    return min(1.0, contradiction)


def count_perceived_dissidents(agent: Agent, threshold: float = -0.15) -> int:
    """How many other agents does this agent believe are dissatisfied?

    This is the key number for cascade dynamics. When an agent believes
    enough others share their dissent, the perceived risk of acting drops.
    """
    count = 0
    for name, stance in agent.believed_stances.items():
        if stance < threshold:
            cred = agent.stance_credence.get(name, 0.0)
            if cred > 0.1:  # only count beliefs with some confidence
                count += 1
    return count


# ---------------------------------------------------------------------------
# Message selection — what does the speaker want to communicate?
# ---------------------------------------------------------------------------


def choose_messages(
    speaker: Agent,
    listener: Agent,
    rng,
) -> list[Message]:
    """Speaker decides what messages to send to listener.

    Selection based on:
    - Active concerns (grievances want to spread, gratitude wants to praise)
    - Goals (ambitious want support/votes)
    - Trust of listener (gates what's safe to share)
    - Traits (schemers spread rumors, honest share truth)

    Returns 1-3 messages to communicate.
    """
    import random as _random
    if rng is None:
        rng = _random.Random()

    messages: list[Message] = []
    trust = speaker.relationships.get(listener.name, 0.0)

    # Always include stance (core of original system)
    disclosed_stance = _compute_disclosure(speaker, trust)
    messages.append(Message(
        kind="stance",
        subject=speaker.name,
        content={"stance": disclosed_stance},
    ))

    # PRIORITY: Check gossip queue (from concern action system)
    # These are deliberate, planned gossip messages about grievance targets
    if speaker.gossip_queue:
        for gossip in list(speaker.gossip_queue):
            # Don't gossip about listener to their face
            if gossip["target"] == listener.name:
                continue
            messages.append(Message(
                kind="grievance",
                subject=gossip["target"],
                content={
                    "source_event": gossip["reason"],
                    "magnitude": gossip["magnitude"],
                    "deliberate": True,  # marks this as planned gossip
                },
            ))
            # Remove from queue after sending
            speaker.gossip_queue.remove(gossip)
            break  # Only one queued gossip per conversation

    # Share grievances with trusted listeners (recruit allies)
    if trust > -0.1 and speaker.concerns:
        grievances = [c for c in speaker.concerns if c.kind == "grievance" and c.target]
        if grievances:
            # Pick most urgent grievance to share
            grievances.sort(key=lambda c: c.magnitude, reverse=True)
            concern = grievances[0]
            # Don't badmouth the listener to their face
            if concern.target != listener.name:
                messages.append(Message(
                    kind="grievance",
                    subject=concern.target,
                    content={
                        "source_event": concern.source_event,
                        "magnitude": concern.magnitude,
                    },
                ))

    # Share virtue beliefs about third parties (gossip)
    # Schemers gossip more, especially negative info
    gossip_chance = 0.15
    if "schemer" in speaker.traits:
        gossip_chance = 0.4
    if speaker.role == "politick":
        gossip_chance = min(0.5, gossip_chance + 0.2)

    if rng.random() < gossip_chance:
        # Pick someone to gossip about
        candidates = [
            name for name in speaker.beliefs
            if name != listener.name and name != speaker.name
            and speaker.credence.get(name, 0.0) > 0.15
        ]
        if candidates:
            subject = rng.choice(candidates)
            beliefs = speaker.beliefs[subject]
            # Share most extreme belief axis
            if beliefs:
                extreme_axis = max(beliefs.items(), key=lambda x: abs(x[1]))
                if abs(extreme_axis[1]) > 0.2:  # only share notable beliefs
                    messages.append(Message(
                        kind="virtue",
                        subject=subject,
                        content={
                            "axis": extreme_axis[0],
                            "signal": extreme_axis[1],
                        },
                    ))

    # Ambitious agents near elections ask for votes
    if speaker.virtues["ambition"] > 0.5 and trust > 0.1:
        messages.append(Message(
            kind="request",
            subject=speaker.name,
            content={"ask": "support"},
        ))

    # Share warnings about threats with friends
    if trust > 0.3:
        threats = [c for c in speaker.concerns if c.kind == "threat" and c.target]
        if threats:
            threat = threats[0]
            messages.append(Message(
                kind="warning",
                subject=threat.target,
                content={"threat_kind": threat.source_event},
            ))

    return messages


def process_message(
    listener: Agent,
    speaker: Agent,
    message: Message,
) -> None:
    """Listener processes a received message, updating beliefs accordingly.

    Trust of speaker gates how much the message is believed.
    Traits affect susceptibility (paranoid discounts, honest believes).
    """
    trust = listener.relationships.get(speaker.name, 0.0)
    trust_factor = max(0.0, (trust + 1.0) / 2.0)  # 0 to 1

    # Paranoid listeners discount everything
    if "paranoid" in listener.traits:
        trust_factor *= 0.5

    if message.kind == "stance":
        # Update belief about speaker's regime stance
        _listener_updates_speaker_belief(
            listener, speaker,
            message.content.get("stance", 0.0),
            trust,
        )

    elif message.kind == "virtue":
        # Update belief about third party's character
        subject = message.subject
        if not subject or subject == listener.name:
            return

        axis = message.content.get("axis")
        signal = message.content.get("signal", 0.0)
        if not axis:
            return

        # Distort based on speaker's honesty
        if "schemer" in speaker.traits:
            # Schemers bias toward their own interests
            bias = speaker.virtues.get(axis, 0.0) * 0.3
            signal = _clamp(signal + bias)

        # Inject the belief (weighted by trust)
        belief_signal = {axis: signal}
        # Lower credence for gossip than direct observation
        credence_amt = CREDENCE_RELAY * trust_factor
        _inject_virtue_belief(listener, subject, belief_signal, credence_amt, trust_factor)

    elif message.kind == "grievance":
        # Listener learns speaker has a grievance against subject
        subject = message.subject
        if not subject:
            return

        source_event = message.content.get("source_event", "")
        magnitude = message.content.get("magnitude", 0.5)
        is_deliberate = message.content.get("deliberate", False)

        # Deliberate gossip (from concern action) is more impactful
        impact_mult = 1.5 if is_deliberate else 1.0

        # Build belief signal based on event type
        belief_signal = {}
        if "welch" in source_event or "betray" in source_event:
            belief_signal = {"honesty_deception": -0.4, "trust_radius": -0.3}
        elif "attack" in source_event:
            belief_signal = {"stability_neuroticism": -0.5, "trust_radius": -0.3}
        elif "exploit" in source_event or "hoarded" in source_event:
            belief_signal = {"individual_collective": -0.5, "honesty_deception": -0.2}
        elif "denounce" in source_event:
            belief_signal = {"stability_neuroticism": -0.2, "ambition": 0.2}
        else:
            # Generic negative
            belief_signal = {"trust_radius": -0.2}

        if belief_signal:
            credence_amt = CREDENCE_RELAY * trust_factor * 0.8 * impact_mult
            _inject_virtue_belief(listener, subject, belief_signal, credence_amt, trust_factor)

        # Listener may develop sympathy grievance if they trust speaker
        existing_rel = listener.relationships.get(subject, 0.0)
        if trust > 0.2:
            # Direct relationship damage from gossip
            damage = 0.05 * magnitude * trust_factor * impact_mult
            listener.relationships[subject] = max(-1.0, existing_rel - damage)

        # Deliberate gossip can create secondary grievances (cascading)
        if is_deliberate and trust > 0.4 and magnitude > 0.5:
            from colony.agent import Concern, HORIZON_SHORT
            # Listener develops their own mild grievance
            listener.concerns.append(Concern(
                kind="grievance",
                target=subject,
                magnitude=magnitude * 0.3,
                created_tick=0,  # will be set when concerns are pruned
                horizon=HORIZON_SHORT,
                source_event=f"heard_about:{source_event}",
            ))

    elif message.kind == "warning":
        # Listener learns about a potential threat
        subject = message.subject
        if not subject or trust < 0.1:
            return

        # Decrease trust of the warned-about person slightly
        old_rel = listener.relationships.get(subject, 0.0)
        listener.relationships[subject] = max(-1.0, old_rel - 0.03 * trust_factor)

    elif message.kind == "request":
        # Speaker is asking for something
        ask = message.content.get("ask")
        if ask == "support" and trust > 0.2:
            # Listener remembers the request (affects voting)
            # Store as a weak vote pledge toward speaker
            old_pledge = listener.vote_pledges.get(speaker.name, 0.0)
            if old_pledge < 0.3:  # don't stack too high from requests alone
                listener.vote_pledges[speaker.name] = old_pledge + 0.1 * trust_factor


def _inject_virtue_belief(
    target: Agent,
    subject_name: str,
    belief_signal: dict[str, float],
    credence_amount: float,
    trust_factor: float,
) -> None:
    """Inject virtue beliefs into target about subject, weighted by trust."""
    if subject_name not in target.beliefs:
        target.beliefs[subject_name] = {a: 0.0 for a in AXES}

    existing_credence = target.credence.get(subject_name, 0.0)
    # Weight inversely proportional to existing credence
    weight = (1.0 - existing_credence) * 0.2 * trust_factor

    if "paranoid" in target.traits:
        weight *= 0.7  # paranoid resists info more

    for axis, signal in belief_signal.items():
        old = target.beliefs[subject_name].get(axis, 0.0)
        target.beliefs[subject_name][axis] = _clamp(
            (1 - weight) * old + weight * signal
        )

    target.credence[subject_name] = min(1.0, existing_credence + credence_amount)


# ---------------------------------------------------------------------------
# Expressive conversation — the new unified interface
# ---------------------------------------------------------------------------


def have_conversation(
    speaker: Agent,
    listener: Agent,
    rng=None,
) -> list[Message]:
    """Speaker has a conversation with listener.

    This is the main interface for agent-to-agent communication.
    Returns the messages that were communicated (for logging/debugging).
    """
    messages = choose_messages(speaker, listener, rng)

    for msg in messages:
        process_message(listener, speaker, msg)

    # Trust adjustment based on stance alignment (keep from old system)
    if messages:
        stance_msg = next((m for m in messages if m.kind == "stance"), None)
        if stance_msg:
            _adjust_trust_from_conversation(
                speaker, listener,
                stance_msg.content.get("stance", 0.0),
            )

    return messages


def share_witnessed_event(
    witness: Agent,
    listener: Agent,
    event_type: str,
    subject: str,
    detail: str = "",
) -> Message | None:
    """Witness tells listener about an event they saw.

    Used for spreading news about welching, attacks, etc.
    Returns the message if shared, None if witness chose not to share.
    """
    trust = witness.relationships.get(listener.name, 0.0)

    # Need minimum trust to share
    if trust < -0.2:
        return None

    # Don't tell listener about themselves
    if subject == listener.name:
        return None

    msg = Message(
        kind="event",
        subject=subject,
        content={
            "event_type": event_type,
            "detail": detail,
        },
    )

    # Process the event message
    _process_event_message(listener, witness, msg)

    return msg


def _process_event_message(
    listener: Agent,
    speaker: Agent,
    message: Message,
) -> None:
    """Listener processes a witnessed event report."""
    subject = message.subject
    event_type = message.content.get("event_type", "")

    trust = listener.relationships.get(speaker.name, 0.0)
    trust_factor = max(0.0, (trust + 1.0) / 2.0)

    if "paranoid" in listener.traits:
        trust_factor *= 0.5

    # Map event types to virtue signals
    event_virtue_signals = {
        "debt_welched": {"honesty_deception": -0.5, "trust_radius": -0.4},
        "debt_honored": {"honesty_deception": 0.3, "trust_radius": 0.2},
        "trade_exploit": {"individual_collective": -0.4, "honesty_deception": -0.3},
        "share_food": {"individual_collective": 0.4, "trust_radius": 0.2},
        "hoard_food": {"individual_collective": -0.4, "trust_radius": -0.2},
        "mental_break:berserk": {"stability_neuroticism": -0.6},
        "mental_break:theft": {"honesty_deception": -0.4, "individual_collective": -0.4},
    }

    signals = event_virtue_signals.get(event_type, {})
    if signals and subject:
        credence_amt = CREDENCE_RELAY * trust_factor
        _inject_virtue_belief(listener, subject, signals, credence_amt, trust_factor)
