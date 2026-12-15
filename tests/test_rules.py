"""规则抽取的单元测试：用与 ego / cua 证据同格式的片段，锁住读数与校验行为。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "collector"))
import rules  # noqa: E402


def snap(*lines: str) -> str:
    return "URL: https://example.test\nTITLE: t\n\nroot\n" + "\n".join(f"  {l}" for l in lines)


class RulesTest(unittest.TestCase):
    def test_openrouter_reads_money(self):
        got = rules.rule_openrouter(snap('text "Total available credits: $35.88"'))
        self.assertEqual(got["value"], 35.88)
        self.assertEqual(got["unit"], "美元")

    def test_workbuddy_skips_label_sentence(self):
        text = snap('text "剩余积分"', 'text "123.45"', 'text "/"', 'text "905"')
        got = rules.rule_workbuddy(text)
        self.assertEqual(got["value"], 123.45)
        self.assertEqual(got["unit"], "积分")

    def test_workbuddy_reads_new_available_label(self):
        """2026-12 改版：卡片写成「可用积分 21,000 / 48,000」，只认旧标签会全轮空转。"""
        text = snap(
            'text "可用积分"',
            'button "可用积分说明"',
            'text "21,000"',
            'text "/"',
            'text "48,000"',
        )
        got = rules.rule_workbuddy(text)
        self.assertIsNotNone(got)
        self.assertEqual(got["value"], 21000)
        self.assertIn("可用积分", got["note"])
        self.assertIn("21,000", got["quote"].replace("21000", "21,000"))

    def test_fish_reads_plan_alongside_balance(self):
        """余额从 8,000 跳到 120,000 是升级到 Plus，套餐卡就在同一页，不能只读余额。"""
        text = snap(
            'text "剩余120,000积分"',
            'text "当前套餐"',
            'button "升级"',
            'text "Plus"',
            'text "按月"',
        )
        got = rules.rule_fish(text)
        self.assertEqual(got["value"], 120000)
        self.assertEqual(got["plan"], "Plus · 按月")

    def test_fish_without_plan_card_still_reads_balance(self):
        got = rules.rule_fish(snap('text "剩余8,000积分"'))
        self.assertEqual(got["value"], 8000)
        self.assertNotIn("plan", got)

    def test_devin_negative_balance(self):
        text = snap('text "Remaining balance"', 'text "-$2.50"')
        got = rules.rule_devin(text)
        self.assertEqual(got["value"], -2.50)

    def test_deepseek_strips_yuan(self):
        text = snap('text "充值余额"', 'text "去设置"', 'text "¥1.99"')
        got = rules.rule_deepseek(text)
        self.assertEqual(got["value"], 1.99)
        self.assertEqual(got["unit"], "元")

    def test_jimeng_wan_multiplier(self):
        text = snap('text "积分余额"', 'text "1.2万"')
        got = rules.rule_jimeng(text)
        self.assertEqual(got["value"], 12000)

    def test_bilibili_without_balance_is_not_verified(self):
        text = snap('text "年度大会员"', 'text "2026.12.08 到期"')
        got = rules.rule_bilibili(text)
        self.assertIsNone(got["value"])
        self.assertIn("到期日", got["not_verified"])

    def test_gemini_percent(self):
        # 账本统一记「剩余」（与 OpenAI / Codex 对齐），页面写「已使用 0%」→ 剩余 100%。
        got = rules.rule_gemini(snap('text "已使用 0%"'))
        self.assertEqual(got["value"], 100.0)
        self.assertEqual(got["unit"], "百分比")

    def test_sanity_rejects_unit_mismatch(self):
        ok, why = rules.sanity({"unit": "积分"}, {"value": 0.0, "unit": "元"})
        self.assertFalse(ok)
        self.assertIn("单位不一致", why)

    def test_sanity_accepts_alias(self):
        ok, _ = rules.sanity({"unit": "大积分"}, {"value": 100.0, "unit": "积分"})
        self.assertTrue(ok)

    def test_sanity_rejects_percent_out_of_range(self):
        ok, why = rules.sanity({"unit": "百分比"}, {"value": 140.0, "unit": "百分比"})
        self.assertFalse(ok)

    def test_libtv_does_not_glue_two_identical_balances(self):
        """LibTV 页面上同一个余额印在两处（按钮 + 正文），拼起来会变成天文数字。"""
        text = snap(
            'text "会员中心"',
            'button [ref=402, loc=role:button[name="12,345"]]',
            'text "12,345"',
        )
        got = rules.rule_libtv(text)
        self.assertEqual(got["value"], 12345.0)
        self.assertIn("12,345", got["quote"])

    def test_number_run_seals_complete_numbers(self):
        """碎片串要能拼，但完整数字不能接下一个完整数字。"""
        self.assertEqual(rules._parse_number_run(["$", "1", "1", ".", "0", "0"], 0)[0], 11.0)
        self.assertEqual(rules._parse_number_run(["-", "2", ".", "5", "0"], 0)[0], -2.50)
        self.assertEqual(rules._parse_number_run(["12,345", "12,345"], 0)[0], 12345.0)
        self.assertEqual(rules._parse_number_run(["12345", "12345"], 0)[0], 12345.0)
        self.assertEqual(rules._parse_number_run(["8,000"], 0)[0], 8000.0)



    def test_jimeng_cli_complete_batches(self):
        text = "可用积分: 1000\n批次: 1000 @ 2027-12-31T00:00:00Z\n会员: maestro @ 2028-12-31T00:00:00Z\n"
        got = rules.rule_jimeng(text)
        self.assertEqual(got["value"], 1000)
        self.assertEqual(got["unit"], "积分")
        self.assertEqual(len(got["credit_batches"]), 1)
        self.assertEqual(got["credit_batches"][0]["value"], 1000)
        self.assertEqual(got["credit_batches"][0]["expires_at"], "2027-12-31T00:00:00Z")
        self.assertEqual(got["renewal"]["kind"], "membership")

    def test_devin_weekly_quota_resets_in_hours(self):
        text = snap(
            'text "Current plan"',
            'text "Max"',
            'text "Weekly quota"',
            'text "99% used"',
            'text "Resets in 2 hours"',
            'text "Remaining balance"',
            'text "-$2.50"',
        )
        got = rules.rule_devin(text)
        self.assertEqual(got["value"], 1.0)
        self.assertEqual(got["unit"], "百分比")
        self.assertEqual(got["usage_windows"][0]["used_percent"], 99.0)
        self.assertEqual(got["usage_windows"][0]["reset_label"], "Resets in 2 hours")
        self.assertIn("Resets in 2 hours", got["note"])
        self.assertEqual(got["plan"], "Devin Max")


    def test_grok_desktop_weekly_and_extra_credits(self):
        """13:00 用量与账单页：每周用量 75% 已用、9 小时后重置、额外积分 $10.25。"""
        text = snap(
            'AXHeading "用量与账单"',
            'AXStaticText = "Ultra"',
            'AXStaticText = "每周用量"',
            'AXStaticText = "75%"',
            'AXStaticText = "已用"',
            'AXLevelIndicator (每周用量：75% 已用)',
            'AXStaticText = "9 小时后重置"',
            'AXHeading "额外用量"',
            'AXStaticText = "额度"',
            'AXStaticText = "剩余"',
            'AXStaticText = "$10.25"',
            'AXStaticText = "额度将在两年后过期"',
            'AXButton "购买额度"',
            'AXStaticText = "每月额外用量"',
            'AXStaticText = "$8.40"',
            'AXStaticText = "每月额外用量限额"',
            'AXStaticText = "$1.00"',
            'AXStaticText = "（占每周上限） · 1月1日 – 1月8日"',
        )
        got = rules.rule_grok(text)
        self.assertEqual(got["value"], 25.0)
        self.assertEqual(got["unit"], "百分比")
        self.assertEqual(got["usage_windows"][0]["used_percent"], 75.0)
        self.assertIn("9 小时后重置", got["usage_windows"][0]["reset_label"])
        self.assertIn("$10.25", got["note"])
        self.assertNotIn("$8.40", got["note"])
        self.assertNotIn("$1.00", got["note"])
        self.assertEqual(got["plan"], "Ultra")
        self.assertEqual(got["renewal"]["kind"], "refresh")

    def test_grok_web_english_dashboard(self):
        """grok.com/dashboard 英文页：周用量 0.1% 已用、额外积分、绝对重置日。"""
        text = snap(
            'text "Usage"',
            'text "My plan"',
            'text "Ultra"',
            'text "Weekly usage limit"',
            'text "0.1% used"',
            'text "Resets on January 15, 2027, 9:56 PM PST"',
            'text "Additional usage"',
            'text "Credits"',
            'text "Remaining $10.25"',
            'button "Buy credits"',
            'text "Monthly additional usage $8.40"',
        )
        got = rules.rule_grok(text)
        self.assertEqual(got["value"], 99.9)
        self.assertEqual(got["usage_windows"][0]["used_percent"], 0.1)
        self.assertIn("$10.25", got["note"])
        self.assertNotIn("$8.40", got["note"])
        self.assertIn("2027-01-16 13:56", got["usage_windows"][0]["reset_label"])
        self.assertIn("北京时间", got["usage_windows"][0]["reset_label"])
        self.assertEqual(got["plan"], "Ultra")

    def test_grok_web_overview_split_percent_and_credit_balance(self):
        """grok.com/dashboard：1 和 % 拆开，钱包是 Credit balance $10.25。"""
        text = snap(
            'heading "Welcome, Demo."',
            'text "Your plan ends on Dec 31, 2027"',
            'text "Ultra"',
            'text "Canceling"',
            'text "1"',
            'text "%"',
            'text "of weekly included usage"',
            'text "Resets Jan 15"',
            'meter "Weekly included usage"',
            'list_item "Grok Bot 1%"',
            'text "Additional usage"',
            'button "Buy credits"',
            'text "$8.40"',
            'text "of $1"',
            'text "Resets Nov 30"',
            'text "Credit balance"',
            'text "$10.25"',
            'image "Credits breakdown. Purchased credits: $10.25"',
        )
        got = rules.rule_grok(text)
        self.assertEqual(got["value"], 99.0)
        self.assertEqual(got["usage_windows"][0]["used_percent"], 1.0)
        self.assertIn("Resets Jan 15", got["usage_windows"][0]["reset_label"])
        self.assertIn("$10.25", got["note"])
        self.assertNotIn("$8.40", got["note"])
        self.assertEqual(got["plan"], "Ultra")
        self.assertEqual(got["renewal"]["kind"], "membership")
        self.assertIn("Dec 31, 2027", got["renewal"]["label"])

    def test_openai_monthly_desktop_not_permission_10_percent(self):
        """桌面「每月使用限额 剩余 100%」，不要把「不超过 10%」读成余额。"""
        text = snap(
            'AXHeading "使用情况"',
            'AXStaticText = "ChatGPT 免费版"',
            'AXStaticText = "每月使用限额"',
            'AXStaticText = "28天13小时 后重置"',
            'AXStaticText = "剩余 100%"',
            'AXProgressIndicator "本月剩余用量"',
            'AXStaticText = "仅当你在对话中明确请求重置，且当前限额的剩余用量不超过 10% 时，才允许助手使用重置次数。"',
        )
        got = rules.rule_openai(text)
        self.assertEqual(got["value"], 100.0)
        self.assertEqual(got["unit"], "百分比")
        self.assertEqual(got["usage_windows"][0]["name"], "每月使用限额")
        self.assertEqual(got["usage_windows"][0]["used_percent"], 0.0)
        self.assertIn("28天13小时 后重置", got["usage_windows"][0]["reset_label"])
        self.assertIn("ChatGPT 免费版", got["plan"])

    def test_openai_ignores_permission_text_alone(self):
        text = snap(
            'text "允许助手使用用量重置次数"',
            'text "仅当你在对话中明确请求重置，且当前限额的剩余用量不超过 10% 时，才允许助手使用重置次数。"',
        )
        self.assertIsNone(rules.rule_openai(text))

    def test_openai_web_five_hour_and_weekly(self):
        """网页用量页同时有 5 小时和每周限额时，主余额取每周剩余。"""
        text = snap(
            'text "Settings"',
            'text "Usage"',
            'text "5-hour limit"',
            'text "62% remaining"',
            'text "Resets in 2 hours"',
            'text "Weekly limit"',
            'text "41% remaining"',
            'text "Resets in 5 days"',
            'text "ChatGPT Plus"',
        )
        got = rules.rule_openai(text)
        self.assertEqual(got["value"], 41.0)
        names = [w["name"] for w in got["usage_windows"]]
        self.assertEqual(names[0], "每周限额")
        self.assertIn("5 小时限额", names)
        weekly = got["usage_windows"][0]
        self.assertEqual(weekly["used_percent"], 59.0)
        self.assertIn("Resets in 5 days", weekly["reset_label"])
        five = next(w for w in got["usage_windows"] if w["name"] == "5 小时限额")
        self.assertEqual(five["used_percent"], 38.0)
        self.assertIn("ChatGPT Plus", got["plan"])

    def test_openai_web_monthly_with_gmt_clock(self):
        """chatgpt.com/settings/usage 页面样本：剩余 75%，重置钟点写在无障碍名称里。"""
        text = snap(
            'text "使用情况"',
            'text "ChatGPT 免费版"',
            'text "每月使用限额"',
            'container "2026年12月20日星期日 GMT-8 22:05:07"',
            'text "21天23小时后重置"',
            'text "剩余 75%"',
            'container "本月剩余用量"',
            'text "仅当你在对话中明确请求重置，且当前限额的剩余用量不超过 10% 时，才允许助手使用重置次数。"',
        )
        got = rules.rule_openai(text)
        self.assertEqual(got["value"], 75.0)
        self.assertEqual(got["usage_windows"][0]["used_percent"], 25.0)
        self.assertEqual(got["usage_windows"][0]["reset_label"], "2026-12-21 14:05（北京时间）")
        self.assertEqual(got["plan"], "ChatGPT 免费版")


    def test_grok_split_nodes_reads_remaining_not_used(self):
        """grok.com/dashboard 把用量拆成三个节点：100 / % / used。

        这是真事故：旧正则一条都不命中，落到模型兜底，模型读对了
        「已用 100%」却写进余额字段，总览就成了「还剩 100%」——
        而页面上明明挂着 "You've hit your usage limits"。
        账本全库的百分比口径都是「剩余」，规则必须自己换算。
        """
        got = rules.rule_grok(
            snap(
                'text "100"',
                'text "%"',
                'text "used"',
                'text "Resets Dec 5"',
                'meter "Weekly included usage"',
                'list_item "Grok Bot 100%"',
                'text "Additional usage"',
            )
        )
        self.assertEqual(got["value"], 0.0)
        self.assertEqual(got["unit"], "百分比")
        self.assertEqual(got["usage_windows"][0]["used_percent"], 100.0)

    def test_grok_remaining_phrasing_kept(self):
        """同一版式写 remaining 时不能再翻转一次。"""
        got = rules.rule_grok(
            snap(
                'text "18"',
                'text "%"',
                'text "remaining"',
                'text "Resets Dec 5"',
                'meter "Weekly included usage"',
            )
        )
        self.assertEqual(got["value"], 18.0)


class SubscriptionTest(unittest.TestCase):
    """订阅时间：日期本身好读，难的是分清「续费日」和「到期日」。"""

    def test_devin_renews_is_not_expiry(self):
        got = rules.extract(
            {"id": "devin-pro"},
            snap(
                'text "Current plan"', 'text "Max"',
                'text "Weekly quota"', 'text "37% used"', 'text "Resets in 4 days"',
                'text "Renews on December 24, 2026"',
            ),
        )
        self.assertEqual(got["renewal"]["semantics"], "renews")
        self.assertEqual(got["renewal"]["at"][:10], "2026-12-24")
        # 页面写 Renews on，本身就是会再扣一次，不是要人去手动续。
        self.assertIs(got["auto_renew"], True)

    def test_google_renewal_date(self):
        got = rules.parse_subscription(
            snap('anchor "Google One Google AI Pro (5 TB) 续订日期：2026年12月25日"')
        )
        self.assertEqual(got["semantics"], "renews")
        self.assertEqual(got["at"][:10], "2026-12-25")

    def test_google_plan_name_after_upgrade(self):
        """Pro → Ultra 的档位只写在订阅页。读不到档位，月费就永远按旧价算。"""
        page = snap(
            'anchor [ref=10, loc=role:link[name="Google One Google AI Ultra (20 TB) 续订日期：2028年5月10日"]]',
            'text "Google One"',
            'text "Google AI Ultra (20 TB)"',
            'text "续订日期：2028年5月10日"',
        )
        self.assertEqual(rules.parse_subscription_plan(page), "Google AI Ultra (20 TB)")

    def test_google_plan_name_pro_still_read(self):
        page = snap('text "Google AI Pro"', 'text "续订日期：2026年12月25日"')
        self.assertEqual(rules.parse_subscription_plan(page), "Google AI Pro")

    def test_plan_name_missing_is_none(self):
        """页面上没写档位时返回 None——不许拿旧档位硬顶。"""
        self.assertIsNone(rules.parse_subscription_plan(snap('text "订阅"', 'text "续订日期：2028年5月10日"')))

    def test_workbuddy_label_noise_stripped(self):
        got = rules.extract(
            {"id": "workbuddy"},
            snap(
                'text "剩余积分"', 'text "12,345.25"',
                'text "Buddy One VIP"', 'text "连续包月"', 'text "关闭自动续费"',
                'text "到期时间"', 'text "2027/01/01 07:03:32"',
                'text "· 到期自动续费"',
            ),
        )
        # 快照节点名不能进 label，否则界面上会出现「到期时间"\n text "2027…」。
        self.assertNotIn("text", got["renewal"]["label"])
        self.assertEqual(got["renewal"]["at"][:10], "2027-01-01")
        self.assertEqual(got["renewal"]["semantics"], "renews")

    def test_jimeng_member_grant_needs_current_match(self):
        from datetime import datetime
        now = datetime.fromisoformat('2025-05-15T12:00:00+08:00')
        grant = ['2025-05-01 08:30','2025-06-01 08:30',12500]
        sample = dict(total=6275,remaining=6250,gift=25,recharge=0,grants=[grant])
        out = rules.jimeng_credits(sample, now)
        self.assertEqual(out['value'],6275)
        self.assertEqual(out['subscription_quota']['remaining'],6250)
        self.assertEqual(out['subscription_quota']['total'],12500)
        for grants in ([],[grant, grant],[[*grant[:2],6000]],[[*grant[:2],True]]):
            self.assertNotIn('subscription_quota', rules.jimeng_credits(dict(sample, grants=grants),now))
        self.assertNotIn('subscription_quota', rules.jimeng_credits(sample, now.replace(year=2026)))
        self.assertIsNone(rules.jimeng_credits(dict(sample,gift=24),now))

    def test_jimeng_packages_independent_of_grant_history(self):
        from datetime import datetime
        now = datetime.fromisoformat('2025-05-15T15:00:00+08:00')
        until, tonight = '2025-06-01 08:30', '2025-05-15 23:59'
        packages = {'remaining': [[6250, until]], 'gift': [[25, tonight]]}
        sample = dict(total=6275, remaining=6250, gift=25, recharge=0, packages=packages, grants=[])
        out = rules.jimeng_credits(sample, now)
        self.assertNotIn('subscription_quota', out)
        self.assertEqual([(q['bucket'],q['value']) for q in out['credit_batches']], [('赠送积分',25),('订阅积分',6250)])
        self.assertEqual(out['credit_batches'][0]['expires_at'], '2025-05-15T23:59:00+08:00')
        sample['grants'] = [['2025-05-01 08:30',until,12500]]
        self.assertEqual(rules.jimeng_credits(sample,now)['subscription_quota']['remaining'],6250)
        for bad in ([[26,tonight]], [[25,'invalid']], [[True,tonight]], [[25,tonight],None], [[25,'2025-05-14 23:59']]):
            packages['gift'] = bad
            self.assertEqual([q['bucket'] for q in rules.jimeng_credits(sample,now)['credit_batches']], ['订阅积分'])
        packages['gift'] = [[1,tonight],[24,'2025-05-16 23:59']]
        self.assertEqual(len(rules.jimeng_credits(sample,now)['credit_batches']),3)
        packages['remaining'] = [[6250,tonight]]
        self.assertNotIn('subscription_quota', rules.jimeng_credits(sample,now))

    def test_libtv_subscription_excludes_free_topups_and_model_cards(self):
        import json
        attr = dict(usablePower=10500,totalPower=12000,freeUsablePower=500,rechargeUsablePower=0,
                    exPowerSummary={'list':[{'sourceName':'模型卡','usablePower':750}]})
        def parse():
            return rules.rule_libtv(snap('text "会员订阅积分"','text "2099/03/10 00:00 重置"') + '\nAPI-RESPONSE: ' +
                json.dumps(dict(code=0,data=dict(attr=attr,effective=True,name='至尊版VIP-10000积分 连续包年'))))
        r = parse()
        self.assertEqual(r['value'],11250)
        self.assertEqual(r['subscription_quota']['total'],10000)
        self.assertEqual(r['subscription_quota']['remaining'],10000)
        attr['rechargeUsablePower']=100
        self.assertEqual(parse()['subscription_quota']['remaining'],9900)
        del attr['freeUsablePower']
        self.assertNotIn('subscription_quota', parse())

    def test_libtv_api_buckets(self):
        payload = (
            '{"code":0,"data":{"name":"至尊版VIP-12000积分 连续包年","startTime":"2025-04-02",'
            '"endTime":"2026-04-02","effective":true,"attr":{"usablePower":300,"totalPower":12000,'
            '"exPowerSummary":{"totalPower":5000,"usablePower":3000,'
            '"list":[{"sourceName":"模型卡Seedance 2.5 3000积分","usablePower":3000}]}}}}'
        )
        got = rules.extract(
            {"id": "libtv-vip"},
            snap('text "3,300"') + "\nAPI-RESPONSE: " + payload + "\n",
        )
        self.assertEqual(got["value"], 3300.0)
        self.assertEqual(len(got["credit_batches"]), 2)
        self.assertEqual(got["renewal"]["at"][:10], "2026-04-02")

    def test_libtv_api_logged_out(self):
        # 登录态过期时接口回 401：不能当成分桶 0，要退回页面规则。
        got = rules.extract(
            {"id": "libtv-vip"},
            snap('text "会员中心"', 'text "3,300"') + '\nAPI-RESPONSE: {"code":401,"msg":"未登录"}\n',
        )
        self.assertEqual(got["value"], 3300.0)
        self.assertNotIn("credit_batches", got)





if __name__ == "__main__":
    unittest.main()
