# Squirrel Away · 36 个月财务模型

[三年预测与情景对照](forecast.md) · [演示稿差异与公式](calculations.md) · [年度 CSV](investor-growth-annual.csv) · [月度 CSV](investor-growth-monthly.csv)

英国与欧洲增长情景 `uk_eu_investor_growth` 用于下学期继续建模。金额为英镑，均为课程项目预测。主情景按 SquirrelAway_PDF.pdf 第 17–18 页的价格计算。要复现第 24–25 页的历史财务数字，请在结果中选 `pitch_financials`。采用不同报价的原因见[核对记录](calculations.md)。

## 如何修改

1. 在 [parameters.json](parameters.json) 改动输入。订阅价格在 `product`，通用付费比例在 `growth`，通用预算在 `costs`。其余主情景参数在 `scenarios.uk_eu_investor_growth`。
2. 运行下列命令。Python 3.10 及以上，无需安装第三方库。
3. 在 `results/forecast.md` 检查变化。确认假设后运行 `python3 refresh.py`，更新仓库的三份展示文件。历史基准变化时请注明原因并复核回归测试。

```sh
python3 model.py
python3 -m unittest
```

| 想调整的项目 | 改这里 | 自动重算 |
|---|---|---|
| 非校园获客 | growth.noncampus_by_market | 非校园累计注册、当月新增、月活和自费人数 |
| 高校签约 | campus.portfolio、campus.plans | 高校数、覆盖席位、年合同额、确认收入和交付成本 |
| 雇主合同 | employer.cohorts、pilot、annual_plans | 试点、转化、续约、实收、递延和在服员工 |
| 优惠券 | vouchers.redeemer_share、orders_per_redeemer | 订单、佣金和按单费用 |
| 团队与税 | annual_finance | 工资、成本、税务和现金流 |
| 融资 | fundraising.ask_gbp、allocation | 各项用途、融资后现金、最低余额 |

`results/monthly.csv` 和 `results/annual.csv` 包含全部情景。可用 `python3 model.py --parameters my-inputs.json --out trial` 另存实验。旧的 9 个情景只覆盖部分成本，见[历史情景](scenarios.md)。早期资料与参考链接见[假设登记](assumptions.md)及 [Plum 对标](plum-benchmark.md)。

## 读表提醒

- 使用 `operating_profit_gbp` 查看税前利润，使用 `after_tax_result_gbp` 查看税后利润。`partial_net_gbp` 尚未扣除人员等支出。
- 使用 `cash_balance_gbp` 查看融资前现金，使用 `cash_with_ask_gbp` 查看假设融资到账后的现金。企业回款包含尚未履约的金额。
- 下载目标、注册、月活和自费人数分别列示。模型尚未验证跨渠道用户重叠、转化率、续约率、跨境成本和机构回款周期。
