"""Monthly and annual Squirrel Away financial scenarios, using only the standard library."""
import argparse
import csv
from copy import deepcopy
from math import isclose
import json
from pathlib import Path

from employer import employer_contribution, project_employers

ROOT = Path(__file__).resolve().parent
PRIMARY = "uk_eu_investor_growth"


def ratio(numerator, denominator):
    return numerator / denominator if numerator is not None and denominator else None


def sum_known(values):
    values = list(values)
    return None if None in values else sum(values)


def ai_event_cost(c, event):
    direct = c.get(f"ai_{event}_gbp")
    if direct is not None:
        return direct
    inputs = [c.get(f"{event}_{kind}_tokens") for kind in ("input", "output")]
    rates = [c.get(f"ai_{kind}_gbp_per_million") for kind in ("input", "output")]
    if None in [*inputs, *rates]:
        return None
    return sum(tokens * rate for tokens, rate in zip(inputs, rates)) / 1_000_000


def bank_unit_cost(c, p, tier):
    per_user = c.get("bank_gbp_per_paid_user_month")
    if per_user is not None:
        return per_user
    rate, links = c.get("bank_link_gbp"), c.get(f"{tier}_average_links")
    if links is not None and not 0 <= links <= p[f"{tier}_account_limit"]:
        raise ValueError(f"{tier} average links must be within the tier limit")
    return None if None in (rate, links) else rate * links


def direct_cost(c, p, bank_cost):
    chat, report = ai_event_cost(c, "chat"), ai_event_cost(c, "report")
    return sum_known([bank_cost, c.get("other_paid_user_month_gbp"),
                      None if chat is None else chat * p["monthly_ai_chats"],
                      None if report is None else report * p["weekly_ai_reports"] * 52 / 12])


def tier_total(counts, costs):
    return sum_known(0 if n == 0 else None if cost is None else n * cost
                     for n, cost in zip(counts, costs))


def partnership_drivers(data, month, mau, campus_mau=0, free_mau=None):
    bank = data.get("bank_referrals", {})
    ads = data.get("merchant_ads", {})
    bank_start, ad_start = bank.get("start_month"), ads.get("start_month")
    openings, commission = bank.get("monthly_eligible_openings"), bank.get("gbp_per_eligible_opening")
    noncampus_rate = bank.get("monthly_eligible_openings_per_mau")
    campus_rate = bank.get("monthly_eligible_campus_openings_per_mau", noncampus_rate)
    if openings is not None and (noncampus_rate is not None or campus_rate is not None):
        raise ValueError("Specify bank opening counts or rates, never both")
    if openings is None and None not in (noncampus_rate, campus_rate):
        openings = (mau - campus_mau) * noncampus_rate + campus_mau * campus_rate
    bank_revenue = 0 if bank_start is None or month < bank_start else None
    if bank_revenue is None and openings is not None and commission is not None:
        bank_revenue = openings * commission

    stickiness = ads.get("dau_to_mau")
    fill_rate = ads.get("fill_rate")
    for rate in (stickiness, fill_rate):
        if rate is not None and not 0 <= rate <= 1:
            raise ValueError("DAU/MAU and ad fill rate must lie between zero and one")
    dau = None if stickiness is None else mau * stickiness
    impressions = ads.get("impressions_per_daily_active_user")
    cpm = ads.get("net_cpm_gbp")
    ad_revenue = 0 if ad_start is None or month < ad_start else None
    free_user_impressions = ads.get("impressions_per_monthly_free_user")
    if free_user_impressions is not None and impressions is not None:
        raise ValueError("Choose monthly free-user or daily advertising impressions")
    if ad_revenue is None:
        if free_user_impressions is not None:
            if None not in (free_mau, fill_rate, cpm):
                ad_revenue = free_mau * free_user_impressions * fill_rate * cpm / 1000
        elif None not in (dau, impressions, fill_rate, cpm):
            ad_revenue = dau * (365.25 / 12) * impressions * fill_rate * cpm / 1000
    return dau, bank_revenue, ad_revenue


def commerce_lines(scenario, month, mau, plus_paid):
    v = scenario.get("vouchers")
    h = scenario.get("savings")
    orders = voucher_revenue = savers = balances = savings_revenue = operating_cost = 0
    if v and v.get("start_month") is not None and month >= v["start_month"]:
        if "redeemer_share" in v:
            if "approved_orders_per_mau" in v:
                raise ValueError("Specify voucher drivers or orders per MAU, never both")
            orders = mau * v["redeemer_share"] * v["orders_per_redeemer"]
        else:
            orders = mau * v["approved_orders_per_mau"]
        voucher_revenue = orders * v["average_order_gbp"] * v["net_commission_share"]
        operating_cost = v["monthly_ops_gbp"] + orders * v["cost_per_order_gbp"]
    if h and h.get("start_month") is not None and month >= h["start_month"]:
        savers = plus_paid * h["funded_plus_share"]
        balances = savers * h["average_funded_balance_gbp"]
        savings_revenue = balances * h["annual_net_balance_share"] / 12
        operating_cost += h["monthly_ops_gbp"]
        if month == h["start_month"]:
            operating_cost += h["setup_gbp"]
    return orders, voucher_revenue, savers, balances, savings_revenue, operating_cost


