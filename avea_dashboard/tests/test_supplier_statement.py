# -*- coding: utf-8 -*-
from datetime import date, timedelta

from odoo import Command, fields
from odoo.tests import tagged
from odoo.addons.point_of_sale.tests.common import TestPoSCommon


@tagged("post_install", "-at_install", "avea_till")
class TestAveaSupplierStatement(TestPoSCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env["res.users"].create(
            {
                "name": "Avea Statement Manager",
                "login": "avea_statement_mgr@dev.local",
                "email": "avea_statement_mgr@dev.local",
                "company_id": cls.env.company.id,
                "company_ids": [Command.set([cls.env.company.id])],
                "group_ids": [
                    Command.set([cls.env.ref("avea_till.group_avea_manager").id])
                ],
            }
        )
        cls.partner = cls.env["res.partner"].create(
            {"name": "Statement Centre Supplier", "supplier_rank": 1}
        )
        cls.product = cls.env["product.product"].create(
            {
                "name": "Statement Centre Product",
                "purchase_ok": True,
                "sale_ok": True,
                "is_storable": True,
                "list_price": 100.0,
                "standard_price": 80.0,
                "taxes_id": False,
                "supplier_taxes_id": False,
            }
        )

    def _create_vendor_move(self, move_type, amount, ref, invoice_date):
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
                        }
                    )
                ],
            }
        )
        move.action_post()
        return move

    def _pay_journal(self):
        journals = self.env.company._avea_expense_journals()
        journal = journals.filtered(lambda rec: rec.type == "cash")[:1] or journals[:1]
        if journal:
            return journal
        journal = self.env["account.journal"].search(
            [
                ("type", "in", ("cash", "bank")),
                ("company_id", "=", self.env.company.id),
            ],
            limit=1,
        )
        if journal and journal not in self.env.company.avea_expense_journal_ids:
            self.env.company.write(
                {"avea_expense_journal_ids": [Command.link(journal.id)]}
            )
        return journal

    def _statement(self, date_from, date_to, partner=None):
        action = (
            self.env["avea.supplier.statement"]
            .with_user(self.manager)
            .action_open(
                partner=partner or self.partner,
                period="custom",
                date_from=date_from,
                date_to=date_to,
            )
        )
        return self.env["avea.supplier.statement"].browse(action["res_id"])

    def test_menu_and_supplier_button_open_the_live_form(self):
        action = self.env["avea.supplier.statement"].action_open()
        self.assertEqual(action["res_model"], "avea.supplier.statement")
        self.assertEqual(action["view_mode"], "form")
        menu = self.env.ref("avea_till.menu_avea_supplier_statement")
        self.assertTrue(menu.action)
        partner_action = self.partner.action_avea_open_supplier_statement()
        statement = self.env["avea.supplier.statement"].browse(partner_action["res_id"])
        self.assertEqual(statement.partner_id, self.partner)

    def test_running_balance_matches_minitra_layout(self):
        opening_day = date(2026, 8, 31)
        period_start = date(2026, 9, 1)
        invoice_day = date(2026, 9, 7)
        credit_day = date(2026, 9, 23)
        period_end = date(2026, 9, 30)
        self._create_vendor_move("in_invoice", 1000.0, "OPEN-1", opening_day)
        invoice = self._create_vendor_move(
            "in_invoice", 500.0, "INV-SEP", invoice_day
        )
        credit = self._create_vendor_move(
            "in_refund", 50.0, "CRN-SEP", credit_day
        )
        statement = self._statement(period_start, period_end)
        self.assertAlmostEqual(statement.opening_balance, 1000.0, places=2)
        types = statement.line_ids.mapped("transaction_type")
        self.assertIn("Opening Balance", types)
        self.assertIn("Tax Invoice", types)
        self.assertIn("Credit Note", types)
        invoice_line = statement.line_ids.filtered(
            lambda line: line.move_id == invoice
        )
        self.assertEqual(len(invoice_line), 1)
        self.assertAlmostEqual(invoice_line.debit, 500.0, places=2)
        self.assertAlmostEqual(invoice_line.credit, 0.0, places=2)
        credit_line = statement.line_ids.filtered(lambda line: line.move_id == credit)
        self.assertEqual(len(credit_line), 1)
        self.assertAlmostEqual(credit_line.credit, 50.0, places=2)
        self.assertAlmostEqual(statement.closing_balance, 1450.0, places=2)
        self.assertAlmostEqual(statement.movement, 450.0, places=2)
        self.assertEqual(invoice_line.reference, "INV-SEP")
        journal = self._pay_journal()
        if not journal:
            return
        pay_day = date(2026, 9, 14)
        self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            invoice,
            journal,
            self.partner,
            self.env.company,
            pay_day,
            "EFT 300",
            amount=300.0,
        )
        paid = self._statement(period_start, period_end)
        payment_line = paid.line_ids.filtered(
            lambda line: line.transaction_type == "Payment"
        )
        self.assertEqual(len(payment_line), 1)
        self.assertAlmostEqual(payment_line.credit, 300.0, places=2)
        self.assertEqual(payment_line.reference, "EFT 300")
        self.assertAlmostEqual(paid.closing_balance, 1150.0, places=2)
        self.assertAlmostEqual(paid.payment_total, 350.0, places=2)
        self.assertTrue(paid.open_line_ids)

    def test_leftover_payment_shows_as_credit_on_account(self):
        invoice_day = date(2026, 10, 14)
        pay_day = date(2026, 10, 13)
        bill = self._create_vendor_move("in_invoice", 14712.42, "11410", invoice_day)
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        surplus = 240.78
        self.env["avea.stock.mixin"]._avea_pay_vendor_bills(
            [(bill, bill.amount_residual)],
            journal,
            self.partner,
            self.env.company,
            pay_day,
            "11410",
            payment_amount=bill.amount_residual + surplus,
        )
        self.partner.invalidate_recordset()
        self.assertAlmostEqual(
            self.partner.avea_supplier_credit_available, surplus, places=2
        )
        statement = self._statement(date(2026, 10, 1), date(2026, 10, 31))
        leftover = statement.open_line_ids.filtered(
            lambda line: line.description == "Credit on account"
        )
        self.assertEqual(len(leftover), 1)
        self.assertAlmostEqual(leftover.amount_residual, -surplus, places=2)
        self.assertAlmostEqual(statement.closing_balance, -surplus, places=2)

    def test_last_month_window_excludes_this_month(self):
        today = fields.Date.context_today(self.env.user)
        first_this = today.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        first_prev = last_prev.replace(day=1)
        self._create_vendor_move("in_invoice", 210.0, "LAST-M", first_prev)
        self._create_vendor_move("in_invoice", 99.0, "THIS-M", first_this)
        action = self.env["avea.supplier.statement"].action_open(
            partner=self.partner, period="last_month"
        )
        statement = self.env["avea.supplier.statement"].browse(action["res_id"])
        self.assertEqual(statement.date_from, first_prev)
        self.assertEqual(statement.date_to, last_prev)
        refs = statement.line_ids.mapped("reference")
        self.assertIn("LAST-M", refs)
        self.assertNotIn("THIS-M", refs)
        self.assertAlmostEqual(statement.invoice_total, 210.0, places=2)
