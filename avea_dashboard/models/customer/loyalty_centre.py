# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import format_date, formatLang

from odoo.addons.avea_till.models.till.loyalty_display import (
    format_loyalty_points_label,
)

AVEA_EXPIRY_NEVER = "never"
AVEA_EXPIRY_INACTIVITY = "inactivity"
AVEA_EXPIRY_FROM_EARN = "from_earn"

_MEMBER_LIMIT = 50


class AveaLoyaltyCentreMember(models.TransientModel):
    _name = "avea.loyalty.centre.member"
    _description = "Loyalty centre member"
    _order = "points desc, id"

    centre_id = fields.Many2one(
        "avea.loyalty.centre",
        required=True,
        ondelete="cascade",
    )
    partner_id = fields.Many2one("res.partner", string="Customer", readonly=True)
    card_id = fields.Many2one("loyalty.card", readonly=True)
    points = fields.Float(string="Points", digits=(16, 2), readonly=True)
    points_display = fields.Char(string="Balance", readonly=True)
    last_activity = fields.Date(string="Last activity", readonly=True)
    last_activity_display = fields.Char(string="Last activity", readonly=True)

    def action_open_customer(self):
        self.ensure_one()
        if not self.partner_id:
            raise UserError(_("This card is not linked to a customer."))
        return self.partner_id.action_avea_open_customer()

    def action_adjust_points(self):
        self.ensure_one()
        return self.centre_id._action_open_adjust(partner=self.partner_id)


