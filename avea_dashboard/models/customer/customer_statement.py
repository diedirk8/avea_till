# -*- coding: utf-8 -*-
from datetime import datetime, time, timedelta

from odoo import _, api, fields, models
from odoo.tools.misc import format_date

from odoo.addons.avea_till.models.till.loyalty_display import (
    format_loyalty_points_label,
)

from odoo.addons.avea_till.models.till.reporting_period import (
    PERIOD_CUSTOM,
    PERIOD_LAST_30,
    PERIOD_MTD,
    normalize_period_key,
)

PERIOD_LAST_MONTH = "last_month"

_PERIOD_SELECTION = [
    (PERIOD_MTD, "This month"),
    (PERIOD_LAST_MONTH, "Last month"),
    (PERIOD_LAST_30, "Last 30 days"),
    (PERIOD_CUSTOM, "Custom"),
]


class AveaCustomerStatementLine(models.TransientModel):
    _name = "avea.customer.statement.line"
    _description = "Customer statement line"
    _order = "sequence, date, id"

    statement_id = fields.Many2one(
        "avea.customer.statement",
        required=True,
        ondelete="cascade",
    )
    sequence = fields.Integer(default=10)
    date = fields.Date(string="Date")
    reference = fields.Char(string="Reference")
    transaction_type = fields.Char(string="Type")
    description = fields.Char(string="Description")
    debit = fields.Monetary(
        string="Debit",
        currency_field="currency_id",
    )
    credit = fields.Monetary(
        string="Credit",
        currency_field="currency_id",
    )
    balance = fields.Monetary(
        string="Balance",
        currency_field="currency_id",
    )
    currency_id = fields.Many2one(related="statement_id.currency_id")
    move_id = fields.Many2one("account.move", string="Entry")
    pos_order_id = fields.Many2one("pos.order", string="Till sale")
    is_opening = fields.Boolean()

    def action_open_document(self):
        self.ensure_one()
        if self.is_opening:
            return False
        ctx = dict(self.env.context, avea_customer_workspace=True)
        if self.pos_order_id:
            return self.pos_order_id.with_context(ctx).get_formview_action()
        if not self.move_id:
            return False
        move = self.move_id
        if move.move_type in ("out_invoice", "out_refund"):
            return move.with_context(ctx).get_formview_action()
        statement_line = self.env["account.bank.statement.line"].search(
            [("move_id", "=", move.id)],
            limit=1,
        )
        if statement_line:
            return statement_line.with_context(ctx).get_formview_action()
        return move.with_context(ctx).get_formview_action()


class AveaCustomerStatementOpenLine(models.TransientModel):
    _name = "avea.customer.statement.open.line"
    _description = "Customer statement open invoice"
    _order = "date, id"

    statement_id = fields.Many2one(
        "avea.customer.statement",
        required=True,
        ondelete="cascade",
    )
    move_id = fields.Many2one("account.move", string="Invoice")
    date = fields.Date(string="Date")
    reference = fields.Char(string="Invoice")
    description = fields.Char(string="What this is")
    amount_total = fields.Monetary(
        string="Original",
        currency_field="currency_id",
    )
    amount_residual = fields.Monetary(
        string="Still open",
        currency_field="currency_id",
    )
    currency_id = fields.Many2one(related="statement_id.currency_id")

    def action_open_document(self):
        self.ensure_one()
        if not self.move_id:
            return False
        return self.move_id.with_context(
            avea_customer_workspace=True
        ).get_formview_action()


