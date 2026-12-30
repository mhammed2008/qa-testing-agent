# Systematic Test Design Matrix

| Technique | When to Use | Minimum Cases to Derive |
|---|---|---|
| **Equivalence Partitioning** | Input fields, filters, enums, pricing tiers | 1 valid representative per class + 1 invalid per rejected class |
| **Boundary Value Analysis** | Lengths, numeric limits, pagination, dates, quotas | `min-1`, `min`, `max`, `max+1`, empty/null, negative/zero |
| **Decision Tables** | Role × Feature × State business rules | One scenario per distinct rule column (especially deny rules) |
| **State Transition** | Orders, auth sessions, approvals, subscriptions | Every valid transition + invalid skip/reverse + double-submit idempotency |
| **Pairwise / Combinatorial** | Browser × Viewport × Role × Locale | Orthogonal pairs covering every 2-way combination without Cartesian explosion |
| **Error Guessing** | High-risk user flows | Back/refresh mid-submit, stale tab/token, concurrent edit, unicode/RTL strings, slow/offline network |
