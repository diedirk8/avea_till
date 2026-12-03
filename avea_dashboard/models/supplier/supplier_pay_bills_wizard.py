# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang


class AveaSupplierPayBillsWizard(models.TransientModel):
    _name = "avea.supplier.pay.bills.wizard"
    _description = "Pay Supplier Bills"

    partner_id = fields.Many2one(
        "res.partner",
        string="Supplier",
        required=True,
        domain="[('supplier_rank', '>', 0)]",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(
        related="company_id.currency_id",
    )
    pay_date = fields.Date(
        string="Paid on",
        required=True,
        default=fields.Date.context_today,
    )
    journal_id = fields.Many2one(
        "account.journal",
        string="Pay from",
        domain="[('id', 'in', available_journal_ids)]",
    )
    available_journal_ids = fields.Many2many(
        "account.journal",
        compute="_compute_available_journal_ids",
    )
    payment_ref = fields.Char(string="Reference")
    payment_amount = fields.Monetary(
        string="This payment",
        currency_field="currency_id",
        help="The amount that left the bank. Split it across bills below.",
    )
    line_ids = fields.One2many(
        "avea.supplier.pay.bills.wizard.line",
        "wizard_id",
        string="Bills",
    )
    amount_total = fields.Monetary(
        string="Applied to bills",
        currency_field="currency_id",
        compute="_compute_amount_total",
    )
    amount_on_account = fields.Monetary(
        string="Still unassigned",
        currency_field="currency_id",
        compute="_compute_amount_total",
    )
    amount_over_payment = fields.Monetary(
        string="Over payment",
        currency_field="currency_id",
        compute="_compute_amount_total",
    )
    has_leftover = fields.Boolean(compute="_compute_amount_total")
    payment_warning = fields.Char(compute="_compute_amount_total")
    selected_count = fields.Integer(compute="_compute_amount_total")
    leftover_action = fields.Selection(
        selection=[
            ("supplier_credit", "Keep on supplier as credit"),
            ("apply_more", "Apply to more bills"),
        ],
        string="What's left of this payment?",
    )
    use_supplier_credit = fields.Boolean(
        string="Apply supplier credit",
    )
    supplier_credit_available = fields.Monetary(
        string="Credit available",
        currency_field="currency_id",
        compute="_compute_supplier_credit_available",
    )
    has_supplier_credit = fields.Boolean(
        compute="_compute_supplier_credit_available",
    )
    credit_to_apply = fields.Monetary(
        string="Credit to apply",
        currency_field="currency_id",
        compute="_compute_credit_preview",
    )
    amount_after_credit = fields.Monetary(
        string="Still needed from bank",
        currency_field="currency_id",
        compute="_compute_credit_preview",
    )

    @api.depends("company_id")
    def _compute_available_journal_ids(self):
        for wizard in self:
            company = wizard.company_id
            wizard.available_journal_ids = (
                company.sudo()._avea_expense_journals() if company else False
            )

    @api.depends("partner_id", "company_id")
    def _compute_supplier_credit_available(self):
        mixin = self.env["avea.stock.mixin"]
        for wizard in self:
            partner = wizard.partner_id
            company = wizard.company_id
            available = (
                mixin._avea_supplier_credit_available(partner, company)
                if partner and company
                else 0.0
            )
            wizard.supplier_credit_available = available
            wizard.has_supplier_credit = available > 0.0

    @api.depends(
        "use_supplier_credit",
        "supplier_credit_available",
        "line_ids.pay",
        "line_ids.amount_due",
        "currency_id",
    )
    def _compute_credit_preview(self):
        for wizard in self:
            currency = wizard.currency_id or wizard.env.company.currency_id
            ticked_due = currency.round(
                sum(
                    (line.amount_due or 0.0)
                    for line in wizard.line_ids.filtered("pay")
                )
            )
            if wizard.use_supplier_credit:
                apply = currency.round(
                    min(wizard.supplier_credit_available or 0.0, ticked_due)
                )
            else:
                apply = 0.0
            wizard.credit_to_apply = apply
            wizard.amount_after_credit = currency.round(max(ticked_due - apply, 0.0))

    @api.depends(
        "line_ids.pay",
        "line_ids.amount",
        "payment_amount",
        "currency_id",
        "use_supplier_credit",
        "credit_to_apply",
    )
    def _compute_amount_total(self):
        for wizard in self:
            currency = wizard.currency_id or wizard.env.company.currency_id
            selected = wizard.line_ids.filtered(
                lambda line: line.pay
                and line.currency_id
                and line.currency_id.compare_amounts(line.amount or 0.0, 0.0) > 0
            )
            wizard.selected_count = len(selected)
            applied = currency.round(sum(selected.mapped("amount")))
            wizard.amount_total = applied
            payment = currency.round(wizard.payment_amount or 0.0)
            credit = (
                currency.round(wizard.credit_to_apply or 0.0)
                if wizard.use_supplier_credit
                else 0.0
            )
            if (
                credit
                and currency.compare_amounts(applied, payment) > 0
            ):
                bank_applied = currency.round(max(applied - credit, 0.0))
            else:
                bank_applied = applied
            if currency.compare_amounts(payment, 0.0) > 0:
                leftover = currency.round(max(payment - bank_applied, 0.0))
                wizard.amount_on_account = leftover
                wizard.has_leftover = currency.compare_amounts(leftover, 0.0) > 0
                if currency.compare_amounts(bank_applied, payment) > 0:
                    wizard.amount_over_payment = currency.round(bank_applied - payment)
                    wizard.payment_warning = _(
                        "Pay now is %(applied)s but this payment is only %(payment)s. "
                        "Lower the amounts on the bills.",
                        applied=formatLang(
                            wizard.env, applied, currency_obj=currency
                        ),
                        payment=formatLang(
                            wizard.env, payment, currency_obj=currency
                        ),
                    )
                else:
                    wizard.amount_over_payment = 0.0
                    wizard.payment_warning = False
            else:
                wizard.amount_on_account = 0.0
                wizard.has_leftover = False
                wizard.amount_over_payment = 0.0
                wizard.payment_warning = False

    @api.onchange("payment_amount")
    def _onchange_payment_amount(self):
        self.leftover_action = False

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        values.setdefault("company_id", self.env.company.id)
        values.setdefault("pay_date", fields.Date.context_today(self))
        partner = self.env["res.partner"].browse(
            values.get("partner_id") or self.env.context.get("default_partner_id")
        )
        if partner:
            values["partner_id"] = partner.id
        company = self.env["res.company"].browse(
            values.get("company_id") or self.env.company.id
        )
        if partner and "line_ids" in fields_list:
            values["line_ids"] = self._avea_line_commands(
                partner,
                company,
                preselect_bill_id=self.env.context.get("default_bill_id"),
            )
        return values

    @api.model_create_multi
    def create(self, vals_list):
        wizards = super().create(vals_list)
        for wizard in wizards:
            if wizard.partner_id and not wizard.line_ids:
                wizard.line_ids = wizard._avea_line_commands(
                    wizard.partner_id,
                    wizard.company_id,
                    preselect_bill_id=self.env.context.get("default_bill_id"),
                )
        return wizards

    def _avea_open_bills(self, partner, company):
        return self.env["account.move"].search(
            [
                ("partner_id", "=", partner.id),
                ("company_id", "=", company.id),
                ("move_type", "=", "in_invoice"),
                ("state", "=", "posted"),
                ("amount_residual", "!=", 0),
            ],
            order="invoice_date_due, invoice_date, id",
        )

    def _avea_line_commands(self, partner, company, preselect_bill_id=None):
        commands = []
        for bill in self._avea_open_bills(partner, company):
            selected = bool(preselect_bill_id and bill.id == preselect_bill_id)
            commands.append(
                (
                    0,
                    0,
                    {
                        "bill_id": bill.id,
                        "pay": selected,
                        "amount": bill.amount_residual if selected else 0.0,
                    },
                )
            )
        return commands

    @api.onchange("partner_id", "company_id")
    def _onchange_partner_id(self):
        self.line_ids = [(5, 0, 0)]
        self.leftover_action = False
        self.use_supplier_credit = False
        if not self.partner_id or not self.company_id:
            return
        self.line_ids = self._avea_line_commands(
            self.partner_id,
            self.company_id,
            preselect_bill_id=self.env.context.get("default_bill_id"),
        )

    def _avea_applied_total(self, exclude_bill_ids=None):
        exclude_bill_ids = set(exclude_bill_ids or [])
        currency = self.currency_id or self.env.company.currency_id
        return currency.round(
            sum(
                (line.amount or 0.0)
                for line in self.line_ids.filtered("pay")
                if line.bill_id.id not in exclude_bill_ids
                and line.currency_id
                and line.currency_id.compare_amounts(line.amount or 0.0, 0.0) > 0
            )
        )

    def _avea_remaining_payment_capacity(self, exclude_bill_ids=None):
        currency = self.currency_id or self.env.company.currency_id
        payment = currency.round(self.payment_amount or 0.0)
        if currency.compare_amounts(payment, 0.0) <= 0:
            return None
        return currency.round(
            max(payment - self._avea_applied_total(exclude_bill_ids), 0.0)
        )

    def action_allocate_oldest_first(self):
        self.ensure_one()
        self._avea_auto_allocate()
        self.leftover_action = False
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "view_id": self.env.ref(
                "avea_till.view_avea_supplier_pay_bills_wizard_form"
            ).id,
            "target": "new",
            "context": dict(self.env.context, avea_supplier_workspace=True),
        }

    def _avea_auto_allocate(self):
        """Optional shortcut: spread this payment oldest-first (user can still edit)."""
        self.ensure_one()
        currency = self.currency_id or self.env.company.currency_id
        if not self.line_ids or currency.compare_amounts(self.payment_amount or 0.0, 0.0) <= 0:
            return
        bills = self.line_ids.mapped("bill_id")
        allocated, _leftover = self.env["avea.stock.mixin"]._avea_allocate_oldest_first(
            bills, self.payment_amount, currency
        )
        amount_by_bill = {bill.id: amount for bill, amount in allocated}
        for line in self.line_ids:
            amount = amount_by_bill.get(line.bill_id.id, 0.0)
            line.amount = amount
            line.pay = bool(currency.compare_amounts(amount, 0.0) > 0)

    def _avea_selected_pay_lines(self):
        return self.line_ids.filtered(
            lambda line: line.pay
            and line.currency_id
            and line.currency_id.compare_amounts(line.amount or 0.0, 0.0) > 0
        )

    def _avea_ticked_lines(self):
        return self.line_ids.filtered("pay")

    def _avea_check_bill_line(self, line):
        bill = line.bill_id.sudo()
        if bill.move_type != "in_invoice" or bill.state != "posted":
            raise UserError(_("Choose posted supplier bills."))
        if bill.partner_id != self.partner_id:
            raise UserError(_("Those bills are not all for this supplier."))
        return bill

    def action_pay(self):
        self.ensure_one()
        if not self.partner_id:
            raise UserError(_("Choose the supplier you paid."))
        currency = self.currency_id or self.env.company.currency_id
        mixin = self.env["avea.stock.mixin"]
        payment_amount = currency.round(self.payment_amount or 0.0)
        ticked = self._avea_ticked_lines()
        selected = self._avea_selected_pay_lines()
        using_credit = bool(self.use_supplier_credit)
        if using_credit:
            available = mixin._avea_supplier_credit_available(
                self.partner_id, self.company_id
            )
            if currency.compare_amounts(available, 0.0) <= 0:
                raise UserError(_("There is no supplier credit to apply."))
            if not ticked:
                raise UserError(_("Tick the bills you want the credit on."))
        if currency.compare_amounts(payment_amount, 0.0) <= 0 and not using_credit:
            raise UserError(_("Enter this payment amount at the top."))
        for line in ticked | selected:
            self._avea_check_bill_line(line)
            bill = line.bill_id.sudo()
            if (
                not using_credit
                and currency.compare_amounts(line.amount or 0.0, bill.amount_residual)
                > 0
            ):
                raise UserError(
                    _(
                        "You cannot pay more than is still open on a bill "
                        "(%(bill)s).",
                        bill=bill.avea_supplier_bill_label or bill.ref or bill.name,
                    )
                )
        credit_by_bill = {}
        if using_credit:
            for line in ticked:
                bill = line.bill_id.sudo()
                applied_credit = mixin._avea_apply_supplier_credits_to_bill(
                    bill, self.partner_id, self.company_id
                )
                bill.invalidate_recordset(["amount_residual", "payment_state"])
                if currency.compare_amounts(applied_credit, 0.0) > 0:
                    credit_by_bill[bill.id] = applied_credit
        statement_line = False
        paid_bills = self.env["account.move"]
        if currency.compare_amounts(payment_amount, 0.0) > 0:
            allocations = []
            applied = 0.0
            for line in selected:
                bill = line.bill_id.sudo()
                residual = bill.amount_residual
                pay_amount = currency.round(min(line.amount or 0.0, residual))
                if currency.compare_amounts(pay_amount, 0.0) <= 0:
                    continue
                allocations.append((bill, pay_amount))
                applied = currency.round(applied + pay_amount)
            if currency.compare_amounts(applied, payment_amount) > 0:
                raise UserError(
                    _(
                        "You applied %(applied)s but this payment is only %(payment)s.",
                        applied=formatLang(self.env, applied, currency_obj=currency),
                        payment=formatLang(
                            self.env, payment_amount, currency_obj=currency
                        ),
                    )
                )
            leftover = currency.round(max(payment_amount - applied, 0.0))
            if currency.compare_amounts(leftover, 0.0) > 0:
                if self.leftover_action == "apply_more":
                    raise UserError(
                        _(
                            "Apply the remaining %(leftover)s on other bills below, "
                            "or choose to keep it on the supplier as credit.",
                            leftover=formatLang(
                                self.env, leftover, currency_obj=currency
                            ),
                        )
                    )
                if self.leftover_action != "supplier_credit":
                    raise UserError(
                        _(
                            "This payment still has %(leftover)s unassigned. "
                            "Apply it on more bills, or choose to keep it on the "
                            "supplier as credit.",
                            leftover=formatLang(
                                self.env, leftover, currency_obj=currency
                            ),
                        )
                    )
            allowed = self.company_id.sudo()._avea_expense_journals()
            if not self.journal_id or self.journal_id not in allowed:
                raise UserError(_("Choose a cash or bank account to pay from."))
            statement_line = mixin._avea_pay_vendor_bills(
                allocations,
                self.journal_id,
                self.partner_id,
                self.company_id,
                self.pay_date or fields.Date.context_today(self),
                self.payment_ref,
                payment_amount=payment_amount,
            )
            for bill, _amount in allocations:
                paid_bills |= bill
        elif not credit_by_bill:
            raise UserError(_("No credit could be applied to those bills."))
        touched = paid_bills | self.env["account.move"].browse(list(credit_by_bill))
        for bill in touched:
            receive = bill.avea_linked_receive_id
            if not receive:
                continue
            bill.invalidate_recordset(["amount_residual", "payment_state"])
            values = {}
            if self.journal_id and currency.compare_amounts(payment_amount, 0.0) > 0:
                values["paid_from_journal_id"] = self.journal_id.id
            if bill.currency_id.is_zero(bill.amount_residual):
                values["mark_as_paid"] = True
            credit_applied = credit_by_bill.get(bill.id)
            if credit_applied:
                values["supplier_credit_applied"] = (
                    receive.supplier_credit_applied or 0.0
                ) + credit_applied
            if values:
                receive.sudo().write(values)
        self.partner_id.invalidate_recordset()
        if not statement_line:
            return self.partner_id.action_avea_open_supplier()
        return statement_line.with_context(
            avea_supplier_workspace=True
        ).get_formview_action()


