# Multiple tracking numbers per order

Objective: an order's fulfillment holds several tracking numbers, each with its own carrier.
Branch: main (single dev). Delivery: work-unit commits on main, push on request. Runners: pytest (backend), tsc/oxlint/vitest (frontend, no new tests).

## Specs

- S1 An order accepts several tracking numbers: "se debe poder poner varios tracking".
- S2 Each tracking number has its own carrier: "pueden ir con transportitsta diferentes".
- S3 (assumption) Sending `SHIPPED` with a carrier and tracking number adds a shipment instead of replacing the previous one; repeating the same carrier + tracking is a 409. Existing single tracking numbers migrate into the new list.
- S4 (assumption) A mistyped tracking number is fixed by removing it (`DELETE .../fulfillment/shipments/<id>/`) and adding the right one; the last one of a `SHIPPED` order cannot be removed.
- S5 (assumption) Each added tracking number emails the customer "has shipped" with that package's carrier and link.
- S6 The admin panel and the customer portal list every tracking number with its link.

## Tasks

| ID | Specs | Route | Status | Commit |
|----|-------|-------|--------|--------|
| T1 | S1-S5 (backend: model, migration, service, API, docs, tests) | inline | pending | |
| T2 | S6 (frontend: types, api, fulfillment panel, portal) | inline | pending | |

Risk: T1 item 1 (moves stored tracking data into a new table) and item 3 (fulfillment JSON contract consumed by the SPA).

## Log

- L1 (2026-12-09) "porque no me deja poner varios tracking se debe poder poner varios tracking"
- L2 (2026-12-09) Asked whether each tracking can use a different carrier: "pueden ir con transportitsta diferentes"
- L3 Route inline: user preference to avoid subagents; one dev on main.
