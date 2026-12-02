# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class BasePartnerMergeAutomaticWizard(models.TransientModel):
    _inherit = "base.partner.merge.automatic.wizard"

    group_by_phone = fields.Boolean(
        string="Phone",
        help="Group customers with the same phone number (ignoring spaces and symbols).",
    )

    @api.model
    def _generate_query(self, fields_list, maximum_group=100):
        if not self.env.context.get("avea_customers_only"):
            return super()._generate_query(fields_list, maximum_group=maximum_group)

        sql_fields = []
        for field in fields_list:
            if field == "email":
                sql_fields.append("lower(email)")
            elif field == "name":
                sql_fields.append("lower(name)")
            elif field == "phone":
                sql_fields.append(
                    "regexp_replace(coalesce(phone, ''), '[^0-9]+', '', 'g')"
                )
            elif field == "vat":
                sql_fields.append("replace(vat, ' ', '')")
            else:
                sql_fields.append(field)
        if not sql_fields:
            return super()._generate_query(fields_list, maximum_group=maximum_group)

        group_fields = ", ".join(sql_fields)
        filters = ["customer_rank > 0"]
        for field in fields_list:
            if field == "email":
                filters.append("email IS NOT NULL AND trim(email) != ''")
            elif field == "name":
                filters.append("name IS NOT NULL AND trim(name) != ''")
            elif field == "phone":
                filters.append("phone IS NOT NULL AND trim(phone) != ''")
            elif field == "vat":
                filters.append("vat IS NOT NULL AND trim(vat) != ''")
            elif field == "is_company":
                filters.append("is_company IS NOT NULL")
            elif field == "parent_id":
                filters.append("parent_id IS NOT NULL")
        criteria = " AND ".join(filters)

        text = [
            "SELECT min(id), array_agg(id)",
            "FROM res_partner",
            f"WHERE {criteria}",
            f"GROUP BY {group_fields}",
            "HAVING COUNT(*) >= 2",
            "ORDER BY min(id)",
        ]
        if maximum_group:
            text.append(f"LIMIT {maximum_group}")
        return " ".join(text)

    def action_avea_start_customer_dedupe(self):
        """Start manual duplicate review for retail customers only."""
        self.ensure_one()
        return self.with_context(avea_customers_only=True).action_start_manual_process()


