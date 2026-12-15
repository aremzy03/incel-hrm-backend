# Annual leave requires staff confirmation

Annual leave (`LeaveType.code == ANNUAL`) is available only when `confirmation_status` is `CONFIRMED` and `confirmation_date` is set. Sick, casual, maternity, paternity, and custom types are unchanged.

`PENDING`, blank, `NOT_APPLICABLE`, and Confirmed with an empty date are blocked. There is no HR override on reconcile.

This does not change `User.is_confirmed` or `LoanEligibilityService`. `is_confirmed` stays true for any `CONFIRMED` row, including one with no date, so existing confirmed staff without a date remain loan-eligible. For Annual leave they are blocked until HR sets a date.

This year's `LeaveBalance` rows are not rewritten on deploy. The month formula runs when HR confirms someone, changes `confirmation_date`, or when accrual opens a later leave year.

---

## Rule

| Confirmation | Annual leave | Other types |
| --- | --- | --- |
| `CONFIRMED` and `confirmation_date` set | Allowed | Allowed (gender rules unchanged) |
| `CONFIRMED` with no date | Blocked | Allowed |
| `PENDING` | Blocked | Allowed |
| `NOT_APPLICABLE` | Blocked | Allowed |
| blank | Blocked | Allowed |

Match Annual by `LeaveType.code == "ANNUAL"`, not by display name.

The personnel HR write API rejects saving `CONFIRMED` with an empty `confirmation_date` (`UserPersonnelHRWriteSerializer`). `PATCH /employees/{id}/confirm/` and `confirm_staff` already store a date.

Message, same shape as maternity and paternity:

> Annual leave is available only to confirmed staff. Ask HR to confirm your employment, or choose another leave type.

---

## Eligibility and gates

`annual_leave_allowed(employee)` is true only when status is `CONFIRMED` and `confirmation_date` is set. `assert_annual_leave_allowed` raises `ValidationError` `{"leave_type": ...}` for Annual when that is false.

`get_eligible_leave_types` drops Annual when the employee is not allowed, after the gender filters. That covers balance list, new-user balance rows, and accrual. `LeaveTypeViewSet` is not filtered, so HR settings still list Annual.

`assert_annual_leave_allowed` is also called from:

- `_assert_leave_type_usable` (create, patch, and create-and-submit)
- `validate_reconcile_row` (single, bulk, and CSV reconcile)
- `LeaveRequestViewSet.submit`, before submission planning
- `LeaveRequestViewSet.approve`, before the status change and before the balance deduction

An Annual request already in the queue stays pending. Approve fails while the employee is not annual-eligible. Existing balance checks still fail the approval when the request is longer than the new balance. Nothing is auto-cancelled.

---

## Month formula

`confirmed_annual_days(confirmation_date, full_days, year_start, year_end)` in `apps/leave/services.py`:

1. Monthly rate = `full_days / 12`, quantized to two decimal places, half up. 20 days is 1.67. 21 days is 1.75.
2. Count calendar months from the confirmation month through the leave-year end, inclusive. The day inside the month does not matter. A date on or before `year_start`, including any day in that year's first month (any January day when the leave year is a calendar year), is 12 months. A date after `year_end` is 0.
3. Round `rate × months` to the nearest whole day, half up.

Worked examples at 20 days:

| Confirmation date | Months | Calculation | Balance |
| --- | --- | --- | --- |
| On or before the leave-year start, or any day in January | 12 | 1.67 × 12 = 20.04 | 20 |
| 15 March | 10 | 1.67 × 10 = 16.70 | 17 |
| 1 February or 14 February | 11 | 1.67 × 11 = 18.37 | 18 |
| 23 June | 7 | 1.67 × 7 = 11.69 | 12 |
| 23 July | 6 | 1.67 × 6 = 10.02 | 10 |
| 23 December | 1 | 1.67 × 1 = 1.67 | 2 |
| After the leave year ends | 0 | — | 0 |

