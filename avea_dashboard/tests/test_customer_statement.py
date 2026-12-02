# -*- coding: utf-8 -*-
from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.addons.point_of_sale.tests.common import TestPoSCommon


@tagged("post_install", "-at_install", "avea_till")
class TestAveaCustomerStatement(TestPoSCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls.basic_config
        cls.manager = cls.env["res.users"].create(
            {
                "name": "Avea Customer Statement Manager",
                "login": "avea_cust_stmt_mgr@dev.local",
                "email": "avea_cust_stmt_mgr@dev.local",
                "company_id": cls.env.company.id,
                "company_ids": [Command.set([cls.env.company.id])],
                "group_ids": [
                    Command.set([cls.env.ref("avea_till.group_avea_manager").id])
                ],
            }
        )
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Statement Centre Customer",
                "customer_rank": 1,
                "email": "statement.customer@example.com",
            }
        )
        cls.product = cls.env["product.product"].create(
            {
                "name": "Statement Customer Product",
                "sale_ok": True,
                "list_price": 100.0,
                "taxes_id": False,
            }
        )
        if not cls.env.company.email:
            cls.env.company.email = "accounts@petsempire.test"

    def _create_customer_move(self, move_type, amount, ref, invoice_date):
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": self.partner.id,
                "invoice_date": invoice_date,
                "invoice_date_due": invoice_date,
                "ref": ref,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.product.id,
                            "name": ref,
                            "quantity": 1,
                            "price_unit": amount,
                            "tax_ids": [Command.clear()],
                        }
                    )
                ],
            }
        )
        move.action_post()
        return move

    def _pay_invoice(self, invoice, amount, pay_date):
        wizard = (
            self.env["account.payment.register"]
            .with_context(active_model="account.move", active_ids=invoice.ids)
            .create({"amount": amount, "payment_date": pay_date})
        )
        wizard.action_create_payments()

    def _statement(self, date_from, date_to, partner=None):
        action = (
            self.env["avea.customer.statement"]
            .with_user(self.manager)
            .action_open(
                partner=partner or self.partner,
                period="custom",
                date_from=date_from,
                date_to=date_to,
            )
        )
        return self.env["avea.customer.statement"].browse(action["res_id"])

    def test_menu_and_customer_button_open_the_live_form(self):
        action = self.env["avea.customer.statement"].action_open()
        self.assertEqual(action["res_model"], "avea.customer.statement")
        self.assertEqual(action["view_mode"], "form")
        menu = self.env.ref("avea_till.menu_avea_customer_statement")
        self.assertTrue(menu.action)
        partner_action = self.partner.action_avea_open_customer_statement()
        statement = self.env["avea.customer.statement"].browse(partner_action["res_id"])
        self.assertEqual(statement.partner_id, self.partner)

    def test_running_balance_matches_account_statement_layout(self):
        opening_day = date(2026, 8, 31)
        period_start = date(2026, 9, 1)
        invoice_day = date(2026, 9, 7)
        credit_day = date(2026, 9, 23)
        period_end = date(2026, 9, 30)
        self._create_customer_move("out_invoice", 1000.0, "OPEN-C", opening_day)
        invoice = self._create_customer_move(
            "out_invoice", 500.0, "INV-C-SEP", invoice_day
        )
        credit = self._create_customer_move(
            "out_refund", 50.0, "CRN-C-SEP", credit_day
        )
        statement = self._statement(period_start, period_end)
        self.assertAlmostEqual(statement.opening_balance, 1000.0, places=2)
        types = statement.line_ids.mapped("transaction_type")
        self.assertIn("Opening Balance", types)
        self.assertIn("Tax Invoice", types)
        self.assertIn("Credit Note", types)
        invoice_line = statement.line_ids.filtered(lambda line: line.move_id == invoice)
        self.assertEqual(len(invoice_line), 1)
        self.assertAlmostEqual(invoice_line.debit, 500.0, places=2)
        self.assertAlmostEqual(invoice_line.credit, 0.0, places=2)
        credit_line = statement.line_ids.filtered(lambda line: line.move_id == credit)
        self.assertEqual(len(credit_line), 1)
        self.assertAlmostEqual(credit_line.credit, 50.0, places=2)
        self.assertAlmostEqual(statement.closing_balance, 1450.0, places=2)
        self.assertAlmostEqual(statement.movement, 450.0, places=2)
        self.assertEqual(invoice_line.reference, invoice.name)
        self._pay_invoice(invoice, 300.0, date(2026, 9, 14))
        paid = self._statement(period_start, period_end)
        payment_line = paid.line_ids.filtered(
            lambda line: line.transaction_type == "Payment"
        )
        self.assertEqual(len(payment_line), 1)
        self.assertAlmostEqual(payment_line.credit, 300.0, places=2)
        self.assertAlmostEqual(paid.closing_balance, 1150.0, places=2)
        self.assertAlmostEqual(paid.payment_total, 350.0, places=2)
        self.assertTrue(paid.open_line_ids)

    def test_last_month_window_excludes_this_month(self):
        today = fields.Date.context_today(self.env.user)
        first_this = today.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        first_prev = last_prev.replace(day=1)
        last_move = self._create_customer_move("out_invoice", 210.0, "LAST-C", first_prev)
        this_move = self._create_customer_move("out_invoice", 99.0, "THIS-C", first_this)
        action = self.env["avea.customer.statement"].action_open(
            partner=self.partner, period="last_month"
        )
        statement = self.env["avea.customer.statement"].browse(action["res_id"])
        self.assertEqual(statement.date_from, first_prev)
        self.assertEqual(statement.date_to, last_prev)
        move_ids = statement.line_ids.mapped("move_id").ids
        self.assertIn(last_move.id, move_ids)
        self.assertNotIn(this_move.id, move_ids)
        self.assertAlmostEqual(statement.invoice_total, 210.0, places=2)

    def test_show_reloads_customer_and_custom_dates(self):
        statement = self._statement(date(2026, 9, 1), date(2026, 9, 30))
        other = self.env["res.partner"].create(
            {"name": "Other Statement Customer", "customer_rank": 1}
        )
        statement.write(
            {
                "partner_id": other.id,
                "period": "custom",
                "date_from": date(2026, 8, 1),
                "date_to": date(2026, 8, 31),
            }
        )
        action = statement.action_apply()
        refreshed = self.env["avea.customer.statement"].browse(action["res_id"])
        self.assertEqual(refreshed.partner_id, other)
        self.assertEqual(refreshed.date_from, date(2026, 8, 1))
        self.assertEqual(refreshed.date_to, date(2026, 8, 31))
        self.assertEqual(refreshed.period, "custom")

    def test_statement_shows_loyalty_balance_and_period_activity(self):
        program = self.env["loyalty.program"].create(
            {
                "name": "Statement Loyalty",
                "program_type": "loyalty",
                "trigger": "auto",
                "applies_on": "both",
            }
        )
        card = self.env["loyalty.card"].create(
            {
                "program_id": program.id,
                "partner_id": self.partner.id,
                "points": 120.0,
            }
        )
        earned = self.env["loyalty.history"].create(
            {
                "card_id": card.id,
                "description": "Till sale 009901",
                "issued": 15.0,
                "used": 0.0,
            }
        )
        redeemed = self.env["loyalty.history"].create(
            {
                "card_id": card.id,
                "description": "Used loyalty on 009902",
                "issued": 0.0,
                "used": 10.0,
            }
        )
        self.env.cr.execute(
            "UPDATE loyalty_history SET create_date = %s WHERE id IN %s",
            [
                datetime(2026, 9, 8, 10, 0, 0),
                tuple([earned.id, redeemed.id]),
            ],
        )
        (earned | redeemed).invalidate_recordset(["create_date"])
        statement = self._statement(date(2026, 9, 1), date(2026, 9, 30))
        self.assertAlmostEqual(statement.loyalty_points, 120.0, places=2)
        self.assertEqual(statement.loyalty_points_display, "120 pts")
        self.assertAlmostEqual(statement.loyalty_earned, 15.0, places=2)
        self.assertAlmostEqual(statement.loyalty_redeemed, 10.0, places=2)
        self.assertEqual(len(statement.loyalty_line_ids), 2)
        html, _report_type = self.env["ir.actions.report"]._render_qweb_html(
            "avea_till.report_avea_customer_statement", statement.ids
        )
        self.assertIn(b"Loyalty points now", html)
        self.assertIn(b"120 pts", html)
        self.assertIn(b"Till sale 009901", html)
        outside = self._statement(date(2026, 8, 1), date(2026, 8, 31))
        self.assertAlmostEqual(outside.loyalty_points, 120.0, places=2)
        self.assertFalse(outside.loyalty_line_ids)
        self.assertAlmostEqual(outside.loyalty_earned, 0.0, places=2)
        statement.write(
            {
                "loyalty_points_display": False,
                "loyalty_earned_display": False,
                "loyalty_redeemed_display": False,
            }
        )
        statement.loyalty_line_ids.unlink()
        html, _report_type = self.env["ir.actions.report"]._render_qweb_html(
            "avea_till.report_avea_customer_statement", statement.ids
        )
        self.assertIn(b"120 pts", html)
        self.assertIn(b"Till sale 009901", html)

    def test_print_download_and_email_statement(self):
        invoice = self._create_customer_move("out_invoice", 80.0, "PDF-C", date(2026, 9, 2))
        statement = self._statement(date(2026, 9, 1), date(2026, 9, 30))
        html, _report_type = self.env["ir.actions.report"]._render_qweb_html(
            "avea_till.report_avea_customer_statement", statement.ids
        )
        self.assertIn(b"Customer statement", html)
        self.assertIn(invoice.name.encode(), html)
        self.assertIn(self.partner.name.encode(), html)
        print_action = statement.action_print_statement()
        self.assertEqual(print_action["type"], "ir.actions.report")
        fake_pdf = b"%PDF-1.4 customer-statement"
        with patch.object(
            type(statement), "_avea_pdf_content", lambda self: fake_pdf
        ):
            download = statement.action_download_statement()
            self.assertEqual(download["type"], "ir.actions.act_url")
            self.assertIn("download=true", download["url"])
            with patch.object(
                type(self.env["pos.order"]),
                "_avea_schedule_receipt_mail_delivery",
                lambda self, mail_id: None,
            ):
                emailed = statement.action_email_statement()
        self.assertEqual(emailed["type"], "ir.actions.client")
        mail = self.env["mail.mail"].search(
            [("email_to", "=", "statement.customer@example.com")],
            order="id desc",
            limit=1,
        )
        self.assertTrue(mail)
        self.assertTrue(mail.attachment_ids)
        self.assertTrue(mail.attachment_ids[0].name.lower().endswith(".pdf"))
        blank = self.env["res.partner"].create(
            {"name": "No Email Statement Customer", "customer_rank": 1}
        )
        empty = self._statement(date(2026, 9, 1), date(2026, 9, 30), partner=blank)
        with self.assertRaises(UserError):
            empty.action_email_statement()
        bare = self.env["avea.customer.statement"].create({})
        with self.assertRaises(UserError):
            bare.action_print_statement()

    def test_till_sale_without_invoice_appears(self):
        product = self.create_product(
            "Statement Till Product", self.categ_basic, 80.0, 30.0
        )
        self.basic_config.write({"payment_method_ids": [(6, 0, self.cash_pm1.ids)]})
        self.open_new_session(0)
        when = datetime(2026, 10, 12, 9, 47, 28)
        order_data = self.create_ui_order_data(
            pos_order_lines_ui_args=[(product, 1)],
            customer=self.partner,
            payments=[(self.cash_pm1, 80.0)],
            uuid="stmt-till-uninvoiced",
        )
        order = self.env["pos.order"].browse(
            self.env["pos.order"].sync_from_ui([order_data])["pos.order"][0]["id"]
        )
        order.write({"date_order": when})
        order.payment_ids.write({"payment_date": when})
        self.assertFalse(order.account_move)
        statement = self._statement(date(2026, 8, 1), date(2026, 12, 2))
        sale = statement.line_ids.filtered(
            lambda line: line.pos_order_id == order and line.transaction_type == "Till sale"
        )
        payment = statement.line_ids.filtered(
            lambda line: line.pos_order_id == order and line.transaction_type == "Payment"
        )
        self.assertEqual(len(sale), 1)
        self.assertAlmostEqual(sale.debit, 80.0, places=2)
        self.assertEqual(len(payment), 1)
        self.assertAlmostEqual(payment.credit, 80.0, places=2)
        self.assertAlmostEqual(statement.invoice_total, 80.0, places=2)
        self.assertAlmostEqual(statement.payment_total, 80.0, places=2)
        self.assertAlmostEqual(statement.closing_balance, 0.0, places=2)

    def test_invoiced_till_sale_is_not_listed_twice(self):
        invoice = self._create_customer_move(
            "out_invoice", 80.0, "INV-TILL", date(2026, 10, 12)
        )
        product = self.create_product(
            "Statement Invoiced Till", self.categ_basic, 80.0, 30.0
        )
        self.basic_config.write({"payment_method_ids": [(6, 0, self.cash_pm1.ids)]})
        self.open_new_session(0)
        order_data = self.create_ui_order_data(
            pos_order_lines_ui_args=[(product, 1)],
            customer=self.partner,
            payments=[(self.cash_pm1, 80.0)],
            uuid="stmt-till-invoiced",
        )
        order = self.env["pos.order"].browse(
            self.env["pos.order"].sync_from_ui([order_data])["pos.order"][0]["id"]
        )
        order.write(
            {
                "date_order": datetime(2026, 10, 12, 9, 0, 0),
                "account_move": invoice.id,
            }
        )
        statement = self._statement(date(2026, 10, 1), date(2026, 10, 31))
        self.assertFalse(
            statement.line_ids.filtered(lambda line: line.transaction_type == "Till sale")
        )
        self.assertTrue(
            statement.line_ids.filtered(lambda line: line.move_id == invoice)
        )

    def test_custom_period_accepts_iso_strings(self):
        action = (
            self.env["avea.customer.statement"]
            .with_user(self.manager)
            .action_open(
                partner=self.partner,
                period="custom",
                date_from="2026-08-01",
                date_to="2026-12-02",
            )
        )
        statement = self.env["avea.customer.statement"].browse(action["res_id"])
        self.assertEqual(str(statement.date_from), "2026-08-01")
        self.assertEqual(str(statement.date_to), "2026-12-02")
