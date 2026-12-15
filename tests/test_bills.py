# -*- coding: utf-8 -*-
"""账单解析回归：钱从哪个月出去、算订阅还是充值，都在这层定死。"""
import sys
import json
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "collector"))

import collect  # noqa: E402


class BillParseTest(unittest.TestCase):
    def parse(self, rows, **cfg):
        return collect.parse_bill_rows(rows, {"url": "test", **cfg}, "2025-09-05T16:00:00+08:00")

    def test_workbuddy_upgrade_keeps_both_payments(self):
        """跨月升级要保留两笔付款。"""
        rows = [
            ["描述", "类型", "金额", "日期", "状态", "订单号", "时长", "数量"],
            ["套餐赠送积分", "购买", "0.00 CNY", "2025-06-04 12:00:00", "已完成", "00000000000000000000001", "1 个月", "1"],
            ["高级版订阅", "退费", "0.00 CNY", "2025-06-04 12:00:00", "已完成", "1", "-", "1"],
            ["Buddy One VIP订阅", "购买", "90.00 CNY", "2025-06-04 12:00:00", "已完成", "2", "1 个月", "1"],
            ["高级版订阅", "购买", "30.00 CNY", "2025-05-12 12:00:00", "已完成", "3", "1 个月", "1"],
        ]
        got = self.parse(rows)
        self.assertEqual([p["amount"] for p in got], [30.0, 90.0])
        self.assertEqual([p["paid_at"][:10] for p in got], ["2025-05-12", "2025-06-04"])
        self.assertTrue(all(p["cycle"] == "monthly" for p in got))

    def test_zero_amount_and_refund_are_skipped(self):
        rows = [
            ["平台奖励积分", "购买", "0.00 CNY", "2025-07-02 10:00:00", "已完成", "1", "1 个月", "1"],
            ["高级版订阅", "退费", "30.00 CNY", "2025-06-04 12:00:00", "已完成", "2", "-", "1"],
        ]
        self.assertEqual(self.parse(rows), [])

    def test_libtv_year_card_and_topup_are_different_kinds(self):
        """升级单名字里带「积分」，但它是会员年费；Seedance 才是充值包。"""
        rows = [
            ["交易时间", "商品名称", "订单编号", "交易金额", "交易状态", "操作"],
            ["2025/03/05", "【由豪华版VIP 12个月升级】至尊版VIP-12000积分 连续包年",
             "ORD_TEST_004", "¥85.75", "成功", "开票"],
            ["2025/03/05", "Seedance 2.5 3000积分", "ORD_TEST_005", "¥25.00", "成功", "开票"],
            ["2025/02/06", "豪华版VIP 12个月", "ORD_TEST_006", "¥600.00", "成功", "下载"],
        ]
        got = self.parse(rows)
        self.assertEqual([p["amount"] for p in got], [600.0, 85.75, 25.0])
        kinds = {p["plan"]: p["kind"] for p in got}
        self.assertEqual(kinds["豪华版VIP 12个月"], "subscription")
        self.assertEqual(kinds["Seedance 2.5 3000积分"], "topup")
        self.assertTrue(all(p["cycle"] == "yearly" for p in got[:2]))

    def test_grok_english_date_sgd_and_unpaid(self):
        rows = [
            ["Date", "Type", "Reference", "Status", "Amount", "Actions"],
            ["Sep 4, 2025\nLatest", "Subscription", "TEST-REF", "Paid", "SGD\u00a032.50", ""],
            ["Aug 5, 2025", "Credits top-up", "DEMO", "Paid", "$20.00", ""],
            ["Jul 1, 2025", "Subscription", "TEST-REF", "Unpaid", "$20.00", "Pay"],
        ]
        got = self.parse(rows, id='grok-bot-ultra')
        self.assertEqual(len(got), 2)
        sgd = next(p for p in got if p["currency"] == "SGD")
        self.assertEqual(sgd["amount"], 32.50)
        self.assertEqual(sgd["paid_at"][:10], "2025-09-04")
        self.assertEqual(sgd["kind"], "subscription")
        self.assertEqual([p["kind"] for p in got if p["currency"] == "USD"], ["topup"])

    def test_min_amount_filters_integration_charges(self):
        """Devin 发票把 $20 的集成费和 $155.25 的 Max 混在一张表里。"""
        rows = [
            ["Date", "Status", "Amount"],
            ["Oct 2, 2025", "Paid", "$155.25"],
            ["Oct 2, 2025", "Paid", "$20.00"],
        ]
        got = self.parse(rows, id='devin-pro', minAmount=100)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["amount"], 155.25)

    def test_requires_confirmed_payment(self):
        prefix = ['测试订阅', '购买', '50.00 CNY', '2025-09-04 23:00:00']
        for status in ['待付款', '支付失败', '已退款', '退款中', '待支付', '已取消', 'Pending',
                       'Unpaid', 'Cancelled', 'Failed', 'Refunded', 'Void', '未知', '']:
            with self.subTest(status=status):
                self.assertFalse(self.parse([prefix + [status, '1 个月']], id='workbuddy'))
        self.assertFalse(self.parse([prefix]))
        self.assertFalse(self.parse([prefix + ['未确认', 'Paid']], id='workbuddy'))
        self.assertFalse(self.parse([prefix + ['已完成', '部分退款']]))
        for status in ['已完成', '已支付', '成功', 'Paid', 'PAID', '支付成功']:
            self.assertEqual(len(self.parse([prefix + [status]], id='workbuddy')), 1)

    def test_no_negative_credit_or_bad_number(self):
        for amount in ['-10 CNY', '¥-10', 'USD -10.00', '¥0', 'USD 10,99', '$10 CAD', '￥10 USD']:
            self.assertFalse(self.parse([['2025-09-04', 'Paid', amount]]), amount)
        for kind in ['退款', 'Refund', 'Credit note', '贷项', '奖励', '退费']:
            self.assertFalse(self.parse([['2025-09-04', 'Paid', kind, '100 CNY']]), kind)
        self.assertFalse(self.parse([['2025-09-04', 'Paid', '$123,456']]))
        self.assertEqual(self.parse([['2025-09-04', 'Paid', 'US$1,250.50']])[0]['amount'], 1250.50)

    def test_scoped_bills_require_product_and_currency(self):
        for aid, plan in [('openai-pending', 'ChatGPT Pro'), ('antigravity', 'Google AI Ultra (20 TB)')]:
            rows = [[name, '2025-09-04', 'Paid', value, 'monthly'] for name, value in [
                (plan, '$102,990'), ('YouTube Premium', 'USD 10'), ('Google One 100 GB', 'USD 5'),
                (plan + ' Credits', 'USD 20'), (plan, 'SGD 29.99')]]
            got = self.parse(rows, id=aid)
            self.assertEqual([(p['amount'], p['currency'], p['cycle']) for p in got], [(29.99, 'SGD', 'monthly')])
            self.assertFalse(self.parse([[plan, '2025-09-04', 'Paid', 'USD 19', 'USD 20']], id=aid))
            self.assertFalse(self.parse([[plan, '2025-09-04', 'Paid', 'USD 19', '2025-09-05']], id=aid))
            annual = self.parse([[plan, '2026年12月1日', '已付款', 'USD 120', 'Annual']], id=aid)
            self.assertEqual(annual[0]['cycle'], 'yearly')

    def test_confirmed_refund_preserves_audit_and_does_not_revive(self):
        cfg = {'id': 'workbuddy', 'url': 'https://www.codebuddy.cn/profile/billing'}
        row = ['高级版订阅', '购买', '120 CNY', '2026-04-08', '已完成', '00000000000000000000002']
        item = {}
        pays = collect.parse_bill_rows([row], cfg, 'before')
        collect.merge_payments(item, pays, 'before')
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'workbuddy.rows.json'
            for status in ('退款中', '部分退款', '已取消', '未知'):
                path.write_text(json.dumps([row[:4]+[status,row[5]]]))
                self.assertEqual(collect.read_bill_pages([cfg], Path(d), 'after'), [])
            path.write_text(json.dumps([row[:4]+['已退款',row[5]]]))
            result = collect.read_bill_pages([cfg], Path(d), 'after')[0]
        self.assertFalse(result['payments'])
        self.assertFalse(collect.merge_payments(item, [], 'after', [dict(result['refunds'][0],source='other')]))
        self.assertFalse(collect.merge_payments(item, [], 'after'))
        self.assertTrue(collect.merge_payments(item, [], 'after', result['refunds']))
        self.assertFalse(collect.merge_payments(item, pays, 'later'))
        self.assertEqual(len(item['payments']), 1)
        self.assertEqual(item['payments'][0]['type'], 'refund')
        self.assertEqual(item['payments'][0]['amount'], 120)
        self.assertNotIn('last_payment', item)

    def test_localized_invoices_and_google_evidence(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d, patch.object(collect,'BILLING',Path(d)/'billing.json'):
            (Path(d)/'fx-history.json').write_text(json.dumps({'2026-03-06':{'CLP':{'rate':0.007,'provider':'sample'}}}))
            rows = [['ChatGPT Pro', '2026/3/8', 'CLP 12,345', '已支付', '', '', 'end:20260408']]
            pays = self.parse(rows,id='openai-pending')
            p = collect.verified_invoice_payments({},pays,{},'now')[0]
            self.assertEqual((p['amount'],p['currency'],p['cycle'],p['fx_cny'],p['auto_renew']), (12345,'CLP','monthly',0.007,False))
            row = ['Google AI Ultra (20 TB)', '2026年3月8日', 'US$9.99', 'play-order', '', '']
            google = lambda: self.parse([row],id='antigravity',scope='google-ai')
            self.assertEqual(collect.verified_invoice_payments({},google(),{},'now'),[])
            item = {'plan':row[0],'membership':{'verified':True,'renews_at':'2026-04-08T00:00:00+08:00'}}
            self.assertEqual(collect.verified_invoice_payments(item,google(),{},'now')[0]['cycle'],'monthly')
            item['plan']='Google AI Pro'
            self.assertFalse(collect.verified_invoice_payments(item,google(),{},'now'))
            fresh = {'plan':row[0], 'subscription_only':True, 'renewal':{'at':'2026-04-08T00:00:00+08:00'}}
            self.assertEqual(collect.verified_invoice_payments({},google(),fresh,'now')[0]['cycle'],'monthly')
            self.assertIn('end_marker',pays[0])
            saved = {'payments':[p]}
            (Path(d)/'fx-history.json').write_text('{}')
            again = collect.verified_invoice_payments(saved, self.parse([rows[0][:6]],id='openai-pending'),{},'later')
            collect.merge_payments(saved,again,'later')
            self.assertEqual(len(saved['payments']),1)
            self.assertEqual((again[0]['cycle'],again[0]['fx_cny']),('monthly',0.007))

    def test_jimeng_member_orders(self):
        row = ['即梦高级会员（测试套餐）连续包年', '连续包年', '¥1,222.00', '2026-03-07 08:15', 'JM_'+'a'*64, '-', '2027-03-07 08:15', True]
        cfg = {'id':'jimeng-vip', 'scope':'jimeng-member', 'url':collect.JIMENG_HOME}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'jimeng-vip.rows.json'
            path.write_text(json.dumps([row, row]))
            self.assertFalse(collect.read_bill_pages([dict(cfg,url='https://other.test')],Path(d),'now'))
            pays = collect.read_bill_pages([cfg],Path(d),'now')[0]['payments']
        self.assertEqual(len(pays),1)
        self.assertEqual((pays[0]['amount'],pays[0]['cycle'],pays[0]['auto_renew']), (1222,'yearly',False))
        self.assertEqual(pays[0]['service_until'],'2027-03-07T08:15:00+08:00')
        for index, value in [(0,'充值积分'),(1,'连续包季'),(2,'¥0'),(2,'¥-1'),(3,'2026-02-30 11:00'),(4,''),(5,'退款中'),(5,'已退款'),(5,'部分退款'),(5,'失败')]:
            bad = row.copy()
            bad[index] = value
            self.assertEqual(collect.jimeng_orders([bad],'now'),([],[]))
        refunded = row.copy()
        refunded[5] = '已全额退款'
        self.assertEqual(collect.jimeng_orders([row,refunded],'now'),([],[{'source':collect.JIMENG_HOME,'order':row[4]}]))

    def test_same_order_not_double_counted(self):
        """翻页边界会把最后一页第一行再抓一次。"""
        row = ["高级版订阅", "购买", "30.00 CNY", "2025-05-12 12:00:00", "已完成", "00000000000000000000003", "1 个月", "1"]
        got = self.parse([row, row])
        self.assertEqual(len(got), 1)


if __name__ == "__main__":
    unittest.main()
