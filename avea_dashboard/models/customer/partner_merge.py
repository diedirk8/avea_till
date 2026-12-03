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

    def _action_next_screen(self):
        action = super()._action_next_screen()
        if (
            self.env.context.get("avea_customer_workspace")
            and self.state == "finished"
        ):
            # Close instead of chaining the "no more contacts" dialog. That
            # extra dialog re-fires onClose after Possible duplicates has
            # already been replaced, which crashes the list controller.
            return {"type": "ir.actions.act_window_close"}
        return action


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
    avea_contact_duplicate_warning = fields.Char(
        string="Existing customer warning",
        compute="_compute_avea_contact_duplicate_warning",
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

    @api.model
    def _avea_sql_normalized_phone_expr(self, column="phone"):
        """SQL that turns a partner phone into the same key as Python normalize."""
        digits = f"regexp_replace(coalesce({column}, ''), '[^0-9]+', '', 'g')"
        return (
            f"CASE WHEN length({digits}) >= 11 AND left({digits}, 2) = '27' "
            f"THEN '0' || substr({digits}, 3) ELSE {digits} END"
        )

    def _avea_contact_exclude_ids(self):
        ids = []
        for partner in self:
            origin = partner._origin
            if origin:
                ids.extend(origin.ids)
        return ids

    @api.model
    def _avea_partner_phone_values(self, partner=None, phone=None, mobile=None):
        values = []
        if partner is not None:
            values.append(partner.phone)
            if "mobile" in partner._fields:
                values.append(partner.mobile)
        else:
            values.extend((phone, mobile))
        return values

    @api.model
    def _avea_search_customers_with_same_contact(
        self, email=None, phone=None, mobile=None, exclude_ids=None
    ):
        """Active customers who already use this email or phone (SA +27/0)."""
        email_key = (email or "").strip().lower()
        min_phone = self._avea_min_duplicate_phone_digits()
        phone_keys = []
        for value in self._avea_partner_phone_values(phone=phone, mobile=mobile):
            key = self._avea_normalize_duplicate_phone_key(value)
            if len(key) >= min_phone and key not in phone_keys:
                phone_keys.append(key)
        if not email_key and not phone_keys:
            return self.browse()
        clauses = [
            "customer_rank > 0",
            "active = true",
            "parent_id IS NULL",
        ]
        params = {}
        exclude_ids = [partner_id for partner_id in (exclude_ids or []) if partner_id]
        if exclude_ids:
            clauses.append("id NOT IN %(exclude)s")
            params["exclude"] = tuple(exclude_ids)
        match_parts = []
        if email_key:
            match_parts.append("lower(trim(coalesce(email, ''))) = %(email_key)s")
            params["email_key"] = email_key
        if phone_keys:
            phone_expr = self._avea_sql_normalized_phone_expr("phone")
            if "mobile" in self._fields:
                mobile_expr = self._avea_sql_normalized_phone_expr("mobile")
                match_parts.append(
                    f"(({phone_expr}) IN %(phone_keys)s OR ({mobile_expr}) IN %(phone_keys)s)"
                )
            else:
                match_parts.append(f"({phone_expr}) IN %(phone_keys)s")
            params["phone_keys"] = tuple(phone_keys)
        clauses.append("(" + " OR ".join(match_parts) + ")")
        self.env.cr.execute(
            "SELECT id FROM res_partner WHERE "
            + " AND ".join(clauses)
            + " ORDER BY name, id LIMIT 8",
            params,
        )
        return self.browse([row[0] for row in self.env.cr.fetchall()])

    @api.model
    def _avea_format_duplicate_partner_names(self, partners):
        names = partners.mapped("display_name")[:3]
        extra = len(partners) - len(names)
        if extra:
            names.append(_("and %s more", extra))
        if not names:
            return ""
        if len(names) == 1:
            return names[0]
        if len(names) == 2:
            return _("%s and %s", names[0], names[1])
        return _("%s, and %s", ", ".join(names[:-1]), names[-1])

    def _avea_contact_duplicate_message(self):
        self.ensure_one()
        matches = self._avea_search_customers_with_same_contact(
            email=self.email,
            phone=self.phone,
            mobile=self.mobile if "mobile" in self._fields else None,
            exclude_ids=self._avea_contact_exclude_ids(),
        )
        if not matches:
            return False
        email_key = (self.email or "").strip().lower()
        phone_keys = {
            self._avea_normalize_duplicate_phone_key(value)
            for value in self._avea_partner_phone_values(partner=self)
            if self._avea_normalize_duplicate_phone_key(value)
        }
        min_phone = self._avea_min_duplicate_phone_digits()
        email_matches = matches.filtered(
            lambda partner: email_key and (partner.email or "").strip().lower() == email_key
        )
        phone_matches = matches.filtered(
            lambda partner: any(
                self._avea_normalize_duplicate_phone_key(value) in phone_keys
                and len(self._avea_normalize_duplicate_phone_key(value)) >= min_phone
                for value in self._avea_partner_phone_values(partner=partner)
            )
        )
        parts = []
        if email_matches:
            parts.append(
                _(
                    "Email already used by %s.",
                    self._avea_format_duplicate_partner_names(email_matches),
                )
            )
        if phone_matches:
            parts.append(
                _(
                    "Phone already used by %s.",
                    self._avea_format_duplicate_partner_names(phone_matches),
                )
            )
        if not parts:
            parts.append(
                _(
                    "This contact already exists: %s.",
                    self._avea_format_duplicate_partner_names(matches),
                )
            )
        parts.append(
            _(
                "Open that customer instead of creating another, unless this is a different person."
            )
        )
        return " ".join(parts)

    @api.depends("email", "phone")
    def _compute_avea_contact_duplicate_warning(self):
        for partner in self:
            partner.avea_contact_duplicate_warning = (
                partner._avea_contact_duplicate_message()
            )

    @api.onchange("email", "phone")
    def _onchange_avea_contact_duplicates(self):
        message = self._avea_contact_duplicate_message()
        if not message:
            return
        return {
            "warning": {
                "title": _("This customer may already exist"),
                "message": message,
            }
        }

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
