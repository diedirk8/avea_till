# -*- coding: utf-8 -*-
from datetime import datetime, timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install", "avea_till")
class TestAveaLoyaltyCentre(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({"name": "Loyalty Test Co"})
        cls.env.user.write(
            {
                "company_id": cls.company.id,
                "company_ids": [(4, cls.company.id)],
            }
        )
        cls.env = cls.env(
            context=dict(cls.env.context, allowed_company_ids=[cls.company.id])
        )
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Club Member Pat",
                "customer_rank": 1,
                "email": "pat.loyalty@example.com",
                "company_id": cls.company.id,
            }
        )

    def _centre(self):
        action = self.env["avea.loyalty.centre"].action_open()
        return self.env["avea.loyalty.centre"].browse(action["res_id"])

    def test_open_creates_club_and_reads_pe_style_rates(self):
        centre = self._centre()
        program = centre.program_id
        self.assertTrue(program)
        self.assertEqual(program.program_type, "loyalty")
        self.assertFalse(program.avea_promotion_id)
        self.assertEqual(centre.earn_mode, "money")
        self.assertAlmostEqual(centre.earn_amount, 100.0, places=2)
        self.assertAlmostEqual(centre.point_value, 1.0, places=2)
        self.assertEqual(centre.expiry_mode, "never")
        self.assertIn("1 point", centre.deal_summary)

    def test_save_updates_live_rule_and_reward(self):
        centre = self._centre()
        centre.write(
            {
                "program_name": "Pets Empire Club",
                "earn_mode": "money",
                "earn_amount": 50.0,
                "point_value": 1.0,
                "expiry_mode": "inactivity",
                "expiry_months": "12",
                "active": True,
            }
        )
        centre.action_save_settings()
        program = self.env["loyalty.program"]._avea_club_program()
        self.assertEqual(program.name, "Pets Empire Club")
        self.assertAlmostEqual(program._avea_club_rule().reward_point_amount, 0.02, places=4)
        self.assertEqual(program._avea_club_rule().reward_point_mode, "money")
        self.assertAlmostEqual(program._avea_club_reward().discount, 1.0, places=2)
        self.assertEqual(program._avea_club_reward().discount_mode, "per_point")
        self.assertEqual(program.avea_expiry_mode, "inactivity")
        self.assertEqual(program.avea_expiry_months, 12)

    def test_extra_loyalty_promotion_is_not_the_club(self):
        club = self.env["loyalty.program"]._avea_club_program(create=True)
        extra = self.env["avea.promotion"].create(
            {
                "name": "Bonus weekend points",
                "deal_type": "extra_loyalty_points",
                "loyalty_points": 5,
                "loyalty_points_mode": "order",
                "open_ended": True,
            }
        )
        extra.flush_recordset()
        self.assertTrue(extra.program_id)
        self.assertEqual(extra.program_id.program_type, "loyalty")
        found = self.env["loyalty.program"]._avea_club_program()
        self.assertEqual(found, club)
        self.assertNotEqual(found, extra.program_id)

    def test_balances_and_adjust_points(self):
        centre = self._centre()
        program = centre.program_id
        card = self.env["loyalty.card"].create(
            {
                "program_id": program.id,
                "partner_id": self.partner.id,
                "points": 12.0,
            }
        )
        self.env["loyalty.history"].create(
            {
                "card_id": card.id,
                "description": "Till sale 009900",
                "issued": 12.0,
                "used": 0.0,
            }
        )
        centre = self._centre()
        self.assertGreaterEqual(centre.members_with_balance, 1)
        self.assertAlmostEqual(centre.points_in_circulation, 12.0, places=2)
        member = centre.member_ids.filtered(lambda row: row.partner_id == self.partner)
        self.assertTrue(member)
        self.assertEqual(member.points_display, "12 pts")
        adjust = self.env["avea.loyalty.adjust"].create(
            {
                "program_id": program.id,
                "partner_id": self.partner.id,
                "points_delta": 3.0,
                "reason": "Goodwill",
            }
        )
        adjust.action_apply()
        self.assertAlmostEqual(card.points, 15.0, places=2)
        self.assertTrue(
            card.history_ids.filtered(lambda row: row.description == "Goodwill")
        )

    def test_inactivity_expiry_zeros_quiet_balances(self):
        centre = self._centre()
        program = centre.program_id
        card = self.env["loyalty.card"].create(
            {
                "program_id": program.id,
                "partner_id": self.partner.id,
                "points": 40.0,
            }
        )
        history = self.env["loyalty.history"].create(
            {
                "card_id": card.id,
                "description": "Old till sale",
                "issued": 40.0,
                "used": 0.0,
            }
        )
        stale = fields.Datetime.now() - timedelta(days=400)
        self.env.cr.execute(
            "UPDATE loyalty_history SET create_date = %s WHERE id = %s",
            [stale, history.id],
        )
        history.invalidate_recordset(["create_date"])
        program.write({"avea_expiry_mode": "inactivity", "avea_expiry_months": 12})
        program._avea_expire_loyalty_points()
        self.assertAlmostEqual(card.points, 0.0, places=2)
        self.assertTrue(
            card.history_ids.filtered(lambda row: "Expired" in (row.description or ""))
        )

    def test_from_earn_expiry_keeps_recent_points(self):
        centre = self._centre()
        program = centre.program_id
        card = self.env["loyalty.card"].create(
            {
                "program_id": program.id,
                "partner_id": self.partner.id,
                "points": 20.0,
            }
        )
        old = self.env["loyalty.history"].create(
            {
                "card_id": card.id,
                "description": "Old batch",
                "issued": 10.0,
                "used": 0.0,
            }
        )
        self.env["loyalty.history"].create(
            {
                "card_id": card.id,
                "description": "New batch",
                "issued": 10.0,
                "used": 0.0,
            }
        )
        stale = datetime(2024, 1, 15, 10, 0, 0)
        self.env.cr.execute(
            "UPDATE loyalty_history SET create_date = %s WHERE id = %s",
            [stale, old.id],
        )
        old.invalidate_recordset(["create_date"])
        program.write({"avea_expiry_mode": "from_earn", "avea_expiry_months": 12})
        program._avea_expire_loyalty_points()
        self.assertAlmostEqual(card.points, 10.0, places=2)

    def test_adjust_cannot_go_negative(self):
        centre = self._centre()
        self.env["loyalty.card"].create(
            {
                "program_id": centre.program_id.id,
                "partner_id": self.partner.id,
                "points": 2.0,
            }
        )
        adjust = self.env["avea.loyalty.adjust"].create(
            {
                "program_id": centre.program_id.id,
                "partner_id": self.partner.id,
                "points_delta": -5.0,
                "reason": "Correction",
            }
        )
        with self.assertRaises(UserError):
            adjust.action_apply()
