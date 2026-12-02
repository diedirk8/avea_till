# -*- coding: utf-8 -*-
from odoo import api, fields, models

from odoo.addons.avea_till.models.till.loyalty_display import (
    format_loyalty_points_label,
)

_LOYALTY_HISTORY_LIMIT = 80


class ResPartner(models.Model):
    _inherit = "res.partner"

    avea_loyalty_card_ids = fields.One2many(
        "loyalty.card",
        "partner_id",
        string="Loyalty cards",
    )
    avea_loyalty_points = fields.Float(
        string="Loyalty points",
        compute="_compute_avea_loyalty_points",
        store=True,
        digits=(16, 2),
        help="Points on active loyalty club cards. Gift cards and store credit are not included.",
    )
    avea_loyalty_points_display = fields.Char(
        string="Loyalty",
        compute="_compute_avea_loyalty_points_display",
    )
    avea_loyalty_history_ids = fields.Many2many(
        "loyalty.history",
        string="Loyalty activity",
        compute="_compute_avea_loyalty_history_ids",
        readonly=True,
    )

    @api.model
    def _avea_loyalty_card_domain(self, partner_ids):
        today = fields.Date.context_today(self)
        return [
            ("partner_id", "in", list(partner_ids)),
            ("active", "=", True),
            ("program_id.program_type", "=", "loyalty"),
            ("program_id.active", "=", True),
            "|",
            ("expiration_date", "=", False),
            ("expiration_date", ">=", today),
        ]

    def _avea_loyalty_cards(self):
        self.ensure_one()
        if not self.id:
            return self.env["loyalty.card"]
        return (
            self.env["loyalty.card"]
            .sudo()
            .search(self._avea_loyalty_card_domain(self.ids))
        )

    @api.depends(
        "avea_loyalty_card_ids.points",
        "avea_loyalty_card_ids.active",
        "avea_loyalty_card_ids.expiration_date",
        "avea_loyalty_card_ids.program_id.program_type",
        "avea_loyalty_card_ids.program_id.active",
    )
    def _compute_avea_loyalty_points(self):
        totals = dict.fromkeys(self.ids, 0.0)
        if self.ids:
            grouped = (
                self.env["loyalty.card"]
                .sudo()
                .read_group(
                    self._avea_loyalty_card_domain(self.ids),
                    ["points:sum"],
                    ["partner_id"],
                )
            )
            for row in grouped:
                partner = row.get("partner_id")
                if partner:
                    totals[partner[0]] = row.get("points", 0.0) or 0.0
        for partner in self:
            partner.avea_loyalty_points = totals.get(partner.id, 0.0)

    @api.depends("avea_loyalty_points")
    def _compute_avea_loyalty_points_display(self):
        for partner in self:
            partner.avea_loyalty_points_display = format_loyalty_points_label(
                partner.avea_loyalty_points
            )

    def _compute_avea_loyalty_history_ids(self):
        History = self.env["loyalty.history"].sudo()
        for partner in self:
            cards = partner._avea_loyalty_cards()
            if not cards:
                partner.avea_loyalty_history_ids = History
                continue
            history = History.search(
                [("card_id", "in", cards.ids)],
                order="id desc",
                limit=_LOYALTY_HISTORY_LIMIT,
            )
            partner.avea_loyalty_history_ids = history