class AveaLoyaltyCentre(models.TransientModel):
    _name = "avea.loyalty.centre"
    _description = "Loyalty centre"
    _rec_name = "program_name"

    program_id = fields.Many2one("loyalty.program", readonly=True)
    currency_id = fields.Many2one(
        "res.currency",
        default=lambda self: self.env.company.currency_id,
    )
    program_name = fields.Char(string="Club name")
    active = fields.Boolean(string="Club is on")
    earn_mode = fields.Selection(
        [
            ("money", "Spend"),
            ("order", "Each sale"),
        ],
        string="How they earn",
        default="money",
        required=True,
    )
    earn_amount = fields.Monetary(
        string="Spend for 1 point",
        currency_field="currency_id",
        help="1 point for every this amount spent.",
    )
    earn_points_per_sale = fields.Float(
        string="Points per sale",
        digits=(16, 2),
        default=1.0,
    )
    point_value = fields.Monetary(
        string="1 point is worth",
        currency_field="currency_id",
        help="Rand value of one point when they redeem on the till.",
    )
    expiry_mode = fields.Selection(
        [
            (AVEA_EXPIRY_NEVER, "Never"),
            (AVEA_EXPIRY_INACTIVITY, "After no earn or redeem"),
            (AVEA_EXPIRY_FROM_EARN, "From the date points were earned"),
        ],
        string="Points expire",
        default=AVEA_EXPIRY_NEVER,
        required=True,
    )
    expiry_months = fields.Selection(
        [
            ("3", "3 months"),
            ("6", "6 months"),
            ("12", "12 months"),
            ("18", "18 months"),
            ("24", "2 years"),
            ("36", "3 years"),
            ("60", "5 years"),
        ],
        string="After",
        default="12",
    )
    deal_summary = fields.Char(compute="_compute_deal_summary")
    expiry_summary = fields.Char(compute="_compute_deal_summary")
    member_count = fields.Integer(readonly=True)
    members_with_balance = fields.Integer(readonly=True)
    points_in_circulation = fields.Float(digits=(16, 2), readonly=True)
    points_in_circulation_display = fields.Char(readonly=True)
    points_earned_mtd = fields.Float(digits=(16, 2), readonly=True)
    points_redeemed_mtd = fields.Float(digits=(16, 2), readonly=True)
    liability_amount = fields.Monetary(
        currency_field="currency_id",
        readonly=True,
    )
    expiry_preview_members = fields.Integer(readonly=True)
    expiry_preview_points_display = fields.Char(readonly=True)
    member_search = fields.Char(string="Find a customer")
    member_ids = fields.One2many(
        "avea.loyalty.centre.member",
        "centre_id",
        string="Balances",
    )

    @api.depends(
        "earn_mode",
        "earn_amount",
        "earn_points_per_sale",
        "point_value",
        "expiry_mode",
        "expiry_months",
        "currency_id",
        "expiry_preview_members",
        "expiry_preview_points_display",
    )
    def _compute_deal_summary(self):
        for centre in self:
            currency = centre.currency_id or self.env.company.currency_id
            point_value = centre.point_value or 0.0
            if centre.earn_mode == "order":
                earn = _("%s per till sale") % format_loyalty_points_label(
                    centre.earn_points_per_sale or 0.0
                )
            else:
                spend = formatLang(
                    self.env, centre.earn_amount or 0.0, currency_obj=currency
                )
                earn = _("1 point for every %s spent") % spend
            redeem = _("1 point is worth %s off") % formatLang(
                self.env, point_value, currency_obj=currency
            )
            back = ""
            if centre.earn_mode == "money" and (centre.earn_amount or 0) > 0 and point_value:
                percent = (point_value / centre.earn_amount) * 100.0
                back = _(" About %.1f%% back.") % percent
            centre.deal_summary = f"{earn}. {redeem}.{back}"
            months = centre.expiry_months or "12"
            if centre.expiry_mode == AVEA_EXPIRY_NEVER:
                summary = _("Points do not expire.")
            elif centre.expiry_mode == AVEA_EXPIRY_INACTIVITY:
                summary = _(
                    "The whole balance expires if they do not earn or redeem for %s months."
                ) % months
            else:
                summary = _(
                    "Each batch of points expires %s months after it was earned."
                ) % months
            preview = centre.expiry_preview_members
            if preview and centre.expiry_mode != AVEA_EXPIRY_NEVER:
                summary = _(
                    "%(rule)s Today that would touch %(members)s members (%(points)s)."
                ) % {
                    "rule": summary,
                    "members": preview,
                    "points": centre.expiry_preview_points_display or "0 pts",
                }
            centre.expiry_summary = summary

    @api.model
    def action_open(self, member_search=None):
        program = self.env["loyalty.program"]._avea_club_program(create=True)
        centre = self.create(self._centre_vals_from_program(program, member_search))
        centre._populate_members()
        return {
            "type": "ir.actions.act_window",
            "name": _("Loyalty"),
            "res_model": self._name,
            "view_mode": "form",
            "res_id": centre.id,
            "target": "current",
            "context": {"avea_customer_workspace": True},
        }

    @api.model
    def _centre_vals_from_program(self, program, member_search=None):
        rule = program._avea_club_rule()
        reward = program._avea_club_reward()
        earn_mode = rule.reward_point_mode if rule.reward_point_mode in ("money", "order") else "money"
        amount = rule.reward_point_amount or 0.0
        earn_amount = 100.0
        earn_points_per_sale = 1.0
        if earn_mode == "money" and amount > 0:
            earn_amount = round(1.0 / amount, 2)
        elif earn_mode == "order":
            earn_points_per_sale = amount or 1.0
        point_value = reward.discount if reward and reward.discount_mode == "per_point" else 1.0
        cards = self.env["loyalty.card"].sudo().search(
            [("program_id", "=", program.id), ("active", "=", True)]
        )
        with_balance = cards.filtered(lambda card: (card.points or 0.0) > 0)
        points = sum(with_balance.mapped("points"))
        today = fields.Date.context_today(self)
        month_start = today.replace(day=1)
        history = self.env["loyalty.history"].sudo().search(
            [
                ("card_id", "in", cards.ids),
                ("create_date", ">=", fields.Datetime.to_datetime(month_start)),
            ]
        )
        preview_members, preview_points = program._avea_expiry_preview()
        months = str(program.avea_expiry_months or 12)
        if months not in {"3", "6", "12", "18", "24", "36", "60"}:
            months = "12"
        return {
            "program_id": program.id,
            "currency_id": (program.currency_id or self.env.company.currency_id).id,
            "program_name": program.name,
            "active": program.active,
            "earn_mode": earn_mode,
            "earn_amount": earn_amount,
            "earn_points_per_sale": earn_points_per_sale,
            "point_value": point_value or 1.0,
            "expiry_mode": program.avea_expiry_mode or AVEA_EXPIRY_NEVER,
            "expiry_months": months,
            "member_count": len(cards.filtered("partner_id")),
            "members_with_balance": len(with_balance),
            "points_in_circulation": points,
            "points_in_circulation_display": format_loyalty_points_label(points),
            "points_earned_mtd": sum(history.mapped("issued")),
            "points_redeemed_mtd": sum(history.mapped("used")),
            "liability_amount": points * (point_value or 0.0),
            "expiry_preview_members": preview_members,
            "expiry_preview_points_display": format_loyalty_points_label(preview_points),
            "member_search": member_search or False,
        }

    def _populate_members(self):
        self.ensure_one()
        self.member_ids.unlink()
        program = self.program_id
        if not program:
            return
        Card = self.env["loyalty.card"].sudo()
        domain = [
            ("program_id", "=", program.id),
            ("active", "=", True),
            ("partner_id", "!=", False),
        ]
        search = (self.member_search or "").strip()
        if search:
            partners = self.env["res.partner"].sudo().search(
                [
                    "|",
                    "|",
                    "|",
                    ("name", "ilike", search),
                    ("phone", "ilike", search),
                    ("mobile", "ilike", search),
                    ("email", "ilike", search),
                ],
                limit=80,
            )
            domain.append(("partner_id", "in", partners.ids))
        else:
            domain.append(("points", ">", 0))
        cards = Card.search(domain, order="points desc, id desc", limit=_MEMBER_LIMIT)
        last_activity = {}
        if cards:
            grouped = (
                self.env["loyalty.history"]
                .sudo()
                .read_group(
                    [("card_id", "in", cards.ids)],
                    ["create_date:max"],
                    ["card_id"],
                )
            )
            for row in grouped:
                card = row.get("card_id")
                latest = row.get("create_date")
                if card and latest:
                    last_activity[card[0]] = fields.Datetime.to_datetime(latest).date()
        Member = self.env["avea.loyalty.centre.member"]
        for card in cards:
            activity = last_activity.get(card.id)
            if not activity and card.create_date:
                activity = fields.Datetime.to_datetime(card.create_date).date()
            Member.create(
                {
                    "centre_id": self.id,
                    "partner_id": card.partner_id.id,
                    "card_id": card.id,
                    "points": card.points or 0.0,
                    "points_display": format_loyalty_points_label(card.points or 0.0),
                    "last_activity": activity,
                    "last_activity_display": (
                        format_date(self.env, activity) if activity else ""
                    ),
                }
            )

    def _validate_settings(self):
        self.ensure_one()
        if self.earn_mode == "money" and (self.earn_amount or 0.0) <= 0:
            raise UserError(_("Enter how much they must spend to earn 1 point."))
        if self.earn_mode == "order" and (self.earn_points_per_sale or 0.0) <= 0:
            raise UserError(_("Enter how many points they earn on each sale."))
        if (self.point_value or 0.0) <= 0:
            raise UserError(_("Enter what 1 point is worth when they redeem."))

    def action_save_settings(self):
        self.ensure_one()
        self._validate_settings()
        program = self.program_id or self.env["loyalty.program"]._avea_club_program(
            create=True
        )
        if self.earn_mode == "money":
            rule_vals = {
                "reward_point_mode": "money",
                "reward_point_amount": 1.0 / self.earn_amount,
                "minimum_qty": 1,
            }
        else:
            rule_vals = {
                "reward_point_mode": "order",
                "reward_point_amount": self.earn_points_per_sale,
                "minimum_qty": 1,
            }
        rule = program._avea_club_rule()
        if rule:
            rule.sudo().write(rule_vals)
        else:
            self.env["loyalty.rule"].sudo().create({**rule_vals, "program_id": program.id})
        reward_vals = {
            "reward_type": "discount",
            "required_points": 1,
            "discount": self.point_value,
            "discount_mode": "per_point",
            "discount_applicability": "order",
            "description": _("R%s off per point") % self.point_value,
        }
        reward = program._avea_club_reward()
        if reward:
            if reward.description:
                reward_vals.pop("description", None)
            reward.sudo().write(reward_vals)
        else:
            self.env["loyalty.reward"].sudo().create(
                {**reward_vals, "program_id": program.id}
            )
        program.sudo().write(
            {
                "name": self.program_name or program.name,
                "active": bool(self.active),
                "pos_ok": True,
                "portal_visible": True,
                "avea_expiry_mode": self.expiry_mode or AVEA_EXPIRY_NEVER,
                "avea_expiry_months": int(self.expiry_months or 12),
            }
        )
        return self.action_open(member_search=self.member_search)

    def action_search_members(self):
        self.ensure_one()
        return self.action_open(member_search=self.member_search)

    def action_adjust_points(self):
        self.ensure_one()
        return self._action_open_adjust()

    def _action_open_adjust(self, partner=None):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Adjust points"),
            "res_model": "avea.loyalty.adjust",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_program_id": self.program_id.id,
                "default_partner_id": partner.id if partner else False,
            },
        }

    def action_run_expiry(self):
        self.ensure_one()
        if not self.program_id:
            return self.action_open()
        self.program_id._avea_expire_loyalty_points()
        return self.action_open(member_search=self.member_search)