class AveaSupplierPayBillsWizardLine(models.TransientModel):
    _name = "avea.supplier.pay.bills.wizard.line"
    _description = "Pay Supplier Bills Line"
    _order = "id"

    wizard_id = fields.Many2one(
        "avea.supplier.pay.bills.wizard",
        required=True,
        ondelete="cascade",
    )
    bill_id = fields.Many2one(
        "account.move",
        string="Bill",
        required=True,
        ondelete="cascade",
        domain="[('move_type', '=', 'in_invoice'), ('state', '=', 'posted')]",
    )
    currency_id = fields.Many2one(related="bill_id.currency_id")
    bill_date = fields.Date(related="bill_id.invoice_date")
    bill_due = fields.Date(related="bill_id.invoice_date_due")
    bill_label = fields.Char(related="bill_id.avea_supplier_bill_label")
    bill_ref = fields.Char(related="bill_id.ref")
    amount_due = fields.Monetary(
        string="Still open",
        currency_field="currency_id",
        related="bill_id.amount_residual",
    )
    pay = fields.Boolean(string="Pay")
    amount = fields.Monetary(
        string="Amount",
        currency_field="currency_id",
    )

    def _avea_clear_leftover_choice(self):
        for line in self:
            if line.wizard_id:
                line.wizard_id.leftover_action = False

    @api.onchange("pay")
    def _onchange_pay(self):
        wizard = self.wizard_id
        for line in self:
            if not line.pay:
                line.amount = 0.0
                continue
            if line.currency_id and line.currency_id.is_zero(line.amount or 0.0):
                due = line.amount_due or 0.0
                cap = wizard._avea_remaining_payment_capacity(
                    exclude_bill_ids=line.bill_id.ids
                )
                if cap is not None:
                    due = min(due, cap)
                line.amount = due
        self._avea_clear_leftover_choice()

    @api.onchange("amount")
    def _onchange_amount(self):
        for line in self:
            if not line.currency_id:
                continue
            if line.currency_id.compare_amounts(line.amount or 0.0, 0.0) > 0:
                line.pay = True
                if line.currency_id.compare_amounts(
                    line.amount, line.amount_due or 0.0
                ) > 0:
                    line.amount = line.amount_due
            elif line.currency_id.is_zero(line.amount or 0.0):
                line.pay = False
        self._avea_clear_leftover_choice()