class ResPartner(models.Model):
    _inherit = "res.partner"

    avea_duplicate_match = fields.Char(
        string="Match",
        compute="_compute_avea_duplicate_match",
    )
    avea_duplicate_group_key = fields.Char(
        compute="_compute_avea_duplicate_match",
    )
    avea_duplicate_group_tone = fields.Integer(
        compute="_compute_avea_duplicate_match",
    )

    @api.model
    def _avea_min_duplicate_phone_digits(self):
        return 7

    @api.model
    def _avea_normalize_duplicate_phone_key(self, digits):
        digits = "".join(ch for ch in (digits or "") if ch.isdigit())
        if len(digits) >= 11 and digits.startswith("27"):
            return "0" + digits[2:]
        return digits

    @api.depends("email", "phone", "active", "customer_rank", "parent_id")
    def _compute_avea_duplicate_match(self):
        if not self.env.context.get("avea_duplicate_review"):
            for partner in self:
                partner.avea_duplicate_match = False
                partner.avea_duplicate_group_key = False
                partner.avea_duplicate_group_tone = 0
            return
        groups = self._avea_duplicate_customer_groups()
        by_id = {}
        for index, group in enumerate(groups):
            for partner_id in group["partner_ids"]:
                by_id[partner_id] = group | {"tone": index % 5}
        for partner in self:
            info = by_id.get(partner.id)
            partner.avea_duplicate_match = info["label"] if info else False
            partner.avea_duplicate_group_key = info["key"] if info else False
            partner.avea_duplicate_group_tone = info["tone"] if info else 0

    @api.model
    def _avea_duplicate_match_buckets(self):
        """Email and phone buckets of active top-level customers (2+ each)."""
        min_phone = self._avea_min_duplicate_phone_digits()
        query = """
            WITH normalized AS (
                SELECT
                    id,
                    lower(trim(coalesce(email, ''))) AS email_key,
                    CASE
                        WHEN length(regexp_replace(coalesce(phone, ''), '[^0-9]+', '', 'g')) >= 11
                             AND left(regexp_replace(coalesce(phone, ''), '[^0-9]+', '', 'g'), 2) = '27'
                        THEN '0' || substr(
                            regexp_replace(coalesce(phone, ''), '[^0-9]+', '', 'g'), 3
                        )
                        ELSE regexp_replace(coalesce(phone, ''), '[^0-9]+', '', 'g')
                    END AS phone_key
                FROM res_partner
                WHERE customer_rank > 0
                  AND active = true
                  AND parent_id IS NULL
            )
            SELECT 'email' AS match_type, email_key AS match_key, array_agg(id) AS ids
            FROM normalized
            WHERE email_key != ''
            GROUP BY email_key
            HAVING COUNT(*) >= 2
            UNION ALL
            SELECT 'phone' AS match_type, phone_key AS match_key, array_agg(id) AS ids
            FROM normalized
            WHERE length(phone_key) >= %(min_phone)s
            GROUP BY phone_key
            HAVING COUNT(*) >= 2
        """
        self.env.cr.execute(query, {"min_phone": min_phone})
        return self.env.cr.fetchall()

    @api.model
    def _avea_duplicate_customer_groups(self, partner=None):
        """Connected duplicate sets: shared email or phone, kept together."""
        buckets = self._avea_duplicate_match_buckets()
        parent = {}

        def find(value):
            parent.setdefault(value, value)
            while parent[value] != value:
                parent[value] = parent[parent[value]]
                value = parent[value]
            return value

        def union(left, right):
            root_left, root_right = find(left), find(right)
            if root_left != root_right:
                parent[root_right] = root_left

        member_matches = {}
        for match_type, match_key, ids in buckets:
            ids = [partner_id for partner_id in (ids or []) if partner_id]
            if len(ids) < 2:
                continue
            for partner_id in ids[1:]:
                union(ids[0], partner_id)
            for partner_id in ids:
                member_matches.setdefault(partner_id, []).append(
                    (match_type, match_key)
                )

        components = {}
        for partner_id in member_matches:
            components.setdefault(find(partner_id), []).append(partner_id)

        partner_records = self.browse(list(member_matches)).exists()
        names = {record.id: (record.name or "", record.id) for record in partner_records}
        phones = {record.id: record.phone or "" for record in partner_records}

        groups = []
        for partner_ids in components.values():
            partner_ids = sorted(partner_ids, key=lambda pid: names.get(pid, ("", pid)))
            emails = []
            phone_keys = []
            seen_emails = set()
            seen_phones = set()
            for partner_id in partner_ids:
                for match_type, match_key in member_matches.get(partner_id, ()):
                    if match_type == "email" and match_key not in seen_emails:
                        seen_emails.add(match_key)
                        emails.append(match_key)
                    elif match_type == "phone" and match_key not in seen_phones:
                        seen_phones.add(match_key)
                        phone_keys.append(match_key)
            parts = []
            for email in emails:
                parts.append(_("same email %s") % email)
            for phone_key in phone_keys:
                display = next(
                    (
                        phones[pid]
                        for pid in partner_ids
                        if self._avea_normalize_duplicate_phone_key(phones.get(pid))
                        == phone_key
                        and phones.get(pid)
                    ),
                    phone_key,
                )
                parts.append(_("same phone %s") % display)
            groups.append(
                {
                    "key": "g:%s" % partner_ids[0],
                    "label": _("Match: %s") % _(" and ").join(parts),
                    "partner_ids": partner_ids,
                }
            )
        groups.sort(
            key=lambda group: names.get(group["partner_ids"][0], ("", 0))
        )
        if partner:
            partner = partner.exists()
            if not partner:
                return []
            groups = [
                group for group in groups if partner.id in group["partner_ids"]
            ]
        return groups

    @api.model
    def _avea_duplicate_customer_candidate_ids(self, partner=None):
        """Partner ids that share a non-empty email or phone with another customer."""
        return [
            partner_id
            for group in self._avea_duplicate_customer_groups(partner=partner)
            for partner_id in group["partner_ids"]
        ]

    @api.model
    def web_search_read(
        self, domain, specification, offset=0, limit=None, order=None, count_limit=None
    ):
        if not self.env.context.get("avea_duplicate_review"):
            return super().web_search_read(
                domain,
                specification,
                offset=offset,
                limit=limit,
                order=order,
                count_limit=count_limit,
            )
        groups = self._avea_duplicate_customer_groups()
        matching = set(
            self.with_context(avea_duplicate_review=False).search(domain or []).ids
        )
        ordered_ids = []
        seen = set()
        for group in groups:
            if any(partner_id in matching for partner_id in group["partner_ids"]):
                for partner_id in group["partner_ids"]:
                    if partner_id not in seen:
                        ordered_ids.append(partner_id)
                        seen.add(partner_id)
        total = len(ordered_ids)
        page_ids = ordered_ids[offset:]
        if limit:
            page_ids = page_ids[:limit]
        records = self.browse(page_ids)
        return {
            "length": total,
            "records": records.web_read(specification),
        }

    def action_avea_merge_customers(self):
        partners = self.exists().filtered(lambda p: p.customer_rank > 0)
        if len(partners) < 2:
            raise UserError(_("Select at least two customers to merge."))
        if len(partners) > 3:
            raise UserError(
                _(
                    "For safety, merge at most three customers at a time. "
                    "Repeat the merge for any remaining duplicates."
                )
            )
        return {
            "type": "ir.actions.act_window",
            "name": _("Merge customers"),
            "res_model": "base.partner.merge.automatic.wizard",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": {
                **self.env.context,
                "active_model": "res.partner",
                "active_ids": partners.ids,
                "avea_customer_workspace": True,
            },
        }

    @api.model
    def action_avea_show_possible_duplicates(self):
        ids = self._avea_duplicate_customer_candidate_ids()
        if not ids:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("No possible duplicates"),
                    "message": _(
                        "No customers share the same email address or phone number."
                    ),
                    "type": "success",
                    "sticky": False,
                },
            }
        groups = self._avea_duplicate_customer_groups()
        action = self.env.ref("avea_till.action_avea_customer_centre").read()[0]
        action["domain"] = [("id", "in", ids)]
        action["context"] = dict(
            self.env.context,
            avea_customer_workspace=True,
            avea_duplicate_review=True,
            avea_duplicate_group_count=len(groups),
        )
        action["name"] = _("Possible duplicates")
        return action

    def action_avea_show_related_duplicates(self):
        self.ensure_one()
        ids = self._avea_duplicate_customer_candidate_ids(partner=self)
        if len(ids) <= 1:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("No duplicates for this customer"),
                    "message": _(
                        "No other customers share this email address or phone number."
                    ),
                    "type": "info",
                    "sticky": False,
                },
            }
        action = self.env.ref("avea_till.action_avea_customer_centre").read()[0]
        action["domain"] = [("id", "in", ids)]
        action["context"] = dict(
            self.env.context,
            avea_customer_workspace=True,
            avea_duplicate_review=True,
            default_partner_id=self.id,
        )
        action["name"] = _("Possible duplicates")
        return action

    @api.model
    def action_avea_open_customer_dedupe_wizard(self):
        wizard = self.env["base.partner.merge.automatic.wizard"].create(
            {
                "group_by_email": True,
                "group_by_phone": True,
                "maximum_group": 100,
            }
        )
        return wizard.with_context(avea_customers_only=True).action_avea_start_customer_dedupe()