class AveaCustomerStatementLoyaltyLine(models.TransientModel):
    _name = "avea.customer.statement.loyalty.line"
    _description = "Customer statement loyalty activity"
    _order = "sequence, date, id"

    statement_id = fields.Many2one(
        "avea.customer.statement",
        required=True,
        ondelete="cascade",
    )
    sequence = fields.Integer(default=10)
    date = fields.Date(string="Date")
    description = fields.Char(string="What happened")
    earned = fields.Float(string="Earned", digits=(16, 2))
    redeemed = fields.Float(string="Redeemed", digits=(16, 2))
    earned_display = fields.Char(compute="_compute_loyalty_line_display")
    redeemed_display = fields.Char(compute="_compute_loyalty_line_display")

    @api.depends("earned", "redeemed")
    def _compute_loyalty_line_display(self):
        for line in self:
            line.earned_display = (
                format_loyalty_points_label(line.earned) if line.earned else ""
            )
            line.redeemed_display = (
                format_loyalty_points_label(line.redeemed) if line.redeemed else ""
            )


class AveaCustomerStatement(models.TransientModel):
    _name = "avea.customer.statement"
    _description = "Customer statement"
    _inherit = ["avea.reporting.workspace.mixin", "avea.partner.statement.share"]

    partner_id = fields.Many2one(
        "res.partner",
        string="Customer",
        domain="[('customer_rank', '>', 0)]",
    )
    period = fields.Selection(
        _PERIOD_SELECTION,
        string="Period",
        default=PERIOD_MTD,
        required=True,
    )
    date_from = fields.Date(string="From")
    date_to = fields.Date(string="To")
    period_range_display = fields.Char(string="Range", readonly=True)
    currency_id = fields.Many2one(
        "res.currency",
        readonly=True,
    )
    opening_balance = fields.Monetary(
        string="Opening",
        currency_field="currency_id",
        readonly=True,
    )
    invoice_total = fields.Monetary(
        string="Invoices",
        currency_field="currency_id",
        readonly=True,
    )
    payment_total = fields.Monetary(
        string="Payments",
        currency_field="currency_id",
        readonly=True,
    )
    closing_balance = fields.Monetary(
        string="Closing",
        currency_field="currency_id",
        readonly=True,
    )
    movement = fields.Monetary(
        string="Movement",
        currency_field="currency_id",
        readonly=True,
    )
    line_ids = fields.One2many(
        "avea.customer.statement.line",
        "statement_id",
        string="Transactions",
        readonly=True,
    )
    open_line_ids = fields.One2many(
        "avea.customer.statement.open.line",
        "statement_id",
        string="Still unpaid",
        readonly=True,
    )
    loyalty_points = fields.Float(
        string="Loyalty points",
        digits=(16, 2),
        readonly=True,
    )
    loyalty_points_display = fields.Char(
        string="Loyalty",
        readonly=True,
    )
    loyalty_earned = fields.Float(
        string="Loyalty earned",
        digits=(16, 2),
        readonly=True,
    )
    loyalty_earned_display = fields.Char(readonly=True)
    loyalty_redeemed = fields.Float(
        string="Loyalty redeemed",
        digits=(16, 2),
        readonly=True,
    )
    loyalty_redeemed_display = fields.Char(readonly=True)
    loyalty_line_ids = fields.One2many(
        "avea.customer.statement.loyalty.line",
        "statement_id",
        string="Loyalty activity",
        readonly=True,
    )

    def _avea_statement_report_xmlid(self):
        return "avea_till.action_report_avea_customer_statement"

    def _avea_refresh_loyalty_values(self):
        """Fill loyalty on statements opened before those fields existed."""
        self.ensure_one()
        if "loyalty_points_display" not in self._fields or not self.partner_id:
            return
        vals = self._avea_loyalty_statement_values(
            self.partner_id, self.date_from, self.date_to
        )
        self.write(
            {
                "loyalty_points": vals["loyalty_points"],
                "loyalty_points_display": vals["loyalty_points_display"],
                "loyalty_earned": vals["loyalty_earned"],
                "loyalty_earned_display": vals["loyalty_earned_display"],
                "loyalty_redeemed": vals["loyalty_redeemed"],
                "loyalty_redeemed_display": vals["loyalty_redeemed_display"],
            }
        )
        if "loyalty_line_ids" not in self._fields:
            return
        self.loyalty_line_ids.unlink()
        if vals["loyalty_lines"]:
            self.env["avea.customer.statement.loyalty.line"].create(
                [
                    {**line, "statement_id": self.id}
                    for line in vals["loyalty_lines"]
                ]
            )

    def _avea_loyalty_qweb_values(self):
        """PDF-safe loyalty values. Never raises if the field is missing."""
        self.ensure_one()
        empty_lines = self.env["avea.customer.statement.loyalty.line"]
        if "loyalty_points_display" not in self._fields:
            return {
                "points_display": "0 pts",
                "earned_display": "0 pts",
                "redeemed_display": "0 pts",
                "lines": empty_lines,
            }
        self._avea_refresh_loyalty_values()
        return {
            "points_display": self.loyalty_points_display or "0 pts",
            "earned_display": self.loyalty_earned_display or "0 pts",
            "redeemed_display": self.loyalty_redeemed_display or "0 pts",
            "lines": self.loyalty_line_ids,
        }

    def _avea_statement_dates(self, period, date_from=None, date_to=None):
        today = fields.Date.context_today(self)
        period = period or PERIOD_MTD
        if period == PERIOD_LAST_MONTH:
            period = PERIOD_LAST_MONTH
        elif period != PERIOD_CUSTOM:
            period = normalize_period_key(period) or PERIOD_MTD
        if period == PERIOD_CUSTOM:
            start = fields.Date.to_date(date_from) or today.replace(day=1)
            end = fields.Date.to_date(date_to) or today
            if start > end:
                start, end = end, start
            return period, start, end
        if period == PERIOD_LAST_MONTH:
            first_this = today.replace(day=1)
            end = first_this - timedelta(days=1)
            start = end.replace(day=1)
            return period, start, end
        if period == PERIOD_LAST_30:
            windows = self._reporting_period_windows(PERIOD_LAST_30)
            start, end = windows["display_current"]
            return period, start, end
        windows = self._reporting_period_windows(PERIOD_MTD)
        start, end = windows["display_current"]
        return PERIOD_MTD, start, end

    def _avea_statement_partner(self, partner):
        return partner.commercial_partner_id if partner else partner

    def _avea_receivable_domain(self, partner, date_from=None, date_to=None):
        commercial = self._avea_statement_partner(partner)
        domain = [
            ("partner_id", "child_of", commercial.id),
            ("parent_state", "=", "posted"),
            ("company_id", "=", self.env.company.id),
            ("account_id.account_type", "=", "asset_receivable"),
            ("display_type", "not in", ("line_section", "line_note")),
        ]
        if date_from:
            domain.append(("date", ">=", date_from))
        if date_to:
            domain.append(("date", "<=", date_to))
        return domain

    def _avea_receivable_balance_before(self, partner, before_date):
        lines = self.env["account.move.line"].sudo().search(
            self._avea_receivable_domain(partner) + [("date", "<", before_date)]
        )
        return sum((line.debit or 0.0) - (line.credit or 0.0) for line in lines)

    def _avea_line_type_and_description(self, move, receivable_line):
        if move.move_type == "out_invoice":
            description = (
                move.ref
                or move.payment_reference
                or move.invoice_origin
                or move.name
            )
            return _("Tax Invoice"), description
        if move.move_type == "out_refund":
            return _("Credit Note"), move.ref or move.name
        statement_line = receivable_line.statement_line_id
        if statement_line:
            return _("Payment"), statement_line.payment_ref or move.name
        return _("Payment"), move.ref or move.name

    def _avea_line_reference(self, move, receivable_line):
        if move.move_type in ("out_invoice", "out_refund"):
            return move.name or move.ref or move.payment_reference
        statement_line = receivable_line.statement_line_id
        if statement_line and statement_line.payment_ref:
            return statement_line.payment_ref
        return move.ref or move.name

    def _avea_local_date(self, value):
        if not value:
            return False
        if isinstance(value, datetime):
            return fields.Datetime.context_timestamp(self, value).date()
        return fields.Date.to_date(value)

    def _avea_pos_sale_description(self, order):
        names = [
            (line.full_product_name or line.product_id.display_name or "").strip()
            for line in order.lines
        ]
        names = [name for name in names if name]
        if not names:
            return order.name
        return ", ".join(names)[:180]

    def _avea_pos_orders(self, partner, date_from=None, date_to=None):
        commercial = self._avea_statement_partner(partner)
        if not commercial:
            return self.env["pos.order"]
        paid_states = self.env["pos.session"]._avea_paid_order_states()
        domain = [
            ("partner_id", "child_of", commercial.id),
            ("company_id", "=", self.env.company.id),
            ("state", "in", paid_states),
        ]
        date_from = fields.Date.to_date(date_from) if date_from else False
        date_to = fields.Date.to_date(date_to) if date_to else False
        if date_from:
            domain.append(
                (
                    "date_order",
                    ">=",
                    datetime.combine(date_from - timedelta(days=1), time.min),
                )
            )
        if date_to:
            domain.append(
                (
                    "date_order",
                    "<=",
                    datetime.combine(date_to + timedelta(days=1), time.max),
                )
            )
        return self.env["pos.order"].sudo().search(domain, order="date_order asc, id asc")

    def _avea_pos_order_residual(self, order):
        paid = sum(order.payment_ids.mapped("amount"))
        return (order.amount_total or 0.0) - paid

    def _avea_pos_balance_before(self, partner, before_date):
        currency = self.env.company.currency_id
        before_date = fields.Date.to_date(before_date)
        if not before_date:
            return 0.0
        total = 0.0
        for order in self._avea_pos_orders(partner, date_to=before_date - timedelta(days=1)):
            if order.account_move:
                continue
            if self._avea_local_date(order.date_order) >= before_date:
                continue
            residual = self._avea_pos_order_residual(order)
            if not currency.is_zero(residual):
                total += residual
        return total

    def _avea_pos_statement_events(self, partner, start, end):
        currency = self.env.company.currency_id
        events = []
        for order in self._avea_pos_orders(partner, start, end):
            order_date = self._avea_local_date(order.date_order)
            if not order_date or order_date < start or order_date > end:
                continue
            if order.account_move:
                continue
            sale = order.amount_total or 0.0
            if not currency.is_zero(sale):
                events.append(
                    {
                        "date": order_date,
                        "reference": order.name,
                        "transaction_type": _("Till sale"),
                        "description": self._avea_pos_sale_description(order),
                        "debit": sale if sale > 0 else 0.0,
                        "credit": -sale if sale < 0 else 0.0,
                        "move_id": False,
                        "pos_order_id": order.id,
                        "sort_key": (order_date, 0, order.id),
                    }
                )
            for payment in order.payment_ids:
                amount = payment.amount or 0.0
                if currency.is_zero(amount):
                    continue
                pay_date = self._avea_local_date(payment.payment_date) or order_date
                method = payment.payment_method_id.name or _("Payment")
                if payment.is_change:
                    method = _("Change — %s") % method
                events.append(
                    {
                        "date": pay_date,
                        "reference": order.name,
                        "transaction_type": _("Payment"),
                        "description": method,
                        "debit": -amount if amount < 0 else 0.0,
                        "credit": amount if amount > 0 else 0.0,
                        "move_id": False,
                        "pos_order_id": order.id,
                        "sort_key": (pay_date, 1, payment.id),
                    }
                )
        return events

    def _avea_account_statement_events(self, partner, start, end):
        currency = self.env.company.currency_id
        events = []
        lines = self.env["account.move.line"].sudo().search(
            self._avea_receivable_domain(partner, start, end),
            order="date asc, id asc",
        )
        for receivable_line in lines:
            change = (receivable_line.debit or 0.0) - (receivable_line.credit or 0.0)
            if currency.is_zero(change):
                continue
            move = receivable_line.move_id
            trans_type, description = self._avea_line_type_and_description(
                move, receivable_line
            )
            events.append(
                {
                    "date": receivable_line.date,
                    "reference": self._avea_line_reference(move, receivable_line),
                    "transaction_type": trans_type,
                    "description": description,
                    "debit": change if change > 0 else 0.0,
                    "credit": -change if change < 0 else 0.0,
                    "move_id": move.id,
                    "pos_order_id": False,
                    "sort_key": (
                        receivable_line.date,
                        0 if change > 0 else 1,
                        receivable_line.id,
                    ),
                }
            )
        events.extend(self._avea_pos_statement_events(partner, start, end))
        events.sort(key=lambda event: event["sort_key"])
        return events

    def _avea_loyalty_history_in_period(self, partner, start, end):
        if not partner:
            return self.env["loyalty.history"]
        cards = partner._avea_loyalty_cards()
        if not cards:
            return self.env["loyalty.history"]
        history = (
            self.env["loyalty.history"]
            .sudo()
            .search(
                [("card_id", "in", cards.ids)],
                order="create_date asc, id asc",
            )
        )
        matching = self.env["loyalty.history"]
        for entry in history:
            entry_date = self._avea_local_date(entry.create_date)
            if entry_date and start <= entry_date <= end:
                matching |= entry
        return matching

    def _avea_loyalty_statement_values(self, partner, start, end):
        points = partner.avea_loyalty_points if partner else 0.0
        history = self._avea_loyalty_history_in_period(partner, start, end)
        lines = []
        earned = 0.0
        redeemed = 0.0
        sequence = 10
        for entry in history:
            issued = entry.issued or 0.0
            used = entry.used or 0.0
            if not issued and not used:
                continue
            earned += issued
            redeemed += used
            lines.append(
                {
                    "sequence": sequence,
                    "date": self._avea_local_date(entry.create_date),
                    "description": entry.description or _("Loyalty"),
                    "earned": issued,
                    "redeemed": used,
                }
            )
            sequence += 1
        return {
            "loyalty_points": points,
            "loyalty_points_display": format_loyalty_points_label(points),
            "loyalty_earned": earned,
            "loyalty_earned_display": format_loyalty_points_label(earned),
            "loyalty_redeemed": redeemed,
            "loyalty_redeemed_display": format_loyalty_points_label(redeemed),
            "loyalty_lines": lines,
        }

    @api.model
    def action_open(self, partner=None, period=PERIOD_MTD, date_from=None, date_to=None):
        period, start, end = self._avea_statement_dates(period, date_from, date_to)
        currency = self.env.company.currency_id
        partner = partner or self.env["res.partner"]
        opening = 0.0
        invoice_total = 0.0
        payment_total = 0.0
        closing = 0.0
        line_vals = []
        open_vals = []
        loyalty_vals = self._avea_loyalty_statement_values(partner, start, end)
        if partner:
            opening = self._avea_receivable_balance_before(partner, start)
            opening += self._avea_pos_balance_before(partner, start)
            closing = opening
            line_vals.append(
                {
                    "sequence": 0,
                    "date": start,
                    "reference": "",
                    "transaction_type": _("Opening Balance"),
                    "description": _("Opening balance as at %s")
                    % format_date(self.env, start),
                    "debit": 0.0,
                    "credit": 0.0,
                    "balance": opening,
                    "is_opening": True,
                }
            )
            sequence = 10
            for event in self._avea_account_statement_events(partner, start, end):
                debit = event["debit"]
                credit = event["credit"]
                closing += debit - credit
                invoice_total += debit
                payment_total += credit
                line_vals.append(
                    {
                        "sequence": sequence,
                        "date": event["date"],
                        "reference": event["reference"],
                        "transaction_type": event["transaction_type"],
                        "description": event["description"],
                        "debit": debit,
                        "credit": credit,
                        "balance": closing,
                        "move_id": event.get("move_id") or False,
                        "pos_order_id": event.get("pos_order_id") or False,
                    }
                )
                sequence += 1
            commercial = self._avea_statement_partner(partner)
            open_invoices = self.env["account.move"].sudo().search(
                [
                    ("partner_id", "child_of", commercial.id),
                    ("move_type", "in", ("out_invoice", "out_refund")),
                    ("state", "=", "posted"),
                    ("amount_residual", "!=", 0),
                    ("company_id", "=", self.env.company.id),
                ],
                order="invoice_date asc, id asc",
            )
            for invoice in open_invoices:
                open_vals.append(
                    {
                        "move_id": invoice.id,
                        "date": invoice.invoice_date,
                        "reference": invoice.payment_reference or invoice.ref or invoice.name,
                        "description": invoice.invoice_origin or invoice.name,
                        "amount_total": invoice.amount_total,
                        "amount_residual": invoice.amount_residual
                        if invoice.move_type == "out_invoice"
                        else -abs(invoice.amount_residual),
                    }
                )
        statement = self.create(
            {
                "partner_id": partner.id if partner else False,
                "period": period,
                "date_from": start,
                "date_to": end,
                "period_range_display": self._reporting_format_day_range(start, end),
                "currency_id": currency.id,
                "opening_balance": opening,
                "invoice_total": invoice_total,
                "payment_total": payment_total,
                "closing_balance": closing,
                "movement": closing - opening,
                "loyalty_points": loyalty_vals["loyalty_points"],
                "loyalty_points_display": loyalty_vals["loyalty_points_display"],
                "loyalty_earned": loyalty_vals["loyalty_earned"],
                "loyalty_earned_display": loyalty_vals["loyalty_earned_display"],
                "loyalty_redeemed": loyalty_vals["loyalty_redeemed"],
                "loyalty_redeemed_display": loyalty_vals["loyalty_redeemed_display"],
            }
        )
        if line_vals:
            self.env["avea.customer.statement.line"].create(
                [{**vals, "statement_id": statement.id} for vals in line_vals]
            )
        if open_vals:
            self.env["avea.customer.statement.open.line"].create(
                [{**vals, "statement_id": statement.id} for vals in open_vals]
            )
        if loyalty_vals["loyalty_lines"]:
            self.env["avea.customer.statement.loyalty.line"].create(
                [
                    {**vals, "statement_id": statement.id}
                    for vals in loyalty_vals["loyalty_lines"]
                ]
            )
        return {
            "type": "ir.actions.act_window",
            "name": _("Customer statement"),
            "res_model": self._name,
            "view_mode": "form",
            "res_id": statement.id,
            "target": "current",
            "context": {"avea_customer_workspace": True},
        }

    def action_period_mtd(self):
        self.ensure_one()
        return self.action_open(partner=self.partner_id, period=PERIOD_MTD)

    def action_period_last_month(self):
        self.ensure_one()
        return self.action_open(partner=self.partner_id, period=PERIOD_LAST_MONTH)

    def action_period_last_30(self):
        self.ensure_one()
        return self.action_open(partner=self.partner_id, period=PERIOD_LAST_30)

    def action_period_custom(self):
        self.ensure_one()
        today = fields.Date.context_today(self)
        if self.period == PERIOD_CUSTOM:
            date_from = self.date_from or today.replace(day=1)
            date_to = self.date_to or today
        else:
            date_from = today.replace(day=1)
            date_to = today
        return self.action_open(
            partner=self.partner_id,
            period=PERIOD_CUSTOM,
            date_from=date_from,
            date_to=date_to,
        )

    @api.onchange("date_from", "date_to")
    def _onchange_statement_dates(self):
        if self.date_from and self.date_to:
            self.period = PERIOD_CUSTOM

    def action_apply(self):
        self.ensure_one()
        period = self.period or PERIOD_CUSTOM
        return self.action_open(
            partner=self.partner_id,
            period=period,
            date_from=self.date_from,
            date_to=self.date_to,
        )
