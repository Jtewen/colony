# Colony — Design Notes

## Current State (v0.1)

Agent-based political simulation. Agents have fixed virtue vectors (6 axes),
evaluate situations via weighted dot product (virtues * situation, filtered by
stakes, blended with material bypass). Single eval function reused at individual
and faction scope. Information layer with three credence tiers (direct > conversation
> relay). Resource flow through generic Transfer primitive. Leader controls
distribution (taxation, patronage). Elections, coups, mental breaks, raids.

## Barter System

### Core insight

The Transfer primitive is already resource-agnostic. Every entity (agent, faction,
colony) has the same `pools` dict. Adding resources is adding strings. What
differentiates resources is the **demand curve** — who needs them, when, how badly.

### Resources and demand profiles

| Resource | Demand type | Who produces | Notes |
|----------|------------|-------------|-------|
| food | constant, universal, lethal at zero | gatherers | current impl |
| medicine | spiky, conditional on injury | doctors | post-raid leverage |
| weapons | threat-driven, scales with paranoia | guards/crafters | coup enabler, raid defense |
| luxury | mood-driven, nonlethal | crafters | patronage currency |

### Production diversity

Roles produce different resources:
- gather → food
- guard → weapons (small passive output) + security (raid defense, existing)
- doctor → medicine
- craft → luxury (new role, uses existing craft skill)

Role selection becomes economic: pick the role whose output you can trade for
what you need, not just the role that feels satisfying.

### Bilateral exchange mechanic

No market, no prices, no clearing house. Favor-trading between pairs.

1. Agent identifies worst satisfaction channel (what they need)
2. Agent identifies neighbors who might provide it (who has relevant resources)
3. Both sides evaluate the proposed exchange as a Context through existing eval
4. Deal happens if both score positive
5. Deferred obligations tracked — "I gave you food, you owe me a vote"

