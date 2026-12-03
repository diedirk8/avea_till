from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models

AVEA_EXPIRY_NEVER = "never"
AVEA_EXPIRY_INACTIVITY = "inactivity"
AVEA_EXPIRY_FROM_EARN = "from_earn"


class LoyaltyProgram(models.Model):
    _inherit = "loyalty.program"

    avea_is_combo = fields.Boolean(string="Avea Combo Price", default=False)
    avea_combo_price = fields.Float(string="Avea Combo Price", digits="Product Price")
    avea_combo_components = fields.Json(string="Avea Combo Components", default=list)
    avea_promotion_id = fields.Many2one("avea.promotion", ondelete="set null", copy=False)
    avea_expiry_mode = fields.Selection(
        [
            (AVEA_EXPIRY_NEVER, "Never"),
            (AVEA_EXPIRY_INACTIVITY, "After no earn or redeem"),
            (AVEA_EXPIRY_FROM_EARN, "From the date points were earned"),
        ],
        string="Loyalty expiry",
        default=AVEA_EXPIRY_NEVER,
        required=True,
    )
    avea_expiry_months = fields.Integer(
        string="Loyalty expiry months",
        default=12,
    )

    def _avea_is_club_program(self):
        self.ensure_one()
        return (
            self.program_type == "loyalty"
            and not self.avea_is_combo
            and not self.avea_promotion_id
        )

    @api.model
    def _avea_club_program_domain(self, company=None):
        company = company or self.env.company
        return [
            ("program_type", "=", "loyalty"),
            ("company_id", "=", company.id),
            ("avea_is_combo", "=", False),
            ("avea_promotion_id", "=", False),
        ]

    @api.model
    def _avea_club_program(self, company=None, create=False):
        company = company or self.env.company
        domain = self._avea_club_program_domain(company)
        programs = self.sudo().search(domain + [("active", "=", True)])
        if not programs:
            programs = self.sudo().search(domain)
        if len(programs) > 1:
            ranked = programs.sorted(
                lambda program: (
                    self.env["loyalty.card"].sudo().search_count(
                        [("program_id", "=", program.id)]
                    ),
                    program.id,
                ),
                reverse=True,
            )
            programs = ranked[:1]
        if programs:
            return programs[0]
        if not create:
            return self.browse()
        return self.sudo().create(
            {
                "name": _("%s Loyalty") % company.name,
                "program_type": "loyalty",
                "trigger": "auto",
                "applies_on": "both",
                "pos_ok": True,
                "portal_visible": True,
                "company_id": company.id,
                "currency_id": company.currency_id.id,
                "avea_expiry_mode": AVEA_EXPIRY_NEVER,
                "avea_expiry_months": 12,
                "rule_ids": [
                    (
                        0,
                        0,
                        {
                            "reward_point_mode": "money",
                            "reward_point_amount": 0.01,
                            "minimum_qty": 1,
                        },
                    )
                ],
                "reward_ids": [
                    (
                        0,
                        0,
                        {
                            "reward_type": "discount",
                            "required_points": 1,
                            "discount": 1,
                            "discount_mode": "per_point",
                            "discount_applicability": "order",
                            "description": _("R1 off per point"),
                        },
                    )
                ],
            }
        )

    def _avea_club_rule(self):
        self.ensure_one()
        return self.rule_ids[:1]

    def _avea_club_reward(self):
        self.ensure_one()
        rewards = self.reward_ids.filtered(
            lambda reward: reward.reward_type == "discount"
        )
        return rewards[:1] or self.reward_ids[:1]

    def _avea_expiry_cutoff_date(self):
        self.ensure_one()
        months = max(int(self.avea_expiry_months or 0), 1)
        return fields.Date.context_today(self) - relativedelta(months=months)

    def _avea_card_last_activity_date(self, card):
        history = card.history_ids
        if history:
            latest = max(history.mapped("create_date"))
            return fields.Datetime.to_datetime(latest).date()
        if card.create_date:
            return fields.Datetime.to_datetime(card.create_date).date()
        return fields.Date.context_today(self)

    def _avea_points_expired_from_earn(self, card, cutoff):
        lots = []
        histories = card.history_ids.sorted(lambda row: (row.create_date, row.id))
        for row in histories:
            issued = row.issued or 0.0
            used = row.used or 0.0
            if issued > 0:
                lots.append(
                    [fields.Datetime.to_datetime(row.create_date).date(), issued]
                )
            remaining_used = used
            for lot in lots:
                if remaining_used <= 0:
                    break
                take = min(lot[1], remaining_used)
                lot[1] -= take
                remaining_used -= take
        expired = sum(lot[1] for lot in lots if lot[0] < cutoff)
        return min(max(expired, 0.0), card.points or 0.0)

    def _avea_write_expired_points(self, card, expired, reason):
        if expired <= 0:
            return
        new_balance = max((card.points or 0.0) - expired, 0.0)
        card.with_context(loyalty_no_mail=True).sudo().write({"points": new_balance})
        self.env["loyalty.history"].sudo().create(
            {
                "card_id": card.id,
                "description": reason,
                "issued": 0.0,
                "used": expired,
            }
        )

    def _avea_expire_loyalty_points(self):
        expired_cards = 0
        expired_points = 0.0
        for program in self:
            if (
                not program._avea_is_club_program()
                or program.avea_expiry_mode == AVEA_EXPIRY_NEVER
            ):
                continue
            cutoff = program._avea_expiry_cutoff_date()
            cards = (
                self.env["loyalty.card"]
                .sudo()
                .search(
                    [
                        ("program_id", "=", program.id),
                        ("active", "=", True),
                        ("points", ">", 0),
                    ]
                )
            )
            months = max(int(program.avea_expiry_months or 0), 1)
            if program.avea_expiry_mode == AVEA_EXPIRY_INACTIVITY:
                reason = _("Expired after %s months with no earn or redeem") % months
                for card in cards:
                    last = program._avea_card_last_activity_date(card)
                    if last < cutoff:
                        expired = card.points or 0.0
                        program._avea_write_expired_points(card, expired, reason)
                        if expired:
                            expired_cards += 1
                            expired_points += expired
            elif program.avea_expiry_mode == AVEA_EXPIRY_FROM_EARN:
                reason = _("Expired: unused points older than %s months") % months
                for card in cards:
                    expired = program._avea_points_expired_from_earn(card, cutoff)
                    program._avea_write_expired_points(card, expired, reason)
                    if expired:
                        expired_cards += 1
                        expired_points += expired
        return expired_cards, expired_points

    def _avea_expiry_preview(self):
        self.ensure_one()
        if self.avea_expiry_mode == AVEA_EXPIRY_NEVER:
            return 0, 0.0
        cutoff = self._avea_expiry_cutoff_date()
        cards = (
            self.env["loyalty.card"]
            .sudo()
            .search(
                [
                    ("program_id", "=", self.id),
                    ("active", "=", True),
                    ("points", ">", 0),
                ]
            )
        )
        card_count = 0
        points = 0.0
        for card in cards:
            if self.avea_expiry_mode == AVEA_EXPIRY_INACTIVITY:
                last = self._avea_card_last_activity_date(card)
                expired = card.points if last < cutoff else 0.0
            else:
                expired = self._avea_points_expired_from_earn(card, cutoff)
            if expired:
                card_count += 1
                points += expired
        return card_count, points

    @api.model
    def _cron_avea_expire_loyalty_points(self):
        programs = self.search(
            [
                ("program_type", "=", "loyalty"),
                ("avea_is_combo", "=", False),
                ("avea_promotion_id", "=", False),
                ("avea_expiry_mode", "!=", AVEA_EXPIRY_NEVER),
            ]
        )
        programs._avea_expire_loyalty_points()

    @api.model
    def _load_pos_data_fields(self, config):
        fields_list = super()._load_pos_data_fields(config)
        fields_list += [
            "active",
            "pos_config_ids",
            "avea_is_combo",
            "avea_combo_price",
            "avea_combo_components",
            "avea_promotion_id",
        ]
        return fields_list
