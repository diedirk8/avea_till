# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.tools.misc import format_date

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


class AveaSupplierStatementLine(models.TransientModel):
    _name = "avea.supplier.statement.line"
    _description = "Supplier statement line"
    _order = "sequence, date, id"

    statement_id = fields.Many2one(
        "avea.supplier.statement",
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
    is_opening = fields.Boolean()

    def action_open_document(self):
        self.ensure_one()
        if self.is_opening or not self.move_id:
            return False
        move = self.move_id
        ctx = dict(self.env.context, avea_supplier_workspace=True)
        if move.move_type in ("in_invoice", "in_refund"):
            return move.with_context(ctx).get_formview_action()
        statement_line = self.env["account.bank.statement.line"].search(
            [("move_id", "=", move.id)],
            limit=1,
        )
        if statement_line:
            return statement_line.with_context(ctx).get_formview_action()
        return move.with_context(ctx).get_formview_action()


class AveaSupplierStatementOpenLine(models.TransientModel):
    _name = "avea.supplier.statement.open.line"
    _description = "Supplier statement open bill"
    _order = "date, id"

    statement_id = fields.Many2one(
        "avea.supplier.statement",
        required=True,
        ondelete="cascade",
    )
    move_id = fields.Many2one("account.move", string="Bill")
    date = fields.Date(string="Date")
    reference = fields.Char(string="Their invoice")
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
        ctx = dict(self.env.context, avea_supplier_workspace=True)
        move = self.move_id
        if move.move_type in ("in_invoice", "in_refund"):
            return move.with_context(ctx).get_formview_action()
        statement_line = self.env["account.bank.statement.line"].search(
            [("move_id", "=", move.id)],
            limit=1,
        )
        if statement_line:
            return statement_line.with_context(ctx).get_formview_action()
        return move.with_context(ctx).get_formview_action()


class AveaSupplierStatement(models.TransientModel):
    _name = "avea.supplier.statement"
    _description = "Supplier statement"
    _inherit = ["avea.reporting.workspace.mixin", "avea.partner.statement.share"]

    def _avea_statement_report_xmlid(self):
        return "avea_till.action_report_avea_supplier_statement"

    def _avea_statement_missing_partner_error(self):
        return _("Choose a supplier first.")

    def _avea_statement_missing_email_error(self):
        return _("This supplier has no email address. Download or print the statement instead.")

    partner_id = fields.Many2one(
        "res.partner",
        string="Supplier",
        domain="[('supplier_rank', '>', 0)]",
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
        "avea.supplier.statement.line",
        "statement_id",
        string="Transactions",
        readonly=True,
    )
    open_line_ids = fields.One2many(
        "avea.supplier.statement.open.line",
        "statement_id",
        string="Still unpaid",
        readonly=True,
    )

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

    def _avea_payable_domain(self, partner, date_from=None, date_to=None):
        domain = [
            ("partner_id", "=", partner.id),
            ("parent_state", "=", "posted"),
            ("company_id", "=", self.env.company.id),
            ("account_id.account_type", "=", "liability_payable"),
            ("display_type", "not in", ("line_section", "line_note")),
        ]
        if date_from:
            domain.append(("date", ">=", date_from))
        if date_to:
            domain.append(("date", "<=", date_to))
        return domain

    def _avea_payable_balance_before(self, partner, before_date):
        lines = self.env["account.move.line"].sudo().search(
            self._avea_payable_domain(partner) + [("date", "<", before_date)]
        )
        return sum((line.credit or 0.0) - (line.debit or 0.0) for line in lines)

    def _avea_line_type_and_description(self, move, payable_line):
        if move.move_type == "in_invoice":
            description = (
                move.avea_supplier_bill_label
                or move.invoice_origin
                or move.ref
                or move.name
            )
            return _("Tax Invoice"), description
        if move.move_type == "in_refund":
            return _("Credit Note"), move.ref or move.name
        statement_line = payable_line.statement_line_id
        if statement_line:
            return _("Payment"), statement_line.payment_ref or move.name
        return _("Payment"), move.ref or move.name

    def _avea_line_reference(self, move, payable_line):
        if move.move_type in ("in_invoice", "in_refund"):
            return move.ref or move.name
        statement_line = payable_line.statement_line_id
        if statement_line and statement_line.payment_ref:
            return statement_line.payment_ref
        return move.ref or move.name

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
        if partner:
            opening = self._avea_payable_balance_before(partner, start)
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
            MoveLine = self.env["account.move.line"].sudo()
            lines = MoveLine.search(
                self._avea_payable_domain(partner, start, end),
                order="date asc, id asc",
            )
            sequence = 10
            for payable_line in lines:
                change = (payable_line.credit or 0.0) - (payable_line.debit or 0.0)
                if currency.is_zero(change):
                    continue
                debit = change if change > 0 else 0.0
                credit = -change if change < 0 else 0.0
                closing += change
                invoice_total += debit
                payment_total += credit
                move = payable_line.move_id
                trans_type, description = self._avea_line_type_and_description(
                    move, payable_line
                )
                line_vals.append(
                    {
                        "sequence": sequence,
                        "date": payable_line.date,
                        "reference": self._avea_line_reference(move, payable_line),
                        "transaction_type": trans_type,
                        "description": description,
                        "debit": debit,
                        "credit": credit,
                        "balance": closing,
                        "move_id": move.id,
                    }
                )
                sequence += 1
            open_bills = self.env["account.move"].sudo().search(
                [
                    ("partner_id", "=", partner.id),
                    ("move_type", "in", ("in_invoice", "in_refund")),
                    ("state", "=", "posted"),
                    ("amount_residual", "!=", 0),
                    ("company_id", "=", self.env.company.id),
                ],
                order="invoice_date asc, id asc",
            )
            for bill in open_bills:
                open_vals.append(
                    {
                        "move_id": bill.id,
                        "date": bill.invoice_date,
                        "reference": bill.ref or bill.name,
                        "description": bill.avea_supplier_bill_label or bill.name,
                        "amount_total": bill.amount_total,
                        "amount_residual": bill.amount_residual
                        if bill.move_type == "in_invoice"
                        else -abs(bill.amount_residual),
                    }
                )
            leftover_lines = self.env["avea.stock.mixin"]._avea_supplier_credit_amls(
                partner, self.env.company
            )
            for leftover in leftover_lines:
                move = leftover.move_id
                if move.move_type in ("in_invoice", "in_refund"):
                    continue
                statement_line = leftover.statement_line_id
                open_vals.append(
                    {
                        "move_id": move.id,
                        "date": leftover.date,
                        "reference": (
                            (statement_line.payment_ref if statement_line else "")
                            or move.ref
                            or move.name
                        ),
                        "description": _("Credit on account"),
                        "amount_total": abs(leftover.debit or 0.0),
                        "amount_residual": -abs(leftover.amount_residual),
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
            }
        )
        if line_vals:
            self.env["avea.supplier.statement.line"].create(
                [{**vals, "statement_id": statement.id} for vals in line_vals]
            )
        if open_vals:
            self.env["avea.supplier.statement.open.line"].create(
                [{**vals, "statement_id": statement.id} for vals in open_vals]
            )
        return {
            "type": "ir.actions.act_window",
            "name": _("Supplier statement"),
            "res_model": self._name,
            "view_mode": "form",
            "res_id": statement.id,
            "target": "current",
            "context": {"avea_supplier_workspace": True},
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
