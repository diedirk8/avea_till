# -*- coding: utf-8 -*-
import base64

from markupsafe import Markup, escape

from odoo import _, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize, formataddr


class AveaPartnerStatementShare(models.AbstractModel):
    _name = "avea.partner.statement.share"
    _description = "Print, download, and email partner statements"

    def _avea_statement_report_xmlid(self):
        raise NotImplementedError

    def _avea_loyalty_qweb_values(self):
        """Customer statements override this. Suppliers have no loyalty."""
        return None

    def _avea_statement_missing_partner_error(self):
        return _("Choose a customer first.")

    def _avea_statement_missing_email_error(self):
        return _("This customer has no email address. Download or print the statement instead.")

    def _avea_statement_filename(self):
        self.ensure_one()
        name = (self.partner_id.display_name or _("customer")).replace("/", "-")
        return _("Statement-%s.pdf") % name

    def _avea_statement_email_subject(self):
        self.ensure_one()
        company = self.env.company
        business = company._avea_receipt_email_business_name() or company.name
        return _("Account statement from %(business)s", business=business)

    def _avea_statement_email_body(self):
        self.ensure_one()
        partner = self.partner_id
        company = self.env.company
        business = company._avea_receipt_email_business_name() or company.name or ""
        period = self.period_range_display or ""
        message = _(
            "Please find your account statement for %(period)s attached.",
            period=period,
        )
        return Markup("<p>{greeting}</p><p>{message}</p><p>{business}</p>").format(
            greeting=escape(_("Hello %s,") % (partner.name or "")),
            message=escape(message),
            business=escape(business),
        )

    def _avea_ensure_statement_partner(self):
        self.ensure_one()
        if not self.partner_id:
            raise UserError(self._avea_statement_missing_partner_error())

    def _avea_pdf_content(self):
        self.ensure_one()
        report = self.env.ref(self._avea_statement_report_xmlid())
        pdf_content, _report_format = report.with_context(
            report_pdf_no_attachment=True,
            force_report_rendering=True,
        )._render_qweb_pdf(report.report_name, res_ids=self.ids)
        if not pdf_content or not pdf_content.startswith(b"%PDF"):
            raise UserError(_("The statement PDF could not be created."))
        return pdf_content

    def action_print_statement(self):
        self._avea_ensure_statement_partner()
        return self.env.ref(self._avea_statement_report_xmlid()).report_action(
            self, config=False
        )

    def action_download_statement(self):
        self._avea_ensure_statement_partner()
        filename = self._avea_statement_filename()
        attachment = self.env["ir.attachment"].sudo().create(
            {
                "name": filename,
                "type": "binary",
                "datas": base64.b64encode(self._avea_pdf_content()),
                "mimetype": "application/pdf",
                "res_model": self._name,
                "res_id": self.id,
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % attachment.id,
            "target": "self",
        }

    def action_email_statement(self):
        self._avea_ensure_statement_partner()
        recipient = email_normalize((self.partner_id.email or "").strip())
        if not recipient:
            raise UserError(self._avea_statement_missing_email_error())
        company = self.env.company
        sender_email = company._avea_receipt_email_sender_email()
        if not sender_email:
            raise UserError(
                _("Set the receipt sender email in Avea settings before emailing statements.")
            )
        sender_name = company._avea_receipt_email_business_name() or company.name
        attachment = self.env["ir.attachment"].sudo().create(
            {
                "name": self._avea_statement_filename(),
                "type": "binary",
                "datas": base64.b64encode(self._avea_pdf_content()),
                "mimetype": "application/pdf",
                "res_model": self._name,
                "res_id": self.id,
            }
        )
        mail = self.env["mail.mail"].sudo().create(
            {
                "subject": self._avea_statement_email_subject(),
                "body_html": self._avea_statement_email_body(),
                "email_from": formataddr((sender_name or company.name, sender_email)),
                "email_to": recipient,
                "reply_to": company._avea_receipt_email_reply_to() or sender_email,
                "attachment_ids": [(4, attachment.id)],
                "auto_delete": False,
            }
        )
        self.env["pos.order"]._avea_schedule_receipt_mail_delivery(mail.id)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Statement emailed"),
                "message": _("Sent to %s.", recipient),
                "type": "success",
                "sticky": False,
            },
        }
