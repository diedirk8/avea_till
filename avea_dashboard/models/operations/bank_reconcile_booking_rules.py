# -*- coding: utf-8 -*-
"""Suggest how to book unmatched bank statement lines (rules, not auto-posting).

Products like Xero and QuickBooks use **bank rules**: when description contains X,
suggest a category and GL account; the user confirms (or enables auto-apply later).
Avea follows the same pattern — suggestions on each line, one click to book.
"""
import re
from datetime import datetime

from odoo import _, fields, models

from .withdraw_cash_wizard import OWNER_DRAWING_ACCOUNT_CODE, SALARY_WAGES_ACCOUNT_CODE

# Outflows at or below this amount with a date-only label are treated as bank fees/charges.
_BANK_FEE_MAX_AMOUNT = 100.0

_DATE_ONLY_LABEL = re.compile(
    r"^\s*(\d{1,2}\s+\w{3,9}|\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\s*$",
    re.IGNORECASE,
)
_DATE_IN_TEXT = re.compile(
    r"\b("
    r"\d{1,2}\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
    r"|\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}/\d{1,2}/\d{2,4}"
    r")\b",
    re.IGNORECASE,
)

_CASH_DEPOSIT_KEYS = (
    "adt cash deposit",
    "adt deposit",
    "cash deposit",
    "payment from cash",
    "fnb app payment from cash",
)
_OWNER_NAME_RE = re.compile(
    r"\b(visagie|dlv|dl\s+visagie|di\s+visagie|di\s+visa)\b",
    re.IGNORECASE,
)

_KEYWORD_RULES = (
    {
        "keys": (
            "accrued bank",
            "bank charge",
            "bank fee",
            "service fee",
            "monthly fee",
            "admin fee",
            "transaction fee",
            "cash handling",
            "int on debit",
            "machine rental",
            "devicerent",
        ),
        "label": "Record as bank charge",
        "import_action": "expense",
        "account_codes": (),
        "account_names": ("bank charge", "bank fee", "bank cost", "finance charge"),
        "partner_role": "bank",
    },
    {
        "keys": ("salary", "salar", "wages", "payroll", "payshap"),
        "label": "Record salary / wages payment",
        "import_action": "expense",
        "account_codes": (SALARY_WAGES_ACCOUNT_CODE,),
        "account_names": ("salary", "wages", "payroll"),
        "require_any": ("salary", "salar", "wages", "payroll"),
        "partner_role": "employee",
    },
    {
        "keys": (
            "fuel",
            "petrol",
            "diesel",
            "engen",
            "shell",
            "sasol",
            " bp ",
            "total energies",
            "garage",
        ),
        "label": "Record as fuel expense",
        "import_action": "expense",
        "account_codes": (),
        "account_names": ("fuel", "petrol", "diesel", "vehicle"),
        "partner_role": "merchant",
    },
    {
        "keys": (
            "prepaid airtime",
            "airtime",
            "vodacom",
            "mtn",
            "cell c",
            "telkom mobile",
        ),
        "label": "Record as telephone / airtime",
        "import_action": "expense",
        "account_codes": (),
        "account_names": ("telephone", "airtime", "mobile", "communication"),
    },
    {
        "keys": (
            "checkers",
            "pick n pay",
            "shoprite",
            "woolworths",
            "spar",
            "sixty60",
            "pos purchase",
        ),
        "label": "Record as retail / operating expense",
        "import_action": "expense",
        "account_codes": (),
        "account_names": ("office", "operating", "general expense", "consumables"),
    },
    {
        "keys": ("rent", "lease"),
        "label": "Record as rent expense",
        "import_action": "expense",
        "account_codes": (),
        "account_names": ("rent", "lease"),
    },
    {
        "keys": ("insurance", "discovery", "outsurance"),
        "label": "Record as insurance expense",
        "import_action": "expense",
        "account_codes": (),
        "account_names": ("insurance",),
    },
    {
        "keys": (
            "payment from",
            "deposit",
            "customer payment",
            "eft credit",
            "received from",
        ),
        "label": "Record as customer / other income",
        "import_action": "income",
        "account_codes": (),
        "account_names": ("sales", "income", "other income"),
        "income": True,
    },
)