class AveaLoyaltyAdjust(models.TransientModel):
    _name = "avea.loyalty.adjust"
    _description = "Adjust loyalty points"

    program_id = fields.Many2one("loyalty.program", required=True)
    partner_id = fields.Many2one(
        "res.partner",
        string="Customer",
        required=True,
    )
    points_delta = fields.Float(
        string="Add or remove",
        digits=(16, 2),
        required=True,
        help="Positive adds points. Negative takes points away.",
    )
    reason = fields.Char(string="Reason", required=True)

    def action_apply(self):
        self.ensure_one()
        if not self.points_delta:
            raise UserError(_("Enter how many points to add or remove."))
        if not (self.reason or "").strip():
            raise UserError(_("Enter a reason so the history is clear."))
        program = self.program_id or self.env["loyalty.program"]._avea_club_program(
            create=True
        )
        Card = self.env["loyalty.card"].sudo().with_context(loyalty_no_mail=True)
        card = Card.search(
            [
                ("program_id", "=", program.id),
                ("partner_id", "=", self.partner_id.id),
                ("active", "=", True),
            ],
            limit=1,
        )
        if not card:
            card = Card.create(
                {
                    "program_id": program.id,
                    "partner_id": self.partner_id.id,
                    "points": 0.0,
                }
            )
        new_balance = (card.points or 0.0) + self.points_delta
        if new_balance < 0:
            raise UserError(
                _("That would take the balance below zero. They have %s.")
                % format_loyalty_points_label(card.points or 0.0)
            )
        issued = self.points_delta if self.points_delta > 0 else 0.0
        used = abs(self.points_delta) if self.points_delta < 0 else 0.0
        self.env["loyalty.history"].sudo().create(
            {
                "card_id": card.id,
                "description": self.reason.strip(),
                "issued": issued,
                "used": used,
            }
        )
        card.write({"points": new_balance})
        return self.env["avea.loyalty.centre"].action_open()
