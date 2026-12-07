# Order execution safety contract

`POST /api/v1/orders` accepts only the server-issued `approvalId`. The
immutable `OrderApproval` snapshot, including the selected account and order
parameters, is the only source used for the broker request.

The Java execution path is deliberately split into three boundaries:

1. A database transaction locks the approved approval, rechecks expiry, and
   creates the unique execution row in `EXECUTING` state.
2. The KIS HTTP request runs after that transaction has committed.
3. A second database transaction records `SUBMITTED`, `REJECTED`, or
   `UNKNOWN` while locking the execution row.

Before the KIS request, the service refreshes the token outside the order
transaction, acquires the per-user session-level PostgreSQL advisory lock,
and revalidates that the reserved account is still connected to the same user,
account id, and trading environment. Account connect/disconnect and other
credential operations use the same coordination domain. The KIS request is
therefore made only while that user operation lock is held, with no order
execution JPA transaction open.

`SUBMITTED` means that KIS accepted the order request; it does not mean that
the order has filled. Explicit business rejection is `REJECTED`. A timeout,
connection failure, server error, or otherwise ambiguous response is
`UNKNOWN`, and the execution is never automatically submitted again.
HTTP 408 (`Request Timeout`) is treated as ambiguous and is also recorded as
`UNKNOWN`; it is never downgraded to a deterministic rejection.

`order_executions.account_id` is an immutable historical snapshot and is
intentionally not a foreign key. Disconnecting the current account may delete
the live `accounts` row while retaining its execution history.

The unique `order_executions.approval_id` constraint and row locks make a
single approval idempotent inside this service. Existing terminal executions,
including `UNKNOWN`, are returned without another KIS call.

There is an unavoidable crash window after `EXECUTING` commits and before the
second transaction records the KIS result. A restart must not retry an
`EXECUTING` row automatically: the request may already have reached KIS.
Reconciliation of that state is deferred to a later order-management change.