class AveaBankReconcileBookingRules(models.AbstractModel):
    _name = "avea.bank.reconcile.booking.rules"
    _description = "Bank reconciliation booking suggestions"

    @classmethod
    def _avea_blob(cls, description, reference):
        return " ".join(filter(None, [(description or ""), (reference or "")])).lower()

    @classmethod
    def _avea_is_cash_deposit(cls, blob):
        return any(key in blob for key in _CASH_DEPOSIT_KEYS)

    @classmethod
    def _avea_is_director_movement(cls, blob, description=""):
        if _OWNER_NAME_RE.search(blob or ""):
            return True
        payee = (
            cls._avea_extract_payer_name(description)
            or cls._avea_extract_merchant_name(description)
            or ""
        )
        return bool(payee and _OWNER_NAME_RE.search(payee))

    @classmethod
    def _avea_is_date_only_label(cls, description, bank_date):
        text = (description or "").strip()
        if not text:
            return True
        if _DATE_ONLY_LABEL.match(text):
            return True
        if isinstance(bank_date, str):
            try:
                bank_date = datetime.strptime(bank_date[:10], "%Y-%m-%d").date()
            except ValueError:
                bank_date = False
        if bank_date:
            for fmt in ("%d %b", "%d %B", "%d/%m/%Y", "%Y-%m-%d"):
                try:
                    if text.lower() == bank_date.strftime(fmt).lower():
                        return True
                except (TypeError, ValueError):
                    continue
        return False

    @classmethod
    def _avea_match_keywords(cls, blob, rule):
        if not any(key in blob for key in rule["keys"]):
            return False
        required = rule.get("require_any")
        if required and not any(token in blob for token in required):
            return False
        return True

    @classmethod
    def infer(cls, env, *, company, description, reference, amount, bank_date, currency):
        """Return dict with booking_suggestion, import_action, expense/income account ids."""
        currency = currency or company.currency_id
        blob = cls._avea_blob(description, reference)
        result = {
            "booking_suggestion": False,
            "import_action": False,
            "suggested_expense_account_id": False,
            "suggested_income_account_id": False,
            "learned_partner_id": False,
            "from_memory": False,
            "partner_role": "supplier",
            "matched_rule": None,
        }
        if "card settlement" in blob and currency.compare_amounts(amount, 0.0) > 0:
            result["import_action"] = "income"
            result["booking_suggestion"] = _(
                "Card batch after the fee. Use Settle."
            )
            return result
        if currency.compare_amounts(amount, 0.0) == 0:
            result["import_action"] = "skip"
            result["booking_suggestion"] = _("No amount — skip")
            return result
        if currency.compare_amounts(amount, 0.0) > 0 and cls._avea_is_cash_deposit(blob):
            result["import_action"] = "transfer"
            result["partner_role"] = "transfer"
            result["booking_suggestion"] = _(
                "Cash deposit — Match Transfer Money if the cash already left "
                "another account. If there is no transfer and the cash accounts "
                "already balance, Record as income and choose Drawings unless "
                "it is actually a sale."
            )
            return result
        learned = cls.recall(
            env,
            company=company,
            description=description,
            reference=reference,
        )
        if learned:
            result["from_memory"] = True
            inbound = currency.compare_amounts(amount, 0.0) > 0
            learned_action = learned.import_action
            if learned_action == "director":
                learned_action = "income" if inbound else "expense"
            result["import_action"] = learned_action
            result["learned_partner_id"] = learned.partner_id.id
            if learned_action == "transfer":
                result["partner_role"] = "transfer"
            else:
                result["partner_role"] = (
                    "supplier" if learned_action == "expense" else "customer"
                )
            result["booking_suggestion"] = _(
                "Same as last time: %(partner)s · %(account)s. Check, then Record.",
                partner=learned.partner_id.display_name or _("no payee"),
                account=learned.account_id.display_name,
            )
            if learned_action == "income":
                result["suggested_income_account_id"] = learned.account_id.id
            else:
                result["suggested_expense_account_id"] = learned.account_id.id
            return result
        if cls._avea_is_director_movement(blob, description):
            # Hint only. Record is still income/expense so they can pick Drawings
            # themselves — do not pin the line to one director.
            if currency.compare_amounts(amount, 0.0) > 0:
                result["import_action"] = "income"
                result["partner_role"] = "customer"
                result["booking_suggestion"] = _(
                    "Could be the owner putting money in. Record as income and "
                    "choose Drawings if it is not a sale — put whose money it "
                    "is in the description."
                )
            else:
                result["import_action"] = "expense"
                result["partner_role"] = "supplier"
                result["booking_suggestion"] = _(
                    "Could be the owner taking money out. Record and choose "
                    "Drawings if it is not a shop expense."
                )
            return result

        matched_rule = None
        if currency.compare_amounts(amount, 0.0) < 0:
            if cls._avea_is_date_only_label(description, bank_date) and abs(amount) <= _BANK_FEE_MAX_AMOUNT:
                matched_rule = _KEYWORD_RULES[0]
            else:
                for rule in _KEYWORD_RULES:
                    if rule.get("income"):
                        continue
                    if cls._avea_match_keywords(blob, rule):
                        matched_rule = rule
                        break
            if not matched_rule:
                result["import_action"] = "expense"
                result["booking_suggestion"] = _("Record expense")
                return result
        else:
            for rule in _KEYWORD_RULES:
                if not rule.get("income"):
                    continue
                if cls._avea_match_keywords(blob, rule):
                    matched_rule = rule
                    break
            if not matched_rule:
                result["import_action"] = "income"
                result["booking_suggestion"] = _("Record income")
                return result

        result["import_action"] = matched_rule["import_action"]
        result["booking_suggestion"] = _(matched_rule["label"])
        result["partner_role"] = matched_rule.get("partner_role", "supplier")
        result["matched_rule"] = matched_rule
        Account = env["account.account"].sudo()
        if matched_rule.get("income"):
            account = cls._avea_resolve_account(
                Account, company, matched_rule, income=True
            )
            result["suggested_income_account_id"] = account.id if account else False
        else:
            account = cls._avea_resolve_account(
                Account, company, matched_rule, income=False
            )
            result["suggested_expense_account_id"] = account.id if account else False
        return result

    @classmethod
    def _avea_resolve_account(cls, Account, company, rule, income=False):
        types = ("income", "income_other") if income else (
            "expense",
            "expense_other",
            "expense_direct_cost",
        )
        base_domain = [
            ("active", "=", True),
            ("account_type", "in", types),
            ("company_ids", "in", company.id),
        ]
        for code in rule.get("account_codes") or ():
            account = Account.search([("code", "=", code)] + base_domain, limit=1)
            if account:
                return account
        for hint in rule.get("account_names") or ():
            account = Account.search(
                base_domain + [("name", "ilike", hint)],
                limit=1,
            )
            if account:
                return account
        return Account.browse()

    @classmethod
    def _avea_extract_employee_name(cls, description):
        text = re.sub(r"(?i)payshap account off-us", "", (description or "")).strip()
        text = re.sub(r"(?i)payshap", "", text).strip()
        text = re.sub(
            r"(?i)(?:internet\s+pmt\s+to|fnb\s+app\s+payment\s+to|"
            r"payment\s+to|paid\s+to|pmt\s+to)\s+",
            "",
            text,
        ).strip()
        text = re.sub(r"(?i)\b(salary|salar|wages|payroll)\b", "", text).strip(" ,")
        text = re.sub(r"\s+", " ", text)
        return text if len(text) >= 2 else False

    @classmethod
    def _avea_extract_merchant_name(cls, description):
        text = (description or "").strip()
        match = re.search(r"(?i)pos purchase\s+(.+)", text)
        if match:
            return match.group(1).strip()
        match = re.search(
            r"(?i)(?:internet\s+pmt\s+to|fnb\s+app\s+payment\s+to|"
            r"payment\s+to|paid\s+to|pmt\s+to)\s+(.+)",
            text,
        )
        if match:
            return match.group(1).strip()
        return False

    @classmethod
    def _avea_extract_payer_name(cls, description):
        """Customer name on an incoming EFT (FNB App Payment From, Magtape Credit)."""
        text = (description or "").strip()
        if not text:
            return False
        match = re.search(
            r"(?i)(?:fnb\s+app\s+payment\s+from|internet\s+pmt\s+from|"
            r"payment\s+from|received\s+from|credit\s+from)\s+(.+)$",
            text,
        )
        if match:
            return match.group(1).strip() or False
        match = re.search(
            r"(?i)magtape\s+credit(?:\s+(?:absa|fnb|standard|nedbank|"
            r"capitec|investec)(?:\s+bank)?)\s+(.+)$",
            text,
        )
        if match:
            name = match.group(1).strip()
            if "possettle" in name.lower() or "yoco" in name.lower():
                return False
            return name or False
        return False

    @classmethod
    def payee_alias_key(cls, text):
        """Fingerprint a bank payee label (Aquarium Depot, Akwa, …)."""
        cleaned = re.sub(r"[^a-z0-9]+", " ", (text or "").lower())
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:180]

    @classmethod
    def remember_payee(cls, env, *, company, description, reference="", partner=None):
        """Remember that this bank narrative belongs to this supplier."""
        if not partner:
            return env["avea.bank.reconcile.payee.alias"]
        payee = cls._avea_extract_merchant_name(description) or ""
        keys = []
        extracted = cls.payee_alias_key(payee)
        if len(extracted) >= 3:
            keys.append(extracted)
        full = cls.payee_alias_key(
            " ".join(filter(None, [description or "", reference or ""]))
        )
        if len(full) >= 6 and full not in keys:
            keys.append(full)
        Alias = env["avea.bank.reconcile.payee.alias"].sudo()
        remembered = Alias.browse()
        for key in keys:
            existing = Alias.search(
                [("company_id", "=", company.id), ("alias_key", "=", key)],
                limit=1,
            )
            if existing:
                existing.partner_id = partner.id
                remembered |= existing
                continue
            remembered |= Alias.create(
                {
                    "company_id": company.id,
                    "alias_key": key,
                    "partner_id": partner.id,
                }
            )
        return remembered

    @classmethod
    def recall_payee(cls, env, *, company, description, reference=""):
        """Partner previously matched to this bank payee label."""
        Alias = env["avea.bank.reconcile.payee.alias"].sudo()
        payee = cls._avea_extract_merchant_name(description) or ""
        keys = [
            cls.payee_alias_key(payee),
            cls.payee_alias_key(
                " ".join(filter(None, [description or "", reference or ""]))
            ),
        ]
        for key in keys:
            if len(key) < 3:
                continue
            found = Alias.search(
                [("company_id", "=", company.id), ("alias_key", "=", key)],
                limit=1,
            )
            if found:
                return found.partner_id
        return env["res.partner"]

    @classmethod
    def aliases_for_partner(cls, env, *, company, partner):
        if not partner:
            return []
        aliases = env["avea.bank.reconcile.payee.alias"].sudo().search(
            [
                ("company_id", "=", company.id),
                ("partner_id", "=", partner.id),
            ]
        )
        return [alias.alias_key for alias in aliases]

    @classmethod
    def suggest_partner(cls, env, *, company, partner_role, description, reference):
        """Best-effort payee for vendor bill + bank payment (not a product supplier)."""
        Partner = env["res.partner"].sudo()
        company_domain = [
            "|",
            ("company_id", "=", False),
            ("company_id", "in", company.id),
        ]

        def _search_name(
            name, *, prefer_supplier=False, prefer_person=False, prefer_employee=False
        ):
            if not name or len(name) < 2:
                return Partner.browse()
            domain = company_domain + [("name", "ilike", name)]
            if prefer_supplier:
                domain.append(("supplier_rank", ">", 0))
            if prefer_employee:
                domain.append(("avea_is_employee", "=", True))
            candidates = Partner.search(domain, limit=8)
            if prefer_employee and not candidates:
                domain = company_domain + [("name", "ilike", name)]
                candidates = Partner.search(domain, limit=8)
            if prefer_person:
                people = candidates.filtered(lambda partner: not partner.is_company)
                if people:
                    candidates = people
            employees = candidates.filtered("avea_is_employee")
            if prefer_employee and employees:
                candidates = employees
            exact = candidates.filtered(
                lambda partner: partner.name.strip().lower() == name.lower()
            )
            if exact:
                return exact[0]
            return candidates[:1]

        if partner_role == "employee":
            payee = cls._avea_extract_employee_name(description)
            if payee:
                partner = _search_name(
                    payee, prefer_person=True, prefer_employee=True
                )
                if partner:
                    return partner
                if " " in payee:
                    partner = _search_name(
                        payee.split()[-1], prefer_person=True, prefer_employee=True
                    )
                    if partner:
                        return partner
            return Partner.browse()

        if partner_role == "bank":
            for term in ("First National Bank", "FNB"):
                partner = _search_name(term, prefer_supplier=True)
                if partner:
                    return partner
            return Partner.browse()

        if partner_role == "merchant":
            merchant = cls._avea_extract_merchant_name(description)
            if merchant:
                partner = _search_name(merchant, prefer_supplier=True)
                if partner:
                    return partner
                token = merchant.split()[0].strip("*")
                if len(token) >= 3:
                    partner = _search_name(token, prefer_supplier=True)
                    if partner:
                        return partner
            return Partner.browse()

        merchant = cls._avea_extract_merchant_name(description)
        if merchant:
            partner = _search_name(merchant, prefer_supplier=True)
            if partner:
                return partner
        recalled = cls.recall_payee(
            env, company=company, description=description, reference=reference
        )
        if recalled:
            return recalled
        return Partner.browse()

    @classmethod
    def partner_hint_for_role(cls, partner_role):
        if partner_role == "employee":
            return _(
                "Salary is paid to a person, not a shop. Choose them from Employees "
                "(or type their name to add them). Advances already paid to them "
                "count as part of this salary."
            )
        if partner_role == "bank":
            return _(
                "Bank charges are usually posted to your bank as payee "
                "(e.g. FNB). Search FNB or add them once if missing."
            )
        return False

    @classmethod
    def booking_key(cls, description, reference=""):
        """Stable fingerprint so next month's similar FNB line finds last month."""
        text = f"{description or ''} {reference or ''}".lower()
        text = _DATE_IN_TEXT.sub(" ", text)
        text = re.sub(r"\b\d+[.,]\d{2}\b", " ", text)
        text = re.sub(r"\d{6,}", " ", text)
        text = re.sub(r"[^a-z0-9* +]+", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:180]

    @classmethod
    def remember(
        cls,
        env,
        *,
        company,
        description,
        reference="",
        partner=None,
        account=None,
        import_action="expense",
    ):
        key = cls.booking_key(description, reference)
        if len(key) < 6 or not account or import_action not in (
            "expense",
            "income",
            "director",
        ):
            return env["avea.bank.reconcile.learned.booking"]
        Learned = env["avea.bank.reconcile.learned.booking"].sudo()
        existing = Learned.search(
            [
                ("company_id", "=", company.id),
                ("booking_key", "=", key),
                ("import_action", "=", import_action),
            ],
            limit=1,
        )
        vals = {
            "partner_id": partner.id if partner else False,
            "account_id": account.id,
        }
        if existing:
            existing.write(vals)
            return existing
        return Learned.create(
            {
                "company_id": company.id,
                "booking_key": key,
                "import_action": import_action,
                **vals,
            }
        )

    @classmethod
    def recall(cls, env, *, company, description, reference="", import_action=None):
        key = cls.booking_key(description, reference)
        if len(key) < 6:
            return env["avea.bank.reconcile.learned.booking"]
        domain = [
            ("company_id", "=", company.id),
            ("booking_key", "=", key),
        ]
        if import_action:
            domain.append(("import_action", "=", import_action))
        return env["avea.bank.reconcile.learned.booking"].sudo().search(domain, limit=1)

    @classmethod
    def expense_account_domain(cls, company):
        """Shop expenses plus owner's drawings, so personal card spend can be taught."""
        return [
            ("active", "=", True),
            ("company_ids", "in", company.id),
            "|",
            "|",
            (
                "account_type",
                "in",
                ("expense", "expense_other", "expense_direct_cost"),
            ),
            ("code", "=", OWNER_DRAWING_ACCOUNT_CODE),
            ("name", "ilike", "drawing"),
        ]

    @classmethod
    def income_account_domain(cls, company):
        """Sales and other income, plus Drawings when a director puts money in."""
        return [
            ("active", "=", True),
            ("company_ids", "in", company.id),
            "|",
            "|",
            ("account_type", "in", ("income", "income_other")),
            ("code", "=", OWNER_DRAWING_ACCOUNT_CODE),
            ("name", "ilike", "drawing"),
        ]


