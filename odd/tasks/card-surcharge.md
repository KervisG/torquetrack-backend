# Card surcharge (3% credit card fee)

Objetivo: cobrar 3% extra cuando el cliente paga con tarjeta de crédito, preguntando crédito o débito antes de pagar.
Rama: `main` (único desarrollador). Entrega: ask-on-risk. Runner: `python -m pytest` (backend), `npm test` (frontend).

## Specs

- S1. "para agregar a las compras con tarjetas de creditos 3% pero debe ver cuando es con tarjeta de creditos y agregar ese 3%" — alternativa elegida: el cliente elige "Credit card" o "Debit card" antes de ir al formulario de Authorize.net (Accept Hosted sigue igual, PCI SAQ A).
- S2. Aviso obligatorio (reglas de Visa/Mastercard; el usuario pidió ocultarlo y se le explicó por qué no): junto a crédito se muestra "Credit cards include a 3% processing fee."; elegir débito exige la casilla "I confirm this is a debit card". El recargo se muestra en el total antes de pagar y en el recibo.
- S3. "si, el 3% en total de los objetos ... los items que aparecen en la pagina igual impuestos y core" — base del 3%: repuestos + core + impuesto, más envío cuando el staff lo carga (supuesto: incluir el envío manual del panel). Lo calcula el servidor y se guarda como `totals.surcharge`.
- S4. "al crear una orden o qoute al cliente que le llegue al correo si es con credit o no y se le cobrara mas osea armando el qoute que pregunte si es credit o debit" — el staff elige crédito o débito al armar la quote y al editar la orden; el correo/PDF de la quote muestra el tipo de tarjeta y el recargo.
- S5. Opción A elegida por el usuario: al pagar (checkout, quote pública, link de pago, cobro del panel) el cliente puede cambiar crédito/débito; viene marcada la elección previa y el total se recalcula antes de abrir Authorize.net.
- S6. (Supuesto) El recargo no cuenta como venta neta en el dashboard; los reembolsos siguen siendo montos manuales.

## Tasks

| ID | Specs | Ruta | Estado | Commit |
|----|-------|------|--------|--------|
| T1 | S3 | inline | hecho | sin commit (main) |
| T2 | S4 | inline | hecho | sin commit (main) |
| T3 | S1,S2,S5 | inline | hecho | sin commit (main) |
| T4 | S2,S4 | inline | hecho | sin commit (main) |
| T5 | S1,S2,S4,S5 | inline | hecho | sin commit (main) |

- T1: columna `surcharge_total` (Order y Quote) + migración, `build_totals(card_type=...)`, línea "Credit card fee" en Authorize.net, todos los recálculos pasan el `cardType` guardado.
- T2: `cardType` (`CREDIT`/`DEBIT`) en el payload del panel para quote y edición de orden.
- T3: el puente `/api/payments/<id>/pay/` pregunta crédito/débito con aviso y casilla, recalcula pedido y `Payment.amount`, después abre Authorize.net.
- T4: fila del recargo y tipo de tarjeta en correo/PDF de quote, recibo y correo del link de pago.
- T5: frontend: selector en quote y orden del panel, fila del recargo en los totales, aviso en checkout.

Ruta: todo inline (preferencia del usuario: sin subagentes; ningún disparador de writer aplica).

## Log

- L1 (2026-12-07): "y para agregar a las compras con tarjetas de creditos 3% pero debe ver cuando es con tarjeta de creditos y agregar ese 3%"
- L2: elegida alternativa 1 (el cliente elige en nuestro checkout); el usuario pidió no avisar del 3% — rechazado por reglas de las marcas, aceptó aviso + casilla de débito.
- L3: "si, hazlo asi tambien al crear una orden o qouete al cliente que le llegue alc orreo si es con credit o no y se le cobrara mas osea armando el qoute que pregunte si es credit o debit"
- L4: base del 3% = total de los ítems + impuesto + core; opción A (el cliente puede cambiar al pagar).
- L5: "no crees rma usamos la misma de main solo soy yo de dev" — se trabaja en `main`.
- L6: diseño: la pregunta crédito/débito vive en el puente de pago del backend, único paso común a los cuatro caminos de cobro.
- L7 (2026-12-07): Postgres de Docker estaba apagado; se levantó (`docker compose up -d db`), la base ya existía. Migraciones `checkout.0004` y `quotes.0003` aplicadas en local.
- L8: verificación. Backend: 1724 pasan, 6 saltados (WeasyPrint en Windows), 1 falla preexistente (`test_openapi_coverage::test_schema_has_no_unguessed_serializers`, falla igual sin estos cambios). Frontend: 188/190 en la suite completa; los 2 que fallan (order-detail, dashboard) pasan solos (19/19): timeouts por carga. tsc 0 errores, lint solo warnings previos, ruff limpio.
- L9: tests escritos después del código (no se observó RED). Cambio de comportamiento: `_matches_quote` ya no compara `total` (solo subtotal/core/shipping/tax) para que cambiar crédito/débito no vuelva viejo el pedido.
- L10: pendiente: commit (lo decide el usuario) y prueba real en sandbox de Authorize.net con la línea "Credit card fee (3%)".