def campus_schedule(campus):
    if not campus or "portfolio" not in campus:
        return campus
    plans = campus["plans"]
    totals = dict(live_schools=[], eligible_students=[], annual_contract_value_gbp=[])
    if totals.keys() & campus.keys():
        raise ValueError("Campus totals must be derived from portfolio only")
    for year in campus["portfolio"]:
        if any(k not in plans or not isinstance(n, int) or n < 0 for k, n in year.items()):
            raise ValueError("Unknown campus plan or invalid school count")
        totals["live_schools"].append(sum(year.values()))
        totals["eligible_students"].append(sum(plans[k]["capacity"] * n for k, n in year.items()))
        totals["annual_contract_value_gbp"].append(sum(plans[k]["gbp"] * n for k, n in year.items()))
    return {**campus, **totals}


def comparison_inputs(data, name):
    """Vary only the named driver while keeping the baseline independent."""
    scenario = deepcopy(data["scenarios"][PRIMARY])
    changes = data["comparisons"][name]
    employer = scenario["employer"]
    if changes.get("exclude_employers"):
        del scenario["employer"]
    if changes.get("use_roadmap_pilots"):
        scenario["campus"]["portfolio"][0]["pilot"] = scenario["roadmap_targets"]["schools"][0]
    if "pilot_gbp" in changes:
        employer["pilot"]["gbp"] = changes["pilot_gbp"]
        employer["annual_plans"]["Growth"]["gbp"] = changes["growth_gbp"]
        employer["annual_plans"]["Enterprise"]["gbp"] = changes["enterprise_gbp"]
    if "discount_gbp" in changes:
        employer["conversion_discount_gbp"] = changes["discount_gbp"]
    return scenario


