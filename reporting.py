"""Generate the review and cross-check the forecast from independent components."""
from math import isclose



def reconcile(rows, opening):
    """Check every month, including the bridge between accrued profit and cash."""
    cash = opening
    deferred = payable = profit = 0
    for r in rows:
        def check(field, expected):
            if not isclose(r[field], expected, rel_tol=1e-10, abs_tol=1e-6):
                raise ValueError(f"{r['scenario']} M{r['month']} {field}: {r[field]} != {expected}")

        def total(*keys):
            return sum(r[k + "_gbp"] for k in keys)

        check("paid", r["starter_paid"] + r["plus_paid"])
        check("registered", r["market_registered"] + r.get("employer_cumulative_registered_employees", 0))
        check("mau", r["market_mau"] + r.get("employer_active_employees", 0))
        if not 0 <= r["paid"] <= r["market_mau"] <= r["market_registered"] or r["mau"] > r["registered"]:
            raise ValueError(f"Invalid user funnel at month {r['month']}")
        employer = r.get("employer_revenue_gbp", 0)
        receipts = r.get("employer_cash_receipts_gbp", 0)
        if "employer_revenue_gbp" in r:
            check("employer_revenue_gbp", total("employer_pilot_revenue", "employer_licence_revenue")
                  - r["employer_conversion_discount_gbp"])
            deferred += receipts - employer
            check("employer_deferred_revenue_gbp", deferred)
        check("revenue_gbp", total("subscription", "manual_partnership", "university_license",
                                  "voucher", "savings", "bank_referral", "merchant_ads") + employer)
        check("fixed_operating_gbp", total("marketing", "compliance", "base_hosting", "campus_cost",
              "commerce_fixed", "payroll_cost", "incorporation_and_setup", "confirmation_statement",
              "other_cash") + r.get("employer_fixed_budget_gbp", 0))
        check("variable_operating_gbp", total("bank_total", "ai_inference", "other_service",
              "selling_fee", "commerce_variable") + r.get("employer_onboarding_support_gbp", 0))
        check("total_cost_gbp", total("fixed_operating", "variable_operating"))
        check("operating_profit_gbp", r["revenue_gbp"] - r["total_cost_gbp"])
        profit += r["operating_profit_gbp"] - r["corporation_tax_gbp"]
        payable += r["corporation_tax_gbp"] - r["corporation_tax_paid_gbp"]
        cash += r["cash_flow_gbp"]
        check("corporation_tax_payable_gbp", payable)
        check("cash_balance_gbp", cash)
        check("cash_balance_gbp", opening + profit + deferred + payable)


METRICS = [
    ("年末注册（含雇主历史注册）", "registered", ",.0f"),
    ("年末月活", "mau", ",.0f"),
    ("年末自费用户（含校园升级）", "paid", ",.0f"),
    ("合作高校", "campus_schools", "d"),
    ("在服雇主（含试点）", "employer_active_clients", "d"),
    ("个人订阅和升级", "subscription_gbp"),
    ("高校授权", "university_license_gbp"),
    ("雇主确认收入", "employer_revenue_gbp"),
    ("银行开户返佣", "bank_referral_gbp"),
    ("优惠券佣金", "voucher_gbp"),
    ("广告", "merchant_ads_gbp"),
    ("储蓄分成", "savings_gbp"),
    ("其他手工合同", "manual_partnership_gbp"),
    ("**收入**", "revenue_gbp"),
    ("固定成本（含人员）", "fixed_operating_gbp"),
    ("可变成本", "variable_operating_gbp"),
    ("**经营成本**", "total_cost_gbp"),
    ("**税前利润**", "operating_profit_gbp"),
    ("公司税计提", "corporation_tax_gbp"),
    ("税后利润", "after_tax_result_gbp"),
    ("累计税前 ROI", "cumulative_pretax_roi", ".1%"),
    ("累计税后 ROI", "cumulative_after_tax_roi", ".1%"),
    ("雇主实收", "employer_cash_receipts_gbp"),
    ("雇主期末递延收入", "employer_deferred_revenue_gbp"),
    ("期末应付税款", "corporation_tax_payable_gbp"),
    ("融资前净现金流", "cash_flow_gbp"),
    ("融资前期末现金", "cash_balance_gbp"),
    ("假设融资到账的期末现金", "cash_with_ask_gbp"),
    ("截至年末最低融资需求", "peak_funding_required_gbp"),
]


