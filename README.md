# Where Should Jev Act in a Trading Agent?

**From ETF Judgments to Order-Level Counterfactuals** · Jae-Hyun Baek · Sogang University

This repository contains the decision code from the JEV trading-agent study, with an offline runner. Start at [run_cycle](jev/cycle.py#L148) to follow a filing from the first model question to a simulated order. See the [한국어 코드 해설](GUIDE.ko.md) for a guided reading in Korean.

## Run the examples

Use Python 3.11 or newer. All examples and tests use the standard library. They run without a network, API keys, a broker account or a package installation.

```sh
git clone https://github.com/LeGenAI/jev-acting-in-trading-agents.git
cd jev-acting-in-trading-agents
python3 -m jev
python3 -m unittest discover -v
```

The first example recomputes the ETF comparisons from [archived answers](examples/etf_observations.json). Four funds appeared twice each. The second example runs a synthetic filing and portfolio through the decision code. A fixture supplies the model response and an in-memory list records confirmed tickets.

```text
Components 32/32   Joint 2/8   Code 8/8   Jev given labels 8/8

Hold       NASA NASA QQQ QQQ QQQ      USD 40.98
Released   ANT NASA NASA QQQ QQQ      USD 36.37
ANT last   NASA NASA QQQ QQQ QQQ      USD 40.98
```

The order example illustrates Figure 4. Seven previous buys count against a weekly limit of twelve. The planner sorts purchases by symbol. Removing the ANT restriction places one candidate ahead of QQQ. All three rows have five approvals. The middle row changes the composition and value. The comparison stops at approval.

## How the agent works

```mermaid
flowchart LR
    A[SEC filing index] --> B[Jev questions]
    B --> C[Response checks]
    C --> D[Symbol state]
    C -->|Unresolved| E[System 2 review]
    E -->|Verdict after warning| D
    F[Trailing stop] --> D
    D --> G[Order planner]
    H[Targets and positions] --> G
    G --> I[Risk checks]
    I --> J[Batch confirmation]
    J --> K[In-memory order log]
```

| Paper | Implementation | What to inspect |
| --- | --- | --- |
| Tables 2–3 | [ETF review](jev/etf.py) | Compare the joint recommendation with the same four answers composed in code. Recompute numeric changes from facts. |
| Table 4 and Figure 2 | [Holdings reader](jev/holdings.py) | Reverse options, check confidence, normalize weights and merge issuer rows. |
| Figure 1 | [Events](jev/events.py), [model questions](jev/guard.py), [fallback](jev/inference.py) | An unread heading can require review even when the pause probability is low. |
| Table 5 | [Grid test](tests/test_grid.py) | Cross four filing types with seven response profiles. Probe an absent symbol separately. |
| Figure 3 | [Review state](jev/cycle.py), [trailing stops](jev/stops.py) | A stop can mask a pending review. Preserve both reasons until a reviewer clears the hold. |
| Figure 4 | [Portfolio accounting](jev/ledger.py), [planner](jev/planner.py), [risk](jev/risk.py), [paired replay](jev/replay.py) | Count approvals in processing order under the same capital and ticket limits. |
| Table 9 | [Dispatch](jev/dispatch.py), [regression tests](tests/test_agent.py) | Confirm the entire batch, reject changes and consume approvals in sequence. |

## What the release reproduces

- **Archived ETF results.** The example rescoring uses 24 quarterly responses across three conditions, 48 monitoring presentations and 608 field answers. Reference labels enter only when evaluating decisions. The [rubric](examples/criteria.json) contains the study thresholds. Repeated presentations share the same underlying funds.
- **Synthetic demonstration.** [The scenario](jev/__main__.py) uses invented quantities, USD 10 prices and a fictional filing. It reproduces the ticket substitution with no actual account positions. The tests use synthetic orders for the dispatch checks. They do not contain the original 75 submitted tickets.
- **Historical comparison.** Readers with the paper's separate ancillary files can run the command below. The replay first checks the observed plan, approvals and vetoes, then removes a single filing restriction and varies the order of candidates. The 23 eligible states contain one changed plan.

```sh
python3 -m jev.replay /path/to/anc/replay_inputs.json
```

## Implementation boundaries

The release retains the decision functions, typed questions and response checks, order sizing, stop transitions, risk checks and single-use batch validation. It adapts the orchestration to explicit inputs and adds validation for malformed fixture responses. The optional model-attempt callback in [inference.py](jev/inference.py) preserves the shared deadline and fallback policy. The default demo does not call a hosted model.

The string `live` in the tests activates the historical window and consent checks. There is no broker adapter, credentials loader, unattended scheduler, production authorization, raw trace export or real order destination. The public runner records decisions without simulating subsequent fills, account returns or review delays.
