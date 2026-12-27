import copy
import json
import unittest
import subprocess
import sys
from tempfile import TemporaryDirectory
from pathlib import Path

from model import PRIMARY, ROOT, ai_event_cost, annualize, comparison_inputs, simulate
from reporting import reconcile


class FinancialModelTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "parameters.json").read_text())
        self.costs = self.data["costs"]

    def test_bank_minimum_offsets_connection_usage(self):
        self.costs.update(bank_gbp_per_paid_user_month=None,
                          bank_link_gbp=.5, starter_average_links=1,
                          plus_average_links=2, bank_monthly_minimum_gbp=100)
        rows = simulate(self.data, "quoted_costs")
        self.assertAlmostEqual(rows[0]["bank_minimum_top_up_gbp"], 91.25)
        self.assertAlmostEqual(rows[11]["bank_usage_gbp"], 105)
        self.assertEqual(rows[11]["bank_minimum_top_up_gbp"], 0)
        self.costs["bank_monthly_minimum_gbp"] = None
        self.assertIsNone(simulate(self.data, "quoted_costs")[11]["bank_minimum_top_up_gbp"])
        self.costs.update(bank_link_gbp=None, bank_monthly_minimum_gbp=100)
        self.assertIsNone(simulate(self.data, "quoted_costs")[11]["bank_minimum_top_up_gbp"])

    def test_vat_and_fees_reconcile(self):
        self.costs["annual_other_cash_gbp"] = [1200, 1200, 1200]
        row = next(annualize(simulate(self.data, "uk_campus_licensing")))
        self.assertAlmostEqual(row["subscription_gbp"], row["subscription_gross_gbp"] / 1.2)
        self.assertAlmostEqual(row["selling_fee_gbp"], row["subscription_gbp"] * .15)
        components = ("fixed_modeled_gbp", "service_gbp", "bank_minimum_top_up_gbp",
                      "commerce_operating_cost_gbp", "campus_cost_gbp", "selling_fee_gbp")
        self.assertAlmostEqual(row["partial_cost_gbp"], sum(row[key] for key in components))
        self.assertAlmostEqual(row["total_cost_gbp"], row["partial_cost_gbp"] + 1200)

    def test_duplicate_stream_and_optional_contracts(self):
        self.data.pop("partnerships", None)
        self.assertEqual(len(simulate(self.data, "uk_campus_licensing")), 36)
        self.data["partnerships"] = [dict(stream="bank-referral", start_month=13,
                                          end_month=14, monthly_gbp=100)]
        with self.assertRaisesRegex(ValueError, "overlaps"):
            simulate(self.data, "uk_campus_licensing")

    def test_token_fallback_and_baseline_voucher_config(self):
        self.costs.pop("ai_chat_gbp")
        self.costs.update(chat_input_tokens=1000, chat_output_tokens=500,
                          ai_input_gbp_per_million=1, ai_output_gbp_per_million=2)
        self.assertAlmostEqual(ai_event_cost(self.costs, "chat"), .002)
        self.data["vouchers"] = copy.deepcopy(self.data["scenarios"]["uk_campus_licensing"]["vouchers"])
        self.assertGreater(simulate(self.data, "base_draft")[9]["voucher_gbp"], 0)

    def test_investor_growth_uses_published_prices(self):
        name = "uk_eu_investor_growth"
        inputs = self.data["scenarios"][name]
        monthly = simulate(self.data, name)
        annual = list(annualize(monthly, inputs["annual_finance"]))
        expected = (
            (25000, 3, 6000, 0, 22192.66, 22374.38, -58087.32, -58087.32),
            (90225, 8, 81000, 14325.86, 170915.15, 68621.63, 16285.12, 41285.12),
            (302025, 14, 288000, 51412.66, 641695.64, 219162.88, 257496.32, 251246.32),
        )
        fields = ("registered", "university_license_gbp", "bank_referral_gbp",
                  "revenue_gbp", "partial_cost_gbp", "after_tax_result_gbp",
                  "after_tax_result_with_grant_gbp")
        for i, (row, (registered, schools, *amounts)) in enumerate(zip(annual, expected)):
            end = monthly[(i + 1) * 12 - 1]
            self.assertEqual(end["campus_schools"], schools)
            self.assertAlmostEqual(end["market_registered"] - end["campus_registered"], sum(
                series[i] for series in inputs["growth"]["noncampus_by_market"].values()
            ))
            self.assertEqual(tuple(round(row[field], 2) for field in fields), (registered, *amounts))

        for row in monthly:
            month = row["month"]
            noncampus_mau = row["market_mau"] - row["campus_mau"]
            noncampus_paid = row["paid"] - row["campus_plus_upgrades"]
            campus_upgrade = row["campus_plus_upgrades"]
            self.assertAlmostEqual(row["merchant_ads_gbp"], (noncampus_mau - noncampus_paid)
                                   * 4 * .6 * 3 / 1000 if month >= 10 else 0)
            self.assertAlmostEqual(row["bank_referral_gbp"], (noncampus_mau * .003
                                   + row["campus_mau"] * .004) * 20 if month >= 13 else 0)
            self.assertAlmostEqual(row["subscription_gross_gbp"], row["starter_paid"] * 3.99
                                   + (row["plus_paid"] - campus_upgrade) * 7.99 + campus_upgrade * 4)
            self.assertAlmostEqual(row["bank_usage_gbp"] + row["bank_minimum_top_up_gbp"],
                                   max(250, (noncampus_paid + row["campus_mau"] + row["employer_active_employees"]) * .25))
            self.assertAlmostEqual(row["revenue_gbp"], sum(row[key] for key in (
                "subscription_gbp", "university_license_gbp", "voucher_gbp",
                "merchant_ads_gbp", "bank_referral_gbp", "savings_gbp", "employer_revenue_gbp",
            )))

    def test_employer_cash_accrual_renewal_and_cost_reconciliation(self):
        name = "uk_eu_investor_growth"
        months = simulate(self.data, name)
        for month, row in enumerate(months, 1):
            self.assertAlmostEqual(row["employer_deferred_revenue_gbp"], sum(
                x["employer_cash_receipts_gbp"] - x["employer_revenue_gbp"] for x in months[:month]))
            self.assertAlmostEqual(row["total_cost_gbp"], row["fixed_operating_gbp"] + row["variable_operating_gbp"])
            self.assertAlmostEqual(row["cash_flow_gbp"], row["operating_profit_gbp"] +
                                   row["employer_cash_receipts_gbp"] - row["employer_revenue_gbp"] -
                                   row["corporation_tax_paid_gbp"])
        self.assertEqual(months[17]["employer_cash_receipts_gbp"], 900)
        self.assertEqual(months[17]["employer_pilot_revenue_gbp"], 300)
        self.assertEqual(months[20]["employer_cash_receipts_gbp"], 4000)
        self.assertEqual(months[32]["employer_cash_receipts_gbp"], 14650)
        self.assertEqual(months[35]["employer_arr_standard_gbp"], 66000)
        self.assertEqual(months[35]["employer_arr_contracted_gbp"], 62000)
        self.assertEqual(months[35]["employer_annual_eligible_employees"], 5500)
        self.assertEqual(months[35]["employer_active_employees"], 550)
        self.assertEqual(months[35]["operating_break_even_month"], 14)
        self.assertEqual(months[35]["cash_payback_month"], 27)
        self.assertAlmostEqual(months[35]["peak_funding_required_gbp"], 63336.443498, places=5)


    def project(self, name=PRIMARY):
        if name != PRIMARY:
            self.data["scenarios"][name] = comparison_inputs(self.data, name)
        rows = simulate(self.data, name)
        finance = self.data["scenarios"][name]["annual_finance"]
        reconcile(rows, finance["cash_opening_gbp"])
        years = list(annualize(rows, finance))
        for year in years:
            self.assertAlmostEqual(year["operating_profit_gbp"], year["pretax_after_payroll_and_setup_gbp"])
        return rows, years

    def test_financial_slide_reproduction_at_previous_prices(self):
        rows, years = self.project("pitch_financials")
        self.assertEqual([round(y["revenue_gbp"], 2) for y in years], [22192.66, 172715.15, 647583.14])
        self.assertEqual([round(y["operating_profit_gbp"], 2) for y in years], [-58087.32, 18085.12, 335481.86])
        self.assertEqual([round(y["after_tax_result_gbp"], 2) for y in years], [-58087.32, 18085.12, 261461.95])
        self.assertEqual(round(rows[-1]["cumulative_pretax_roi"], 3), .540)
        self.assertEqual(round(rows[-1]["cumulative_after_tax_roi"], 3), .405)
        self.assertEqual(self.data["scenarios"][PRIMARY]["employer"]["pilot"]["gbp"], 900)

    def test_unit_economics_first_year_breakdown_and_milestones(self):
        rows, years = self.project()
        first = years[0]
        for field, value in dict(b2c_net_price_gbp=4.66, b2c_variable_cost_gbp=1.13,
                                 b2c_unit_contribution_gbp=3.53, b2c_net_lifetime_contribution_gbp=31.63,
                                 b2c_implied_cac_gbp=12.43, bank_total_gbp=3000).items():
            self.assertEqual(round(first[field], 2), value)
        self.assertEqual(round(100 * first["b2c_margin_share"], 1), 75.7)
        self.assertEqual(round(first["ai_inference_gbp"]), 136)
        self.assertEqual(round(first["other_service_gbp"]), 593)
        self.assertEqual(round(first["mau"]), 8541)
        self.assertEqual(round(years[-1]["paid"]), 5336)
        self.assertEqual(rows[-1]["peak_funding_month"], 13)
        self.assertEqual(rows[-1]["pretax_payback_month"], 27)
        self.assertAlmostEqual(rows[-1]["minimum_cash_with_ask_gbp"], 36663.556502, places=5)
        self.assertEqual(years[1]["employer_active_clients"], 3)
        self.assertEqual(years[1]["employer_annual_clients"], 2)
        self.assertEqual(years[1]["employer_pilot_conversion_rate"], 1)
        self.assertEqual(years[2]["employer_pilot_conversion_rate"], 8 / 13)

    def test_single_school_propagates_to_seats_income_and_peak(self):
        rows, years = self.project("roadmap_one_school")
        self.assertEqual(years[0]["campus_schools"], 1)
        self.assertEqual(years[0]["campus_eligible_students"], 1000)
        self.assertEqual(years[0]["university_license_gbp"], 2000)
        self.assertEqual(years[1]["campus_cost_gbp"], 19000)
        self.assertAlmostEqual(rows[-1]["peak_funding_required_gbp"], 66548.70, places=2)

    def test_usage_changes_flow_from_one_driver(self):
        scenario = self.data["scenarios"][PRIMARY]
        scenario["growth"]["noncampus_by_market"]["eu"][2] += 100
        scenario["employer"]["cohorts"][0]["extra_seats"] = 10
        scenario["vouchers"]["redeemer_share"] = 0
        rows, years = self.project()
        self.assertAlmostEqual(rows[-1]["registered"], 302128)
        self.assertEqual(rows[20]["employer_cash_receipts_gbp"], 4070)
        self.assertEqual(rows[-1]["employer_arr_standard_gbp"], 66070)
        self.assertEqual(years[0]["voucher_gbp"], 0)

    def test_no_employer_still_pays_staff_and_tax(self):
        rows, years = self.project("no_employers")
        self.assertAlmostEqual(years[0]["payroll_cost_gbp"], 57305.6)
        self.assertGreater(years[-1]["corporation_tax_gbp"], 0)
        self.assertEqual(round(rows[-1]["cash_balance_gbp"], 2), 263841.71)
        self.assertNotIn("employer_revenue_gbp", rows[-1])

    def test_duplicates_and_inconsistent_inputs_are_rejected(self):
        for group, key, value in [
            ("campus", "live_schools", [1, 2, 3]),
            ("campus", "launch_months", [10, 12, 25]),
            ("campus", "average_mau_share", .5),
            ("growth", "year_end_registered", [100, 200, 300]),
            ("vouchers", "approved_orders_per_mau", .25),
            ("bank_referrals", "monthly_eligible_openings", 20),
            ("merchant_ads", "impressions_per_daily_active_user", 2),
            ("costs", "cash_opening_gbp", 1),
            ("fundraising", "allocation", {"safety_buffer": .8}),
        ]:
            with self.subTest(group=group, key=key):
                data = copy.deepcopy(self.data)
                data["scenarios"][PRIMARY][group][key] = value
                with self.assertRaises(ValueError):
                    simulate(data, PRIMARY)

    def test_opening_cash_grant_and_payable_do_not_duplicate(self):
        finance = self.data["scenarios"][PRIMARY]["annual_finance"]
        finance["cash_opening_gbp"] = 5000
        finance["tax_payment_lag_months"] = 0
        rows, years = self.project()
        self.assertAlmostEqual(rows[-1]["corporation_tax_payable_gbp"], 0)
        self.assertAlmostEqual(rows[-1]["peak_funding_required_gbp"], 58336.443498, places=5)
        self.assertAlmostEqual(years[1]["after_tax_result_with_grant_gbp"] - years[1]["after_tax_result_gbp"], 25000)
        self.assertAlmostEqual(years[-1]["cash_less_tax_and_deferred_gbp"],
                               5000 + years[-1]["cumulative_after_tax_result_gbp"])

    def test_reconciliation_identifies_corrupted_month(self):
        rows = simulate(self.data, PRIMARY)
        rows[11]["variable_operating_gbp"] += rows[11]["bank_usage_gbp"]
        with self.assertRaisesRegex(ValueError, "M12 variable_operating"):
            reconcile(rows, 0)


    def test_snapshot_files_match_model(self):
        with TemporaryDirectory() as work:
            subprocess.run([sys.executable, str(ROOT / "model.py"), "--out", work],
                           stdout=subprocess.PIPE, check=True)
            for file in ("forecast.md", "investor-growth-annual.csv", "investor-growth-monthly.csv"):
                with self.subTest(file=file):
                    self.assertTrue((Path(work) / file).read_bytes() == (ROOT / file).read_bytes(),
                                    f"Stale {file}. Run python3 refresh.py and review the changes")

    def test_manual_income_and_duplicate_contract(self):
        contract = dict(stream="cosmetics", start_month=4, end_month=4, monthly_gbp=100)
        self.data["partnerships"] = [contract]
        _, years = self.project()
        self.assertEqual(round(years[0]["revenue_gbp"], 2), 22292.66)
        self.data["partnerships"].append(contract.copy())
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            simulate(self.data, PRIMARY)

    def test_ai_and_bank_costs_have_one_basis(self):
        for key in ("ai_chat_gbp", "bank_link_gbp"):
            with self.subTest(key=key):
                data = copy.deepcopy(self.data)
                data["scenarios"][PRIMARY]["costs"][key] = .1
                with self.assertRaisesRegex(ValueError, "Choose"):
                    simulate(data, PRIMARY)


if __name__ == "__main__":
    unittest.main()