def export_review(out, scenarios, monthly, annual, primary, write_csv):
    inputs = scenarios[primary]
    rows = [r for r in monthly if r["scenario"] == primary]
    years = [r for r in annual if r["scenario"] == primary]
    for name in dict.fromkeys(r["scenario"] for r in annual if "cash_flow_gbp" in r):
        scenario_rows = [r for r in monthly if r["scenario"] == name]
        opening = scenarios[name]["annual_finance"]["cash_opening_gbp"]
        reconcile(scenario_rows, opening)
    write_csv(out / "investor-growth-monthly.csv", rows)
    write_csv(out / "investor-growth-annual.csv", years)
    lines = ["# Squirrel Away · 财务预测", "",
             "金额为英镑。人数为期末预期值，金额按未舍入数据汇总。基准采用定价页的雇主报价。", "",
             "| 指标 | 第一年 | 第二年 | 第三年 |", "|---|---:|---:|---:|"]
    for label, key, *fmt in METRICS:
        values = [format(y.get(key, 0), fmt[0] if fmt else ",.2f") for y in years]
        lines.append("| " + " | ".join([label, *values]) + " |")
    lines.extend(["", "## 同一成本口径下的情景对照", "",
                  "旧报价用于复现演示稿财务页。其他情景各自只改变一个条件。", "",
                  "| 情景 | 首年收入 | 次年收入 | 第三年收入 | 第三年税前利润 | 峰值缺口 | 现金回正月 |",
                  "|---|---:|---:|---:|---:|---:|---:|"])
    labels = {primary: "价目表基准", "pitch_financials": "财务页旧报价",
              "roadmap_one_school": "首年仅一校", "no_employers": "不开展雇主业务",
              "no_conversion_discount": "取消首签折扣"}
    for name, label in labels.items():
        series = [y for y in annual if y["scenario"] == name]
        if not series:
            continue
        last = series[-1]
        amounts = [y["revenue_gbp"] for y in series]
        amounts.extend([last["operating_profit_gbp"], last["peak_funding_required_gbp"]])
        payback = last["cash_payback_month"] or "未达到"
        lines.append(f"| {label} | " + " | ".join(f"{v:,.2f}" for v in amounts) + f" | {payback} |")
    first, last = years[0], years[-1]
    lines.extend(["", "## 盈亏平衡", "",
                  "| 首次单月盈利或持平 | 累计税前利润回正 | 融资前现金回到期初 |",
                  "|---:|---:|---:|",
                  "| " + " | ".join(str(last[k] or "未达到") for k in (
                      "operating_break_even_month", "pretax_payback_month", "cash_payback_month")) + " |",
                  "", "## 订阅单位经济", "",
                  f"首年每付费用户月净价 £{first['b2c_net_price_gbp']:.2f}，"
                  f"可变成本 £{first['b2c_variable_cost_gbp']:.2f}，"
                  f"贡献 £{first['b2c_unit_contribution_gbp']:.2f}，贡献率 {first['b2c_margin_share']:.1%}。"])
    if first["b2c_net_lifetime_contribution_gbp"] is not None:
        lines.extend(["", f"按首年反推 CAC £{first['b2c_implied_cac_gbp']:.2f}，"
                      f"终身贡献 £{first['b2c_contribution_ltv_gbp']:.2f}，"
                      f"扣除 CAC 后 £{first['b2c_net_lifetime_contribution_gbp']:.2f}。先计算再舍入。"])
    if inputs.get("fundraising"):
        funding = inputs["fundraising"]
        ask = funding["ask_gbp"]
        low = last["minimum_cash_with_ask_gbp"]
        allocation = funding["allocation"]
        buffer = ask * allocation["safety_buffer"]
        below = next((r["month"] for r in rows if r["cash_with_ask_gbp"] < 0), None)
        lines.extend(["", "## 融资与现金", "",
                      f"假设期初收到 £{ask:,.0f}，最低余额 £{low:,.2f}。"
                      f"比计划安全储备 £{buffer:,.0f} {'少' if low < buffer else '多'} £{abs(low - buffer):,.2f}。"
                      f"融资前峰值缺口出现在第 {last['peak_funding_month'] or '—'} 月。", "",
                      f"演示稿目标为 {funding['runway_target_months']} 个月。"
                      + (f"第 {below} 月首次出现负余额。" if below else f"预测期 {len(rows)} 个月内没有负余额。"),
                      "", "以下为资金用途计划，未再次扣作经营成本。", "",
                      "| 用途 | 比例 | 金额 |", "|---|---:|---:|"])
        purposes = dict(safety_buffer="安全储备", campus_pilots="校园试点", growth="增长",
                        product_and_banking="产品与银行接入", compliance="合规")
        for key, share in allocation.items():
            lines.append(f"| {purposes.get(key, key)} | {share:.0%} | £{ask * share:,.0f} |")
    targets = inputs.get("roadmap_targets")
    if targets:
        lines.extend(["", "## 目标与预测", "",
                      "下载和注册统计的事件不同。下载目标不进入注册或收入公式。", "",
                      "| 年份 | 下载目标 | 高校目标 | 高校预测 | 雇主目标 | 在服雇主预测 |",
                      "|---|---:|---:|---:|---:|---:|"])
        for i, y in enumerate(years):
            lines.append(f"| Y{i+1} | {targets['downloads'][i]:,} | {targets['schools'][i]} | "
                         f"{y['campus_schools']} | {targets['employers'][i]} | {y.get('employer_active_clients', 0)} |")
        target = targets["year_one_active"]
        lines.extend(["", f"首年月活目标 {target:,}，按 {first['b2c_paid_share']:.0%} 得到"
                      f" {target * first['b2c_paid_share']:,.0f} 名付费用户。"
                      f"模型预计月活 {first['mau']:,.0f}，含校园升级的自费用户 {first['paid']:,.0f}。"])
    (out / "forecast.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