Key dynamics this enables:
- **Exploitation**: hoarding during scarcity creates leverage. Individualist
  agents can profit from famine they helped create (currently the eval produces
  the satisfaction signal but there's no action pathway to exploit it).
- **Favor debt**: an agent who accepted medicine when dying owes something.
  How much depends on their honesty axis. Schemers welch. Honest agents honor it.
- **Information as currency**: politickers trade gossip for material goods.
  "I'll tell you who's planning the coup if you give me food."
- **Protection rackets**: guards sell security to individuals, not just the colony.

### Non-degeneracy constraints

The barter system must not collapse into trivial equilibria:

1. **No infinite accumulation**: resources decay/spoil. Food already spoils at 2%.
   Medicine degrades. Weapons rust. Luxury loses novelty. This prevents one agent
   from cornering the entire economy.

2. **Exchange requires proximity/trust**: you can only trade with neighbors in the
   social graph above a trust threshold. This prevents perfect markets. Information
   asymmetry is preserved — you don't know what distant agents have.

3. **Exploitation has costs**: hoarding damages relationships with everyone who
   knows about it (existing belief update from hoard_food action). The hoarder
   gains material leverage but loses social capital. The balance between these
   determines whether hoarding is viable.

4. **Deferred obligations are unreliable**: the debtor's honesty axis determines
   follow-through probability. This means lending to schemers is risky — you might
   not get repaid. Trust-based credit networks emerge: honest agents can borrow,
   deceptive agents must trade spot.

5. **Leader can intervene**: taxation and confiscation apply to all resources, not
   just food. A leader who confiscates weapons from a rival faction is making a
   strategic resource play. This keeps political power entangled with economic power.

6. **Production is not free**: energy cost per role already exists. Overworking
   tanks energy, which tanks production. You can't just grind luxury forever.

### What to watch for (degenerate dynamics)

- **Autarky**: if agents can self-supply, no trade happens. Fix: no role produces
  everything. Gatherers need medicine when hurt. Doctors need food always.
  Specialization forces interdependence.
- **Single resource dominance**: if food is so critical that nothing else matters,
  barter collapses to "food for everything." Fix: injury/raid frequency keeps
  medicine demand real. Mood mechanics keep luxury demand real.
- **Kingmaker hoarding**: one agent accumulates everything and becomes unchallengeable.
  Fix: spoilage + confiscation + reputation cost of hoarding. The richer you get,
  the bigger target you become.
- **Bilateral deadlock**: two agents both want what the other has but neither will
  offer first. Fix: trust threshold — high-trust pairs trade freely, low-trust
  pairs don't trade at all. The problem solves itself through network structure.

## Knowledge as Continuous Compounding

### Core insight

Knowledge is not a stockpile — it's a rate. Researchers don't produce "a blueprint"
the way gatherers produce food. They produce **improvement to production functions**.
The colony's farming output isn't static at 1.0x — it's 1.0, 1.02, 1.05... because
someone is continuously discovering better techniques. Stop the research and the
number stops growing. Existing output doesn't disappear, but the trajectory flattens.

Researchers are custodians of the derivative, not the value.

### Resource classification by rivalrousness

| Type | Examples | Power mechanism | Hoarding strategy |
|------|----------|----------------|-------------------|
| Rival | food, weapons, medicine, luxury | control supply | physical stockpiling |
| Non-rival | knowledge, techniques, blueprints | control access | selective disclosure |

Rival goods: I give you a sword, I don't have a sword. Power = scarcity control.

Non-rival goods: I teach you farming, I still know farming. Power = deciding who
gets the latest delta. The existing info layer (honesty gates distortion, trust
gates disclosure, credence tracks reliability) handles knowledge transfer natively —
it just carries beliefs about agents right now instead of beliefs about techniques.

### Knowledge mechanics

**Production**: researchers produce `delta` — a multiplier improvement to a
specific production function. Each tick of research adds a small increment to
the colony's (or faction's, or individual's) technique level for a domain.

**Absorption**: not everyone can use every delta. Skill level gates absorption.
A farming delta requires labor skill > N to understand and apply. Medical research
requires medicine skill > M. This creates natural stratification:
- High-skill agents absorb complex deltas → they become more productive → they
  have more to trade → they accumulate resources → they can afford to specialize
  further. Compounding advantage.
- Low-skill agents get last season's techniques for free (common knowledge) but
  can't absorb the frontier. Permanently one step behind.

**Disclosure**: the researcher chooses who gets the latest delta. Routes through
existing conversation mechanics:
- Honest researcher: shares broadly, everyone benefits, no personal leverage
- Deceptive researcher: shares selectively with allies, creating factional
  production advantage
- Schemer researcher: sells access for political support, distorts what they
  teach to rivals (degraded technique via distort_info)

**Obsolescence**: deltas have diminishing relevance. Last tick's improvement is
worth 100%, ten ticks ago is worth 80%, fifty ticks ago is baked into baseline
and worth 0% as tradeable knowledge. This is the non-rival equivalent of spoilage —
keeps researchers relevant instead of becoming one-time knowledge pumps.

### Emergent class structure

This produces stratification without hard-coding classes:

- **Researchers**: low direct output, high delta production. Invisible power —
  you don't notice their value until they're gone or playing favorites.
- **Skilled laborers**: high direct output, benefit most from latest deltas.
  Natural allies of researchers — they need the updates, they produce the food
  researchers eat.
- **Guards/politicians**: don't directly benefit from production deltas. Trade in
  security, influence, coercion. Orthogonal power base that intersects with
  knowledge economy only through force (confiscation) or politics (policy).

### The slow decay connection

An ambitious leader who diverts researchers into propaganda (growth allocation)
sacrifices the colony's production trajectory for personal power. This tick's food
is fine. Next tick's food is fine. But the compound curve is flattening and nobody
notices until it's too late. The slow decay scenario emerges from mechanics instead
of needing a scripted production penalty.

### Elite vs common discourse

Frontier knowledge circulates first among those who can absorb it (high-skill
agents). By the time it trickles down to common knowledge, the frontier has moved.
This isn't "we know things you don't" — it's "we're always one step ahead."
The information gap between elite and common discourse is the derivative of the
knowledge function, not the integral.

Politickers bridge this gap: they can't absorb technical knowledge, but they can
relay *who knows what* and broker introductions. The politicker who connects a
hungry researcher with a wealthy patron takes a cut of both sides. Information
brokerage as a service economy layered on top of the knowledge economy.

## Hyperparameter Tuning

### Problem

~30+ hand-tuned stakes weights per context type. Simulation behavior dominated by
these choices rather than agent properties. No principled basis for current values.

### Approach

Expose a tuner that does greedy grid search from developer-intuition seed weights.

### Fitness metrics (all should stay in target bands)

| Metric | Too low | Target band | Too high |
|--------|---------|-------------|----------|
| Leadership transitions per 100 ticks | stable dictatorship (boring) | 0.5 - 3.0 | chaos (no structure) |
| Max faction count | no politics | 2 - 5 | fragmentation |
| Agent survival rate at t=300 | broken economy | 40% - 90% | no stakes |
| Information gap (believed vs actual stances) | deception broken | 0.1 - 0.5 avg | info layer broken |
| Trade volume per tick (future) | autarky | nonzero, variable | degenerate exchange |

### Implementation

1. Define fitness function over metric bands
2. Seed from current hand-tuned values
3. Grid search (or random search) over stakes weights
4. Output: parameter sets with fitness scores
5. Ship as named profiles: `v0.1_author`, `v0.2_grid_search`, etc.

### Versioning

Parameter sets are versioned separately from code. A "regime" is a parameter
profile. Scenarios define initial conditions, regimes define physics.
