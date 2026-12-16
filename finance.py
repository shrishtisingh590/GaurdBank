# Interest and EMI maths for fixed deposits and loans.
# Kept separate from the web code so it is easy to read and test on its own.
# All money is Decimal and rounded to 2 places at the end.

from decimal import Decimal, ROUND_HALF_UP

PAISE = Decimal("0.01")


def money(value):
    # round to 2 decimal places, the way money is stored
    return Decimal(value).quantize(PAISE, rounding=ROUND_HALF_UP)


def simple_interest(principal, annual_rate, months):
    # interest = P * r * t, with r as a fraction per year and t in years
    rate = Decimal(annual_rate) / Decimal("100")
    years = Decimal(months) / Decimal("12")
    interest = Decimal(principal) * rate * years
    return money(interest)


def compound_maturity(principal, annual_rate, months, times_per_year=4):
    # A = P * (1 + r/n) ^ (n*t). We compound every quarter (n = 4).
    # Done as a loop so the maths stays in Decimal and is easy to follow.
    rate_per_period = Decimal(annual_rate) / Decimal("100") / Decimal(times_per_year)
    periods = months * times_per_year // 12
    amount = Decimal(principal)
    for _ in range(periods):
        amount = amount * (Decimal("1") + rate_per_period)
    return money(amount)


def maturity_amount(principal, annual_rate, months, interest_type):
    if interest_type == "COMPOUND":
        return compound_maturity(principal, annual_rate, months)
    return money(Decimal(principal) + simple_interest(principal, annual_rate, months))


def emi(principal, annual_rate, months):
    # EMI = P * r * (1+r)^n / ((1+r)^n - 1), r = monthly rate, n = number of months
    principal = Decimal(principal)
    r = Decimal(annual_rate) / Decimal("100") / Decimal("12")
    if r == 0:
        return money(principal / Decimal(months))
    factor = (Decimal("1") + r) ** months
    return money(principal * r * factor / (factor - Decimal("1")))


def emi_schedule(principal, annual_rate, months):
    # Returns one row per month: (emi_no, amount, principal_part, interest_part, balance_after).
    # The last row is adjusted so the balance ends exactly at zero.
    r = Decimal(annual_rate) / Decimal("100") / Decimal("12")
    instalment = emi(principal, annual_rate, months)
    balance = Decimal(principal)
    rows = []
    for n in range(1, months + 1):
        interest_part = money(balance * r)
        if n == months:
            # clear whatever is left on the final instalment
            principal_part = balance
            amount = money(principal_part + interest_part)
        else:
            principal_part = money(instalment - interest_part)
            amount = instalment
        balance = money(balance - principal_part)
        rows.append((n, amount, principal_part, interest_part, balance))
    return rows
