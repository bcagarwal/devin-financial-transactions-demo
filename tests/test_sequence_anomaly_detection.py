"""Comprehensive unit tests for sequence_anomaly_detection.py."""

import csv
import os

import pandas as pd
import pytest

# Ensure the project root is importable
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sequence_anomaly_detection import (
    assign_anomaly_level,
    build_dest_index,
    build_transfer_amounts,
    detect_confirmed_fraud_sequences,
    detect_high_value_cashout,
    detect_high_value_transfer,
    detect_repeated_high_value_to_dest,
    detect_sudden_amount_spike,
    detect_transfer_cashout_pairs,
    generate_report,
    load_and_prepare,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

COLUMNS = [
    "step", "type", "amount", "nameOrig", "nameDest",
    "oldbalanceOrg", "newbalanceOrig", "oldbalanceDest",
    "newbalanceDest", "isFraud", "isFlaggedFraud",
]


def _make_df(rows):
    """Build a DataFrame from a list of dicts, filling in defaults."""
    defaults = {
        "step": 1,
        "type": "TRANSFER",
        "amount": 100.0,
        "nameOrig": "C1000",
        "nameDest": "C2000",
        "oldbalanceOrg": 50000.0,
        "newbalanceOrig": 49900.0,
        "oldbalanceDest": 0.0,
        "newbalanceDest": 100.0,
        "isFraud": 0,
        "isFlaggedFraud": 0,
    }
    full_rows = []
    for r in rows:
        row = {**defaults, **r}
        full_rows.append(row)
    return pd.DataFrame(full_rows, columns=COLUMNS)


# ===================================================================
# 1. load_and_prepare
# ===================================================================

class TestLoadAndPrepare:
    def test_transaction_id_added(self, tmp_path):
        """Verify transaction_id column is added starting from 1."""
        csv_file = tmp_path / "test.csv"
        rows = [
            {"step": 2, "type": "TRANSFER", "amount": 500, "nameOrig": "C200",
             "nameDest": "C300", "oldbalanceOrg": 1000, "newbalanceOrig": 500,
             "oldbalanceDest": 0, "newbalanceDest": 500, "isFraud": 0, "isFlaggedFraud": 0},
            {"step": 1, "type": "CASH_OUT", "amount": 200, "nameOrig": "C100",
             "nameDest": "C400", "oldbalanceOrg": 2000, "newbalanceOrig": 1800,
             "oldbalanceDest": 0, "newbalanceDest": 200, "isFraud": 0, "isFlaggedFraud": 0},
            {"step": 1, "type": "PAYMENT", "amount": 50, "nameOrig": "C200",
             "nameDest": "M100", "oldbalanceOrg": 500, "newbalanceOrig": 450,
             "oldbalanceDest": 0, "newbalanceDest": 50, "isFraud": 0, "isFlaggedFraud": 0},
        ]
        df_tmp = pd.DataFrame(rows)
        df_tmp.to_csv(csv_file, index=False)

        df = load_and_prepare(str(csv_file))

        assert "transaction_id" in df.columns
        # transaction_id is assigned before sorting, so values 1..N exist
        assert sorted(df["transaction_id"].tolist()) == [1, 2, 3]

    def test_sorted_by_nameOrig_then_step(self, tmp_path):
        """Verify rows are sorted by nameOrig then step."""
        csv_file = tmp_path / "test.csv"
        rows = [
            {"step": 3, "type": "TRANSFER", "amount": 100, "nameOrig": "C200",
             "nameDest": "C300", "oldbalanceOrg": 1000, "newbalanceOrig": 900,
             "oldbalanceDest": 0, "newbalanceDest": 100, "isFraud": 0, "isFlaggedFraud": 0},
            {"step": 1, "type": "CASH_OUT", "amount": 200, "nameOrig": "C100",
             "nameDest": "C400", "oldbalanceOrg": 2000, "newbalanceOrig": 1800,
             "oldbalanceDest": 0, "newbalanceDest": 200, "isFraud": 0, "isFlaggedFraud": 0},
            {"step": 2, "type": "PAYMENT", "amount": 50, "nameOrig": "C200",
             "nameDest": "M100", "oldbalanceOrg": 900, "newbalanceOrig": 850,
             "oldbalanceDest": 0, "newbalanceDest": 50, "isFraud": 0, "isFlaggedFraud": 0},
        ]
        df_tmp = pd.DataFrame(rows)
        df_tmp.to_csv(csv_file, index=False)

        df = load_and_prepare(str(csv_file))

        # C100 first, then C200 sorted by step (2, 3)
        assert list(df["nameOrig"]) == ["C100", "C200", "C200"]
        assert list(df["step"]) == [1, 2, 3]


# ===================================================================
# 2. build_dest_index
# ===================================================================

class TestBuildDestIndex:
    def test_groups_by_nameDest(self):
        """Multiple rows with same nameDest are grouped together."""
        df = _make_df([
            {"nameOrig": "C1", "nameDest": "C9", "amount": 100},
            {"nameOrig": "C2", "nameDest": "C9", "amount": 200},
            {"nameOrig": "C3", "nameDest": "C8", "amount": 300},
        ])
        dest_index = build_dest_index(df)

        assert "C9" in dest_index
        assert "C8" in dest_index
        assert len(dest_index["C9"]) == 2
        assert len(dest_index["C8"]) == 1
        # Verify the grouped data contains correct nameOrig values
        origins_c9 = [t["nameOrig"] for t in dest_index["C9"]]
        assert set(origins_c9) == {"C1", "C2"}


# ===================================================================
# 3. build_transfer_amounts
# ===================================================================

class TestBuildTransferAmounts:
    def test_only_transfers_included(self):
        """Only TRANSFER rows appear in result."""
        df = _make_df([
            {"type": "TRANSFER", "step": 1, "amount": 5000.0},
            {"type": "CASH_OUT", "step": 1, "amount": 5000.0},
            {"type": "PAYMENT", "step": 1, "amount": 5000.0},
        ])
        result = build_transfer_amounts(df)

        # Only one key expected (from the single TRANSFER row)
        assert len(result) == 1
        key = (1, 5000.0)
        assert key in result
        assert len(result[key]) == 1

    def test_grouping_by_step_and_amount(self):
        """Rows are grouped by (step, round(amount, 2))."""
        df = _make_df([
            {"type": "TRANSFER", "step": 1, "amount": 5000.0, "nameOrig": "C1"},
            {"type": "TRANSFER", "step": 1, "amount": 5000.0, "nameOrig": "C2"},
            {"type": "TRANSFER", "step": 2, "amount": 5000.0, "nameOrig": "C3"},
        ])
        result = build_transfer_amounts(df)

        assert len(result[(1, 5000.0)]) == 2
        assert len(result[(2, 5000.0)]) == 1


# ===================================================================
# 4. detect_repeated_high_value_to_dest
# ===================================================================

class TestDetectRepeatedHighValueToDest:
    def test_two_high_value_to_same_dest(self):
        """>=2 high-value txns to same non-merchant dest returns findings."""
        df = _make_df([
            {"nameOrig": "C1", "nameDest": "C9", "amount": 20000},
            {"nameOrig": "C2", "nameDest": "C9", "amount": 30000},
        ])
        dest_index = build_dest_index(df)
        findings = detect_repeated_high_value_to_dest(df, dest_index)

        assert len(findings) >= 2  # one finding per sender
        for f in findings:
            assert "REPEATED_HIGH_VALUE_TO_C9" in f["pattern"]
            assert f["score"] > 0

    def test_merchant_destination_excluded(self):
        """Merchant destinations (starting with 'M') produce no findings."""
        df = _make_df([
            {"nameOrig": "C1", "nameDest": "M100", "amount": 50000},
            {"nameOrig": "C2", "nameDest": "M100", "amount": 60000},
        ])
        dest_index = build_dest_index(df)
        findings = detect_repeated_high_value_to_dest(df, dest_index)

        assert findings == []

    def test_less_than_two_high_value_no_findings(self):
        """Only one high-value txn to a dest produces no findings."""
        df = _make_df([
            {"nameOrig": "C1", "nameDest": "C9", "amount": 20000},
            {"nameOrig": "C2", "nameDest": "C9", "amount": 5000},  # below threshold
        ])
        dest_index = build_dest_index(df)
        findings = detect_repeated_high_value_to_dest(df, dest_index)

        assert findings == []


# ===================================================================
# 5. detect_transfer_cashout_pairs
# ===================================================================

class TestDetectTransferCashoutPairs:
    def test_matching_transfer_cashout(self):
        """TRANSFER + CASH_OUT at same step and amount produces findings for both."""
        df = _make_df([
            {"type": "TRANSFER", "step": 1, "amount": 15000, "nameOrig": "C1", "nameDest": "C5"},
            {"type": "CASH_OUT", "step": 1, "amount": 15000, "nameOrig": "C2", "nameDest": "C6"},
        ])
        transfer_amounts = build_transfer_amounts(df)
        findings = detect_transfer_cashout_pairs(df, transfer_amounts)

        assert len(findings) == 2
        customer_ids = [f["customer_id"] for f in findings]
        assert "C1" in customer_ids
        assert "C2" in customer_ids
        for f in findings:
            assert f["score"] == 45
            assert "TRANSFER_THEN_CASHOUT" in f["pattern"]

    def test_no_matching_pairs(self):
        """No matching step/amount between TRANSFER and CASH_OUT gives empty list."""
        df = _make_df([
            {"type": "TRANSFER", "step": 1, "amount": 15000, "nameOrig": "C1"},
            {"type": "CASH_OUT", "step": 2, "amount": 15000, "nameOrig": "C2"},  # different step
        ])
        transfer_amounts = build_transfer_amounts(df)
        findings = detect_transfer_cashout_pairs(df, transfer_amounts)

        assert findings == []


# ===================================================================
# 6. detect_sudden_amount_spike
# ===================================================================

class TestDetectSuddenAmountSpike:
    def test_spike_detected(self):
        """ratio >= 0.95 and amount > 10,000 generates a finding."""
        # amount=20000, balance=20000 -> ratio=1.0 >= 0.95, amount > 10000
        df = _make_df([
            {"nameOrig": "C1", "amount": 20000, "oldbalanceOrg": 20000, "type": "TRANSFER"},
        ])
        findings = detect_sudden_amount_spike(df)

        assert len(findings) == 1
        assert findings[0]["customer_id"] == "C1"
        assert "SUDDEN_INCREASE" in findings[0]["pattern"]

    def test_ratio_below_threshold(self):
        """ratio < 0.95 produces no finding."""
        # amount=10001, balance=20000 -> ratio=0.50 < 0.95
        df = _make_df([
            {"nameOrig": "C1", "amount": 10001, "oldbalanceOrg": 20000},
        ])
        findings = detect_sudden_amount_spike(df)

        assert findings == []

    def test_amount_below_threshold(self):
        """amount <= 10,000 produces no finding even if ratio >= 0.95."""
        # amount=9500, balance=10000 -> ratio=0.95, but amount <= 10000
        df = _make_df([
            {"nameOrig": "C1", "amount": 9500, "oldbalanceOrg": 10000},
        ])
        findings = detect_sudden_amount_spike(df)

        assert findings == []

    def test_zero_balance_skipped(self):
        """oldbalanceOrg <= 0 is skipped (no finding, no division error)."""
        df = _make_df([
            {"nameOrig": "C1", "amount": 50000, "oldbalanceOrg": 0},
        ])
        findings = detect_sudden_amount_spike(df)

        assert findings == []


# ===================================================================
# 7. detect_high_value_cashout
# ===================================================================

class TestDetectHighValueCashout:
    def test_score_30_for_above_10k(self):
        """amount > 10,000 (but <= 100,000) gives score 30."""
        df = _make_df([
            {"type": "CASH_OUT", "amount": 50000, "nameOrig": "C1"},
        ])
        findings = detect_high_value_cashout(df)

        assert len(findings) == 1
        assert findings[0]["score"] == 30

    def test_score_40_for_above_100k(self):
        """amount > 100,000 (but <= 200,000) gives score 40."""
        df = _make_df([
            {"type": "CASH_OUT", "amount": 150000, "nameOrig": "C1"},
        ])
        findings = detect_high_value_cashout(df)

        assert len(findings) == 1
        assert findings[0]["score"] == 40

    def test_score_50_for_above_200k(self):
        """amount > 200,000 gives score 50."""
        df = _make_df([
            {"type": "CASH_OUT", "amount": 300000, "nameOrig": "C1"},
        ])
        findings = detect_high_value_cashout(df)

        assert len(findings) == 1
        assert findings[0]["score"] == 50


# ===================================================================
# 8. detect_high_value_transfer
# ===================================================================

class TestDetectHighValueTransfer:
    def test_score_20_for_above_10k(self):
        """amount > 10,000 (but <= 100,000) gives score 20."""
        df = _make_df([
            {"type": "TRANSFER", "amount": 50000, "nameOrig": "C1", "nameDest": "C2"},
        ])
        findings = detect_high_value_transfer(df)

        assert len(findings) == 1
        assert findings[0]["score"] == 20

    def test_score_30_for_above_100k(self):
        """amount > 100,000 (but <= 500,000) gives score 30."""
        df = _make_df([
            {"type": "TRANSFER", "amount": 200000, "nameOrig": "C1", "nameDest": "C2"},
        ])
        findings = detect_high_value_transfer(df)

        assert len(findings) == 1
        assert findings[0]["score"] == 30

    def test_score_40_for_above_500k(self):
        """amount > 500,000 gives score 40."""
        df = _make_df([
            {"type": "TRANSFER", "amount": 600000, "nameOrig": "C1", "nameDest": "C2"},
        ])
        findings = detect_high_value_transfer(df)

        assert len(findings) == 1
        assert findings[0]["score"] == 40


# ===================================================================
# 9. detect_confirmed_fraud_sequences
# ===================================================================

class TestDetectConfirmedFraudSequences:
    def test_isFraud_only(self):
        """isFraud=1 only gives score 15."""
        df = _make_df([
            {"nameOrig": "C1", "isFraud": 1, "isFlaggedFraud": 0, "amount": 5000, "type": "TRANSFER"},
        ])
        findings = detect_confirmed_fraud_sequences(df)

        assert len(findings) == 1
        assert findings[0]["score"] == 15

    def test_isFlaggedFraud_only(self):
        """isFlaggedFraud=1 only gives score 10."""
        df = _make_df([
            {"nameOrig": "C1", "isFraud": 0, "isFlaggedFraud": 1, "amount": 5000, "type": "TRANSFER"},
        ])
        findings = detect_confirmed_fraud_sequences(df)

        assert len(findings) == 1
        assert findings[0]["score"] == 10

    def test_both_fraud_flags(self):
        """Both isFraud=1 and isFlaggedFraud=1 gives score 25."""
        df = _make_df([
            {"nameOrig": "C1", "isFraud": 1, "isFlaggedFraud": 1, "amount": 5000, "type": "TRANSFER"},
        ])
        findings = detect_confirmed_fraud_sequences(df)

        assert len(findings) == 1
        assert findings[0]["score"] == 25


# ===================================================================
# 10. assign_anomaly_level
# ===================================================================

class TestAssignAnomalyLevel:
    def test_low_below_40(self):
        assert assign_anomaly_level(0) == "LOW"
        assert assign_anomaly_level(39) == "LOW"

    def test_medium_at_40(self):
        assert assign_anomaly_level(40) == "MEDIUM"

    def test_medium_at_70(self):
        assert assign_anomaly_level(70) == "MEDIUM"

    def test_high_above_70(self):
        assert assign_anomaly_level(71) == "HIGH"
        assert assign_anomaly_level(100) == "HIGH"


# ===================================================================
# 11. generate_report — integration test
# ===================================================================

class TestGenerateReport:
    def test_report_columns(self):
        """Output has the expected columns."""
        df = _make_df([
            {"type": "CASH_OUT", "amount": 50000, "nameOrig": "C1", "nameDest": "C9",
             "oldbalanceOrg": 60000, "isFraud": 1, "isFlaggedFraud": 0},
        ])
        report = generate_report(df)

        expected_cols = {"customer_id", "sequence_pattern", "anomaly_score", "anomaly_level", "explanation"}
        assert expected_cols.issubset(set(report.columns))

    def test_sorted_by_anomaly_score_desc(self):
        """Report is sorted by anomaly_score descending."""
        df = _make_df([
            {"type": "CASH_OUT", "amount": 50000, "nameOrig": "C1", "nameDest": "C9",
             "oldbalanceOrg": 60000, "isFraud": 0, "isFlaggedFraud": 0},
            {"type": "CASH_OUT", "amount": 300000, "nameOrig": "C2", "nameDest": "C8",
             "oldbalanceOrg": 400000, "isFraud": 1, "isFlaggedFraud": 1},
        ])
        report = generate_report(df)

        if len(report) >= 2:
            scores = list(report["anomaly_score"])
            assert scores == sorted(scores, reverse=True)

    def test_anomaly_score_capped_at_100(self):
        """anomaly_score should never exceed 100."""
        # Create a customer with many high-scoring signals to push score above 100
        df = _make_df([
            # High-value cash-out (score 50) + sudden spike + confirmed fraud
            {"type": "CASH_OUT", "amount": 300000, "nameOrig": "C1", "nameDest": "C9",
             "oldbalanceOrg": 300000, "newbalanceOrig": 0,
             "isFraud": 1, "isFlaggedFraud": 1, "step": 1},
            # Another high-value cash-out to push score higher
            {"type": "CASH_OUT", "amount": 250000, "nameOrig": "C1", "nameDest": "C8",
             "oldbalanceOrg": 250000, "newbalanceOrig": 0,
             "isFraud": 1, "isFlaggedFraud": 1, "step": 2},
        ])
        report = generate_report(df)

        for _, row in report.iterrows():
            assert row["anomaly_score"] <= 100