`full_days` is the Annual policy for the leave year being credited. A confirmation date inside that year uses the policy in force on that date, so until the next leave-year start the rate is still 1.75 (21 / 12). A confirmation on or before the year start uses the policy in force on the year start. After the successor policy begins, that is 20 and the rate is 1.67. The formula does not use `date_joined`, `prorate_new_joiners`, or `accrued_to_date`.

The result replaces that year's Annual allocation. It is not topped up to the full year later in the same year. `allocated_days` is never reduced below `used_days + pending_days`. Carry-forward, if any legacy amount is already on the row, stays separate and is not increased.

---

## Grant, accrual, and carry-forward

`grant_annual_entitlement_on_confirmation(employee)` writes the current leave year's Annual `allocated_days` through the balance ledger (`ADJUST` / `HR_ADJUST`). It does not save `User`.

Hooked from `post_save` on `User` in `apps/leave/signals.py`:

- Skip `created=True`. Users created already confirmed get their opening Annual balance from `create_leave_balances_on_user_create`, which uses `confirmed_annual_days` instead of the raw full entitlement.
- If `update_fields` is set and includes neither `confirmation_status` nor `confirmation_date`, skip.
- Run only when the saved status is `CONFIRMED` and either the previous status was not `CONFIRMED` or `confirmation_date` changed.
- The same date on an already confirmed user does not change the balance.
- Do not call the grant from each HR endpoint. The signal covers the personnel form, `EmployeeConfirmView`, `confirm_staff`, and Django admin.

Unconfirmed staff get no Annual credit. Accrual and rollover cap Annual at `confirmed_annual_days`, not `accrue_for_year`. The next leave year is exactly the full entitlement (20 after the successor policy) when `confirmation_date` is on or before that year's start, otherwise the month figure.

Annual never carries unused days forward, even if a policy flag is still on. Rollover skips carry-forward for Annual and expires unused Annual days. The policy serializer rejects `carry_forward=True` on an Annual policy. Other leave types still follow their own policy.

---

## Default entitlement: 21 until the next leave year, then 20

Do not edit migrations `0002` or `0014`. Data migration `0024_annual_confirmation_entitlement` (run time, not a hardcoded 1 January):

- Sets Annual `LeaveType.default_days` to 20.
- For each **active** Annual policy whose `annual_entitlement` is still 21: keeps it `ACTIVE`, sets `effective_to` to the day before the next leave-year start (from `LeaveSettings` / the same boundary as `leave_year_start_date`), and creates an `ACTIVE` successor at 20 with `version` one higher, `effective_from` that start, and `effective_to` null. Assignments are copied onto the successor with the same scope and the new window, and the source assignment is closed at the day before that start.
- Policies whose entitlement is not 21 do not get a 20 successor.
- Sets `carry_forward` false on every Annual policy.
- Does not update `LeaveBalance` rows. Someone who already has 21 days keeps 21 until a confirmation grant or the next year's accrual replaces that year's allocation.

`publish_leave_policy` is not used. It would archive the 21-day policy immediately.

Until that next leave-year start, `get_annual_entitlement` for Annual stays 21. On that start date it is 20. A non-21 Annual policy is left as HR set it.

---

## Frontend

Apply and reconciliation hide Annual unless the **employee being recorded** is `CONFIRMED` and has a confirmation date. While personnel is loading, do not offer Annual. Other leave types stay available. Settings, history, and the approvals queue keep Annual visible. In-flight requests are not removed.

---

## Out of scope

- Clawing back Annual days already allocated to people who are still unconfirmed. Those rows stay. They are hidden from the balance API until the person is confirmed with a date, and they do not grow.
- Rewriting this year's Annual balances from 21 to 20 on deploy.
- Changing `User.is_confirmed`, loan eligibility, or any leave type other than Annual.
- Using `date_of_employment` or `date_joined` to size Annual leave.
- Auto-cancelling in-flight Annual requests.
