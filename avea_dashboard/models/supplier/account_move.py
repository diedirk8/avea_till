# -*- coding: utf-8 -*-
from collections.abc import Collection

from markupsafe import Markup, escape
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain
from odoo.tools.misc import format_date, formatLang
from odoo.tools.safe_eval import safe_eval


def _avea_search_values(value):
    """Unwrap Odoo 19 domain values (`in` + OrderedSet) into a plain list."""
    if isinstance(value, str) or value is False or value is True or value is None:
        return [value]
    if isinstance(value, Collection):
        return list(value)
    return [value]


class AccountMoveSupplierBill(models.Model):
    _inherit = "account.move"

    avea_supplier_bill_label = fields.Char(
        string="What this is",
        compute="_compute_avea_supplier_bill_info",
        search="_search_avea_supplier_bill_label",
    )
    avea_supplier_bill_source = fields.Selection(
        selection=[
            ("stock", "Stock receipt"),
            ("expense", "Expense"),
            ("credit", "Credit note"),
            ("arrears", "Opening arrears"),
            ("bill", "Supplier bill"),
        ],
        string="Bill type",
        compute="_compute_avea_supplier_bill_info",
        search="_search_avea_supplier_bill_source",
    )
    avea_linked_receive_id = fields.Many2one(
        "avea.stock.receive",
        string="Stock receipt",
        compute="_compute_avea_supplier_bill_info",
    )
    avea_can_pay_bill = fields.Boolean(
        compute="_compute_avea_supplier_bill_info",
    )
    avea_can_void_credit = fields.Boolean(
        compute="_compute_avea_can_void_credit",
    )
    avea_can_delete_bill = fields.Boolean(
        compute="_compute_avea_can_delete_bill",
    )
    avea_bill_status = fields.Selection(
        selection=[
            ("open", "Open"),
            ("overdue", "Overdue"),
            ("paid", "Paid"),
            ("credit", "Credit"),
        ],
        string="Bill status",
        compute="_compute_avea_bill_status",
        search="_search_avea_bill_status",
    )
    avea_amount_paid = fields.Monetary(
        string="Amount paid",
        currency_field="currency_id",
        compute="_compute_avea_bill_status",
    )
    avea_applied_html = fields.Html(
        string="What reduced this",
        compute="_compute_avea_applied_html",
        sanitize=False,
    )

    @api.depends(
        "move_type",
        "state",
        "ref",
        "name",
        "invoice_origin",
        "invoice_line_ids.name",
        "amount_residual",
        "currency_id",
    )
    def _compute_avea_supplier_bill_info(self):
        Receive = self.env["avea.stock.receive"].sudo()
        receives = Receive.search([("bill_id", "in", self.ids)])
        receive_by_bill = {receive.bill_id.id: receive for receive in receives}
        for move in self:
            receive = receive_by_bill.get(move.id)
            move.avea_linked_receive_id = receive
            move.avea_can_pay_bill = bool(
                move.move_type == "in_invoice"
                and move.state == "posted"
                and move.currency_id
                and not move.currency_id.is_zero(move.amount_residual)
            )
            if move.move_type == "in_refund":
                move.avea_supplier_bill_source = "credit"
                move.avea_supplier_bill_label = (
                    move.ref or move.name or _("Supplier credit note")
                )
                continue
            if receive:
                move.avea_supplier_bill_source = "stock"
                invoice = receive.invoice_number or move.ref or move.name
                move.avea_supplier_bill_label = _("Stock receipt %s", invoice)
                continue
            origin = (move.invoice_origin or "").lower()
            if "opening arrears" in origin:
                move.avea_supplier_bill_source = "arrears"
                move.avea_supplier_bill_label = (
                    move.ref or _("Opening arrears")
                )
                continue
            if "operational expense" in origin:
                lines = move.invoice_line_ids.filtered(
                    lambda line: line.display_type == "product"
                )
                move.avea_supplier_bill_source = "expense"
                move.avea_supplier_bill_label = (
                    lines[:1].name or move.ref or _("Expense")
                )
                continue
            move.avea_supplier_bill_source = "bill"
            move.avea_supplier_bill_label = (
                move.ref or move.invoice_origin or move.name or _("Supplier bill")
            )

    def _search_avea_supplier_bill_label(self, operator, value):
        return [
            "|",
            "|",
            ("ref", operator, value),
            ("name", operator, value),
            ("invoice_origin", operator, value),
        ]

    def _search_avea_supplier_bill_source(self, operator, value):
        if operator not in ("=", "in", "!=", "not in"):
            return NotImplemented
        values = _avea_search_values(value)
        stock_bills = (
            self.env["avea.stock.receive"]
            .sudo()
            .search([("bill_id", "!=", False)])
            .mapped("bill_id")
        )
        parts = []
        for item in values:
            if item == "credit":
                parts.append(Domain([("move_type", "=", "in_refund")]))
            elif item == "stock":
                parts.append(Domain([("id", "in", stock_bills.ids)]))
            elif item == "expense":
                parts.append(Domain([("invoice_origin", "ilike", "operational expense")]))
            elif item == "arrears":
                parts.append(Domain([("invoice_origin", "ilike", "opening arrears")]))
            elif item == "bill":
                parts.append(
                    Domain(
                        [
                            ("move_type", "=", "in_invoice"),
                            ("id", "not in", stock_bills.ids),
                            ("invoice_origin", "not ilike", "operational expense"),
                            ("invoice_origin", "not ilike", "opening arrears"),
                        ]
                    )
                )
        if not parts:
            result = Domain(False)
        else:
            result = Domain.OR(parts)
        if operator in ("!=", "not in"):
            return ~result
        return result

    @api.depends(
        "move_type",
        "invoice_date",
        "invoice_date_due",
        "amount_residual",
        "amount_total",
        "currency_id",
    )
    def _compute_avea_bill_status(self):
        today = fields.Date.context_today(self)
        for move in self:
            if move._name != "account.move":
                move.avea_amount_paid = 0.0
                move.avea_bill_status = False
                continue
            paid = move.amount_total - move.amount_residual
            move.avea_amount_paid = move.currency_id.round(paid) if move.currency_id else paid
            if move.move_type == "in_refund":
                move.avea_bill_status = "credit"
                continue
            if not move.currency_id or move.currency_id.is_zero(move.amount_residual):
                move.avea_bill_status = "paid"
                continue
            due = move.invoice_date_due or move.invoice_date
            if due and due < today:
                move.avea_bill_status = "overdue"
            else:
                move.avea_bill_status = "open"

    def _search_avea_bill_status(self, operator, value):
        if operator not in ("=", "in", "!=", "not in"):
            return NotImplemented
        values = _avea_search_values(value)
        today = fields.Date.context_today(self)
        domains = []
        for status in values:
            if status == "credit":
                domains.append(
                    Domain(
                        [("move_type", "=", "in_refund"), ("state", "=", "posted")]
                    )
                )
            elif status == "paid":
                domains.append(
                    Domain(
                        [
                            ("move_type", "=", "in_invoice"),
                            ("state", "=", "posted"),
                            ("amount_residual", "=", 0),
                        ]
                    )
                )
            elif status == "overdue":
                domains.append(
                    Domain(
                        [
                            ("move_type", "=", "in_invoice"),
                            ("state", "=", "posted"),
                            ("amount_residual", "!=", 0),
                            "|",
                            ("invoice_date_due", "<", today),
                            "&",
                            ("invoice_date_due", "=", False),
                            ("invoice_date", "<", today),
                        ]
                    )
                )
            elif status == "open":
                domains.append(
                    Domain(
                        [
                            ("move_type", "=", "in_invoice"),
                            ("state", "=", "posted"),
                            ("amount_residual", "!=", 0),
                            "|",
                            ("invoice_date_due", ">=", today),
                            "&",
                            ("invoice_date_due", "=", False),
                            "|",
                            ("invoice_date", "=", False),
                            ("invoice_date", ">=", today),
                        ]
                    )
                )
        result = Domain.OR(domains) if domains else Domain(False)
        if operator in ("!=", "not in"):
            return ~result
        return result

    def _avea_application_counterpart(self, payable_line, partial):
        if partial.credit_move_id == payable_line:
            return partial.debit_move_id
        if partial.debit_move_id == payable_line:
            return partial.credit_move_id
        return self.env["account.move.line"]

    def _avea_application_kind_label(self, other):
        move = other.move_id
        statement = move.statement_line_id
        if move.move_type == "in_refund":
            kind = _("Credit note")
        elif move.move_type == "in_invoice":
            kind = _("Supplier bill")
        elif statement or other.payment_id:
            kind = _("Bank / cash payment")
        else:
            kind = _("Journal entry")
        label = (
            (statement.payment_ref if statement else False)
            or move.ref
            or other.name
            or move.name
            or ""
        )
        if move.name and move.name not in (label or "") and move.name != "/":
            label = f"{label} ({move.name})" if label else move.name
        return kind, label

    def _avea_bill_application_rows(self):
        self.ensure_one()
        rows = []
        payable_lines = self.line_ids.filtered(
            lambda line: line.account_id.account_type == "liability_payable"
        )
        for payable in payable_lines:
            partials = payable.matched_debit_ids | payable.matched_credit_ids
            for partial in partials:
                other = self._avea_application_counterpart(payable, partial)
                if not other or other == payable:
                    continue
                kind, label = self._avea_application_kind_label(other)
                rows.append(
                    {
                        "date": other.date or partial.max_date,
                        "kind": kind,
                        "label": label,
                        "amount": partial.amount,
                    }
                )
        rows.sort(key=lambda row: (row["date"] or fields.Date.today(), row["label"] or ""))
        return rows

    @api.depends(
        "line_ids.amount_residual",
        "line_ids.matched_debit_ids",
        "line_ids.matched_credit_ids",
        "line_ids.matched_debit_ids.amount",
        "line_ids.matched_credit_ids.amount",
    )
    def _compute_avea_applied_html(self):
        for move in self:
            if move._name != "account.move":
                move.avea_applied_html = False
                continue
            rows = move._avea_bill_application_rows()
            if not rows:
                move.avea_applied_html = False
                continue
            parts = [Markup('<div class="o_avea_stock_product_fields">')]
            currency = move.currency_id or move.company_id.currency_id
            for row in rows:
                amount = formatLang(self.env, row["amount"], currency_obj=currency)
                date_label = (
                    format_date(self.env, row["date"]) if row["date"] else ""
                )
                parts.append(
                    Markup(
                        '<div class="o_avea_workspace_info_item o_avea_stock_product_fields_span">'
                    )
                    + Markup('<span class="o_avea_workspace_info_label">')
                    + escape(date_label)
                    + Markup("</span><span>")
                    + escape(
                        _("%s · %s · %s", row["kind"], row["label"], amount)
                    )
                    + Markup("</span></div>")
                )
            parts.append(Markup("</div>"))
            move.avea_applied_html = Markup("").join(parts)

    def _compute_avea_can_void_credit(self):
        can_void = self.env.user._avea_can_delete_supplier_payment()
        for move in self:
            move.avea_can_void_credit = bool(
                can_void
                and move._name == "account.move"
                and move.move_type == "in_refund"
                and move.state == "posted"
            )

    def _compute_avea_can_delete_bill(self):
        can_delete = self.env.user._avea_can_delete_supplier_payment()
        for move in self:
            move.avea_can_delete_bill = bool(
                can_delete
                and move._name == "account.move"
                and move.move_type == "in_invoice"
                and move.state == "posted"
            )

    def action_avea_void_supplier_credit(self):
        """Cancel a posted supplier credit note.

        Unapplies it first so any bill it reduced goes back to unpaid for
        that amount. Use this when the supplier never credited you.
        """
        self.ensure_one()
        if not self.env.user._avea_can_delete_supplier_payment():
            raise AccessError(_("Only an administrator can void a credit note."))
        if self.move_type != "in_refund":
            raise UserError(_("Only a supplier credit note can be voided this way."))
        if self.state != "posted":
            raise UserError(_("This credit note is not posted."))
        credit = self.sudo()
        label = credit.avea_supplier_bill_label or credit.name
        partner = credit.partner_id
        credit.line_ids.remove_move_reconcile()
        if credit.state == "posted":
            credit.button_draft()
        if credit.state != "cancel":
            credit.button_cancel()
        if partner:
            partner.invalidate_recordset()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Credit note voided"),
                "message": _(
                    "Removed %s. What we owe this supplier is updated.",
                    label,
                ),
                "type": "success",
                "next": self.action_avea_open_bills(),
            },
        }

    def action_avea_delete_bill(self):
        """Remove a supplier bill. Stock-receipt bills are undone so you can receive again."""
        self.ensure_one()
        if not self.env.user._avea_can_delete_supplier_payment():
            raise AccessError(_("Only an administrator can delete a bill."))
        if self.move_type != "in_invoice":
            raise UserError(_("Only a supplier bill can be deleted this way."))
        if self.state != "posted":
            raise UserError(_("This bill is not posted."))
        bill = self.sudo()
        receive = bill.avea_linked_receive_id
        payments = self.env["avea.stock.mixin"].sudo()._avea_statement_lines_for_bill(
            bill
        )
        if payments.filtered("avea_cleared"):
            raise UserError(
                _(
                    "This bill has a payment already matched on a bank statement. "
                    "Unmatch it in bank recon first, then delete the bill."
                )
            )
        if receive:
            receive._avea_reset_after_bill_delete()
        for payment in payments.exists():
            if payment.avea_is_supplier_payment:
                payment._avea_unlink_supplier_payment()
            else:
                payment.line_ids.remove_move_reconcile()
        bill.invalidate_recordset()
        if bill.exists():
            bill.line_ids.remove_move_reconcile()
            po_lines = bill.invoice_line_ids.filtered(
                lambda line: "purchase_line_id" in line._fields and line.purchase_line_id
            )
            if po_lines:
                po_lines.write({"purchase_line_id": False})
            if bill.state == "posted":
                bill.button_draft()
            bill.with_context(force_delete=True).unlink()
        if receive and receive.exists():
            receive._avea_clear_posted_links()
            return receive._avea_receive_action(
                receive, name=_("Receive Stock")
            )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Bill deleted"),
                "message": _("You can record it again from Receive Stock or Expenses."),
                "type": "success",
                "next": self.env["account.move"].action_avea_open_bills(),
            },
        }

    def action_avea_pay_bills(self):
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "avea_till.action_avea_pay_bills_wizard"
        )
        ctx = action.get("context") or {}
        if isinstance(ctx, str):
            ctx = safe_eval(ctx, {"uid": self.env.uid})
        ctx = dict(ctx)
        ctx["avea_supplier_workspace"] = True
        moves = self.filtered(lambda move: move.move_type == "in_invoice")
        if len(moves) == 1:
            ctx["default_partner_id"] = moves.partner_id.id
            ctx["default_bill_id"] = moves.id
        elif len(moves.mapped("partner_id")) == 1:
            ctx["default_partner_id"] = moves.partner_id.id
        action["context"] = ctx
        return action

    def action_avea_open_bills(self):
        return self.env["ir.actions.act_window"]._for_xml_id(
            "avea_till.action_avea_bills"
        )

    def _avea_use_supplier_bill_form(self):
        self.ensure_one()
        if self._name != "account.move":
            return False
        if self.env.context.get("avea_supplier_workspace"):
            return self.move_type in ("in_invoice", "in_refund")
        user = self.env.user
        if not (
            hasattr(user, "_avea_uses_product_shell") and user._avea_uses_product_shell()
        ):
            return False
        return self.move_type in ("in_invoice", "in_refund")

    def get_formview_id(self, access_uid=None):
        user = self.env.user
        if access_uid:
            user = self.env["res.users"].browse(access_uid)
        if hasattr(user, "_avea_uses_product_shell") and user._avea_uses_product_shell():
            if len(self) == 1 and self._avea_use_supplier_bill_form():
                return self.env.ref("avea_till.view_avea_supplier_bill_form").id
        return super().get_formview_id(access_uid=access_uid)

    def get_formview_action(self, access_uid=None):
        action = super().get_formview_action(access_uid=access_uid)
        user = self.env.user
        if access_uid:
            user = self.env["res.users"].browse(access_uid)
        if hasattr(user, "_avea_uses_product_shell") and user._avea_uses_product_shell():
            if len(self) == 1 and self._avea_use_supplier_bill_form():
                view_id = self.env.ref("avea_till.view_avea_supplier_bill_form").id
                action["views"] = [(view_id, "form")]
                ctx = dict(action.get("context") or {})
                ctx["avea_supplier_workspace"] = True
                action["context"] = ctx
        return action

    def action_avea_open_linked_receive(self):
        self.ensure_one()
        receive = self.avea_linked_receive_id
        if not receive:
            raise UserError(_("This bill is not linked to a stock receipt."))
        return receive._avea_receive_action(
            receive,
            name=_("Stock received"),
            view_xmlid="avea_till.view_avea_stock_receive_history_form",
        )

    def action_avea_open_supplier(self):
        self.ensure_one()
        if not self.partner_id:
            raise UserError(_("This bill has no supplier."))
        return self.partner_id.action_avea_open_supplier()

    def action_avea_pay_supplier_bill(self):
        self.ensure_one()
        if not self.avea_can_pay_bill:
            raise UserError(_("This bill is already paid or is not a supplier bill."))
        wizard = (
            self.env["avea.supplier.bill.pay.wizard"]
            .sudo()
            .create(
                {
                    "bill_id": self.id,
                    "amount": self.amount_residual,
                    "pay_date": fields.Date.context_today(self),
                }
            )
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Record payment"),
            "res_model": "avea.supplier.bill.pay.wizard",
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
            "context": {"avea_supplier_workspace": True},
        }