class AveaBankReconcileLearnedBooking(models.Model):
    _name = "avea.bank.reconcile.learned.booking"
    _description = "Remembered bank statement booking"
    _order = "write_date desc, id desc"
    _company_key_action_uniq = models.Constraint(
        "unique(company_id, booking_key, import_action)",
        "Each bank description remembers one booking.",
    )

    company_id = fields.Many2one(
        "res.company",
        required=True,
        ondelete="cascade",
        index=True,
    )
    booking_key = fields.Char(required=True, index=True)
    import_action = fields.Selection(
        selection=[
            ("expense", "Expense"),
            ("income", "Income"),
            ("director", "Owner / director"),
        ],
        required=True,
    )
    partner_id = fields.Many2one("res.partner", ondelete="set null")
    account_id = fields.Many2one(
        "account.account",
        required=True,
        ondelete="cascade",
    )


class AveaBankReconcilePayeeAlias(models.Model):
    _name = "avea.bank.reconcile.payee.alias"
    _description = "Bank statement payee alias"
    _order = "write_date desc, id desc"
    _company_alias_uniq = models.Constraint(
        "unique(company_id, alias_key)",
        "Each bank payee label remembers one supplier.",
    )

    company_id = fields.Many2one(
        "res.company",
        required=True,
        ondelete="cascade",
        index=True,
    )
    alias_key = fields.Char(required=True, index=True)
    partner_id = fields.Many2one(
        "res.partner",
        required=True,
        ondelete="cascade",
    )
