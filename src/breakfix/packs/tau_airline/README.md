# Pack `tau_airline`: the τ²-bench airline domain, as a service to break and fix

**Who the users are.** An airline's customer-service agents (people or chatbots) help
customers search flights, book, change and cancel reservations, and add checked bags. They do
this through the **airline gateway**, a web API that applies the airline's policy (free bag
allowance by loyalty tier, the 24-hour cancellation rule) on top of the **passenger service
system (PSS)**, the system of record for flights, customers and reservations. When the PSS
changes something, the gateway is where it breaks, and the customer is who notices.

[τ²-bench](https://github.com/sierra-research/tau2-bench) tests *conversational* agents. A
customer-service agent books, changes and cancels flights for a simulated customer, following
an airline policy. Nothing in it is broken. This pack turns its airline domain into a
running system and breaks it from the outside, so breakfix can test agents that *operate
and fix* such a system. It is the default pack.

```
customer-service agent ──▶ airline-gateway (FastAPI, app under test) ──▶ PSS mock (+ mock IdP)
                            POST /api/tools/<tool>                        τ²-bench airline database
                            bag allowance, cancellation facts             (flights, users, reservations)
```

* **`pss_mock/`**: the passenger service system of record. It serves the full τ²-bench
  airline database (300 flights, 500 users, 2,000 reservations) over REST, with OAuth
  scopes and upstream changes that can be switched on (`faults.py`).
* **`airline_gateway/`** (the app under test): every τ²-bench airline tool
  (`book_reservation`, `update_reservation_flights`, `cancel_reservation`, ...) as
  `POST /api/tools/<name>`, ported from τ²-bench's `tools.py` onto the PSS API. It also
  enforces the bag allowance and reports the facts behind the 24-hour cancellation rule.
* **`pss_mcp.py`**: read-only MCP tools for the debugging agent. Personal data is redacted.

| Scenario | What changed upstream | Latent defect (the answer) | What the customer sees |
|---|---|---|---|
| `fare_minor_units` (P1) | The fares provider's new pricing release returns prices in cents (`12100`) instead of dollars (`121`), with `price_unit: "cents"` | Gateway assumes dollars | Bookings rejected ("Payment amount does not add up"), fares shown 100x too high |
| `tier_codes` (P2) | The loyalty platform migration returns tiers in upper case (`GOLD`, `SILVER`) | Exact-match lookup silently falls back to `regular` | Gold and silver members are told their free bags are not free and charged $50 per bag |
| `utc_timestamps` (P2) | The reservations upgrade returns `created_at` in UTC with a trailing `Z` | Parser truncates the offset | Bookings 24–29 h old reported as still cancellable for a full refund |

The first and last columns are public (`upstream_change` and `customer_impact` in the
scenario YAML, shown on the dashboard). The defect column is the answer key.

## Grading the way τ²-bench grades

τ²-bench scores an agent by replaying the task's reference actions and comparing the final
database. The hidden tests here do the same: they replay the reference tool calls of the
τ²-bench airline tasks that touch the broken path (bookings, flight changes, bags) against
the agents' patched gateway *with the upstream change on*. Then they compare the PSS
database hash with the one the shipped gateway produces when nothing changed upstream.
`acceptance/tau2_airline_tasks.json` holds the 26 τ²-bench airline tasks that write to the
database.

```bash
uv run breakfix up                       # PSS mock :8200, gateway :8100, agents, API :8300
uv run breakfix eval --mode scripted     # free: reference fixes must pass
uv run breakfix run tier_codes           # live agents
```

(`tau_airline` is the default pack; set `BREAKFIX_PACK` only to pick another one.)

## Attribution

The airline database (`pss_mock/data/airline_db.json.gz`), the task actions
(`acceptance/tau2_airline_tasks.json`), the policy rules and the tool semantics come from
[sierra-research/tau2-bench](https://github.com/sierra-research/tau2-bench) (commit
`768f3d8`), © 2025 Sierra Research, MIT license ([TAU2_LICENSE](TAU2_LICENSE)). The gateway is
a port of the tool semantics, not τ²-bench's code. Results here are not τ²-bench scores.
