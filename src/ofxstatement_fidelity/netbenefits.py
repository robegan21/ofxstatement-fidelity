"""NetBenefits plan-unit activity; no ticker or cash balance is inferred."""

import hashlib
import json
import logging
import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, DecimalException, localcontext
from os import path

from ofxstatement import statement as core
from ofxstatement.exceptions import ParseError
from ofxstatement.statement import InvestStatementLine, Statement

from ofxstatement_fidelity.balance import CashRecord
from ofxstatement_fidelity.plugin import FidelityCSVParser, IdGenerator

LOG = logging.getLogger(__name__)


class NetBenefitsCSVParser(FidelityCSVParser):
    fields = FidelityCSVParser.netbenefits_columns
    preamble_labels = {"plan name", "plan name:", "date range", "date range:"}

    def parse_source(self, row):
        date = self.parse_date_field(row[0], "Date")
        if not row[1]:
            raise ParseError(self.cur_record, "Missing required field: Investment")
        if len(row[1]) > 120:
            raise ParseError(self.cur_record, "Investment name exceeds OFX name limit")
        units = self.parse_numeric_field(row[3], "Shares/Unit")
        amount = self.parse_numeric_field(row[4], "Amount")
        action = row[2].casefold()
        if action not in {
            "contribution",
            "contributions",
            "dividend",
            "dividends",
            "administrative fees",
            "exchange",
            "exchanges",
            "realized gain/loss",
        }:
            raise ParseError(
                self.cur_record, "Unsupported NetBenefits transaction type"
            )
        return date, units, amount, action

    def require_core(self):
        if not (
            all(
                hasattr(InvestStatementLine, field)
                for field in ("security_name", "units_precision")
            )
            and "BUYOTHER" in core.INVEST_TRANSACTION_TYPES
            and "SELLOTHER" in core.INVEST_TRANSACTION_TYPES
        ):
            raise ParseError(
                self.cur_record,
                "NetBenefits conversion requires the updated patched ofxstatement core "
                "with named OTHER investments and unit precision support",
            )

    @staticmethod
    def bank(date, amount, detail, memo):
        line = InvestStatementLine()
        line.date = line.date_user = date
        line.trntype, line.trntype_detailed = "INVBANKTRAN", detail
        line.amount, line.memo = amount, memo
        return line

    @staticmethod
    def fractional_places(value):
        parts = value.as_tuple()
        trailing = len(parts.digits) - len("".join(map(str, parts.digits)).rstrip("0"))
        return max(0, -int(parts.exponent) - trailing)

    def trade(self, row, date, units, amount, memo):
        scale = self.fractional_places(units)
        if scale > 18:
            raise ParseError(
                self.cur_record, "Shares/Unit precision exceeds supported limit"
            )
        identifier = json.dumps(
            [self.statement.account_id, row[1]],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        line = InvestStatementLine()
        line.date = line.date_user = date
        line.trntype = "BUYOTHER" if units > 0 else "SELLOTHER"
        line.trntype_detailed = "BUY" if units > 0 else "SELL"
        line.security_id = "NB" + hashlib.sha256(identifier.encode()).hexdigest()[:30]
        line.security_id_type, line.security_type = "OTHER", "OTHER"
        line.security_name = row[1]
        line.units, line.units_precision = units, max(5, scale)
        line.amount, line.memo = amount.copy_negate(), memo
        with localcontext() as context:
            context.prec = 40
            line.unit_price = (amount / units).copy_abs()
        return line

    def convert(self, row, date, units, amount, action):
        self.require_core()
        memo = f"NetBenefits {row[2]}: {row[1]}"
        if action == "realized gain/loss":
            if units:
                raise ParseError(
                    self.cur_record, "Unconfirmed NetBenefits unit/amount convention"
                )
            line = self.bank(
                date,
                Decimal(0),
                "OTHER",
                "FIDELITY_REVIEW NETBENEFITS_GAIN_LOSS: Zero-unit gain/loss; "
                "review plan statement and adjust manually if needed; no cash "
                f"or units imported. {memo}; CSV Amount={row[4]} (reference only)",
            )
            self.require_review_note_support(line, "NetBenefits gain/loss")
            LOG.warning(
                "CSV line %d: FIDELITY_REVIEW NETBENEFITS_GAIN_LOSS: "
                "zero-unit value requires manual review; no cash or units booked",
                self.cur_record,
            )
            return [("gain_loss_review", line)]

        if (
            not units
            or not amount
            or (units > 0) != (amount > 0)
            or (
                action in ("contribution", "contributions", "dividend", "dividends")
                and amount < 0
            )
            or (action == "administrative fees" and amount > 0)
        ):
            raise ParseError(
                self.cur_record, "Unconfirmed NetBenefits unit/amount convention"
            )
        if self.fractional_places(amount) > 2:
            raise ParseError(
                self.cur_record,
                "NetBenefits unit movements require cent-precision Amount",
            )
        trade = self.trade(row, date, units, amount, memo)
        result = [("fund", trade)]
        if action in ("contribution", "contributions"):
            result.append(
                (
                    "funding",
                    self.bank(
                        date,
                        amount,
                        "CREDIT",
                        "FIDELITY_REVIEW CONTRIBUTION_SOURCE: Select contribution source "
                        f"account; employee/employer split not supplied. {memo}",
                    ),
                )
            )
            LOG.warning(
                "CSV line %d: FIDELITY_REVIEW CONTRIBUTION_SOURCE: "
                "select the contribution funding account; source split not supplied",
                self.cur_record,
            )
        elif action == "administrative fees":
            result.append(("fee", self.bank(date, amount, "FEE", memo)))
        elif action in ("dividend", "dividends"):
            # The row supplies both dividend income and the units bought with
            # it. Two existing standard transactions preserve both, with no
            # contribution credit and no residual cash.
            income = InvestStatementLine(
                date=date,
                memo=memo,
                trntype="INCOME",
                trntype_detailed="DIV",
                security_id=trade.security_id,
                amount=amount,
                security_id_type=trade.security_id_type,
                security_type=trade.security_type,
                security_name=trade.security_name,
            )
            income.date_user = date
            result.append(("dividend_income", income))
        return result

    def parse(self) -> Statement:
        self.statement = Statement()
        self.statement.broker_id = "Fidelity"
        self.statement.currency = self.currency
        match = re.fullmatch(
            r"History_for_Account_(.*)\.csv", path.basename(self.filename)
        )
        self.statement.account_id = self.account or (match[1] if match else None)
        self.id_generator = IdGenerator()
        self.cur_record, self.balance_report = 0, None
        identities = {}
        cash_records = []
        exchanges = defaultdict(list)
        source_count = 0
        order = None
        width = 0
        in_disclaimer = False
        with open(self.filename, encoding="utf-8-sig", newline="") as stream:
            for raw in self.read_rows(stream):
                if not raw or all(not value.strip() for value in raw):
                    continue
                names = [value.strip().removesuffix(" ($)") for value in raw]
                if self.is_netbenefits_header(names):
                    if len(names) != len(set(names)) or set(names) != set(self.fields):
                        raise ParseError(
                            self.cur_record,
                            "Invalid or ambiguous NetBenefits CSV header",
                        )
                    if order is not None:
                        raise ParseError(
                            self.cur_record,
                            "Multiple NetBenefits sections require separate conversion",
                        )
                    if not self.statement.account_id:
                        raise ParseError(
                            self.cur_record,
                            "NetBenefits conversion requires a configured account identifier",
                        )
                    order = [names.index(field) for field in self.fields]
                    width = len(raw)
                    continue
                if raw[0].strip().casefold() in self.preamble_labels:
                    if order is not None:
                        raise ParseError(
                            self.cur_record,
                            "Multiple NetBenefits sections require separate conversion",
                        )
                    continue
                if len(raw) == 1:
                    text = raw[0].strip()
                    if order is not None and text.startswith(self.disclaimer_start):
                        in_disclaimer = True
                    if not text[:1].isdigit() or (
                        in_disclaimer and self.footer_reference.fullmatch(text)
                    ):
                        continue
                if order is None:
                    raise ParseError(self.cur_record, "Missing NetBenefits CSV header")
                if len(raw) != width:
                    raise ParseError(
                        self.cur_record,
                        "NetBenefits transaction column count differs from header",
                    )
                in_disclaimer = False
                if any(self.invalid_xml_text.search(value) for value in raw):
                    raise ParseError(
                        self.cur_record, "Invalid XML character in transaction"
                    )
                row = [raw[index].strip() for index in order]
                try:
                    date, units, amount, action = self.parse_source(row)
                    lines = self.convert(row, date, units, amount, action)
                    canonical = [
                        row[0],
                        row[2],
                        row[1],
                        row[1],
                        "NetBenefits",
                        "",
                        row[3],
                        "",
                        "",
                        "",
                        row[4],
                        "",
                        "",
                    ]
                    identity = [
                        "fidelity-netbenefits:1",
                        self.transaction_identity(canonical),
                    ]
                    for role, line in lines:
                        line.id = "pending"
                        line.assert_valid()
                        self.statement.invest_lines.append(line)
                        identities[line] = identity + [role]
                        if action in ("exchange", "exchanges"):
                            exchanges[date].append((line, amount, self.cur_record))
                except (ValueError, DecimalException, AssertionError):
                    raise ParseError(
                        self.cur_record,
                        "Invalid or unsupported NetBenefits transaction fields",
                    ) from None
                source_count += 1
                cash_records.append(CashRecord(self.cur_record, date, None, None))

        if order is None:
            raise ParseError(self.cur_record, "Missing NetBenefits CSV header")
        for group in exchanges.values():
            net = sum(
                (Decimal(format(amount, ".2f")) for _, amount, _ in group), Decimal(0)
            )
            has_both_sides = any(amount > 0 for _, amount, _ in group) and any(
                amount < 0 for _, amount, _ in group
            )
            if not has_both_sides or abs(net) > self.balance_tolerance:
                for line, _, _ in group:
                    line.memo = (
                        "FIDELITY_REVIEW NETBENEFITS_EXCHANGE: Matching exchange "
                        "legs not confirmed; verify fund movements and cash. "
                        + line.memo
                    )
                LOG.warning(
                    "CSV lines %d-%d: FIDELITY_REVIEW NETBENEFITS_EXCHANGE: "
                    "exchange legs do not offset; review export completeness",
                    min(number for _, _, number in group),
                    max(number for _, _, number in group),
                )
        self.check_cash_balances(cash_records)
        self.statement.invest_lines.sort(key=lambda line: line.date or datetime.min)
        for line in self.statement.invest_lines:
            line.id = (
                self.id_generator.create_id(line.date)
                if self.id_strategy == "legacy"
                else self.id_generator.create_stable_id(identities[line])
            )
            line.assert_valid()
        if self.statement.invest_lines:
            self.statement.start_date = self.statement.invest_lines[0].date
            self.statement.end_date = self.statement.invest_lines[-1].date
        LOG.info(
            "NetBenefits conversion: %d source records, %d investment entries",
            source_count,
            len(self.statement.invest_lines),
        )
        return self.statement
