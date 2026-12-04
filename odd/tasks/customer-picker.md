# customer-picker

Objective: readable customer numbers, a customer search/picker in the quote editor, and auto-saving new customers from a quote.
Branch: main (uncommitted until the DB-backed suite runs; Docker was down). Repos: torquetrack-backend + torquetrack-frontend. Runner: pytest (needs Docker Postgres), vitest.

## Specs

- S1 "Número de cliente legible, por ejemplo `C10001`, igual que las cotizaciones y órdenes. Los clientes que ya existen recibirían su número."
- S2 "Buscador en "New quote" (y en la orden): escribes nombre, email, teléfono o número de cliente, lo seleccionas y se rellenan solos sus datos y su dirección."
- S3 "Guardado automático: si escribes un cliente nuevo y guardas la cotización, se crea el `Customer` con su número. Si el email ya existe, se vincula a ese cliente en vez de duplicarlo."
  - Decision (see L3): a typed email that matches an existing customer is NOT auto-linked; the existing customer is selected through the picker.
- S4 "ignorar los acentos. Hoy "garcia" **no** encuentra a "García"... Lo corregiría en los dos lugares." (Customers page and picker.)
- S5 Each result shows name, company, phone and number.

## Tasks

- T1 S1 backend: `Customer.number`, migration with backfill, numbering at every creation point, serialized as `number`. Route: inline. Status: written, tests pending DB.
- T2 S3 backend: DROPPED (see L4). The frontend already saves the customer before the quote (`use-save-quote.ts`, needs `customers.edit`).
- T3 S2 S4 S5 frontend: picker in quote form, shared accent-insensitive matcher, number column. Route: inline. Status: done; vitest customers+quotes 47/47, tsc and oxlint clean.

## Log

- L1 (2026-12-04) "y se puede buscar cliente por su nombrE? tambien" / "si implementalo asi," — accepting the proposal: customer number, search by name, email, phone or number, auto-save customer when creating a quote.
- L2 Customer numbers reuse `next_document_number("customer", "C")` (apps/numbering).
- L3 `find_staff_customer` deliberately refuses to link a guest by typed email ("el email tipeado no prueba que sea esa persona"); auto-linking by email could apply another customer's tax exemption. So S3 creates only when the email is unknown; an existing email stays unlinked and is picked from the search.
- L4 Found `useSaveQuote` already upserts the customer via `POST /api/admin/customers/` (reuses by email) when staff has `customers.edit`; a backend auto-create would duplicate it and bypass that permission. Reverted T2.
- L5 Pending: backend pytest (Docker down), commits.
