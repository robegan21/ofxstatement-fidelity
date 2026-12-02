import csv
import re
import hashlib
import json
import logging
from decimal import Decimal, Decimal as D, DecimalException
from datetime import datetime
from typing import Dict, Optional, Any, TextIO
from os import path

from ofxstatement.plugin import Plugin
from ofxstatement import statement as core_statement
from ofxstatement.exceptions import ParseError
from ofxstatement.parser import AbstractStatementParser
from ofxstatement.statement import Statement, InvestStatementLine, StatementLine

from ofxstatement_fidelity.balance import BalanceReport, CashRecord, reconcile_cash

LOG = logging.getLogger(__name__)


class FidelityPlugin(Plugin):
    """Fidelity CSV plugin for ofxstatement"""

    def get_parser(self, filename: str) -> "FidelityCSVParser":
        return FidelityCSVParser(
            filename,
            self.settings.get("id_strategy", "stable"),
            account=self.settings.get("account"),
            currency=self.settings.get("currency", "USD"),
            balance_check=self.settings.get("balance_check", "warn"),
            balance_tolerance=self.settings.get("balance_tolerance", "0.01"),
        )


class FidelityCSVParser(AbstractStatementParser):
    statement: Statement
    fin: TextIO

    date_format: str = "%Y-%m-%d"
    cur_record: int = 0
    invalid_xml_text = re.compile(
        r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]"
    )
    columns = (
        "Run Date",
        "Action",
        "Symbol",
        "Description",
        "Type",
        "Price",
        "Quantity",
        "Commission",
        "Fees",
        "Accrued Interest",
        "Amount",
        "Cash Balance",
        "Settlement Date",
    )

    netbenefits_columns = (
        "Date",
        "Investment",
        "Transaction Type",
        "Shares/Unit",
        "Amount",
    )

    @classmethod
    def is_netbenefits_header(cls, names):
        return len(set(names) & set(cls.netbenefits_columns)) >= 3

    optional_columns = frozenset(("Commission", "Accrued Interest", "Cash Balance"))
    disclaimer_start = (
        "The data and information in this spreadsheet is provided to you solely"
    )
    footer_reference = re.compile(r"[0-9]{7,}\.[0-9]+\.[0-9]+")

    merger_action = re.compile(r"^MERGER MER (?:FROM|PAYOUT)(?: |$)")
    merger_review_marker = "FIDELITY_REVIEW MERGER"
    crypto_deposit_action = re.compile(
        r"([0-9]+(?:\.[0-9]+)?) ([A-Z][A-Z0-9]{1,9}) deposited"
    )
    crypto_deposit_review_marker = "FIDELITY_REVIEW CRYPTO_DEPOSIT"
    stock_action_cusip = re.compile(r"\(([A-Z0-9]{8}[0-9])\) \((?:Cash|Margin)\)$")

    # Pre-compile regex patterns for performance
    mappings = [
        (re.compile(r"^REINVESTMENT "), "BUYSTOCK", "BUY"),
        (re.compile(r"^DIVIDEND RECEIVED "), "INCOME", "DIV"),
        (re.compile(r"^YOU BOUGHT "), "BUYSTOCK", "BUY"),
        (re.compile(r"^YOU SOLD "), "SELLSTOCK", "SELL"),
        (re.compile(r"^DIRECT DEBIT "), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^Electronic Funds Transfer Paid "), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^TRANSFERRED FROM "), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^TRANSFERRED TO "), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^DIRECT DEPOSIT "), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^INTEREST EARNED "), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^INTEREST(?: |$)"), "INVBANKTRAN", "INT"),
        (re.compile(r"^MARGIN INTEREST(?: |$)"), "INVBANKTRAN", "INT"),
        (re.compile(r"^CONTRIBUTION "), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^PARTIC CONTR "), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^PARTIAL DISTRIBUTION "), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^NORMAL DISTR PARTIAL(?: |$)"), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^FED TAX W/H "), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^STATE TAX W/H(?: |$)"), "INVBANKTRAN", "DEBIT"),
        # Additive mappings from upstream PRs 1/3/4 and the zhou13/tmwoodruff forks.
        (re.compile(r"^CHECK RECEIVED(?: |$)"), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^TRANSFER OF ASSETS CHECK RECEIVED "), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^FOREIGN TAX PAID "), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^WIRE TRANSFER TO(?: |$)"), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^WIRE TRANSFER FROM(?: |$)"), "INVBANKTRAN", "CREDIT"),
        (
            re.compile(r"^Electronic Funds Transfer Received(?: |$)"),
            "INVBANKTRAN",
            "CREDIT",
        ),
        (re.compile(r"^Check Paid(?: |$)"), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^DEBIT CARD PURCHASE(?: |$)"), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^DEBIT CARD RETURN(?: |$)"), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^BILL PAYMENT(?: |$)"), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^CASH ADVANCE(?: |$)"), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^FEE CHARGED(?: |$)"), "INVBANKTRAN", "FEE"),
        (re.compile(r"^ADVISORY FEE(?: |$)"), "INVBANKTRAN", "FEE"),
        (re.compile(r"^ADJUST FEE CHARGED(?: |$)"), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^TAX WITHHELD(?: |$)"), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^ROLLOVER CASH(?: |$)"), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^PART CONTRIB(?: |$)"), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^Contributions$"), "INVBANKTRAN", "CREDIT"),
        (re.compile(r"^Withdrawals$"), "INVBANKTRAN", "DEBIT"),
        (re.compile(r"^JOURNALED(?: |$)"), "INVBANKTRAN", "OTHER"),
        (
            re.compile(r"^TRANSFER OF ASSETS ACAT (?:RECEIVE|RES\.CREDIT) \(Cash\)$"),
            "INVBANKTRAN",
            "XFER",
        ),
        (re.compile(r"^SHORT-TERM CAP GAIN(?: |$)"), "INCOME", "CGSHORT"),
        (re.compile(r"^LONG-TERM CAP GAIN(?: |$)"), "INCOME", "CGLONG"),
        (re.compile(r"^IN LIEU OF FRX SHARE SPINOFF(?: |$)"), "INCOME", "MISC"),
        (re.compile(r"^DISTRIBUTION(?: |$)"), "TRANSFER", "IN"),
        (re.compile(r"^TRANSFER OF ASSETS ACAT RECEIVE(?: |$)"), "TRANSFER", "IN"),
        (re.compile(r"^TRANSFER OF ASSETS ACAT DELIVER(?: |$)"), "TRANSFER", "OUT"),
        (re.compile(r"^REDEMPTION FROM CORE ACCOUNT(?: |$)"), "SELLSTOCK", "SELL"),
    ]

    def __init__(
        self,
        filename: str,
        id_strategy: str = "stable",
        *,
        account: Optional[str] = None,
        currency: str = "USD",
        balance_check: str = "warn",
        balance_tolerance: str = "0.01",
    ) -> None:
        super().__init__()
        if id_strategy not in ("stable", "legacy"):
            raise ValueError("id_strategy must be stable or legacy")
        if balance_check not in ("warn", "strict", "off"):
            raise ValueError("balance_check must be warn, strict or off")
        try:
            tolerance = D(balance_tolerance)
        except DecimalException:
            raise ValueError(
                "balance_tolerance must be finite and nonnegative"
            ) from None
        if not tolerance.is_finite() or tolerance < 0:
            raise ValueError("balance_tolerance must be finite and nonnegative")
        self.balance_check = balance_check
        self.balance_tolerance = tolerance
        self.balance_report: Optional[BalanceReport] = None
        self.filename = filename
        self.id_strategy = id_strategy
        self.account = account
        self.currency = currency
        self.statement = Statement()
        self.statement.broker_id = "Fidelity"
        self.statement.currency = "USD"
        self.id_generator = IdGenerator()

    def parse_datetime(self, value: str) -> datetime:
        return datetime.strptime(value, self.date_format)

    @staticmethod
    def parse_fidelity_date(value: str) -> datetime:
        for date_format in ("%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y", "%m-%d-%y"):
            try:
                return datetime.strptime(value.strip(), date_format)
            except ValueError:
                continue
        raise ValueError("Invalid Fidelity date")

    def parse_decimal(self, value: str) -> D:
        # Remove thousand separators for US format (1,234.56 -> 1234.56)
        number = D(value.replace(",", "").replace(" ", ""))
        if not number.is_finite():
            raise ValueError("Numeric values must be finite")
        if (
            re.fullmatch(
                r"[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?",
                value.strip(),
                flags=re.ASCII,
            )
            is None
        ):
            raise ValueError("Invalid US numeric grouping")
        return number

    def parse_numeric_field(self, value: str, field: str) -> D:
        if not value:
            raise ParseError(self.cur_record, f"Missing required field: {field}")
        try:
            return self.parse_decimal(value)
        except (ValueError, DecimalException):
            raise ParseError(
                self.cur_record, f"Invalid numeric field: {field}"
            ) from None

    def parse_date_field(self, value: str, field: str) -> datetime:
        try:
            return self.parse_fidelity_date(value)
        except ValueError:
            raise ParseError(self.cur_record, f"Invalid date field: {field}") from None

    @staticmethod
    def validation_error_message(line: Optional[InvestStatementLine]) -> str:
        # Report only fixed field names, never a core exception or row value.
        if line is not None:
            if line.trntype is None:
                return "Unsupported transaction action"
            fields: list[tuple[str, Any]] = [("Amount", line.amount)]
            if line.trntype in (
                "BUYSTOCK",
                "SELLSTOCK",
                "BUYMF",
                "SELLMF",
                "BUYDEBT",
                "SELLDEBT",
            ):
                fields[:0] = [
                    ("Symbol", line.security_id),
                    ("Quantity", line.units),
                    ("Price", line.unit_price),
                ]
            elif line.trntype == "TRANSFER":
                fields = [("Symbol", line.security_id), ("Quantity", line.units)]
            elif line.trntype in ("INCOME", "INVEXPENSE"):
                fields.insert(0, ("Symbol", line.security_id))
            for field, value in fields:
                if value is None or value == "":
                    return f"Missing required field: {field}"
                if isinstance(value, D) and value == 0:
                    return f"Zero {field} is unsupported by the installed core"
        return "Invalid or unsupported transaction fields"

    def parse_value(self, value: Optional[str], field: str) -> Any:
        tp = StatementLine.__annotations__.get(field)
        if value is None:
            return None

        if tp in (datetime, Optional[datetime]):
            return self.parse_datetime(value)
        elif tp in (Decimal, Optional[Decimal]):
            return self.parse_decimal(value)
        else:
            return value

    def parse_record(self, line):
        """Parse given transaction line and return StatementLine object"""

        # CSV Column Mapping Reference:
        # line[0 ] : Run Date
        # line[1 ] : Action
        # line[2 ] : Symbol
        # line[3 ] : Description
        # line[4 ] : Type
        # line[5 ] : Price ($)
        # line[6 ] : Quantity
        # line[7 ] : Commission ($)
        # line[8 ] : Fees ($)
        # line[9 ] : Accrued Interest ($)
        # line[10] : Amount ($)
        # line[11] : Cash Balance ($)
        # line[12] : Settlement Date

        # Robustness: Check if the first column is a valid date.
        try:
            date = self.parse_fidelity_date(line[0])
        except ValueError:
            return None

        line_length = len(line)
        if line_length != 13:
            return None

        merger = self.merger_action.match(line[1]) is not None
        crypto_deposit = self.crypto_deposit_action.fullmatch(line[1])
        treasury_type = None if merger or crypto_deposit else self.treasury_type(line)
        if treasury_type and not all(
            hasattr(InvestStatementLine, name)
            for name in (
                "security_id_type",
                "security_type",
                "par_value",
                "debt_type",
                "accrued_interest",
                "debt_sell_reason",
                "date_settle",
            )
        ):
            raise ParseError(
                self.cur_record,
                "Treasury conversion requires the updated patched ofxstatement core",
            )

        invest_stmt_line = InvestStatementLine()
        invest_stmt_line.date = date
        invest_stmt_line.date_user = date

        # Try to parse settlement date
        if line[12]:
            invest_stmt_line.date_user = self.parse_date_field(
                line[12], "Settlement Date"
            )

        invest_stmt_line.memo = line[1]

        # Common fields
        if line[7] or line[8]:
            invest_stmt_line.fees = sum(
                (self.parse_decimal(value) for value in line[7:9] if value), D(0)
            )
        if line[10]:
            invest_stmt_line.amount = self.parse_decimal(line[10])

        if merger:
            return self.parse_merger_review(line, invest_stmt_line)
        if crypto_deposit:
            return self.parse_crypto_deposit(line, invest_stmt_line, crypto_deposit)

        if treasury_type:
            return self.parse_treasury(line, invest_stmt_line, treasury_type)

        # 1. Identify the Transaction Type
        action = line[1]
        for pattern, trntype, detailed in self.mappings:
            if pattern.match(action):
                invest_stmt_line.trntype = trntype
                invest_stmt_line.trntype_detailed = detailed
                break

        # A returned/reversed check remains an outgoing cash movement.
        if (
            invest_stmt_line.trntype == "INVBANKTRAN"
            and action.startswith("CHECK RECEIVED")
            and invest_stmt_line.amount is not None
            and invest_stmt_line.amount < 0
        ):
            invest_stmt_line.trntype_detailed = "DEBIT"

        # Production 0.9.3 validates bank entries against a narrower type list.
        if (
            invest_stmt_line.trntype == "INVBANKTRAN"
            and invest_stmt_line.trntype_detailed == "FEE"
            and "FEE"
            not in getattr(
                core_statement,
                "INVBANKTRAN_TYPES_DETAILED",
                getattr(core_statement, "STMTTRN_TRNTYPES", ()),
            )
        ):
            invest_stmt_line.trntype_detailed = "DEBIT"

        # 2. Extract Data based on Type
        if invest_stmt_line.trntype in ("BUYSTOCK", "SELLSTOCK"):
            invest_stmt_line.security_id = line[2]
            if not line[2]:
                # Fidelity may retain the original CUSIP in the action after a
                # symbol disappears. "EXCHANGED FOR CUSIP" in Description names
                # the replacement, which must not be used for this earlier trade.
                identifier = self.stock_action_cusip.search(action)
                if identifier:
                    if not all(
                        hasattr(InvestStatementLine, field)
                        for field in ("security_id_type", "security_type")
                    ):
                        raise ParseError(
                            self.cur_record,
                            "Action CUSIP conversion requires the updated patched "
                            "ofxstatement core",
                        )
                    invest_stmt_line.security_id = identifier.group(1)
                    invest_stmt_line.security_id_type = "CUSIP"
                    invest_stmt_line.security_type = "STOCK"
            invest_stmt_line.unit_price = self.parse_numeric_field(line[5], "Price")
            invest_stmt_line.units = self.parse_numeric_field(line[6], "Quantity")

        elif invest_stmt_line.trntype == "TRANSFER":
            if not hasattr(core_statement, "INVEST_TRANSACTION_TFERACTION"):
                raise ParseError(
                    self.cur_record, "Security transfers require patched ofxstatement"
                )
            invest_stmt_line.security_id = line[2]
            invest_stmt_line.units = self.parse_numeric_field(line[6], "Quantity")
            if line[5]:
                invest_stmt_line.unit_price = self.parse_numeric_field(line[5], "Price")

        elif invest_stmt_line.trntype == "INCOME":
            invest_stmt_line.security_id = line[2]
            if not line[2] and invest_stmt_line.trntype_detailed in (
                "CGSHORT",
                "CGLONG",
            ):
                invest_stmt_line.trntype = "INVBANKTRAN"
                invest_stmt_line.trntype_detailed = "CREDIT"

        if (
            invest_stmt_line.trntype == "INVBANKTRAN"
            and invest_stmt_line.trntype_detailed == "INT"
            and re.match(r"^INTEREST(?: |$)", action)
        ):
            self.annotate_security_interest(line, invest_stmt_line)

        return invest_stmt_line

    def annotate_security_interest(self, row, line):
        # The cash payment is explicit; the par denomination needed by DEBTINFO
        # is not. Keep the reference in a memo instead of inventing a security
        # record or labeling a corporate bond as stock.
        if line.amount is None:
            raise ParseError(self.cur_record, "Missing required field: Amount")
        line.memo = (
            "FIDELITY_REVIEW INTEREST: Cash interest imported; review interest "
            "income account for this security. "
            f"Security={row[2] or '(blank)'}; {row[1]}; Description={row[3]}; "
            f"Commission={row[7] or '(blank)'}; Fees={row[8] or '(blank)'}; "
            f"Accrued Interest={row[9] or '(blank)'}"
        )
        line.fees = None
        LOG.warning(
            "CSV line %d: FIDELITY_REVIEW INTEREST: cash interest imported; "
            "review interest income account for this security; "
            "security metadata has not been inferred",
            self.cur_record,
        )

    def require_review_note_support(self, line, category):
        line.id = "pending"
        try:
            line.assert_valid()
        except AssertionError:
            raise ParseError(
                self.cur_record,
                f"{category} review notes require the updated patched ofxstatement "
                "core with zero-value bank entry support",
            ) from None

    def parse_crypto_deposit(self, row, line, action):
        quantity, symbol = action.groups()
        if self.parse_numeric_field(quantity, "Action quantity") <= 0:
            raise ParseError(
                self.cur_record, "Crypto deposit quantity must be positive"
            )
        if row[2] and row[2] != symbol:
            raise ParseError(
                self.cur_record,
                "Crypto symbol differs between Action and Symbol fields",
            )
        if row[4] != "Deposit":
            raise ParseError(
                self.cur_record, "Crypto deposit action requires Type=Deposit"
            )
        if row[6] and self.parse_decimal(row[6]) != self.parse_decimal(quantity):
            raise ParseError(
                self.cur_record,
                "Crypto quantity differs between Action and Quantity fields",
            )
        # A deposit does not establish its source or original basis. GnuCash
        # also drops standard share-only TRANSFER entries without an amount.
        # Preserve all decimal places in a review memo, without fake cash,
        # a zero-basis purchase, or silently rounded crypto units.
        line.trntype, line.trntype_detailed = "INVBANKTRAN", "OTHER"
        line.amount, line.fees = D(0), None
        line.memo = (
            f"{self.crypto_deposit_review_marker}: Enter crypto deposit manually; "
            "source/basis unspecified; cash/crypto holdings unchanged. "
            f"Quantity={quantity}; Symbol={symbol}; "
            f"CSV Amount={row[10] or '(blank)'} (reference only); "
            f"{row[1]}; Description={row[3]}; "
            f"CSV Quantity={row[6] or '(blank)'}; Price={row[5] or '(blank)'}; "
            f"Commission={row[7] or '(blank)'}; Fees={row[8] or '(blank)'}"
        )
        self.require_review_note_support(line, "Crypto deposit")
        LOG.warning(
            "CSV line %d: %s: zero-value reminder only; enter crypto deposit "
            "manually; source/basis unspecified; no cash or crypto holdings booked",
            self.cur_record,
            self.crypto_deposit_review_marker,
        )
        return line

    def parse_merger_review(self, row, line):
        # Amounts on these exchange rows need not be cash or carrying basis.
        # Emit an explicit reminder, leaving the actual exchange to the user.
        line.trntype, line.trntype_detailed = "INVBANKTRAN", "OTHER"
        line.amount = D(0)
        line.fees = None
        line.memo = (
            f"{self.merger_review_marker}: Enter exchange manually; verify "
            "basis/lots; cash/shares unchanged. "
            f"Quantity={row[6] or '(blank)'}; "
            f"CSV Amount={row[10] or '(blank)'} (reference only); "
            f"Symbol={row[2] or '(blank)'}; {row[1]}; Description={row[3]}; "
            f"Commission={row[7] or '(blank)'}; Fees={row[8] or '(blank)'}"
        )
        # Older cores reject zero bank amounts. Never replace zero with a
        # fictitious cash amount or bypass their validation to force an import.
        self.require_review_note_support(line, "Merger")
        LOG.warning(
            "CSV line %d: %s: zero-value reminder only; enter the exchange "
            "manually in GnuCash and verify basis/lots; source Amount is not "
            "booked as cash",
            self.cur_record,
            self.merger_review_marker,
        )
        return line

    @staticmethod
    def treasury_type(row):
        description = " ".join((row[1], row[3]))
        if re.search(
            r"\bUNITED STATES TREAS(?:URY)?\s+BILLS?\b", description, re.IGNORECASE
        ):
            return "ZERO"
        if re.search(
            r"\bUNITED STATES TREAS(?:URY)?\b.*\bNTS NOTE\b",
            description,
            re.IGNORECASE | re.DOTALL,
        ):
            return "COUPON"
        return None

    def parse_treasury(self, row, line, debt_type):
        if re.fullmatch(r"[A-Z0-9]{8}[0-9]", row[2]) is None:
            raise ValueError("Missing or invalid Treasury CUSIP")
        charges = [self.parse_decimal(value or "0") for value in row[7:10]]
        if any(charge < 0 for charge in charges):
            raise ValueError("Negative Treasury charge")
        fees, accrued = charges[0] + charges[1], charges[2]
        if line.amount is None or not line.amount:
            raise ValueError("Missing Treasury cash amount")
        line.security_id = row[2]
        line.security_id_type = "CUSIP"
        line.security_type = "DEBT"
        line.par_value = D("100")
        line.debt_type = debt_type
        action = row[1]
        if action.startswith("INTEREST "):
            if fees or accrued:
                raise ValueError("Unsupported charges on Treasury interest")
            line.trntype, line.trntype_detailed = "INCOME", "INTEREST"
            return line
        buying = action.startswith("YOU BOUGHT ")
        selling = action.startswith(("YOU SOLD ", "REDEMPTION PAYOUT "))
        if not (buying or selling):
            raise ValueError("Unsupported Treasury action")
        face_value = abs(self.parse_decimal(row[6]))
        if (
            not face_value
            or (buying and line.amount >= 0)
            or (selling and line.amount <= 0)
        ):
            raise ValueError("Invalid Treasury trade direction or face value")
        # OFX excludes accrued interest from TOTAL. Keep net CSV cash exact.
        line.amount += accrued if buying else -accrued
        principal = -line.amount - fees if buying else line.amount + fees
        if principal <= 0:
            raise ValueError("Invalid Treasury principal")
        line.trntype = "BUYDEBT" if buying else "SELLDEBT"
        line.trntype_detailed = None
        line.units = face_value if buying else -face_value
        # As in upstream PR #2, cash precision avoids rounded CSV price errors.
        # A CSV redemption price of $1 per face dollar becomes OFX 100% of par.
        # This scales UNITPRICE only; the cash amount above is never divided by 100.
        line.unit_price = principal * 100 / face_value
        line.accrued_interest = accrued if row[9] else None
        if row[12]:
            line.date_settle = self.parse_fidelity_date(row[12])
        if selling:
            line.debt_sell_reason = (
                "MATURITY" if action.startswith("REDEMPTION PAYOUT ") else "SELL"
            )
        return line

    def read_rows(self, fin):
        reader = csv.reader(fin, strict=True)
        try:
            for row in reader:
                self.cur_record = reader.line_num
                yield row
        except csv.Error:
            raise ParseError(reader.line_num, "Malformed CSV record") from None

    def transaction_identity(self, row):
        # Canonical decimal tuples avoid context rounding and huge exponent expansion.
        def number_identity(value):
            number = self.parse_decimal(value or "0")
            if not number:
                return "0"
            parts = number.as_tuple()
            digits = "".join(str(digit) for digit in parts.digits)
            significant = digits.rstrip("0")
            return [
                parts.sign,
                significant,
                int(parts.exponent) + len(digits) - len(significant),
            ]

        return [
            "fidelity:2",
            self.statement.account_id,
            self.statement.currency,
            self.parse_fidelity_date(row[0]).isoformat(),
            row[1:5],
            [number_identity(value) for value in row[5:11]],
            self.parse_fidelity_date(row[12] or row[0]).isoformat(),
        ]

    @staticmethod
    def cash_change(line):
        if (
            line.trntype == "TRANSFER"
            or line.amount is None
            or (line.memo or "").startswith(
                (
                    FidelityCSVParser.merger_review_marker,
                    FidelityCSVParser.crypto_deposit_review_marker,
                )
            )
        ):
            return None
        # The standard writer emits TOTAL and ACCRDINT with two decimal places.
        # Round those fields separately before reconstructing their cash flow.
        amount = D(format(line.amount, ".2f"))
        accrued = D(format(getattr(line, "accrued_interest", None) or D(0), ".2f"))
        if line.trntype == "BUYDEBT":
            return amount - accrued
        if line.trntype == "SELLDEBT":
            return amount + accrued
        return amount

    def check_cash_balances(self, records):
        if self.balance_check == "off":
            return
        self.balance_report = report = reconcile_cash(records, self.balance_tolerance)
        LOG.info(
            "Cash balance checks: %d verified intervals, %d mismatches, %d unverified intervals; %d within rounding tolerance. Unverified reasons: %s",
            report.checked,
            len(report.mismatches),
            len(report.unverified),
            report.rounding,
            ", ".join(sorted({issue.reason for issue in report.unverified})) or "none",
        )
        for issue in report.mismatches:
            message = f"Cash balance mismatch between CSV lines {issue.start_line} and {issue.end_line}"
            if self.balance_check == "strict":
                raise ParseError(issue.end_line, message)
            LOG.warning(
                "%s; exceeds configured tolerance (filtered activity or settlement timing may explain it)",
                message,
            )

    def parse(self) -> Statement:
        """Main entry point for parsers"""
        self.statement = Statement()
        self.statement.broker_id = "Fidelity"
        self.statement.currency = self.currency
        self.statement.account_id = self.account
        self.id_generator = IdGenerator()
        self.cur_record = 0
        self.balance_report = None
        cash_records = []
        with open(self.filename, "r", encoding="utf-8-sig", newline="") as fin:
            self.fin = fin
            column_order = None
            in_disclaimer = False
            identities = {}
            expected_width = 0
            account_column = None
            source_account = None

            for csv_line in self.read_rows(self.fin):
                if not csv_line or all(
                    not value.strip("\ufeff \t") for value in csv_line
                ):
                    continue
                names = [value.strip().removesuffix(" ($)") for value in csv_line]
                if self.is_netbenefits_header(names):
                    if column_order is not None:
                        raise ParseError(
                            self.cur_record, "Cannot mix Fidelity CSV schemas"
                        )
                    from ofxstatement_fidelity.netbenefits import NetBenefitsCSVParser

                    parser = NetBenefitsCSVParser(
                        self.filename,
                        self.id_strategy,
                        account=self.account,
                        currency=self.currency,
                        balance_check=self.balance_check,
                        balance_tolerance=str(self.balance_tolerance),
                    )
                    self.statement = parser.parse()
                    self.balance_report = parser.balance_report
                    self.cur_record = parser.cur_record
                    self.id_generator = parser.id_generator
                    return self.statement
                if column_order is None and csv_line[0].strip().casefold() in {
                    "plan name",
                    "plan name:",
                    "date range",
                    "date range:",
                }:
                    continue
                if "Run Date" in names:
                    if (
                        len(names) != len(set(names))
                        or not (set(self.columns) - self.optional_columns).issubset(
                            names
                        )
                        or not set(names).issubset(
                            set(self.columns) | {"Account", "Account Number"}
                        )
                    ):
                        raise ParseError(
                            self.cur_record, "Invalid or ambiguous CSV header"
                        )
                    column_order = [
                        names.index(column) if column in names else None
                        for column in self.columns
                    ]
                    expected_width = len(names)
                    in_disclaimer = False
                    account_column = (
                        names.index("Account Number")
                        if "Account Number" in names
                        else None
                    )
                    continue
                # Keep numeric-looking rows strict unless a known disclaimer
                # has begun and this is a single-field dotted footer reference.
                if len(csv_line) == 1:
                    text = csv_line[0].strip()
                    if column_order is not None and text.startswith(
                        self.disclaimer_start
                    ):
                        in_disclaimer = True
                    if not text[:1].isdigit() or (
                        in_disclaimer and self.footer_reference.fullmatch(text)
                    ):
                        continue
                if column_order is None:
                    raise ParseError(self.cur_record, "Missing CSV header")
                if len(csv_line) != expected_width:
                    raise ParseError(
                        self.cur_record, "Transaction column count differs from header"
                    )
                in_disclaimer = False
                if any(self.invalid_xml_text.search(value) for value in csv_line):
                    raise ParseError(
                        self.cur_record, "Invalid XML character in transaction"
                    )
                if account_column is not None:
                    row_account = csv_line[account_column].strip()
                    if not row_account:
                        raise ParseError(
                            self.cur_record, "Missing source account number"
                        )
                    if source_account is not None and row_account != source_account:
                        raise ParseError(
                            self.cur_record, "Cannot merge multiple source accounts"
                        )
                    source_account = row_account
                csv_line = [
                    csv_line[index].strip() if index is not None else ""
                    for index in column_order
                ]
                for index in (5, 6, 7, 8, 9, 11):
                    if csv_line[index] == "--":
                        csv_line[index] = ""
                invest_stmt_line = None
                try:
                    for index, value in enumerate(csv_line[5:11], 5):
                        if value:
                            self.parse_numeric_field(value, self.columns[index])
                    balance_text = csv_line[11].casefold()
                    pending_balance = balance_text in (
                        "processing",
                        "pending",
                        "unsettled",
                    )
                    reported_balance = (
                        None
                        if pending_balance
                        or balance_text in ("", "--", "n/a", "unavailable")
                        else self.parse_numeric_field(csv_line[11], "Cash Balance")
                    )
                    if (
                        column_order[9] is None
                        and csv_line[1].startswith(
                            ("YOU BOUGHT ", "YOU SOLD ", "REDEMPTION PAYOUT ")
                        )
                        and self.treasury_type(csv_line) == "COUPON"
                    ):
                        raise ParseError(
                            self.cur_record,
                            "Treasury note trades require the Accrued Interest column",
                        )
                    invest_stmt_line = self.parse_record(csv_line)
                    if invest_stmt_line is None:
                        raise ParseError(
                            self.cur_record, "Invalid date field: Run Date"
                        )
                    if (
                        invest_stmt_line.amount is None
                        and invest_stmt_line.trntype != "TRANSFER"
                    ):
                        raise ParseError(
                            self.cur_record, "Missing required field: Amount"
                        )
                    # Validate immediately so failures retain their source line number.
                    invest_stmt_line.id = "pending"
                    invest_stmt_line.assert_valid()
                except (ValueError, DecimalException, AssertionError):
                    raise ParseError(
                        self.cur_record, self.validation_error_message(invest_stmt_line)
                    ) from None
                self.statement.invest_lines.append(invest_stmt_line)
                identities[invest_stmt_line] = csv_line
                cash_records.append(
                    CashRecord(
                        self.cur_record,
                        invest_stmt_line.date,
                        reported_balance,
                        self.cash_change(invest_stmt_line),
                        "margin" in csv_line[4].casefold(),
                        pending_balance,
                        (
                            self.parse_fidelity_date(csv_line[12])
                            if csv_line[12]
                            else None
                        ),
                    )
                )

            if column_order is None:
                raise ParseError(self.cur_record, "Missing CSV header")
            self.check_cash_balances(cash_records)

            # derive account id from file name
            match = re.search(
                r".*History_for_Account_(.*)\.csv", path.basename(self.filename)
            )
            if self.account:
                self.statement.account_id = self.account
            elif source_account:
                self.statement.account_id = source_account
            elif match:
                self.statement.account_id = match[1]

            # reverse the lines to get Chronological Order (Oldest -> Newest)
            self.statement.invest_lines.reverse()

            # Generate IDs sequentially after sorting and VALIDATE
            for invest_line in self.statement.invest_lines:
                if self.id_strategy == "legacy":
                    new_id = self.id_generator.create_id(invest_line.date)
                else:
                    new_id = self.id_generator.create_stable_id(
                        self.transaction_identity(identities[invest_line])
                    )
                invest_line.id = new_id
                # Now that ID exists, we can validate the line
                invest_line.assert_valid()

            if self.statement.invest_lines:
                self.statement.start_date = min(
                    sl.date for sl in self.statement.invest_lines if sl.date is not None
                )
                self.statement.end_date = max(
                    sl.date for sl in self.statement.invest_lines if sl.date is not None
                )

            return self.statement


class IdGenerator:
    """Generates a unique ID based on the date"""

    def __init__(self) -> None:
        self.date_count: Dict[datetime, int] = {}
        self.content_count: Dict[str, int] = {}

    def create_stable_id(self, identity) -> str:
        encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        count = self.content_count.get(digest, 0) + 1
        self.content_count[digest] = count
        return digest if count == 1 else f"{digest}-{count}"

    def create_id(self, date) -> str:
        self.date_count[date] = self.date_count.get(date, 0) + 1
        return f'{datetime.strftime(date, "%Y%m%d")}-{self.date_count[date]}'