def simulate(data, name):
    p, g, c = (data[key] for key in ("product", "growth", "costs"))
    s = data["scenarios"][name]
    growth = s.get("growth", {})
    g = {**g, **growth}
    if "noncampus_mau_reference" in growth:
        if "year_end_mau" in growth or "registration_weights" not in g:
            raise ValueError("A reference MAU needs a separate cohort forecast")
        g["year_end_mau"] = growth["noncampus_mau_reference"]
    if "noncampus_by_market" in growth:
        if "year_end_registered" in growth:
            raise ValueError("Use registration breakdown or a total, never both")
        markets = growth["noncampus_by_market"].values()
        if not markets or any(len(v) != len(g["year_end_mau"]) or min(v) < 0 or sorted(v) != v
                              for v in markets):
            raise ValueError("Regional registrations must be cumulative for each year")
        g["year_end_registered"] = [sum(values) for values in zip(*markets)]
    c = {**c, **s.get("costs", {})}
    data = {**data, **{key: {**data.get(key, {}), **s.get(key, {})}
                       for key in ("bank_referrals", "merchant_ads", "vouchers", "savings")}}
    campus = campus_schedule(s.get("campus"))
    employer = s.get("employer")
    finance = s.get("annual_finance")
    contracts = data.get("partnerships", [])
    aliases = {"bank_referral": "bank_referrals", "voucher": "vouchers",
               "university_license": "campus", "university_licence": "campus",
               "university": "campus", "savings_balance_share": "savings",
               "app_open_ads": "merchant_ads", "coupon_commission": "vouchers"}
    driver_starts = {key: data[key].get("start_month")
                     for key in ("bank_referrals", "merchant_ads", "vouchers", "savings")}
    driver_starts["employer"] = min((c["pilot_month"] for c in employer["cohorts"]), default=None) if employer else None
    aliases.update(employer_pilot="employer", employer_licence="employer", employer_license="employer")
    aliases.update(subscriptions="subscription", personal_subscription="subscription",
                   employer_revenue="employer", voucher_commission="vouchers",
                   merchant_ad="merchant_ads", bank_referral_commission="bank_referrals")
    driver_starts["subscription"] = 1
    driver_starts["campus"] = min(campus["launch_months"]) if campus else None
    seen = set()
    for contract in contracts:
        stream = contract["stream"].strip().lower().replace("-", "_").replace(" ", "_")
        stream = aliases.get(stream, stream)
        identity = (stream, contract["start_month"], contract["end_month"],
                    contract["monthly_gbp"], contract.get("contract_id"))
        if identity in seen:
            raise ValueError("Duplicate manual contract. Distinguish contracts with contract_id")
        seen.add(identity)
        start = driver_starts.get(stream)
        if not 1 <= contract["start_month"] <= contract["end_month"]:
            raise ValueError("Invalid manual contract dates")
        if start is not None and contract["end_month"] >= start:
            raise ValueError(f"Manual contract overlaps the modelled revenue stream: {stream}")
    mix = g["plus_paid_mix"]
    shares = list(g["year_end_paid_share"])
    fixed_keys = ("annual_marketing_gbp", "annual_compliance_gbp", "annual_base_hosting_gbp")
    years = len(g["year_end_mau"])
    for series in [g["year_end_registered"], shares, *(c[k] for k in fixed_keys)]:
        if len(series) != years:
            raise ValueError("Annual series must match the MAU horizon")
    if campus and "eligible_students" in campus:
        validate_campus(campus, years)
    if finance:
        if (c.get("cash_opening_gbp") is not None
                and c["cash_opening_gbp"] != finance["cash_opening_gbp"]):
            raise ValueError("Conflicting opening cash balances")
        if c["annual_other_cash_gbp"] is None or None in c["annual_other_cash_gbp"]:
            raise ValueError("Enter explicit other cash costs for the funded scenario")
        funding = s.get("fundraising")
        if funding:
            weights = funding["allocation"]
            if (min(weights.values()) < 0 or not isclose(sum(weights.values()), 1)
                    or funding["ask_gbp"] < 0):
                raise ValueError("Funding allocation must be nonnegative and sum to 100%")
        if finance["tax_payment_lag_months"] < 0 or not isinstance(finance["tax_payment_lag_months"], int):
            raise ValueError("Tax lag must be a nonnegative integer number of months")
        for key, values in finance.items():
            if isinstance(values, list) and len(values) != years:
                raise ValueError(f"{key} must cover the forecast horizon")
    other = c["annual_other_cash_gbp"]
    if other is not None and len(other) != years:
        raise ValueError("Other annual cash costs must match the MAU horizon")
    override = s.get("paid_share_override")
    if override is not None:
        shares = [override] * years
    churn = g["monthly_paid_churn"]
    fee = c["subscription_fee_share"]
    vat = c.get("vat_rate", 0.2)
    for rate in [mix, *shares, churn, fee, vat, data["vouchers"].get("redeemer_share"),
                 data["vouchers"].get("net_commission_share"), data["savings"].get("funded_plus_share"),
                 data["bank_referrals"].get("monthly_eligible_openings_per_mau"),
                 data["bank_referrals"].get("monthly_eligible_campus_openings_per_mau")]:
        if rate is not None and not 0 <= rate <= 1:
            raise ValueError("Rates must lie between zero and one")
    prices = (p["starter_gbp"], s.get("plus_price_override", p["plus_gbp"]))
    net_prices = tuple(price / (1 + vat) for price in prices) if vat is not None else (None, None)
    proxy = s.get("paid_user_month_cost_proxy_gbp")
    if proxy is None:
        if c.get("bank_gbp_per_paid_user_month") is not None and c.get("bank_link_gbp") is not None:
            raise ValueError("Choose per-user or per-link banking costs")
        for event in ("chat", "report"):
            if c.get(f"ai_{event}_gbp") is not None and all(c.get(k) is not None for k in (
                    f"{event}_input_tokens", f"{event}_output_tokens",
                    "ai_input_gbp_per_million", "ai_output_gbp_per_million")):
                raise ValueError(f"Choose direct AI {event} cost or token pricing")
    bank_costs = tuple(bank_unit_cost(c, p, tier) for tier in ("starter", "plus")) if proxy is None else (None, None)
    tier_costs = (proxy, proxy) if proxy is not None else tuple(
        direct_cost(c, p, bank_cost) for bank_cost in bank_costs
    )
    if (finance or employer) and (None in (*bank_costs, *tier_costs, c.get("bank_monthly_minimum_gbp", 0))):
        raise ValueError("Full forecast requires explicit bank and service costs")
    employer_months = project_employers(employer, years * 12, tier_costs[0], bank_costs[0]) if employer else None
    # A scenario proxy covers modeled direct service costs. Selling fees are independent.
    margins = [None if None in (cost, price) else price * (1 - (fee or 0)) - cost
               for price, cost in zip(net_prices, tier_costs)]
    balance = c["cash_opening_gbp"]
    previous_mau = previous_registered = previous_paid = 0
    cumulative_partial = 0
    rows = []
    active_stock = 0
    campus_active = campus_registered = live_schools = 0
    campus_cohorts = []
    campus_eligibility = 0
    campus_contract_value = 0
    weights = g.get("registration_weights")
    if weights is not None:
        if len(weights) != 12 or min(weights) < 0 or sum(weights) <= 0:
            raise ValueError("Registration weights must define 12 nonnegative months")
        if any(not 0 <= g[k] <= 1 for k in ("activation_rate", "monthly_active_churn")):
            raise ValueError("Activation and churn must lie between zero and one")
        weights = [weight / sum(weights) for weight in weights]
    for year, (mau, registered, share) in enumerate(
        zip(g["year_end_mau"], g["year_end_registered"], shares), start=1
    ):
        if registered < previous_registered or (weights is None and not 0 <= mau <= registered):
            raise ValueError("MAU must fit cumulative registrations, which cannot decrease")
        for period in range(1, 13):
            weight = period / 12
            month = (year - 1) * 12 + period
            active = previous_mau + weight * (mau - previous_mau)
            total_registered = previous_registered + weight * (registered - previous_registered)
            if weights is not None:
                new_registrations = (registered - previous_registered) * weights[period - 1]
                total_registered = previous_registered + (registered - previous_registered) * sum(weights[:period])
                active_stock = active_stock * (1 - g["monthly_active_churn"]) + new_registrations * g["activation_rate"]
                active = active_stock
            prior_share = shares[year - 2] if year > 1 else share
            paid_share = prior_share + weight * (share - prior_share)
            paid = active * paid_share
            counts = (paid * (1 - mix), paid * mix)
            license_revenue = campus_cost = campus_upgrades = 0
            campus_active *= 1 - g.get("monthly_active_churn", 0)
            if campus:
                if month == campus["launch_months"][year - 1]:
                    next_schools = campus["live_schools"][year - 1]
                    campus_cost = max(0, next_schools - live_schools) * campus["setup_per_new_school_gbp"]
                    live_schools = next_schools
                    if "eligible_students" in campus:
                        eligible = campus["eligible_students"][year - 1]
                        campus_cohorts.append((month, max(0, eligible - campus_eligibility)))
                        campus_eligibility = eligible
                        campus_contract_value = campus["annual_contract_value_gbp"][year - 1]
                    else:
                        campus_new = live_schools * campus["billed_seats_per_school"] * campus["incremental_registration_share"]
                        campus_registered += campus_new
                        campus_active += campus_new * g["activation_rate"]
                if "eligible_students" in campus:
                    launch_share = campus["average_mau_share"]
                    subsequent_share = (campus["first_year_registration_share"] - launch_share) / 11
                    campus_registered += sum(
                        students * (launch_share if month == launch else subsequent_share)
                        for launch, students in campus_cohorts if month - launch < 12
                    )
                    campus_active = campus_eligibility * launch_share
                    license_revenue = campus_contract_value / 12
                else:
                    license_revenue = live_schools * campus["billed_seats_per_school"] * campus["annual_gbp_per_seat"] / 12
                campus_cost += live_schools * campus["annual_ops_per_school_gbp"] / 12
                campus_upgrades = campus_active * paid_share * mix
            active += campus_active
            total_registered += campus_registered
            subscription_gross = sum(n * price for n, price in zip(counts, prices))
            subscription_gross += campus_upgrades * (prices[1] - prices[0])
            subscription = subscription_gross / (1 + vat) if vat is not None else None
            booked = {}
            for contract in contracts:
                if contract["start_month"] <= month <= contract["end_month"]:
                    stream = contract["stream"]
                    booked[stream] = booked.get(stream, 0) + contract["monthly_gbp"]
            free_noncampus_mau = max(0, active - campus_active - paid)
            dau, bank_referral, ads = partnership_drivers(
                data, month, active, campus_active, free_noncampus_mau
            )
            orders, voucher, savers, balances, savings, commerce_cost = commerce_lines(data, month, active, counts[1] + campus_upgrades)
            partnership = sum_known([sum(booked.values()), bank_referral, ads, voucher, savings, license_revenue])
            employer_row = employer_months[month - 1] if employer_months else {}
            partnership = sum_known([partnership, employer_row.get("employer_revenue_gbp", 0)])
            revenue = sum_known([subscription, partnership])
            service_counts = (counts[0] + campus_active - campus_upgrades, counts[1] + campus_upgrades)
            service = tier_total(service_counts, tier_costs)
            fixed = sum(c[k][year - 1] for k in fixed_keys) / 12
            selling_fee = None if fee is None or subscription is None else subscription * fee
            bank_spend = tier_total(service_counts, bank_costs) if proxy is None else None
            bank_minimum = c.get("bank_monthly_minimum_gbp", 0)
            minimum_top_up = 0
            if proxy is None and bank_minimum != 0:
                minimum_top_up = None if None in (bank_minimum, bank_spend) else max(0, bank_minimum - bank_spend)
            employer_costs = []
            if employer_row:
                employer_row.update(employer_contribution(employer_row, bank_spend, bank_minimum))
                bank_spend += employer_row["employer_bank_usage_gbp"]
                minimum_top_up = max(0, bank_minimum - bank_spend)
                service += employer_row["employer_service_gbp"]
                employer_costs = [employer_row["employer_fixed_budget_gbp"],
                                  employer_row["employer_onboarding_support_gbp"]]
                employer_row.update(
                    employer_ai_gbp=employer_row["employer_service_gbp"] - employer_row["employer_bank_usage_gbp"]
                    - employer_row["employer_active_employees"] * c["other_paid_user_month_gbp"],
                    employer_cloud_and_other_gbp=employer_row["employer_active_employees"] * c["other_paid_user_month_gbp"],
                )
            if finance:
                if None in (revenue, service, minimum_top_up, selling_fee):
                    raise ValueError(f"{name} M{month} requires complete revenue, service and fee inputs")
                commerce_variable = orders * data["vouchers"].get("cost_per_order_gbp", 0)
                employer_row.update(
                    fixed_operating_gbp=fixed + campus_cost + commerce_cost - commerce_variable
                    + employer_row.get("employer_fixed_budget_gbp", 0),
                    variable_operating_gbp=service + minimum_top_up + commerce_variable + selling_fee
                    + employer_row.get("employer_onboarding_support_gbp", 0),
                )
            partial_cost = sum_known([fixed, service, minimum_top_up, commerce_cost,
                                      campus_cost, selling_fee if selling_fee is not None else 0, *employer_costs])
            other_cash = None if other is None else other[year - 1] / 12
            # The complete finance pass adds payroll, filing and tax after annual aggregation.
            total_cost = (sum_known([partial_cost, other_cash])
                          if not finance and selling_fee is not None else None)
            partial_net = revenue - partial_cost if None not in (revenue, partial_cost) else None
            cumulative_partial = sum_known([cumulative_partial, partial_net])
            net = revenue - total_cost if None not in (revenue, total_cost) else None
            balance = sum_known([balance, net])
            new_paid = paid - previous_paid * (1 - churn) if churn is not None else None
            cac = ratio(c[fixed_keys[0]][year - 1] / 12, new_paid) if new_paid and new_paid > 0 else None
            blended_margin = sum_known([margins[0] * (1 - mix) if margins[0] is not None else None,
                                        margins[1] * mix if margins[1] is not None else None])
            rows.append(dict(scenario=name, month=month, year=year, registered=total_registered + employer_row.get("employer_cumulative_registered_employees", 0),
                             mau=active + employer_row.get("employer_active_employees", 0), estimated_dau=dau, paid=paid + campus_upgrades, starter_paid=counts[0], plus_paid=counts[1] + campus_upgrades,
                             market_registered=total_registered, market_mau=active,
                             manual_partnership_gbp=sum(booked.values()),
                             campus_schools=live_schools, campus_mau=campus_active,
                             campus_registered=campus_registered, campus_plus_upgrades=campus_upgrades,
                             university_license_gbp=license_revenue, campus_cost_gbp=campus_cost,
                             subscription_gross_gbp=subscription_gross, subscription_gbp=subscription, partnership_gbp=partnership,
                             bank_referral_gbp=bank_referral, merchant_ads_gbp=ads,
                             voucher_orders=orders, voucher_gbp=voucher, funded_savers=savers,
                             savings_balance_gbp=balances, savings_gbp=savings,
                             commerce_operating_cost_gbp=commerce_cost,
                             revenue_gbp=revenue, fixed_modeled_gbp=fixed, service_gbp=service,
                             selling_fee_gbp=selling_fee, other_cash_gbp=other_cash,
                             bank_usage_gbp=bank_spend, bank_minimum_top_up_gbp=minimum_top_up,
                             noncampus_mau_anchor=mau if period == 12 else None,
                             noncampus_mau_vs_anchor=active - campus_active - mau if period == 12 else None,
                             partial_cost_gbp=partial_cost,
                             partial_net_gbp=partial_net, cumulative_partial_net_gbp=cumulative_partial,
                             total_cost_gbp=total_cost, net_gbp=net, cash_balance_gbp=balance,
                             starter_modeled_margin_gbp=margins[0], plus_modeled_margin_gbp=margins[1],
                             implied_paid_cac_at_target_gbp=cac,
                             modeled_contribution_ltv_gbp=ratio(blended_margin, churn)
                             if blended_margin is not None else None, **employer_row))
            if finance:
                usage = sum(service_counts) + employer_row.get("employer_active_employees", 0)
                other_service = usage * c["other_paid_user_month_gbp"]
                rows[-1].update(
                    b2c_paid_share=paid_share,
                    campus_eligible_students=campus_eligibility,
                    campus_acv_gbp=campus_contract_value,
                    marketing_gbp=c["annual_marketing_gbp"][year - 1] / 12,
                    compliance_gbp=c["annual_compliance_gbp"][year - 1] / 12,
                    base_hosting_gbp=c["annual_base_hosting_gbp"][year - 1] / 12,
                    bank_total_gbp=bank_spend + minimum_top_up,
                    ai_inference_gbp=service - bank_spend - other_service,
                    other_service_gbp=other_service,
                    commerce_variable_gbp=commerce_variable,
                    commerce_fixed_gbp=commerce_cost - commerce_variable,
                    implied_new_paid=new_paid,
                    b2c_net_price_gbp=sum(x * w for x, w in zip(net_prices, (1 - mix, mix))),
                    b2c_unit_contribution_gbp=blended_margin,
                )
            previous_paid = paid
        previous_mau, previous_registered = mau, registered
    if finance:
        apply_monthly_finance(rows, finance, funding)
    return rows


