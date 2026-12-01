from ofxstatement.ui import UI
from ofxstatement_fidelity.plugin import FidelityCSVParser, FidelityPlugin


def ids_by_symbol(statement):
    return {line.security_id: line.id for line in statement.invest_lines}


def test_ids_survive_overlapping_exports(csv_file, transaction):
    other = transaction.copy()
    other[1], other[2] = "YOU BOUGHT SECOND", "SECOND"
    full = FidelityCSVParser(csv_file([other, transaction])).parse()
    subset = FidelityCSVParser(csv_file([other])).parse()
    assert ids_by_symbol(full)["SECOND"] == ids_by_symbol(subset)["SECOND"]
    assert ids_by_symbol(full)["SECOND"] != ids_by_symbol(full)["SYNTH"]


def test_ids_survive_reordering_and_numeric_formatting(csv_file, transaction):
    other = transaction.copy()
    other[1], other[2] = "YOU BOUGHT SECOND", "SECOND"
    first = FidelityCSVParser(csv_file([transaction, other])).parse()
    transaction[5], transaction[6], transaction[10], transaction[11] = (
        "25.00",
        "4.000",
        "-100.00",
        "9999",
    )
    second = FidelityCSVParser(csv_file([other, transaction])).parse()
    assert ids_by_symbol(first) == ids_by_symbol(second)


def test_exact_duplicates_keep_multiplicity(csv_file, transaction):
    first = FidelityCSVParser(csv_file([transaction, transaction])).parse()
    second = FidelityCSVParser(csv_file([transaction, transaction])).parse()
    ids = [line.id for line in first.invest_lines]
    assert len(set(ids)) == 2
    assert ids == [line.id for line in second.invest_lines]


def test_ids_are_namespaced_by_account(csv_file, transaction):
    first = FidelityCSVParser(csv_file([transaction], name="ACCOUNT_A")).parse()
    second = FidelityCSVParser(csv_file([transaction], name="ACCOUNT_B")).parse()
    assert first.invest_lines[0].id != second.invest_lines[0].id


def test_legacy_ids_remain_available(csv_file, transaction):
    plugin = FidelityPlugin(UI(), {"id_strategy": "legacy"})
    statement = plugin.get_parser(csv_file([transaction, transaction])).parse()
    assert [line.id for line in statement.invest_lines] == ["20260102-1", "20260102-2"]


def test_invalid_id_strategy_fails_early():
    import pytest

    with pytest.raises(ValueError, match="id_strategy"):
        FidelityPlugin(UI(), {"id_strategy": "typo"}).get_parser("unused.csv")
