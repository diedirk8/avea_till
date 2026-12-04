/** @odoo-module **/

import { describe, expect, test } from "@odoo/hoot";
import {
    capStoreCreditPaymentAmount,
    getAvailableStoreCreditForOrder,
    isStoreCreditPaymentAvailable,
} from "@avea_till/pos/store_credit";

const STORE_CREDIT = { is_avea_store_credit: true };
const CASH = { is_avea_store_credit: false };

function makePos() {
    return { config: { avea_credit_enabled: true } };
}

function makePayment(amount, method = STORE_CREDIT, uuid = "sc") {
    return {
        uuid,
        is_change: false,
        payment_method_id: method,
        getAmount: () => amount,
    };
}

function makeOrder({ balance = 0, payments = [] } = {}) {
    return {
        getPartner: () => ({ avea_credit_balance: balance }),
        payment_ids: payments,
        isRefund: false,
        isExchange: false,
    };
}

describe("capStoreCreditPaymentAmount", () => {
    test("clicking store credit applies available credit, not the full sale", () => {
        const line = makePayment(1059);
        const order = makeOrder({ balance: 600, payments: [line] });
        expect(capStoreCreditPaymentAmount(order, makePos(), 1059, line)).toBe(600);
    });

    test("store credit covering the sale applies only remaining due", () => {
        const line = makePayment(400);
        const order = makeOrder({ balance: 600, payments: [line] });
        expect(capStoreCreditPaymentAmount(order, makePos(), 400, line)).toBe(400);
    });

    test("does not apply more than unused credit after a prior store credit line", () => {
        const existing = makePayment(400, STORE_CREDIT, "sc1");
        const next = makePayment(300, STORE_CREDIT, "sc2");
        const order = makeOrder({ balance: 600, payments: [existing, next] });
        expect(capStoreCreditPaymentAmount(order, makePos(), 300, next)).toBe(200);
    });

    test("returns zero when the customer has no store credit", () => {
        const line = makePayment(1059);
        const order = makeOrder({ balance: 0, payments: [line] });
        expect(capStoreCreditPaymentAmount(order, makePos(), 1059, line)).toBe(0);
    });
});

describe("isStoreCreditPaymentAvailable", () => {
    test("is unavailable after the unused balance has been applied", () => {
        const order = makeOrder({
            balance: 600,
            payments: [makePayment(600)],
        });
        expect(isStoreCreditPaymentAvailable(makePos(), STORE_CREDIT, order)).toBe(false);
    });

    test("stays available when unused credit remains", () => {
        const order = makeOrder({
            balance: 600,
            payments: [makePayment(200, CASH, "cash")],
        });
        expect(isStoreCreditPaymentAvailable(makePos(), STORE_CREDIT, order)).toBe(true);
        expect(getAvailableStoreCreditForOrder(order, makePos())).toBe(600);
    });
});