def apply_monthly_finance(rows, finance, funding=None):
    forecasts = list(annualize(rows, finance))
    taxes_due = {year["year"] * 12 + finance["tax_payment_lag_months"]: year["corporation_tax_gbp"]
                 for year in forecasts}
    opening = finance["cash_opening_gbp"]
    cash = opening
    peak_gap = cumulative_profit = cumulative_cost = tax_payable = 0
    operating_break_even = cash_break_even = peak_month = None
    cumulative_pretax = cumulative_revenue = 0
    profit_payback = None
    ask = funding["ask_gbp"] if funding else 0
    funded_low = opening + ask
    for row in rows:
        month, year = row["month"], row["year"]
        annual = forecasts[year - 1]
        payroll = annual["payroll_cost_gbp"] / 12
        setup = annual["incorporation_and_setup_gbp"] if month % 12 == 1 else 0
        filing = annual["confirmation_statement_gbp"] if month % 12 == 1 else 0
        fixed = row["fixed_operating_gbp"] + payroll + setup + filing + (row["other_cash_gbp"] or 0)
        total = fixed + row["variable_operating_gbp"]
        operating_profit = row["revenue_gbp"] - total
        accrued_tax = annual["corporation_tax_gbp"] if month % 12 == 0 else 0
        tax_paid = taxes_due.get(month, 0)
        net_cash = (operating_profit - row.get("employer_revenue_gbp", 0)
                    + row.get("employer_cash_receipts_gbp", 0) - tax_paid)
        cash += net_cash
        if -cash > peak_gap:
            peak_gap, peak_month = -cash, month
        cumulative_profit += operating_profit - accrued_tax
        cumulative_cost += total
        cumulative_revenue += row["revenue_gbp"]
        cumulative_pretax += operating_profit
        funded_low = min(funded_low, cash + ask)
        if profit_payback is None and cumulative_pretax >= 0:
            profit_payback = month
        tax_payable += accrued_tax - tax_paid
        if operating_break_even is None and operating_profit >= 0:
            operating_break_even = month
        if cash_break_even is None and cash >= opening:
            cash_break_even = month
        row.update(
            payroll_cost_gbp=payroll, incorporation_and_setup_gbp=setup, confirmation_statement_gbp=filing,
            fixed_operating_gbp=fixed, total_cost_gbp=total, net_gbp=operating_profit,
            operating_profit_gbp=operating_profit, corporation_tax_gbp=accrued_tax,
            corporation_tax_paid_gbp=tax_paid, corporation_tax_payable_gbp=tax_payable,
            after_tax_result_gbp=operating_profit - accrued_tax,
            cash_flow_gbp=net_cash, cash_balance_gbp=cash,
            peak_funding_required_gbp=peak_gap,
            operating_break_even_month=operating_break_even, cash_payback_month=cash_break_even,
            cumulative_roi=ratio(cumulative_profit, cumulative_cost),
            cumulative_after_tax_roi=ratio(cumulative_profit, cumulative_cost),
            cumulative_pretax_roi=ratio(cumulative_pretax, cumulative_cost),
            cumulative_pretax_result_gbp=cumulative_pretax,
            cumulative_revenue_gbp=cumulative_revenue,
            cumulative_operating_cost_gbp=cumulative_cost,
            pretax_payback_month=profit_payback,
            cash_with_ask_gbp=cash + ask,
            minimum_cash_with_ask_gbp=funded_low,
            peak_funding_month=peak_month,
            cumulative_after_tax_result_gbp=cumulative_profit,
            cash_less_tax_and_deferred_gbp=cash - tax_payable - row.get("employer_deferred_revenue_gbp", 0),
        )
        if "employer_active_employees" in row:
            row["employer_direct_contribution_per_active_employee_gbp"] = ratio(
                row["employer_direct_contribution_gbp"], row["employer_active_employees"])


