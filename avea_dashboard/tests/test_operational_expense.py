# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install", "avea_till")
class TestAveaOperationalExpense(TransactionCase):
    def _expense_account_id(self):
        return (
            self.env["account.account"]
            .search(
                [
                    ("company_ids", "in", self.env.company.id),
                    ("account_type", "in", ("expense", "expense_other")),
                ],
                limit=1,
            )
            .id
        )

    def test_drawings_does_not_require_payee(self):
        drawings = self.env["account.account"].search(
            [
                ("code", "=", "300070"),
                ("company_ids", "in", self.env.company.id),
            ],
            limit=1,
        )
        journals = self.env.company._avea_expense_journals()
        if not drawings or not journals:
            return
        journal = journals[0]
        wizard = self.env["avea.operational.expense.wizard"].create(
            {
                "description": "FNB App Payment To Dlv",
                "amount": 2500.0,
                "expense_date": "2026-09-09",
                "expense_account_id": drawings.id,
                "paid_from_journal_id": journal.id,
                "company_id": self.env.company.id,
            }
        )
        self.assertTrue(wizard.is_drawings)
        wizard._avea_resolve_partner()
        statement_line = wizard._avea_post_drawings()
        self.assertTrue(statement_line)
        self.assertAlmostEqual(statement_line.amount, -2500.0, places=2)
        counterpart = statement_line.move_id.line_ids.filtered(
            lambda aml: aml.account_id == drawings
        )
        self.assertTrue(counterpart)

    def test_resolve_partner_requires_selection(self):
        wizard = self.env["avea.operational.expense.wizard"].create(
            {
                "description": "Test",
                "amount": 10.0,
                "expense_account_id": self._expense_account_id(),
            }
        )
        with self.assertRaises(UserError):
            wizard._avea_resolve_partner()

    def test_name_create_supplier_from_expense_context(self):
        Partner = self.env["res.partner"].with_context(
            avea_operational_expense_supplier=True
        )
        partner_id, display_name = Partner.name_create("Expense Wizard Supplier")
        partner = Partner.browse(partner_id)
        self.assertEqual(display_name, partner.display_name)
        self.assertEqual(partner.name, "Expense Wizard Supplier")
        self.assertGreaterEqual(partner.supplier_rank, 1)

    def test_name_create_employee_from_salary_payee_context(self):
        Partner = self.env["res.partner"].with_context(
            avea_operational_expense_supplier=True,
            avea_expense_payee_person=True,
            avea_staff_payee=True,
        )
        partner_id, display_name = Partner.name_create("Emily Salar")
        partner = Partner.browse(partner_id)
        self.assertEqual(display_name, partner.display_name)
        self.assertTrue(partner.avea_is_employee)
        self.assertFalse(partner.is_company)
        self.assertEqual(partner.supplier_rank, 0)

    def test_name_search_accepts_odoo19_domain_keyword(self):
        Partner = self.env["res.partner"].with_context(
            avea_operational_expense_supplier=True
        )
        results = Partner.name_search("Expense", domain=[], operator="ilike", limit=8)
        self.assertIsInstance(results, list)
