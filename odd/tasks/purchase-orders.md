# Purchase orders

Objective: staff create purchase orders (POs) for suppliers, email them as PDF, and track the supplier shipment.
Branch: main (single dev). Delivery: work-unit commits on main, push on request. Runners: pytest (backend), vitest/tsc/oxlint (frontend, no new tests).

## Specs

- S1 Supplier per PO, free text: name, email, phone. Typing suggests suppliers already used on earlier POs ("1 si").
- S2 A PO is created standalone or from an order ("2 suelta y desde orden"). From an order it copies the parts and the customer's ship-to address and keeps the order link.
- S3 Ship-to is chosen per PO: warehouse or customer ("3 se elige bodega o cliente").
- S4 Parts without prices: part number, title, quantity.
- S5 Statuses `Draft -> Sent -> Received`, plus `Cancelled` ("4 y si").
- S6 Automatic number `PO10001` ("7 si").
- S7 Email to the supplier with the PO attached as PDF ("5 si se crea un pdf adjunto"). Sending moves Draft to Sent.
- S8 New permissions: "View purchase orders" and "Manage purchase orders" ("6 permisos nuevos").
- S9 List with search and status filter.
- S10 Tracking "tipo DHL": carrier (DHL, UPS, FedEx, USPS, Other) + tracking number, with a link to the carrier's tracking page ("2 a").
- S11 When the PO ships to the customer and tracking is set, the customer gets an email ("3 si cuandola po va al cliente que llegue a su correo, usa el envio de gmail que tenemos actualmente solo es armar el correo y lsito"). Sent through the existing mailer (Resend).

## Tasks

| ID | Specs | Route | Status | Commit |
|----|-------|-------|--------|--------|
| T1 | S1-S6, S8, S9 | inline | done (pytest green) | efbe917 |
| T2 | S7, S10, S11 | inline | done (pytest green) | efbe917 |
| T3 | S1-S11 (frontend) | inline | done (tsc, oxlint, vitest green) | frontend 5570d2c |

## Log

- L1 (2026-12-07) Original item 6, from the user's pasted list (paraphrase; verbatim text not in the saved transcript): "Purchase Orders system: supplier, ship-to address, parts without prices, automatic PO number, email to supplier, list with search and status."
- L2 (2026-12-07) User answers: "1 no tengo lista de proveedores, 2 suelta y desde orden, 3 se elige bodega o cliente, 4 y si, 5 si se crea un pdf adjunto, 6 permisos nuevos, y 7 si, tambien quiero trackear tipo dhl del envio, 8 enviarle al usuario cuando su pedido fue enviado pro gmail"
- L3 (2026-12-07) User answers: "1 si, 2 a, 3 si cuandola po va al cliente que llegue a su correo, usa el envio de gmail que tenemos actualmente solo es armar el correo y lsito"
- L4 Decisions: new app `apps.purchasing`. Mail goes through `apps/integrations/email/resend.py` (the current mailer; it is not Gmail). DHL is added to the shared `Carrier` choices, so orders gain it too. Warehouse address is typed on the PO and prefilled from the last warehouse PO.
- L5 (2026-12-07) User: "UPS Fedes USPS Gofo, esas   yin algo asi". Carrier gains GOFO (and DHL). GoFo has no confirmed official tracking URL, so its link uses 17TRACK (`https://t.17track.net/en#nums=<n>`).
- L6 T1+T2 verified: backend suite 1757 passed; only the pre-existing openapi failure (AdminOrderContentsView) remains.
- L7 T3 verified: tsc and oxlint clean; vitest 190 tests green (dashboard test flaky under load, passes alone). Not checked in a browser yet. Deploy needs `migrate` (purchasing 0001, checkout 0006).
