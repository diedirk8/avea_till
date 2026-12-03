# -*- coding: utf-8 -*-
import re
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import OrderedSet
from odoo.addons.point_of_sale.tests.common import TestPoSCommon


@tagged("post_install", "-at_install", "avea_till")
class TestAveaSupplierBills(TestPoSCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env["res.users"].create(
            {
                "name": "Avea Bills Manager",
                "login": "avea_bills_mgr@dev.local",
                "email": "avea_bills_mgr@dev.local",
                "company_id": cls.env.company.id,
                "company_ids": [Command.set([cls.env.company.id])],
                "group_ids": [
                    Command.set([cls.env.ref("avea_till.group_avea_manager").id])
                ],
            }
        )
        cls.owner = cls.env["res.users"].create(
            {
                "name": "Avea Bills Owner",
                "login": "avea_bills_owner@dev.local",
                "email": "avea_bills_owner@dev.local",
                "company_id": cls.env.company.id,
                "company_ids": [Command.set([cls.env.company.id])],
                "group_ids": [
                    Command.set([cls.env.ref("avea_till.group_avea_owner").id])
                ],
            }
        )
        cls.partner = cls.env["res.partner"].create(
            {"name": "Bills Centre Supplier", "supplier_rank": 1}
        )
        cls.product = cls.env["product.product"].create(
            {
                "name": "Bills Centre Product",
                "purchase_ok": True,
                "sale_ok": True,
                "is_storable": True,
                "list_price": 100.0,
                "standard_price": 80.0,
            }
        )

    def _create_vendor_move(self, move_type, amount, ref, invoice_date, due=None):
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": self.partner.id,
                "invoice_date": invoice_date,
                "invoice_date_due": due or invoice_date,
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

    def test_bill_status_open_overdue_paid_and_credit(self):
        today = fields.Date.context_today(self.env.user)
        open_bill = self._create_vendor_move(
            "in_invoice",
            400.0,
            "OPEN-1",
            today,
            due=today + timedelta(days=14),
        )
        overdue_bill = self._create_vendor_move(
            "in_invoice",
            250.0,
            "OVER-1",
            today - timedelta(days=40),
            due=today - timedelta(days=10),
        )
        paid_bill = self._create_vendor_move(
            "in_invoice",
            180.0,
            "PAID-1",
            today - timedelta(days=5),
            due=today + timedelta(days=5),
        )
        credit = self._create_vendor_move(
            "in_refund",
            90.0,
            "CRED-1",
            today,
            due=today,
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            paid_bill,
            journal,
            self.partner,
            self.env.company,
            today,
            "Pay PAID-1",
        )
        paid_bill.invalidate_recordset()
        self.assertEqual(open_bill.avea_bill_status, "open")
        self.assertEqual(overdue_bill.avea_bill_status, "overdue")
        self.assertEqual(paid_bill.avea_bill_status, "paid")
        self.assertEqual(credit.avea_bill_status, "credit")
        self.assertAlmostEqual(open_bill.avea_amount_paid, 0.0, places=2)
        self.assertAlmostEqual(paid_bill.avea_amount_paid, 180.0, places=2)

        Move = self.env["account.move"]
        self.assertIn(open_bill, Move.search([("avea_bill_status", "=", "open")]))
        self.assertIn(overdue_bill, Move.search([("avea_bill_status", "=", "overdue")]))
        self.assertIn(paid_bill, Move.search([("avea_bill_status", "=", "paid")]))
        self.assertIn(credit, Move.search([("avea_bill_status", "=", "credit")]))
        self.assertNotIn(open_bill, Move.search([("avea_bill_status", "=", "paid")]))
        self.assertIn(
            paid_bill,
            Move.search([("avea_bill_status", "in", OrderedSet(["paid"]))]),
        )
        self.assertIn(
            overdue_bill,
            Move.search([("avea_bill_status", "in", ["overdue"])]),
        )
        action_domain = [
            ("move_type", "in", ("in_invoice", "in_refund")),
            ("state", "=", "posted"),
        ]
        paid = Move.search(action_domain + [("avea_bill_status", "=", "paid")])
        self.assertIn(paid_bill, paid)
        self.assertNotIn(open_bill, paid)
        self.assertNotIn(overdue_bill, paid)
        self.assertNotIn(credit, paid)

    def test_bills_and_payments_actions_are_wired(self):
        bills = self.env.ref("avea_till.action_avea_bills")
        self.assertEqual(bills.res_model, "account.move")
        self.assertIn("in_invoice", bills.domain)
        self.assertIn("in_refund", bills.domain)
        self.assertEqual(
            self.env.ref("avea_till.menu_avea_bills").action, bills
        )

        payments = self.env.ref("avea_till.action_avea_supplier_payments")
        self.assertEqual(payments.res_model, "account.bank.statement.line")
        self.assertIn("avea_is_supplier_payment", payments.domain)
        self.assertEqual(
            self.env.ref("avea_till.menu_avea_supplier_payments").action, payments
        )

        back = self.env["account.move"].action_avea_open_bills()
        self.assertEqual(back["res_model"], "account.move")
        self.assertEqual(back["id"], bills.id)

        credits = self.env.ref("avea_till.action_avea_supplier_credits")
        self.assertEqual(credits.res_model, "account.move")
        self.assertIn("in_refund", credits.domain)
        self.assertEqual(
            self.env.ref("avea_till.menu_avea_supplier_credits").action, credits
        )

    def test_paid_bill_appears_in_payments(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice",
            305.0,
            "PAY-1",
            today,
            due=today + timedelta(days=7),
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        line = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill,
            journal,
            self.partner,
            self.env.company,
            today,
            "Pay PAY-1",
        )
        self.assertTrue(line.avea_is_supplier_payment)
        self.assertTrue(line.avea_is_bill_payment)
        self.assertEqual(line.avea_payment_kind, "bill")
        self.assertAlmostEqual(line.avea_paid_amount, 305.0, places=2)
        self.assertEqual(line.avea_bank_match_label, "Not on a statement yet")
        self.assertIn(
            line,
            self.env["account.bank.statement.line"].search(
                [("avea_is_bill_payment", "=", True)]
            ),
        )
        found = self.env["account.bank.statement.line"].search(
            [("avea_is_supplier_payment", "=", True), ("id", "=", line.id)]
        )
        self.assertEqual(found, line)
        manager_found = (
            self.env["account.bank.statement.line"]
            .with_user(self.manager)
            .search([("id", "=", line.id)])
        )
        self.assertEqual(manager_found, line)
        view_id = line.with_context(avea_supplier_workspace=True).get_formview_id()
        self.assertEqual(
            view_id, self.env.ref("avea_till.view_avea_supplier_payment_form").id
        )

        partner_bills = self.partner.action_avea_open_supplier_bills()
        self.assertEqual(partner_bills["res_model"], "account.move")
        self.assertIn(("partner_id", "=", self.partner.id), partner_bills["domain"])
        partner_payments = self.partner.action_avea_open_supplier_payments()
        self.assertEqual(partner_payments["res_model"], "account.bank.statement.line")
        self.assertIn(("partner_id", "=", self.partner.id), partner_payments["domain"])

    def test_payment_journals_start_blank(self):
        receive_defaults = self.env["avea.stock.receive"].default_get(
            ["paid_from_journal_id"]
        )
        self.assertFalse(receive_defaults.get("paid_from_journal_id"))
        pay_defaults = self.env["avea.supplier.pay.bills.wizard"].default_get(
            ["journal_id", "company_id", "pay_date"]
        )
        self.assertFalse(pay_defaults.get("journal_id"))
        expense_defaults = self.env["avea.operational.expense.wizard"].default_get(
            ["paid_from_journal_id"]
        )
        self.assertFalse(expense_defaults.get("paid_from_journal_id"))
        withdraw_defaults = self.env["avea.withdraw.cash.wizard"].default_get(
            ["cash_journal_id"]
        )
        self.assertFalse(withdraw_defaults.get("cash_journal_id"))
        income_defaults = self.env["avea.operational.income.wizard"].default_get(
            ["received_in_journal_id"]
        )
        self.assertFalse(income_defaults.get("received_in_journal_id"))
        transfer_defaults = self.env["avea.money.transfer.wizard"].default_get(
            ["from_journal_id", "to_journal_id"]
        )
        self.assertFalse(transfer_defaults.get("from_journal_id"))
        self.assertFalse(transfer_defaults.get("to_journal_id"))

    def test_pay_supplier_bill_wizard_starts_without_journal(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 90.0, "BLANK-1", today, due=today + timedelta(days=7)
        )
        action = bill.action_avea_pay_supplier_bill()
        wizard = self.env["avea.supplier.bill.pay.wizard"].browse(action["res_id"])
        self.assertFalse(wizard.journal_id)
        with self.assertRaises(UserError):
            wizard.action_pay()

    def test_pay_bills_wizard_one_payment_covers_two_bills(self):
        today = fields.Date.context_today(self.env.user)
        first = self._create_vendor_move(
            "in_invoice", 400.0, "BIO-1", today, due=today + timedelta(days=7)
        )
        second = self._create_vendor_move(
            "in_invoice", 410.0, "BIO-2", today, due=today + timedelta(days=14)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        action = self.partner.action_avea_pay_bills()
        self.assertEqual(action["res_model"], "avea.supplier.pay.bills.wizard")
        wizard = (
            self.env["avea.supplier.pay.bills.wizard"]
            .with_context(**action["context"])
            .create(
                {
                    "partner_id": self.partner.id,
                    "pay_date": today,
                    "journal_id": journal.id,
                    "payment_ref": "Biofarm EFT",
                }
            )
        )
        self.assertGreaterEqual(len(wizard.line_ids), 2)
        for line in wizard.line_ids.filtered(lambda rec: rec.bill_id in (first, second)):
            line.pay = True
            line.amount = line.bill_id.amount_residual
        result = wizard.action_pay()
        first.invalidate_recordset()
        second.invalidate_recordset()
        self.assertTrue(first.currency_id.is_zero(first.amount_residual))
        self.assertTrue(second.currency_id.is_zero(second.amount_residual))
        payment = self.env["account.bank.statement.line"].browse(result["res_id"])
        self.assertAlmostEqual(
            payment.avea_paid_amount,
            first.amount_total + second.amount_total,
            places=2,
        )
        self.assertEqual(payment.partner_id, self.partner)
        self.assertTrue(payment.avea_is_supplier_payment)

    def test_pay_bills_wizard_partial_amount_on_one_bill(self):
        today = fields.Date.context_today(self.env.user)
        full = self._create_vendor_move(
            "in_invoice", 250.0, "PART-FULL", today, due=today + timedelta(days=7)
        )
        partial = self._create_vendor_move(
            "in_invoice", 400.0, "PART-OPEN", today, due=today + timedelta(days=7)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
            }
        )
        for line in wizard.line_ids:
            if line.bill_id == full:
                line.pay = True
                line.amount = 250.0
            elif line.bill_id == partial:
                line.pay = True
                line.amount = 100.0
            else:
                line.pay = False
                line.amount = 0.0
        wizard.action_pay()
        full.invalidate_recordset()
        partial.invalidate_recordset()
        self.assertTrue(full.currency_id.is_zero(full.amount_residual))
        self.assertAlmostEqual(partial.amount_residual, 300.0, places=2)

    def test_open_payments_button_works_on_a_record(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 90.0, "BACK-1", today, due=today + timedelta(days=7)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        line = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill, journal, self.partner, self.env.company, today, "Pay BACK-1"
        )
        action = line.action_avea_open_payments()
        self.assertEqual(action["res_model"], "account.bank.statement.line")

    def test_delete_payment_reopens_bills(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 180.0, "UNDO-1", today, due=today + timedelta(days=7)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        line = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill, journal, self.partner, self.env.company, today, "Pay UNDO-1"
        )
        bill.invalidate_recordset()
        self.assertTrue(bill.currency_id.is_zero(bill.amount_residual))
        self.assertTrue(line.avea_is_bill_payment)
        self.assertFalse(
            self.manager.with_user(self.manager)._avea_can_delete_supplier_payment()
        )
        self.assertTrue(
            self.owner.with_user(self.owner)._avea_can_delete_supplier_payment()
        )
        expected_residual = bill.amount_total
        with self.assertRaises(AccessError):
            line.with_user(self.manager).action_avea_delete_payment()
        line.with_user(self.owner).action_avea_delete_payment()
        bill.invalidate_recordset()
        self.assertAlmostEqual(bill.amount_residual, expected_residual, places=2)
        self.assertFalse(
            self.env["account.bank.statement.line"].search([("id", "=", line.id)])
        )

    def test_delete_bill_removes_posted_invoice(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 95.0, "DEL-BILL-1", today, due=today + timedelta(days=7)
        )
        self.assertTrue(bill.with_user(self.owner).avea_can_delete_bill)
        bill.invalidate_recordset(["avea_can_delete_bill"])
        self.assertFalse(bill.with_user(self.manager).avea_can_delete_bill)
        with self.assertRaises(AccessError):
            bill.with_user(self.manager).action_avea_delete_bill()
        bill.with_user(self.owner).action_avea_delete_bill()
        self.assertFalse(
            self.env["account.move"].search([("id", "=", bill.id)])
        )

    def test_delete_bill_removes_unmatched_payment(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 88.0, "DEL-PAID-1", today, due=today + timedelta(days=7)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        line = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill, journal, self.partner, self.env.company, today, "Pay DEL-PAID-1"
        )
        bill.invalidate_recordset()
        self.assertTrue(bill.currency_id.is_zero(bill.amount_residual))
        bill.with_user(self.owner).action_avea_delete_bill()
        self.assertFalse(self.env["account.move"].search([("id", "=", bill.id)]))
        self.assertFalse(
            self.env["account.bank.statement.line"].search([("id", "=", line.id)])
        )

    def test_cannot_delete_bill_with_matched_payment(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 64.0, "DEL-MATCHED-1", today, due=today + timedelta(days=7)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        line = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill, journal, self.partner, self.env.company, today, "Pay DEL-MATCHED-1"
        )
        line.avea_cleared = True
        line.invalidate_recordset()
        with self.assertRaises(UserError):
            bill.with_user(self.owner).action_avea_delete_bill()
        self.assertTrue(bill.exists())
        self.assertTrue(line.exists())

    def test_bill_views_have_delete_button(self):
        form = self.env.ref("avea_till.view_avea_supplier_bill_form").arch_db or ""
        bills = self.env.ref("avea_till.view_avea_bills_list").arch_db or ""
        self.assertIn("action_avea_delete_bill", form)
        self.assertIn("Delete bill", form)
        self.assertIn("action_avea_delete_bill", bills)

    def test_void_credit_note_reopens_applied_bill(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 200.0, "VOID-BILL", today, due=today + timedelta(days=7)
        )
        credit = self._create_vendor_move(
            "in_refund", 51.75, "VOID-CN", today, due=today
        )
        credit_total = credit.amount_total
        applied = self.env["avea.stock.mixin"]._avea_apply_supplier_credits_to_bill(
            bill, self.partner, self.env.company
        )
        self.assertAlmostEqual(applied, credit_total, places=2)
        bill.invalidate_recordset()
        credit.invalidate_recordset()
        self.assertAlmostEqual(
            bill.amount_residual, bill.amount_total - credit_total, places=2
        )
        self.assertTrue(credit.currency_id.is_zero(credit.amount_residual))
        self.assertTrue(credit.with_user(self.owner).avea_can_void_credit)
        credit.invalidate_recordset(["avea_can_void_credit"])
        self.assertFalse(credit.with_user(self.manager).avea_can_void_credit)
        self.assertFalse(bill.with_user(self.owner).avea_can_void_credit)
        with self.assertRaises(AccessError):
            credit.with_user(self.manager).action_avea_void_supplier_credit()
        credit.with_user(self.owner).action_avea_void_supplier_credit()
        credit.invalidate_recordset()
        bill.invalidate_recordset()
        self.assertEqual(credit.state, "cancel")
        self.assertAlmostEqual(bill.amount_residual, bill.amount_total, places=2)

    def test_delete_payment_drops_in_progress_bank_recon_links(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 180.0, "RECON-1", today, due=today + timedelta(days=7)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        line = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill, journal, self.partner, self.env.company, today, "Pay RECON-1"
        )
        recon = self.env["avea.bank.reconciliation"].create(
            {
                "journal_id": journal.id,
                "state": "in_progress",
                "date_from": today,
                "date_to": today,
            }
        )
        book = self.env["avea.bank.reconcile.book.line"].create(
            {
                "reconciliation_id": recon.id,
                "statement_line_id": line.id,
                "book_date": today,
                "label": "Pay RECON-1",
                "amount": line.amount,
            }
        )
        recon_line = self.env["avea.bank.reconcile.line"].create(
            {
                "reconciliation_id": recon.id,
                "bank_date": today,
                "description": "The Feeder Co",
                "amount": line.amount,
                "statement_line_id": line.id,
                "match_state": "possible",
                "candidate_statement_line_ids": [Command.set([line.id])],
            }
        )
        line.with_user(self.owner).action_avea_delete_payment()
        self.assertFalse(book.exists())
        self.assertTrue(recon_line.exists())
        self.assertFalse(recon_line.statement_line_id)
        self.assertEqual(recon_line.match_state, "unmatched")
        self.assertFalse(
            self.env["account.bank.statement.line"].search([("id", "=", line.id)])
        )
        bill.invalidate_recordset()
        self.assertAlmostEqual(bill.amount_residual, bill.amount_total, places=2)

    def test_bulk_delete_payments(self):
        today = fields.Date.context_today(self.env.user)
        bill_a = self._create_vendor_move(
            "in_invoice", 120.0, "BULK-A", today, due=today + timedelta(days=7)
        )
        bill_b = self._create_vendor_move(
            "in_invoice", 80.0, "BULK-B", today, due=today + timedelta(days=7)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        line_a = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill_a, journal, self.partner, self.env.company, today, "Pay BULK-A"
        )
        line_b = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill_b, journal, self.partner, self.env.company, today, "Pay BULK-B"
        )
        lines = line_a | line_b
        self.assertTrue(all(lines.mapped("avea_can_delete_payment")))
        with self.assertRaises(AccessError):
            lines.with_user(self.manager).action_avea_bulk_delete_payment()
        lines.with_user(self.owner).action_avea_bulk_delete_payment()
        bill_a.invalidate_recordset()
        bill_b.invalidate_recordset()
        self.assertAlmostEqual(bill_a.amount_residual, bill_a.amount_total, places=2)
        self.assertAlmostEqual(bill_b.amount_residual, bill_b.amount_total, places=2)
        self.assertFalse(
            self.env["account.bank.statement.line"].search([("id", "in", lines.ids)])
        )

    def test_bulk_delete_rejects_matched_payment_in_selection(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 90.0, "BULK-MATCH", today, due=today + timedelta(days=7)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        ok_line = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill, journal, self.partner, self.env.company, today, "Pay BULK-OK"
        )
        blocked = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            self._create_vendor_move(
                "in_invoice", 40.0, "BULK-BLOCK", today, due=today + timedelta(days=7)
            ),
            journal,
            self.partner,
            self.env.company,
            today,
            "Pay BULK-BLOCK",
        )
        blocked.avea_cleared = True
        blocked.invalidate_recordset()
        with self.assertRaises(UserError):
            (ok_line | blocked).with_user(self.owner).action_avea_bulk_delete_payment()
        self.assertTrue(ok_line.exists())
        self.assertTrue(blocked.exists())

    def test_cannot_delete_payment_matched_on_statement(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 75.0, "MATCHED-1", today, due=today + timedelta(days=7)
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        line = self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            bill, journal, self.partner, self.env.company, today, "Pay MATCHED-1"
        )
        line.avea_cleared = True
        line.invalidate_recordset()
        self.assertFalse(line.avea_can_delete_payment)
        with self.assertRaises(UserError):
            line.action_avea_delete_payment()

    def test_cash_movement_is_not_a_bill_payment(self):
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        payable = self.env["avea.stock.mixin"]._avea_supplier_payable_account(
            self.partner, self.env.company
        )
        line = (
            self.env["account.bank.statement.line"]
            .sudo()
            .with_context(no_retrieve_partner=True)
            .create(
                {
                    "journal_id": journal.id,
                    "amount": -8000.0,
                    "date": fields.Date.context_today(self.env.user),
                    "payment_ref": "BANK - XAL",
                    "partner_id": self.partner.id,
                    "counterpart_account_id": payable.id,
                }
            )
        )
        line.invalidate_recordset()
        self.assertTrue(line.avea_is_supplier_payment)
        self.assertFalse(line.avea_is_bill_payment)
        self.assertEqual(line.avea_payment_kind, "other")
        self.assertNotIn(
            line,
            self.env["account.bank.statement.line"].search(
                [("avea_is_bill_payment", "=", True)]
            ),
        )

    def test_pay_bills_wizard_auto_allocates_payment_amount_oldest_first(self):
        today = fields.Date.context_today(self.env.user)
        older = self._create_vendor_move(
            "in_invoice",
            31626.90,
            "OPEN-1",
            today - timedelta(days=5),
            due=today - timedelta(days=5),
        )
        newer = self._create_vendor_move(
            "in_invoice",
            6691.60,
            "OPEN-2",
            today,
            due=today + timedelta(days=7),
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": 8000.0,
            }
        )
        wizard._avea_auto_allocate()
        older_line = wizard.line_ids.filtered(lambda line: line.bill_id == older)
        newer_line = wizard.line_ids.filtered(lambda line: line.bill_id == newer)
        self.assertTrue(older_line.pay)
        self.assertAlmostEqual(older_line.amount, 8000.0, places=2)
        self.assertFalse(newer_line.pay)
        self.assertTrue(newer.currency_id.is_zero(newer_line.amount))

    def test_pay_bills_wizard_keeps_typed_pay_now_on_invoice(self):
        today = fields.Date.context_today(self.env.user)
        self._create_vendor_move(
            "in_invoice",
            31626.90,
            "CLOSE-OPEN",
            today - timedelta(days=5),
            due=today - timedelta(days=5),
        )
        invoice = self._create_vendor_move(
            "in_invoice",
            6691.60,
            "INV0050375",
            today,
            due=today,
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": 8000.0,
            }
        )
        line = wizard.line_ids.filtered(lambda rec: rec.bill_id == invoice)
        line.amount = 6691.60
        line._onchange_amount()
        self.assertAlmostEqual(line.amount, 6691.60, places=2)
        self.assertTrue(line.pay)

    def test_pay_bills_wizard_manual_split_across_two_bills(self):
        today = fields.Date.context_today(self.env.user)
        older = self._create_vendor_move(
            "in_invoice",
            31626.90,
            "CLOSE-OPEN",
            today - timedelta(days=5),
            due=today - timedelta(days=5),
        )
        newer = self._create_vendor_move(
            "in_invoice",
            6691.60,
            "INV0050375",
            today,
            due=today + timedelta(days=7),
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": 8000.0,
            }
        )
        older_line = wizard.line_ids.filtered(lambda line: line.bill_id == older)
        newer_line = wizard.line_ids.filtered(lambda line: line.bill_id == newer)
        newer_line.amount = 6691.60
        newer_line._onchange_amount()
        self.assertAlmostEqual(newer_line.amount, 6691.60, places=2)
        older_line.amount = 1308.40
        older_line._onchange_amount()
        newer_line._onchange_amount()
        self.assertAlmostEqual(older_line.amount, 1308.40, places=2)
        self.assertAlmostEqual(newer_line.amount, 6691.60, places=2)
        result = wizard.action_pay()
        older.invalidate_recordset()
        newer.invalidate_recordset()
        self.assertTrue(newer.currency_id.is_zero(newer.amount_residual))
        self.assertAlmostEqual(
            older.amount_residual, older.amount_total - 1308.40, places=2
        )
        payment = self.env["account.bank.statement.line"].browse(result["res_id"])
        self.assertAlmostEqual(payment.amount, -8000.0, places=2)

    def test_pay_bills_wizard_leftover_requires_choice(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 6691.60, "PART", today, due=today
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": 8000.0,
            }
        )
        line = wizard.line_ids.filtered(lambda rec: rec.bill_id == bill)
        line.pay = True
        line.amount = 6691.60
        with self.assertRaises(UserError):
            wizard.action_pay()
        wizard.leftover_action = "supplier_credit"
        wizard.action_pay()
        bill.invalidate_recordset()
        self.assertTrue(bill.currency_id.is_zero(bill.amount_residual))

    def test_pay_bills_wizard_rejects_applied_over_payment_amount(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 31626.90, "BIG-1", today, due=today
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": 8000.0,
            }
        )
        line = wizard.line_ids.filtered(lambda rec: rec.bill_id == bill)
        line.pay = True
        line.amount = bill.amount_residual
        with self.assertRaises(UserError):
            wizard.action_pay()

    def test_pay_bills_wizard_applies_eft_across_invoice_and_arrears(self):
        today = fields.Date.context_today(self.env.user)
        invoice = self._create_vendor_move(
            "in_invoice", 6691.60, "INV-WEEK", today, due=today
        )
        arrears = self._create_vendor_move(
            "in_invoice", 5000.0, "OPENING-ARREARS", today, due=today
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        invoice_open = invoice.amount_residual
        surplus = 1308.40
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": invoice_open + surplus,
                "payment_ref": "Minitra EFT",
            }
        )
        for line in wizard.line_ids:
            if line.bill_id == invoice:
                line.pay = True
                line.amount = invoice_open
            elif line.bill_id == arrears:
                line.pay = True
                line.amount = surplus
            else:
                line.pay = False
                line.amount = 0.0
        result = wizard.action_pay()
        invoice.invalidate_recordset()
        arrears.invalidate_recordset()
        self.assertTrue(invoice.currency_id.is_zero(invoice.amount_residual))
        self.assertAlmostEqual(arrears.amount_residual, arrears.amount_total - surplus, places=2)
        payment = self.env["account.bank.statement.line"].browse(result["res_id"])
        self.assertAlmostEqual(payment.amount, -(invoice_open + surplus), places=2)

    def test_pay_bills_wizard_leftover_stays_on_account(self):
        today = fields.Date.context_today(self.env.user)
        bill = self._create_vendor_move(
            "in_invoice", 6691.60, "INV-ONLY", today, due=today
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        payable = self.env["avea.stock.mixin"]._avea_supplier_payable_account(
            self.partner, self.env.company
        )
        open_amount = bill.amount_residual
        surplus = 1308.40
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": open_amount + surplus,
                "leftover_action": "supplier_credit",
            }
        )
        for line in wizard.line_ids:
            if line.bill_id == bill:
                line.pay = True
                line.amount = open_amount
            else:
                line.pay = False
                line.amount = 0.0
        result = wizard.action_pay()
        bill.invalidate_recordset()
        self.assertTrue(bill.currency_id.is_zero(bill.amount_residual))
        payment = self.env["account.bank.statement.line"].browse(result["res_id"])
        leftover = payment.move_id.line_ids.filtered(
            lambda aml: aml.account_id == payable and not aml.reconciled
        )
        self.assertAlmostEqual(
            abs(sum(leftover.mapped("amount_residual"))), surplus, places=2
        )
        self.partner.invalidate_recordset()
        self.assertAlmostEqual(
            self.partner.avea_supplier_credit_available, surplus, places=2
        )
        self.assertAlmostEqual(
            self.env["avea.stock.mixin"]._avea_supplier_credit_available(
                self.partner, self.env.company
            ),
            surplus,
            places=2,
        )
        self.assertFalse(self.partner.avea_open_credit_move_ids)
        self.assertTrue(self.partner.avea_unused_credit_html)
        self.assertIn("leftover payment", self.partner.avea_unused_credit_html)

    def test_pay_bills_leftover_credit_applies_to_next_bill(self):
        today = fields.Date.context_today(self.env.user)
        first = self._create_vendor_move(
            "in_invoice", 6691.60, "INV-FIRST", today, due=today
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        surplus = 1308.40
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": first.amount_residual + surplus,
                "leftover_action": "supplier_credit",
            }
        )
        for line in wizard.line_ids:
            if line.bill_id == first:
                line.pay = True
                line.amount = first.amount_residual
            else:
                line.pay = False
                line.amount = 0.0
        wizard.action_pay()
        next_bill = self._create_vendor_move(
            "in_invoice", 2000.0, "INV-NEXT", today, due=today
        )
        applied = self.env["avea.stock.mixin"]._avea_apply_supplier_credits_to_bill(
            next_bill, self.partner, self.env.company
        )
        next_bill.invalidate_recordset()
        self.partner.invalidate_recordset()
        self.assertAlmostEqual(applied, surplus, places=2)
        self.assertAlmostEqual(
            next_bill.amount_residual, next_bill.amount_total - surplus, places=2
        )
        self.assertTrue(
            self.env.company.currency_id.is_zero(
                self.partner.avea_supplier_credit_available
            )
        )

    def test_pay_bills_wizard_applies_existing_credit_without_eft(self):
        today = fields.Date.context_today(self.env.user)
        first = self._create_vendor_move(
            "in_invoice", 6691.60, "INV-CREDIT-SRC", today, due=today
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        surplus = 1308.40
        seed = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": first.amount_residual + surplus,
                "leftover_action": "supplier_credit",
            }
        )
        for line in seed.line_ids:
            if line.bill_id == first:
                line.pay = True
                line.amount = first.amount_residual
            else:
                line.pay = False
                line.amount = 0.0
        seed.action_pay()
        next_bill = self._create_vendor_move(
            "in_invoice", 2000.0, "INV-CREDIT-DST", today, due=today
        )
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "use_supplier_credit": True,
                "payment_amount": 0.0,
            }
        )
        for line in wizard.line_ids:
            if line.bill_id == next_bill:
                line.pay = True
                line.amount = next_bill.amount_residual
            else:
                line.pay = False
                line.amount = 0.0
        action = wizard.action_pay()
        next_bill.invalidate_recordset()
        self.partner.invalidate_recordset()
        self.assertEqual(action["res_model"], "res.partner")
        self.assertEqual(action["res_id"], self.partner.id)
        self.assertAlmostEqual(
            next_bill.amount_residual, next_bill.amount_total - surplus, places=2
        )
        self.assertTrue(
            self.env.company.currency_id.is_zero(
                self.partner.avea_supplier_credit_available
            )
        )

    def test_pay_bills_wizard_applies_credit_then_bank_remainder(self):
        today = fields.Date.context_today(self.env.user)
        first = self._create_vendor_move(
            "in_invoice", 6691.60, "INV-CREDIT-BANK-SRC", today, due=today
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        surplus = 1308.40
        seed = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": first.amount_residual + surplus,
                "leftover_action": "supplier_credit",
            }
        )
        for line in seed.line_ids:
            if line.bill_id == first:
                line.pay = True
                line.amount = first.amount_residual
            else:
                line.pay = False
                line.amount = 0.0
        seed.action_pay()
        next_bill = self._create_vendor_move(
            "in_invoice", 2000.0, "INV-CREDIT-BANK-DST", today, due=today
        )
        remainder = next_bill.amount_residual - surplus
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "use_supplier_credit": True,
                "payment_amount": remainder,
            }
        )
        for line in wizard.line_ids:
            if line.bill_id == next_bill:
                line.pay = True
                line.amount = remainder
            else:
                line.pay = False
                line.amount = 0.0
        wizard.action_pay()
        next_bill.invalidate_recordset()
        self.partner.invalidate_recordset()
        self.assertTrue(next_bill.currency_id.is_zero(next_bill.amount_residual))
        self.assertTrue(
            self.env.company.currency_id.is_zero(
                self.partner.avea_supplier_credit_available
            )
        )

    def test_pay_bills_wizard_credit_covers_gap_when_pay_now_is_full_due(self):
        today = fields.Date.context_today(self.env.user)
        first = self._create_vendor_move(
            "in_invoice", 6691.60, "INV-CREDIT-FULL-SRC", today, due=today
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        surplus = 1308.40
        seed = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "payment_amount": first.amount_residual + surplus,
                "leftover_action": "supplier_credit",
            }
        )
        for line in seed.line_ids:
            if line.bill_id == first:
                line.pay = True
                line.amount = first.amount_residual
            else:
                line.pay = False
                line.amount = 0.0
        seed.action_pay()
        next_bill = self._create_vendor_move(
            "in_invoice", 2000.0, "INV-CREDIT-FULL-DST", today, due=today
        )
        remainder = next_bill.amount_residual - surplus
        wizard = self.env["avea.supplier.pay.bills.wizard"].create(
            {
                "partner_id": self.partner.id,
                "pay_date": today,
                "journal_id": journal.id,
                "use_supplier_credit": True,
                "payment_amount": remainder,
            }
        )
        for line in wizard.line_ids:
            if line.bill_id == next_bill:
                line.pay = True
                line.amount = next_bill.amount_residual
            else:
                line.pay = False
                line.amount = 0.0
        wizard.action_pay()
        next_bill.invalidate_recordset()
        self.partner.invalidate_recordset()
        self.assertTrue(next_bill.currency_id.is_zero(next_bill.amount_residual))
        self.assertTrue(
            self.env.company.currency_id.is_zero(
                self.partner.avea_supplier_credit_available
            )
        )

    def test_opening_arrears_creates_open_bill(self):
        equity = self.env["account.account"].search(
            [
                ("company_ids", "in", self.env.company.id),
                ("account_type", "in", ("equity", "equity_unaffected")),
            ],
            limit=1,
        )
        if not equity:
            self.skipTest("No equity account for opening arrears")
        wizard = self.env["avea.supplier.opening.arrears.wizard"].create(
            {
                "partner_id": self.partner.id,
                "bill_date": "2026-09-01",
                "amount": 10737.05,
                "ref": "Previous system",
                "offset_account_id": equity.id,
            }
        )
        wizard.action_create_arrears()
        bill = self.env["account.move"].search(
            [
                ("partner_id", "=", self.partner.id),
                ("invoice_origin", "ilike", "Opening arrears"),
            ],
            limit=1,
        )
        self.assertTrue(bill)
        self.assertEqual(bill.payment_state, "not_paid")
        self.assertAlmostEqual(bill.amount_residual, 10737.05, places=2)
        self.assertEqual(bill.avea_supplier_bill_source, "arrears")

    def test_bill_shows_what_reduced_it_and_hides_used_credit_notes(self):
        today = fields.Date.context_today(self.env.user)
        arrears = self._create_vendor_move(
            "in_invoice",
            31626.90,
            "Closing Balance as at: 02/09/2026",
            today,
            due=today,
        )
        journal = self._pay_journal()
        if not journal:
            self.skipTest("No Avea cash/bank journal is configured")
        applied_amount = 1308.40
        self.env["avea.stock.mixin"]._avea_pay_vendor_bill(
            arrears,
            journal,
            self.partner,
            self.env.company,
            today,
            "Closing Balance as at: 02/09/2026, INV0050375",
            amount=applied_amount,
        )
        arrears.invalidate_recordset()
        self.assertAlmostEqual(arrears.avea_amount_paid, applied_amount, places=2)
        html = (arrears.avea_applied_html or "").replace("\xa0", " ")
        self.assertIn("Bank / cash payment", html)
        self.assertIn("130840", re.sub(r"\D", "", html))

        used_credit = self._create_vendor_move(
            "in_refund", 51.75, "CN-USED", today, due=today
        )
        self.env["avea.stock.mixin"]._avea_apply_supplier_credits_to_bill(
            arrears, self.partner, self.env.company
        )
        open_credit = self._create_vendor_move(
            "in_refund", 379.50, "CN-OPEN", today, due=today
        )
        self.partner.invalidate_recordset()
        open_credit.invalidate_recordset()
        used_credit.invalidate_recordset()
        self.assertIn(open_credit, self.partner.avea_open_credit_move_ids)
        self.assertNotIn(used_credit, self.partner.avea_open_credit_move_ids)
        self.assertNotIn(open_credit, self.partner.avea_open_vendor_move_ids)
        Move = self.env["account.move"]
        unused = Move.search(
            [
                ("move_type", "=", "in_refund"),
                ("amount_residual", "!=", 0),
                ("id", "in", (open_credit.id, used_credit.id)),
            ]
        )
        self.assertEqual(unused, open_credit)
