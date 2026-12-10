# Invoices, charges, and payments

## `billing_invoice`

An invoice records an amount owed by one tenant. It may be linked to a lease and unit. `total` is the sum of its invoice lines, `amount_paid` is the sum of non-reversed payments, and balance is `total - amount_paid`.

Invoice statuses:

- `open`: nothing has been paid and money remains due.
- `partially_paid`: some money has been paid and a balance remains.
- `paid`: the invoice is fully paid.
- `void`: cancelled financial record; exclude it from live balances.

An invoice is overdue when it is open or partially paid and `due_date` is before today. Overdue is calculated, not stored as a separate status.

`period_start` identifies the rent month for generated rent invoices. It is empty for one-off charges. Only one non-void rent invoice may exist for a lease and period.

## `billing_invoiceline`

Invoice lines explain the total. Kinds are:

- `rent`
- `late_fee`
- `utility`
- `deposit`
- `other`

Every line amount must be greater than zero.

## `billing_payment`

A payment is always recorded against an existing invoice. It is not recorded directly against a tenant without an invoice.

Payment methods are `cash`, `mobile_money`, `bank_transfer`, `card`, and `cheque`.

A valid payment:

- Has an amount greater than zero.
- Is not dated in the future.
- Does not exceed the invoice's remaining balance.
- Is not applied to a void invoice.

`reference` stores a mobile-money transaction ID, bank reference, cheque number, or similar external reference. A reversal preserves the original payment and sets `reversed_at`; reversed payments do not count toward collections or invoice amount paid.

The assistant may create an invoice and record a payment only after explicit approval. It may not void invoices, reverse payments, generate monthly invoices in bulk, or submit fiscal records to ZRA.

Property managers may create invoices and record manual payments only for
tenants/invoices in their current assigned or actively covered properties. The
Dwella API checks that scope again when each action is submitted.

## Online collections and payouts

Long stays keep monthly billing, months paid in advance and separate security deposits.
There is no term-billing scheme. Optional fixed monthly utilities/other extras are
separate invoice lines added to rent. Property defaults copy into new leases only.
Changes take effect prospectively; issued invoices keep their amounts. A payment
covering base rent alone may leave the extras unpaid; report the invoice balance.
Advance review shows each month's rent, extras, amount applied and remaining balance.
Unknown metered charges are not prepaid. Do not describe an advance as fully covering
a month unless its complete issued invoice balance is settled.

An initiated, pending, failed or expired checkout is not a recorded payment.
Count only confirmed, non-reversed `billing_payment` records as collections.
Do not manually record an online payment to make a pending checkout appear paid;
that can duplicate a later confirmed receipt.

An invoice payment, provider settlement and withdrawal to a manager are separate
events. A paid invoice does not prove funds reached the manager's account. The
assistant cannot initiate checkout, transfers or withdrawals, inspect bank
details, approve receiving accounts or reconcile provider funds. Direct the user
to the application payment screen for current status. Do not query private
provider tables or invent settlement/withdrawal balances.

