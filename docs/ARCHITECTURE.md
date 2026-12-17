# Six-stage closed loop

Research Orchestrator coordinates bounded work and records the evidence behind its
acceptance decisions. One process owns run state. Worker and reviewer calls return structured
results through adapters for Codex CLI, Claude Code, or Antigravity.

```mermaid
flowchart TD
    A["1 · Frame task and load context"] --> B["2 · Plan and route"]
    B --> C["3 · Execute and synthesize"]
    C --> D["4 · Verify evidence"]
    D -->|"Evidence eligible for review"| E["5 · Review and decide"]
    D -->|"Evidence finding needs repair"| C
    E -->|"Targeted rework within limits"| C
    D -->|"Rejected or held"| F["6 · Report and record"]
    E --> F
    F -->|"Ingested decisions and evidence references"| A
```

| Stage | Responsibility |
|---|---|
| **1. Frame and retrieve** | `ro run` normalizes the goal, acceptance criteria, working directory, access and limits. Optional memory lookups supply historical context. Optional EvidPort queries gather pinned passages for the author. |
| **2. Plan and route** | The lead works directly or proposes a dependency graph. The engine checks delegation depth, width, dependencies and total calls. Task type, difficulty and model class determine routes. The deep preset additionally reviews the root split before dispatch. |
| **3. Execute and synthesize** | Ready subtasks run within their access and call budgets. Parents receive results, including failures, and synthesize them. An interrupted write-capable call is held for inspection. SQLite run state supports resuming from completed work. |
| **4. Verify evidence** | `ro check-evidence` is the deterministic notary. EvidPort checks pinned citations and exact quotations against source versions and admission status. BioAI Evidence Validator checks supplied records and can check a record built from cited claims. The engine carries evidence verdicts and findings forward. |
| **5. Review and decide** | Reviewers assess acceptance criteria and substantive issues in separate calls. The routing policy controls reviewer models, quorum and targeted rework. The engine keeps execution status, evidence status and acceptance status distinct. |
| **6. Report and record** | Reports and structured artifacts preserve attempts, checks and review decisions. `ro record` writes a Round Record and can lint and ingest it through a configured memory engine. A later task can retrieve that history through Stage 1. |

## The deterministic notary

Stage 4 runs at zero model-call cost. Its checks establish properties such as a citation
resolving to an admitted version, a quotation matching stored text, or a record satisfying
a configured validator profile. Interpretation and methodological soundness go to Stage 5.
A task can require cited evidence explicitly. When no claims or records are supplied and
evidence is optional, the evidence status is `none`.

Configure and enable the EvidPort and BioAI Evidence Validator commands locally.
The recommended preset enables claim-to-record conversion. A rejected evidence verdict
normally short-circuits `ro gate` before model review. The diagnostics option
`--panel-on-rejected` makes the review callable even when initial evidence is rejected.
The combined gate rechecks claims and records after the panel, and acceptance requires
the final evidence status to be `admitted` or `none`. Pending checks and operational
errors can require human review.

The [routing and quorum guide](ROUTING_AND_QUORUM.md) documents the measured behavior of
Stage 4 and the review choices it informed. The historical cards in
`knowledge_network/rounds/` retain original evidence fingerprints. Locators under
`<benchmark_archive>` refer to source artifacts outside this checkout.