def validate_campus(campus, years):
    """This cohort model supports one expansion per year and no lost seats."""
    for key in ("live_schools", "eligible_students", "annual_contract_value_gbp", "launch_months"):
        values = campus[key]
        if len(values) != years or min(values) < 0:
            raise ValueError(f"Campus {key} must have a nonnegative value for each year")
        if key in ("live_schools", "eligible_students") and sorted(values) != values:
            raise ValueError(f"Campus {key} cannot decrease in the expansion model")
    for year, month in enumerate(campus["launch_months"]):
        if not isinstance(month, int) or not year * 12 < month <= (year + 1) * 12:
            raise ValueError("Each campus launch must fall in its forecast year")
    if not 0 <= campus["average_mau_share"] <= campus["first_year_registration_share"] <= 1:
        raise ValueError("Campus MAU must fit first-year registrations")


def corporation_tax(profit, finance):
    if profit <= finance["corporation_tax_small_threshold_gbp"]:
        return profit * finance["corporation_tax_small_rate"]
    relief = max(0, finance["corporation_tax_upper_threshold_gbp"] - profit)
    return (profit * finance["corporation_tax_main_rate"]
            - relief * finance["corporation_tax_marginal_fraction"])


def annualize(rows, finance=None):
    sums = ("manual_partnership_gbp", "subscription_gross_gbp", "selling_fee_gbp", "other_cash_gbp", "bank_usage_gbp", "university_license_gbp", "campus_cost_gbp", "voucher_gbp", "savings_gbp", "commerce_operating_cost_gbp", "subscription_gbp", "partnership_gbp", "bank_referral_gbp", "merchant_ads_gbp",
            "revenue_gbp", "fixed_modeled_gbp",
            "service_gbp", "bank_minimum_top_up_gbp", "partial_cost_gbp", "partial_net_gbp", "total_cost_gbp", "net_gbp")
    losses = [0, 0]
    cumulative_after_tax = [0, 0]
    for start in range(0, len(rows), 12):
        months = rows[start:start + 12]
        end = months[-1]
        annual = {key: end[key] for key in ("scenario", "year", "registered", "mau", "paid",
                                           "market_registered", "market_mau", "campus_schools",
                                           "campus_registered", "campus_mau",
                                           "cumulative_partial_net_gbp", "cash_balance_gbp",
                                           "noncampus_mau_anchor", "noncampus_mau_vs_anchor")}
        annual.update({key: sum_known(row[key] for row in months) for key in sums})
        if "employer_revenue_gbp" in end:
            stock = ("employer_active_pilots", "employer_active_clients", "employer_annual_clients",
                     "employer_starter_clients", "employer_growth_clients", "employer_enterprise_clients",
                     "employer_annual_eligible_employees", "employer_eligible_employees",
                     "employer_registered_employees", "employer_cumulative_registered_employees",
                     "employer_active_employees", "employer_cumulative_paid_clients",
                     "employer_arr_standard_gbp", "employer_arr_contracted_gbp", "employer_deferred_revenue_gbp")
            annual.update({key: end[key] for key in stock})
            employer_flows = ("employer_pilots_due_for_conversion", "employer_new_pilots", "employer_new_annual_clients",
                              "employer_pilot_revenue_gbp", "employer_licence_revenue_gbp",
                              "employer_conversion_discount_gbp", "employer_revenue_gbp", "employer_cash_receipts_gbp",
                              "employer_service_gbp", "employer_bank_usage_gbp", "employer_ai_gbp",
                              "employer_cloud_and_other_gbp", "employer_dashboard_gbp", "employer_sales_marketing_gbp",
                              "employer_contracts_privacy_gbp", "employer_fixed_budget_gbp", "employer_onboarding_support_gbp",
                              "employer_incremental_direct_gbp", "employer_direct_contribution_gbp",
                              "employer_operating_contribution_gbp")
            annual.update({key: sum(row[key] for row in months) for key in employer_flows})
            annual["employer_pilot_conversion_rate"] = ratio(annual["employer_new_annual_clients"], annual["employer_pilots_due_for_conversion"])
            annual["employer_sales_cost_per_new_annual_client_gbp"] = ratio(
                annual["employer_sales_marketing_gbp"], annual["employer_new_annual_clients"])
            annual["employer_direct_contribution_per_active_employee_gbp"] = ratio(
                annual["employer_direct_contribution_gbp"], sum(row["employer_active_employees"] for row in months))
        if "b2c_unit_contribution_gbp" in end:
            annual.update({key: end[key] for key in ("campus_eligible_students", "campus_acv_gbp", "b2c_paid_share")})
            for key in ("marketing_gbp", "compliance_gbp", "base_hosting_gbp", "bank_total_gbp",
                        "ai_inference_gbp", "other_service_gbp", "commerce_variable_gbp",
                        "commerce_fixed_gbp", "implied_new_paid"):
                annual[key] = sum_known(row[key] for row in months)
            new_paid = annual["implied_new_paid"]
            cac = ratio(annual["marketing_gbp"], new_paid) if new_paid and new_paid > 0 else None
            margin = end["b2c_unit_contribution_gbp"]
            price = end["b2c_net_price_gbp"]
            ltv = end["modeled_contribution_ltv_gbp"]
            annual.update(b2c_net_price_gbp=price, b2c_unit_contribution_gbp=margin,
                          b2c_variable_cost_gbp=price - margin, b2c_margin_share=ratio(margin, price),
                          b2c_implied_cac_gbp=cac, b2c_contribution_ltv_gbp=ltv,
                          b2c_net_lifetime_contribution_gbp=None if None in (cac, ltv) else ltv - cac)
        if "cash_flow_gbp" in end:
            annual.update({key: sum(row[key] for row in months) for key in (
                "cash_flow_gbp", "operating_profit_gbp", "corporation_tax_paid_gbp",
                "fixed_operating_gbp", "variable_operating_gbp")})
            annual.update({key: end[key] for key in (
                "peak_funding_required_gbp", "peak_funding_month", "cash_less_tax_and_deferred_gbp", "operating_break_even_month", "cash_payback_month",
                "cumulative_revenue_gbp", "cumulative_pretax_result_gbp", "cumulative_operating_cost_gbp",
                "pretax_payback_month", "cash_with_ask_gbp", "minimum_cash_with_ask_gbp",
                "cumulative_pretax_roi", "cumulative_after_tax_roi",
                "corporation_tax_payable_gbp", "cumulative_roi")})
            annual["annual_pretax_roi"] = ratio(annual["operating_profit_gbp"], annual["total_cost_gbp"])
            annual["annual_roi"] = ratio(sum(row["after_tax_result_gbp"] for row in months), annual["total_cost_gbp"])
        cost = annual["partial_cost_gbp"]
        annual["partial_cost_to_revenue"] = ratio(cost, annual["revenue_gbp"]) if cost is not None else None
        if finance is not None:
            year = end["year"] - 1
            headcount = finance["salary_headcount"][year]
            salary = finance["annual_salary_per_person_gbp"][year]
            gross_pay = headcount * salary
            gross_ni = headcount * max(0, salary - finance["employer_ni_threshold_gbp"]) * finance["employer_ni_rate"]
            allowance = min(gross_ni, finance["employment_allowance_gbp"])
            pensionable = max(0, min(salary, finance["pension_upper_gbp"]) - finance["pension_lower_gbp"])
            pension = headcount * pensionable * finance["employer_pension_rate"]
            payroll = gross_pay + gross_ni - allowance + pension
            setup = finance["incorporation_and_setup_gbp"][year]
            filing = finance["confirmation_statement_gbp"][year]
            pretax = sum_known([annual["partial_net_gbp"], -payroll, -setup, -filing])
            if annual["other_cash_gbp"] is not None:
                pretax = sum_known([pretax, -annual["other_cash_gbp"]])
            if "operating_profit_gbp" in annual and not isclose(
                    annual["operating_profit_gbp"], pretax, rel_tol=1e-10, abs_tol=1e-6):
                raise ValueError(f"Year {year + 1} monthly and annual profits differ")
            grant = finance["competitive_grant_upside_gbp"][year]
            annual.update(
                salary_headcount=headcount,
                annual_salary_per_person_gbp=salary,
                weekly_paid_hours=finance["weekly_paid_hours"][year],
                payroll_gross_gbp=gross_pay,
                employer_ni_before_allowance_gbp=gross_ni,
                employment_allowance_gbp=allowance,
                employer_pension_gbp=pension,
                payroll_cost_gbp=payroll,
                incorporation_and_setup_gbp=setup,
                confirmation_statement_gbp=filing,
                pretax_after_payroll_and_setup_gbp=pretax,
                competitive_grant_upside_gbp=grant,
            )
            for i, (grant_amount, suffix) in enumerate(((0, ""), (grant, "_with_grant"))):
                taxable_before_losses = sum_known([pretax, setup, grant_amount])
                taxable = sum_known([taxable_before_losses, None if losses[i] is None else -losses[i]])
                tax = None if taxable is None else corporation_tax(max(0, taxable), finance)
                losses[i] = None if taxable is None else max(0, -taxable)
                after_tax = sum_known([pretax, grant_amount, None if tax is None else -tax])
                cumulative_after_tax[i] = sum_known([cumulative_after_tax[i], after_tax])
                annual[f"tax_losses_carried_forward{suffix}_gbp"] = losses[i]
                annual[f"corporation_tax{suffix}_gbp"] = tax
                annual[f"after_tax_result{suffix}_gbp"] = after_tax
                annual[f"cumulative_after_tax_result{suffix}_gbp"] = cumulative_after_tax[i]
        yield annual


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        fields = dict.fromkeys(key for row in rows for key in row)
        writer = csv.DictWriter(file, fieldnames=list(fields), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: round(v, 6) if isinstance(v, float) else v
                          for k, v in row.items()} for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parameters", type=Path, default=ROOT / "parameters.json")
    parser.add_argument("--out", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    data = json.loads(args.parameters.read_text(encoding="utf-8"))
    monthly, annual = [], []
    for name in data.get("comparisons", {}):
        if name in data["scenarios"]:
            raise ValueError(f"Duplicate scenario: {name}")
        data["scenarios"][name] = comparison_inputs(data, name)
    for name in data["scenarios"]:
        rows = simulate(data, name)
        monthly.extend(rows)
        annual.extend(annualize(rows, data["scenarios"][name].get("annual_finance")))
    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "monthly.csv", monthly)
    write_csv(args.out / "annual.csv", annual)
    if PRIMARY in data["scenarios"] and data["scenarios"][PRIMARY].get("annual_finance"):
        from reporting import export_review
        export_review(args.out, data["scenarios"], monthly, annual, PRIMARY, write_csv)
    print(f"{len(monthly)} monthly and {len(annual)} annual rows in {args.out}")


if __name__ == "__main__":
    main()
