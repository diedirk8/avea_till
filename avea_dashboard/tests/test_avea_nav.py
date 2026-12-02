# -*- coding: utf-8 -*-
from odoo import Command
from odoo.tests import tagged
from odoo.addons.point_of_sale.tests.common import TestPoSCommon


@tagged("post_install", "-at_install", "avea_till")
class TestAveaNav(TestPoSCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls._create_user("owner", "avea_till.group_avea_owner")
        cls.manager = cls._create_user("manager", "avea_till.group_avea_manager")
        cls.cashier = cls._create_user("cashier", "avea_till.group_avea_cashier")

    @classmethod
    def _create_user(cls, role, xmlid):
        return cls.env["res.users"].create(
            {
                "name": "Avea Nav %s" % role.title(),
                "login": "avea_nav_%s@dev.local" % role,
                "email": "avea_nav_%s@dev.local" % role,
                "company_id": cls.env.company.id,
                "company_ids": [Command.set([cls.env.company.id])],
                "group_ids": [Command.set([cls.env.ref(xmlid).id])],
            }
        )

    def _section_ids(self, user):
        nav = user._avea_nav_structure()
        self.assertTrue(nav)
        return [section["id"] for section in nav["sections"]]

    def test_cashier_nav_is_minimal(self):
        nav = self.cashier._avea_nav_structure()
        self.assertEqual(nav["role"], "cashier")
        self.assertEqual(nav["sections"], [])
        self.assertTrue(nav["home"])
        self.assertEqual(nav["home"]["label"], "Today's Session")
        self.assertTrue(nav["sell"])
        self.assertFalse(nav["settings"])

    def test_manager_sees_operational_sections_without_settings(self):
        sections = self._section_ids(self.manager)
        self.assertEqual(
            sections,
            [
                "business",
                "sessions",
                "stock",
                "selling",
                "customers",
                "suppliers",
                "accounting",
                "money",
            ],
        )
        nav = self.manager._avea_nav_structure()
        self.assertTrue(nav["home"])
        self.assertEqual(nav["home"]["label"], "Home")
        self.assertTrue(nav["settings"])
        self.assertEqual(nav["settings"]["label"], "Settings")
        settings_labels = [item["label"] for item in nav["settings"]["items"]]
        self.assertIn("Data", settings_labels)
        self.assertIn("Credit Reasons", settings_labels)

    def test_owner_matches_manager_nav_except_employees(self):
        owner_nav = self.owner._avea_nav_structure()
        manager_nav = self.manager._avea_nav_structure()
        self.assertNotIn("employees", self._section_ids(self.manager))
        self.assertIn("employees", self._section_ids(self.owner))
        self.assertEqual(
            [section for section in self._section_ids(self.owner) if section != "employees"],
            self._section_ids(self.manager),
        )
        self.assertEqual(owner_nav["home"], manager_nav["home"])
        self.assertEqual(owner_nav["settings"], manager_nav["settings"])

    def test_manager_with_employee_access_sees_employees(self):
        group = self.env.ref("avea_till.group_avea_employee_access")
        self.manager.write({"group_ids": [Command.link(group.id)]})
        self.assertIn("employees", self._section_ids(self.manager))

    def test_business_section_excludes_overview(self):
        nav = self.manager._avea_nav_structure()
        business = next(s for s in nav["sections"] if s["id"] == "business")
        labels = {item["label"] for item in business["items"]}
        self.assertEqual(labels, {"Performance", "Transactions"})

    def test_accounting_section_and_money_nested_groups(self):
        nav = self.manager._avea_nav_structure()
        sessions = next(s for s in nav["sections"] if s["id"] == "sessions")
        self.assertEqual(
            [item["label"] for item in sessions["items"]],
            ["Session Dashboard", "Sales Ledger", "Quotes"],
        )

        selling = next(s for s in nav["sections"] if s["id"] == "selling")
        self.assertEqual(
            [item["label"] for item in selling["items"]],
            ["Promotions", "Price lists", "Sales Platforms"],
        )

        customers = next(s for s in nav["sections"] if s["id"] == "customers")
        self.assertEqual(customers["items"][0]["label"], "Customers")
        self.assertEqual(customers["items"][1]["label"], "Statement")
        self.assertEqual(customers["items"][2]["label"], "Loyalty")
        store_credit = customers["items"][3]
        self.assertEqual(store_credit["label"], "Store Credit")
        self.assertEqual(len(customers["items"]), 4)
        self.assertEqual(
            [item["label"] for item in store_credit["items"]],
            [
                "Credit Dashboard",
                "Customer Ledger",
                "Issue Credit",
                "Statements",
                "Outstanding Credit",
                "Credit Activity",
            ],
        )

        suppliers = next(s for s in nav["sections"] if s["id"] == "suppliers")
        self.assertEqual(
            [item["label"] for item in suppliers["items"]],
            ["Suppliers", "Statement", "Bills", "Payments"],
        )

        nav = self.owner._avea_nav_structure()
        employees = next(s for s in nav["sections"] if s["id"] == "employees")
        self.assertEqual(
            [item["label"] for item in employees["items"]],
            ["Employees", "Pay history"],
        )

        accounting = next(s for s in nav["sections"] if s["id"] == "accounting")
        accounting_labels = [item["label"] for item in accounting["items"]]
        self.assertEqual(
            accounting_labels[:2],
            ["Income & expense accounts", "Asset accounts"],
        )
        reports = accounting["items"][2]
        self.assertEqual(reports["label"], "Reports")
        report_labels = [item["label"] for item in reports["items"]]
        self.assertEqual(
            report_labels,
            [
                "Reports home",
                "Profit and loss",
                "Balance sheet",
                "Trial balance",
                "General ledger",
            ],
        )

        money = next(s for s in nav["sections"] if s["id"] == "money")
        money_labels = [item["label"] for item in money["items"]]
        self.assertNotIn("Accounts", money_labels)
        record_group = money["items"][-1]
        self.assertEqual(record_group["label"], "Record")
        record_labels = {item["label"] for item in record_group["items"]}
        self.assertIn("Manual Entry", record_labels)
        self.assertIn("Add Expense", record_labels)

    def test_stock_history_nested_group(self):
        nav = self.manager._avea_nav_structure()
        stock = next(s for s in nav["sections"] if s["id"] == "stock")
        op_labels = [item["label"] for item in stock["items"][:5]]
        self.assertEqual(
            op_labels,
            [
                "Products",
                "Receive Stock",
                "Stock Take",
                "Return Stock",
                "Use Stock",
            ],
        )
        history = stock["items"][5]
        self.assertEqual(history["label"], "History")
        self.assertIn("items", history)
        history_labels = [item["label"] for item in history["items"]]
        self.assertEqual(
            history_labels,
            [
                "Receive history",
                "Return history",
                "Stock take history",
                "Use stock history",
            ],
        )
