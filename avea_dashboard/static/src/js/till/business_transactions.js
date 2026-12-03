/** @odoo-module **/

import { Pager } from "@web/core/pager/pager";
import { serializeDate, today } from "@web/core/l10n/dates";
import { ListController } from "@web/views/list/list_controller";
import { ListRenderer } from "@web/views/list/list_renderer";
import { listView } from "@web/views/list/list_view";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { onMounted, useState } from "@odoo/owl";

const TRANSACTION_FILTER_NAMES = new Set([
    "avea_tx_today",
    "avea_tx_last_7",
    "avea_tx_last_30",
]);
const CUSTOM_FILTER_NAME = "avea_tx_custom";

export class AveaBusinessTransactionsRenderer extends ListRenderer {
    setup() {
        super.setup();
        this.orm = useService("orm");
        this.actionService = useService("action");
    }

    getCellClass(column, record) {
        const className = super.getCellClass(column, record);
        if (
            column.name === "transaction_date_label" ||
            column.name === "reference"
        ) {
            return `${className} o_list_text o_avea_ledger_wrap_cell`.trim();
        }
        return className;
    }

    async onCellClicked(record, column, ev, newWindow) {
        if (record.resId) {
            ev.preventDefault();
            ev.stopPropagation();
            const action = await this.orm.call(
                "avea.business.transaction",
                "action_open_source_record",
                [[record.resId]]
            );
            if (action && action.type) {
                return this.actionService.doAction(action);
            }
            return;
        }
        return super.onCellClicked(record, column, ev, newWindow);
    }
}

export class AveaBusinessTransactionsController extends ListController {
    static template = "avea_till.BusinessTransactionsList";
    static components = { ...ListController.components, Pager };

    setup() {
        super.setup();
        const defaultDates = this._defaultCustomDates();
        this.bannerState = useState({
            activeFilter: "today",
            dateFrom: defaultDates.dateFrom,
            dateTo: defaultDates.dateTo,
        });
        onMounted(() => {
            const active = this._activeTransactionFilterName();
            this.bannerState.activeFilter = active;
            if (!TRANSACTION_FILTER_NAMES.has(`avea_tx_${active}`) && active !== "custom") {
                this.onFilterClick("today");
            }
        });
    }

    get className() {
        const base = this.props.className || "";
        return `${base} o_avea_workspace o_avea_workspace--sales-ledger o_avea_workspace--business-transactions`.trim();
    }

    get display() {
        return {
            ...super.display,
            controlPanel: false,
        };
    }

    _transactionSearchItem(name) {
        return Object.values(this.env.searchModel.searchItems).find(
            (item) => item.name === name
        );
    }

    _activeTransactionFilterName() {
        if (this._customFilterItems().some((item) => this._isSearchItemActive(item))) {
            return "custom";
        }
        for (const name of TRANSACTION_FILTER_NAMES) {
            const item = this._transactionSearchItem(name);
            if (item && this._isSearchItemActive(item)) {
                return name.replace("avea_tx_", "");
            }
        }
        return "today";
    }

    _isSearchItemActive(item) {
        return this.env.searchModel.query.some((q) => q.searchItemId === item.id);
    }

    _customFilterItems() {
        return Object.values(this.env.searchModel.searchItems).filter(
            (item) => item.name === CUSTOM_FILTER_NAME
        );
    }

    _defaultCustomDates() {
        const end = today();
        const start = end.startOf("month");
        return {
            dateFrom: serializeDate(start),
            dateTo: serializeDate(end),
        };
    }

    _ensureCustomDates() {
        if (!this.bannerState.dateFrom || !this.bannerState.dateTo) {
            const defaults = this._defaultCustomDates();
            this.bannerState.dateFrom = this.bannerState.dateFrom || defaults.dateFrom;
            this.bannerState.dateTo = this.bannerState.dateTo || defaults.dateTo;
        }
    }

    _normalizedCustomDates() {
        let dateFrom = this.bannerState.dateFrom;
        let dateTo = this.bannerState.dateTo;
        if (!dateFrom || !dateTo) {
            const defaults = this._defaultCustomDates();
            dateFrom = dateFrom || defaults.dateFrom;
            dateTo = dateTo || defaults.dateTo;
        }
        if (dateFrom > dateTo) {
            return { dateFrom: dateTo, dateTo: dateFrom };
        }
        return { dateFrom, dateTo };
    }

    _filterButtonClass(filterKey) {
        return this.bannerState.activeFilter === filterKey
            ? "btn btn-primary o_avea_period_btn"
            : "btn btn-secondary o_avea_period_btn";
    }

    _clearNamedPeriodFilters() {
        const searchModel = this.env.searchModel;
        for (const name of TRANSACTION_FILTER_NAMES) {
            const item = this._transactionSearchItem(name);
            if (item && this._isSearchItemActive(item)) {
                searchModel.toggleSearchItem(item.id);
            }
        }
    }

    _deactivateCustomFilters() {
        const searchModel = this.env.searchModel;
        const groups = new Set();
        for (const item of this._customFilterItems()) {
            if (this._isSearchItemActive(item)) {
                groups.add(item.groupId);
            }
        }
        for (const groupId of groups) {
            searchModel.deactivateGroup(groupId);
        }
    }

    async onFilterClick(filterKey) {
        if (filterKey === "custom") {
            this._ensureCustomDates();
            this.bannerState.activeFilter = "custom";
            return;
        }

        this._deactivateCustomFilters();
        this._clearNamedPeriodFilters();
        const item = this._transactionSearchItem(`avea_tx_${filterKey}`);
        if (item) {
            this.env.searchModel.toggleSearchItem(item.id);
        }
        this.bannerState.activeFilter = filterKey;
        await this.env.searchModel.search();
    }

    onCustomDateChange(field, ev) {
        this.bannerState[field] = ev.target.value;
    }

    async onApplyCustomPeriod() {
        const { dateFrom, dateTo } = this._normalizedCustomDates();
        this.bannerState.dateFrom = dateFrom;
        this.bannerState.dateTo = dateTo;
        this._deactivateCustomFilters();
        this._clearNamedPeriodFilters();
        this.env.searchModel.createNewFilters([
            {
                description: `${dateFrom} – ${dateTo}`,
                domain: [
                    ["transaction_date", ">=", dateFrom],
                    ["transaction_date", "<=", dateTo],
                ],
                name: CUSTOM_FILTER_NAME,
            },
        ]);
        this.bannerState.activeFilter = "custom";
        await this.env.searchModel.search();
    }
}

registry.category("views").add("avea_business_transactions_list", {
    ...listView,
    Controller: AveaBusinessTransactionsController,
    Renderer: AveaBusinessTransactionsRenderer,
    props: (genericProps, view) => {
        const props = listView.props(genericProps, view);
        return {
            ...props,
            allowSelectors: false,
        };
    },
});
