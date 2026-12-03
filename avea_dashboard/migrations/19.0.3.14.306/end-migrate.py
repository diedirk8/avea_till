# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Write leftover overpayments onto stored supplier credit (WCB and others)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    partners = (
        env["res.partner"]
        .with_context(active_test=False)
        .search([("supplier_rank", ">", 0)])
    )
    if not partners:
        return
    field_names = [
        "avea_supplier_credit_available",
        "avea_supplier_payable",
        "avea_supplier_spend_total",
    ]
    for company in env["res.company"].search([]):
        recs = partners.with_company(company)
        for name in field_names:
            recs.env.add_to_compute(recs._fields[name], recs)
        recs.flush_recordset(field_names)
