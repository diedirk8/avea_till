/** @odoo-module **/

import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { usePos } from "@point_of_sale/app/hooks/pos_hook";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { capStoreCreditPaymentAmount, formatLoyaltyPointsForDisplay } from "./store_credit";
import { onWillUnmount, useState } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import {
    buildAveaPaymentMethodList,
    getPaymentMethodVisualKind,
    materializeConfigPaymentMethods,
    normalizePaymentMethodSource,
    paymentMethodButtonClass,
    paymentMethodIconClass,
} from "./payment_method_visual";

patch(PaymentScreen.prototype, {
    setup() {
        materializeConfigPaymentMethods(usePos());
        super.setup(...arguments);
        this._aveaStoreCreditLastAmount = null;
        this.aveaClock = useState({ now: new Date() });
        this._aveaClockTimer = setInterval(() => {
            this.aveaClock.now = new Date();
        }, 1000);
        onWillUnmount(() => clearInterval(this._aveaClockTimer));
    },

    getPaymentMethodVisualKind(paymentMethod) {
        return getPaymentMethodVisualKind(paymentMethod);
    },

    paymentMethodIconClass(paymentMethod) {
        return paymentMethodIconClass(paymentMethod);
    },

    paymentMethodButtonClass(paymentMethod) {
        return paymentMethodButtonClass(paymentMethod, {
            "opacity-50":
                this.isStoreCreditPaymentDisabled(paymentMethod) ||
                (this.pos.paymentTerminalInProgress &&
                    paymentMethod.use_payment_terminal),
            "d-flex justify-content-between align-items-center": true,
            "avea-pm-selected": this.isPaymentMethodOnOrder(paymentMethod),
        });
    },

    paymentMethodCardClass(paymentMethod) {
        const kind = getPaymentMethodVisualKind(paymentMethod);
        return {
            "avea-pay-card": true,
            "avea-pay-card-cash": kind === "cash",
            "avea-pay-card-card": kind === "card",
            "avea-pay-card-eft": kind === "eft",
            "avea-pay-card-store-credit": kind === "store_credit",
            "avea-pay-card-other": kind === "other",
            "avea-pay-card-selected": this.isPaymentMethodOnOrder(paymentMethod),
            "avea-pay-card-disabled":
                this.isStoreCreditPaymentDisabled(paymentMethod) ||
                (this.pos.paymentTerminalInProgress &&
                    paymentMethod.use_payment_terminal),
        };
    },

    paymentMethodTitle(paymentMethod) {
        const kind = getPaymentMethodVisualKind(paymentMethod);
        const titles = {
            cash: _t("Cash"),
            card: _t("Card"),
            eft: _t("EFT"),
            store_credit: _t("Store Credit"),
        };
        return titles[kind] || paymentMethod?.name || "";
    },

    paymentMethodSubtitle(paymentMethod) {
        const kind = getPaymentMethodVisualKind(paymentMethod);
        const subtitles = {
            cash: _t("Pay with cash"),
            card: _t("Pay with card"),
            eft: _t("Electronic transfer"),
            store_credit: _t("Pay with store credit"),
        };
        return subtitles[kind] || "";
    },


    isPaymentMethodOnOrder(paymentMethod) {
        const lines = this.currentOrder?.payment_ids;
        if (!lines || typeof lines.some !== "function") {
            return false;
        }
        return lines.some((line) => line.payment_method_id?.id === paymentMethod?.id);
    },

    /**
     * Cash is the keyboard/numpad fallback when the cashier has not
     * clicked a payment method. This does not pre-select Cash visually;
     * a cash line is only created when an amount is actually entered.
     */
    _aveaKeyboardFallbackPaymentMethod() {
        const methods = this._aveaPaymentMethodSource();
        return (
            methods.find((method) => method.type === "cash" || method.is_cash_count) ||
            methods[0]
        );
    },

    paymentMethodImage(id) {
        const method =
            this.pos.models["pos.payment.method"].get(id) || this.paymentMethod;
        if (method?.image) {
            return `/web/image/pos.payment.method/${id}/image`;
        }
        if (method?.type === "cash") {
            return "/point_of_sale/static/src/img/money.png";
        }
        if (method?.type === "pay_later") {
            return "/point_of_sale/static/src/img/pay-later.png";
        }
        return "/point_of_sale/static/src/img/card-bank.png";
    },

    getNumpadButtons() {
        const extraClass = {
            "+10": "avea-key avea-key-quick",
            "+20": "avea-key avea-key-quick",
            "+50": "avea-key avea-key-quick",
            "-": "avea-key avea-key-sign",
            Backspace: "avea-key avea-key-back",
        };
        const decimal = this.env.services.localization.decimalPoint;
        extraClass[decimal] = "avea-key avea-key-decimal";
        const buttons = super.getNumpadButtons?.() ?? [];
        return buttons.map((button) => ({
            ...button,
            class: `${button.class || ""} ${extraClass[button.value] || "avea-key"}`.trim(),
            text: button.value === "Backspace" ? "✕" : button.text,
        }));
    },

    _aveaPaymentMethodSource() {
        if (Array.isArray(this.payment_methods_from_config)) {
            return this.payment_methods_from_config;
        }
        return normalizePaymentMethodSource(this.pos.config?.payment_method_ids);
    },

    getAveaPaymentMethods() {
        try {
            const storeCredit = this.pos.isAveaCreditEnabled?.()
                ? this.pos.getStoreCreditPaymentMethod?.()
                : null;
            return buildAveaPaymentMethodList(this._aveaPaymentMethodSource(), storeCredit);
        } catch (error) {
            console.error("Avea payment methods unavailable:", error);
            return buildAveaPaymentMethodList(this._aveaPaymentMethodSource(), null);
        }
    },

    get availablePaymentMethods() {
        return this.getAveaPaymentMethods();
    },

    get showPartnerStoreCredit() {
        return this.currentOrder?.getPartner() && this.pos.isAveaCreditEnabled();
    },

    get partnerStoreCreditBalance() {
        const partner = this.currentOrder?.getPartner();
        if (!partner) {
            return 0;
        }
        return this.pos.getPartnerStoreCreditBalance(partner);
    },

    get partnerDisplayName() {
        return this.currentOrder?.getPartner()?.name || _t("Walk-in Customer");
    },

    get partnerLoyaltyPointsLabel() {
        const partner = this.currentOrder?.getPartner();
        if (!partner || typeof this.pos.getLoyaltyCards !== "function") {
            return "—";
        }
        const cards = (this.pos.getLoyaltyCards(partner) || []).filter(
            (card) =>
                card &&
                card.program_id?.program_type === "loyalty" &&
                !card.isExpired?.()
        );
        if (!cards.length) {
            return "—";
        }
        const points = cards.reduce((sum, card) => {
            const balance = Number(card.points) || 0;
            const spent = (this.currentOrder?._get_reward_lines?.() || [])
                .filter((line) => line.coupon_id?.id === card.id)
                .reduce((spentSum, line) => spentSum + (Number(line.points_cost) || 0), 0);
            return sum + Math.max(0, balance - spent);
        }, 0);
        return _t("%s pts", formatLoyaltyPointsForDisplay(points));
    },

    get partnerAvailableCreditLabel() {
        const partner = this.currentOrder?.getPartner();
        if (!partner || !this.pos.isAveaCreditEnabled?.()) {
            return "—";
        }
        const available = this.pos.getAvailableStoreCreditForOrder(this.currentOrder);
        return this.pos.formatStoreCreditAmount(available, partner);
    },

    _aveaLoyaltyClaimableRewards() {
        const order = this.currentOrder;
        if (!order || typeof order.getClaimableRewards !== "function") {
            return [];
        }
        return (order.getClaimableRewards() || []).filter(
            ({ reward }) =>
                reward?.program_id?.program_type === "loyalty" &&
                reward.reward_type === "discount"
        );
    },

    get aveaLoyaltyRewardLines() {
        const lines = this.currentOrder?._get_reward_lines?.() || [];
        return lines.filter(
            (line) => line.reward_id?.program_id?.program_type === "loyalty"
        );
    },

    get hasAveaLoyaltyApplied() {
        return this.aveaLoyaltyRewardLines.length > 0;
    },

    get canUseLoyaltyPoints() {
        const order = this.currentOrder;
        if (!order) {
            return false;
        }
        if ((order.isRefund && !order.isExchange) || this.hasAveaLoyaltyApplied) {
            return false;
        }
        if (!order.getPartner()) {
            return false;
        }
        return this._aveaLoyaltyClaimableRewards().length > 0;
    },

    _aveaRewardLineAmount(line) {
        const raw =
            line.prices?.total_included ??
            (typeof line.getPriceWithTax === "function" ? line.getPriceWithTax() : null) ??
            (line.price_unit || 0) * (line.qty || 1);
        return Math.abs(Number(raw) || 0);
    },

    get aveaLoyaltyAppliedAmount() {
        return this.aveaLoyaltyRewardLines.reduce(
            (sum, line) => sum + this._aveaRewardLineAmount(line),
            0
        );
    },

    get aveaLoyaltyAppliedDisplay() {
        return this.env.utils.formatCurrency(this.aveaLoyaltyAppliedAmount);
    },

    async clickUseLoyaltyPoints() {
        if (!this.canUseLoyaltyPoints) {
            return;
        }
        const claimable = this._aveaLoyaltyClaimableRewards();
        if (!claimable.length) {
            this.dialog.add(AlertDialog, {
                title: _t("Loyalty Points"),
                body: _t("This customer does not have enough loyalty points to redeem on this order."),
            });
            return;
        }
        const { reward, coupon_id } = claimable[0];
        this.currentOrder.uiState.disabledRewards?.delete(reward.id);
        const result = this.currentOrder._applyReward(reward, coupon_id, {});
        if (result !== true) {
            this.dialog.add(AlertDialog, {
                title: _t("Loyalty Points"),
                body: result || _t("The reward could not be applied."),
            });
            return;
        }
        this.pos.updateRewards?.();
    },

    removeAveaLoyaltyReward() {
        const lines = [...this.aveaLoyaltyRewardLines];
        if (!lines.length) {
            return;
        }
        for (const line of lines) {
            if (line.reward_id?.id) {
                this.currentOrder.uiState.disabledRewards?.add(line.reward_id.id);
            }
        }
        for (const line of lines) {
            line.delete();
        }
        this.pos.updateRewards?.();
    },

    get orderTotalDisplay() {
        const order = this.currentOrder;
        if (!order) {
            return "";
        }
        return this.env.utils.formatCurrency(order.totalDue);
    },

    get canValidatePayment() {
        const order = this.currentOrder;
        if (!order) {
            return false;
        }
        return order.canBeValidated() && !order.isRefundInProcess();
    },

    get saleSummaryLines() {
        const lines = this.currentOrder?.lines;
        if (!lines || typeof lines.filter !== "function") {
            return [];
        }
        return lines.filter((line) => !line.combo_parent_id);
    },

    saleSummaryLineQuantity(line) {
        try {
            return line?.getQuantityStr?.()?.qtyStr ?? "";
        } catch {
            return "";
        }
    },

    saleSummaryLineUnitPrice(line) {
        try {
            return line?.currencyDisplayPriceUnit ?? "";
        } catch {
            return "";
        }
    },

    saleSummaryLineTotal(line) {
        try {
            return line?.currencyDisplayPrice ?? "";
        } catch {
            return "";
        }
    },

    get saleDiscountTotal() {
        return this.currentOrder?.getTotalDiscount?.() || 0;
    },

    get saleDiscountDisplay() {
        if (!this.saleDiscountTotal) {
            return "";
        }
        return this.env.utils.formatCurrency(-Math.abs(this.saleDiscountTotal));
    },

    get showSaleSubtotal() {
        const order = this.currentOrder;
        if (!order?.currency) {
            return false;
        }
        return (
            this.pos.config?.iface_tax_included !== "total" &&
            !order.currency.isZero(order.amountTaxes)
        );
    },

    get saleSubtotalDisplay() {
        const order = this.currentOrder;
        if (!order) {
            return "";
        }
        return this.env.utils.formatCurrency(order.priceExcl);
    },

    get paymentIsSettled() {
        return Boolean(this.currentOrder?.orderHasZeroRemaining);
    },

    get paymentShowsChange() {
        const order = this.currentOrder;
        if (!order?.currency) {
            return false;
        }
        return order.orderHasZeroRemaining && !order.currency.isZero(order.change);
    },

    get paymentStatusLabel() {
        return this.paymentShowsChange ? _t("Change") : _t("Remaining");
    },

    get paymentStatusAmount() {
        const order = this.currentOrder;
        if (!order) {
            return "";
        }
        return this.env.utils.formatCurrency(
            this.paymentShowsChange ? order.change : order.remainingDue
        );
    },

    get aveaTillName() {
        return this.pos.config?.name || "";
    },

    get aveaCashierName() {
        const cashier = this.pos.cashier || this.pos.getCashier?.() || this.pos.user;
        return cashier?.name || "";
    },

    get aveaIsOnline() {
        return !this.pos.data?.network?.offline;
    },

    get aveaStatusTime() {
        return this.aveaClock.now.toLocaleTimeString(undefined, {
            hour: "2-digit",
            minute: "2-digit",
            hour12: false,
        });
    },

    get aveaStatusDate() {
        return this.aveaClock.now.toLocaleDateString(undefined, {
            day: "numeric",
            month: "short",
            year: "numeric",
        });
    },

    storeCreditAvailableLabel(paymentMethod) {
        if (!this.pos.isStoreCreditPaymentMethod(paymentMethod)) {
            return "";
        }
        const partner = this.currentOrder.getPartner();
        if (!partner) {
            return "";
        }
        const available = this.pos.getAvailableStoreCreditForOrder(this.currentOrder);
        return _t("Available %s", this.pos.formatStoreCreditAmount(available, partner));
    },

    isStoreCreditPaymentDisabled(paymentMethod) {
        return (
            this.pos.isStoreCreditPaymentMethod(paymentMethod) &&
            !this.pos.isStoreCreditPaymentAvailable(paymentMethod, this.currentOrder)
        );
    },

    async clickPaymentMethod(paymentMethod) {
        if (this.pos.isStoreCreditPaymentMethod(paymentMethod)) {
            await this._aveaRefreshCurrentPartnerStoreCredit();
        }
        if (this.isStoreCreditPaymentDisabled(paymentMethod)) {
            const partner = this.currentOrder.getPartner();
            this.dialog.add(AlertDialog, {
                title: _t("Store Credit"),
                body: partner
                    ? _t("No Store Credit is available for this customer.")
                    : _t("Select a customer before using Store Credit."),
            });
            return false;
        }
        return this.addNewPaymentLine(paymentMethod);
    },

    onMounted() {
        this._aveaPaymentScreenOnMounted();
        void this._aveaPaymentScreenMounted();
    },

    _aveaPaymentScreenOnMounted() {
        const order = this.pos.getOrder();
        if (!order) {
            return;
        }
        const configuredMethods = this._aveaPaymentMethodSource();
        const configuredIds = configuredMethods.map((method) => method.id);
        for (const payment of order.payment_ids) {
            const pmid = payment.payment_method_id?.id;
            if (pmid && !configuredIds.includes(pmid)) {
                payment.delete({ backend: true });
            }
        }
        if (configuredMethods.length === 1 && this.paymentLines.length === 0) {
            this.addNewPaymentLine(configuredMethods[0]);
        }
    },

    async _aveaPaymentScreenMounted() {
        const order = this.currentOrder;
        if (!order) {
            return;
        }
        try {
            if (this.pos.isAveaCreditEnabled()) {
                await this._aveaRefreshCurrentPartnerStoreCredit();
            }
            if (!order.isRefund || order.isExchange) {
                await this._aveaEnsurePartnerLoyaltyCards();
            }
            this._aveaSetupRefundStoreCredit();
            this._aveaSetupExchangeStoreCredit();
        } catch (error) {
            console.error("Avea PaymentScreen setup failed:", error);
        }
    },

    async _aveaEnsurePartnerLoyaltyCards() {
        const partner = this.currentOrder?.getPartner();
        if (!partner || typeof this.pos.fetchCoupons !== "function") {
            return;
        }
        const existing = this.pos.getLoyaltyCards?.(partner) || [];
        if (!existing.some((card) => card?.program_id?.program_type === "loyalty")) {
            try {
                await this.pos.fetchCoupons(
                    [
                        ["partner_id", "=", partner.id],
                        ["program_id.program_type", "=", "loyalty"],
                    ],
                    20
                );
                this.pos.computePartnerCouponIds?.();
            } catch {
                // Loyalty cards are display-only here; missing data shows "—".
            }
        }
        if (!this.currentOrder?.isRefund || this.currentOrder?.isExchange) {
            this.pos.updateRewards?.();
        }
    },

    async _aveaRefreshCurrentPartnerStoreCredit() {
        const partner = this.currentOrder?.getPartner();
        if (!partner || !this.pos.isAveaCreditEnabled()) {
            return;
        }
        await this.pos.refreshPartnerStoreCreditBalance(partner.id);
    },

    _aveaSetupExchangeStoreCredit() {
        const order = this.currentOrder;
        if (!order.isExchange || !this.pos.isAveaCreditEnabled()) {
            return;
        }
        const returnTotal = order.getAveaExchangeReturnTotal();
        const originalStoreCreditPaid = this.pos.getOriginalStoreCreditPaid(order);
        if (returnTotal <= 0 || originalStoreCreditPaid <= 0) {
            return;
        }
        const storeCreditMethod = this.pos.getStoreCreditPaymentMethod();
        if (!storeCreditMethod) {
            return;
        }
        const hasStoreCreditLine = order.payment_ids.some((payment) =>
            this.pos.isStoreCreditPaymentMethod(payment.payment_method_id)
        );
        if (hasStoreCreditLine) {
            return;
        }
        const storeCreditAmount = Math.min(originalStoreCreditPaid, returnTotal);
        if (storeCreditAmount <= 0) {
            return;
        }
        const result = order.addPaymentline(storeCreditMethod);
        if (result.status) {
            result.data.setAmount(-storeCreditAmount);
            this.numberBuffer.set((-storeCreditAmount).toString());
        }
    },

    _aveaSetupRefundStoreCredit() {
        const order = this.currentOrder;
        if (!order.isRefund || order.isExchange || !this.pos.isAveaCreditEnabled()) {
            return;
        }
        const originalStoreCreditPaid = this.pos.getOriginalStoreCreditPaid(order);
        if (originalStoreCreditPaid <= 0) {
            return;
        }
        const storeCreditMethod = this.pos.getStoreCreditPaymentMethod();
        if (!storeCreditMethod) {
            return;
        }
        const hasStoreCreditLine = order.payment_ids.some((payment) =>
            this.pos.isStoreCreditPaymentMethod(payment.payment_method_id)
        );
        if (hasStoreCreditLine) {
            return;
        }
        const due = Math.abs(order.remainingDue);
        const storeCreditAmount = Math.min(originalStoreCreditPaid, due);
        if (storeCreditAmount <= 0) {
            return;
        }
        const result = order.addPaymentline(storeCreditMethod);
        if (result.status) {
            // Refund payment lines are negative; a positive amount leaves the
            // refund unpaid and blocks Validate.
            result.data.setAmount(-storeCreditAmount);
            this.numberBuffer.set((-storeCreditAmount).toString());
        }
    },

    async addNewPaymentLine(paymentMethod) {
        if (this.pos.isStoreCreditPaymentMethod(paymentMethod)) {
            const partner = this.currentOrder.getPartner();
            if (!partner) {
                this.dialog.add(AlertDialog, {
                    title: _t("Customer required"),
                    body: _t("Select a customer before using Store Credit."),
                });
                return false;
            }
            if (
                !this.currentOrder.isRefund &&
                !this.currentOrder.isExchange &&
                !this.pos.isStoreCreditPaymentAvailable(paymentMethod, this.currentOrder)
            ) {
                this.dialog.add(AlertDialog, {
                    title: _t("Store Credit"),
                    body: _t("No Store Credit is available for this customer."),
                });
                return false;
            }
        }
        const result = await super.addNewPaymentLine(...arguments);
        this._aveaCapSelectedStoreCreditLine();
        return result;
    },

    /**
     * Odoo fills a new payment line with remaining due. Cap Store Credit at
     * the unused customer balance so a R1,059 sale with R600 credit tenders
     * R600 and leaves R459 remaining for card/cash/EFT.
     */
    _aveaCapSelectedStoreCreditLine() {
        const order = this.currentOrder;
        const line = this.selectedPaymentLine;
        if (
            !order ||
            !line ||
            !this.pos.isStoreCreditPaymentMethod(line.payment_method_id) ||
            order.isRefund ||
            order.isExchange ||
            line.getAmount() < 0
        ) {
            return;
        }
        const requested = line.getAmount();
        const capped = capStoreCreditPaymentAmount(order, this.pos, requested, line);
        if (capped + 0.00001 < requested) {
            line.setAmount(capped);
            this.numberBuffer.set(capped ? String(capped) : "");
        }
    },

    updateSelectedPaymentline(amount = false) {
        // Odoo auto-creates a line with payment_methods_from_config[0]
        // (Card here) when the cashier types with no selected method.
        // Create Cash first so that path stays the same except for
        // which unpaid method receives the typed amount.
        const paymentLines = this.currentOrder?.payment_ids;
        if (paymentLines && typeof paymentLines.every === "function" && paymentLines.every((line) => line.paid)) {
            const fallback = this._aveaKeyboardFallbackPaymentMethod();
            if (fallback) {
                this.currentOrder.addPaymentline(fallback);
            }
        }
        const line = this.selectedPaymentLine;
        const previousAmount = line?.getAmount() ?? 0;
        super.updateSelectedPaymentline(...arguments);
        if (!line || !this.pos.isStoreCreditPaymentMethod(line.payment_method_id)) {
            return;
        }
        if (line.getAmount() >= 0) {
            const requested = line.getAmount();
            const capped = capStoreCreditPaymentAmount(
                this.currentOrder,
                this.pos,
                requested,
                line
            );
            if (capped + 0.00001 < requested) {
                line.setAmount(capped);
                this.numberBuffer.set(capped ? String(capped) : "");
                this.dialog.add(AlertDialog, {
                    title: _t("Store Credit"),
                    body: _t(
                        "Only %s Store Credit is available for this customer.",
                        this.pos.formatStoreCreditAmount(
                            capped,
                            this.currentOrder.getPartner()
                        )
                    ),
                });
            }
            return;
        }
        const error = this.pos.validateStoreCreditPaymentAmount(this.currentOrder, line);
        if (error) {
            line.setAmount(previousAmount);
            this.numberBuffer.set(previousAmount ? previousAmount.toString() : "");
            this.dialog.add(AlertDialog, {
                title: _t("Store Credit"),
                body: error,
            });
        }
    },

    deletePaymentLine(uuid) {
        const line = this.paymentLines.find((paymentLine) => paymentLine.uuid === uuid);
        if (
            line &&
            this.pos.isStoreCreditPaymentMethod(line.payment_method_id) &&
            (this.currentOrder.isRefund || this.currentOrder.isExchange) &&
            this.pos.getOriginalStoreCreditPaid(this.currentOrder) > 0
        ) {
            this.dialog.add(AlertDialog, {
                title: _t("Store Credit refund"),
                body: _t(
                    "Store Credit refunds must return to the customer's Store Credit balance."
                ),
            });
            return;
        }
        return super.deletePaymentLine(...arguments);
    },

    toggleIsToInvoice() {
        // Avea POS does not expose invoice generation on the payment screen.
    },
});
