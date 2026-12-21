from datetime import datetime
from decimal import Decimal
import importlib.util
from pathlib import Path
import sys
import types
import unittest


PROCESSOR_SRC = Path(__file__).resolve().parents[1] / "src"
MODULE_PATH = PROCESSOR_SRC / "insert-position-sales.py"


def load_insert_position_sales():
    """Load insert-position-sales.py without requiring a live MySQL server."""
    fake_helpers = types.ModuleType("helpers")
    fake_helpers.get_coins = lambda cnx: []
    fake_helpers.get_context = lambda: None

    fake_mysql = types.ModuleType("mysql")
    fake_connector = types.ModuleType("mysql.connector")
    fake_connector.Error = Exception
    fake_errorcode = types.ModuleType("mysql.connector.errorcode")
    fake_errorcode.ER_ACCESS_DENIED_ERROR = 1045
    fake_errorcode.ER_BAD_DB_ERROR = 1049
    fake_connector.errorcode = fake_errorcode
    fake_mysql.connector = fake_connector

    saved_modules = {
        name: sys.modules.get(name)
        for name in ("helpers", "mysql", "mysql.connector", "mysql.connector.errorcode")
    }
    try:
        sys.modules["helpers"] = fake_helpers
        sys.modules["mysql"] = fake_mysql
        sys.modules["mysql.connector"] = fake_connector
        sys.modules["mysql.connector.errorcode"] = fake_errorcode

        spec = importlib.util.spec_from_file_location("insert_position_sales", MODULE_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for name, original in saved_modules.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original


class FakePositionCursor:
    """Simulates a MariaDB cursor over out-of-order inserted positions/sales."""

    def __init__(self, positions, sales, executed_queries):
        self._positions = positions
        self._sales = sales
        self._executed_queries = executed_queries
        self._rows = []
        self.rowcount = 0
        self.closed = False

    def execute(self, query, params=None):
        self._executed_queries.append((query, params))
        normalized = " ".join(query.split()).upper()

        if "FROM POSITIONS" in normalized:
            coin, sell_date = params
            matching = [
                row for row in self._positions
                if row["Coin"] == coin
                and row["Remaining_Qty"] > Decimal("0")
                and row["Order_Date"] <= sell_date
            ]
            # Simulate MariaDB: only sort chronologically when explicit ORDER BY is present;
            # otherwise return in primary-key (Id) insertion order.
            if "ORDER BY ORDER_DATE ASC, ID ASC" in normalized:
                matching.sort(key=lambda r: (r["Order_Date"], r["Id"]))
            else:
                matching.sort(key=lambda r: r["Id"])

            self._rows = [
                (r["Id"], r["Order_Id"], r["Order_Date"], r["Remaining_Qty"])
                for r in matching
            ]

        elif "FROM SALES" in normalized:
            (coin,) = params
            matching = [
                row for row in self._sales
                if row["Coin"] == coin and row["Processed"] == 0
            ]
            if "ORDER BY ORDER_DATE ASC, ID ASC" in normalized:
                matching.sort(key=lambda r: (r["Order_Date"], r["Id"]))
            else:
                matching.sort(key=lambda r: r["Id"])

            self._rows = [
                (r["Id"], r["Order_Id"], r["Order_Date"], r["Qty"])
                for r in matching
            ]

    def __iter__(self):
        return iter(self._rows)

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, positions=None, sales=None):
        self.positions = positions or []
        self.sales = sales or []
        self.executed_queries = []

    def cursor(self, buffered=True):
        return FakePositionCursor(self.positions, self.sales, self.executed_queries)


class FifoPositionOrderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_insert_position_sales()

    def test_get_candidate_positions_enforces_chronological_order_and_id_tiebreaker(self):
        # Simulate out-of-order imports:
        # Id=1 was imported first (2023 buy), Id=2 and Id=3 were backfilled later (2021 buys on same timestamp).
        positions = [
            {
                "Id": 1,
                "Coin": "BTC",
                "Order_Id": "coinbase-2023",
                "Order_Date": datetime(2023, 5, 10, 12, 0, 0),
                "Remaining_Qty": Decimal("1.500000000"),
            },
            {
                "Id": 3,
                "Coin": "BTC",
                "Order_Id": "binance-2021-b",
                "Order_Date": datetime(2021, 2, 1, 9, 30, 0),
                "Remaining_Qty": Decimal("0.750000000"),
            },
            {
                "Id": 2,
                "Coin": "BTC",
                "Order_Id": "binance-2021-a",
                "Order_Date": datetime(2021, 2, 1, 9, 30, 0),
                "Remaining_Qty": Decimal("0.500000000"),
            },
            {
                "Id": 4,
                "Coin": "BTC",
                "Order_Id": "after-sale",
                "Order_Date": datetime(2024, 1, 5, 0, 0, 0),
                "Remaining_Qty": Decimal("2.000000000"),
            },
        ]
        cnx = FakeConnection(positions=positions)
        sell_date = datetime(2023, 12, 1, 0, 0, 0)

        rows = self.module.get_candidate_positions("BTC", sell_date, cnx)

        self.assertEqual([r[0] for r in rows], [2, 3, 1])
        self.assertEqual([r[1] for r in rows], ["binance-2021-a", "binance-2021-b", "coinbase-2023"])

        executed_sql, executed_params = cnx.executed_queries[0]
        self.assertIn("ORDER BY Order_Date ASC, Id ASC", executed_sql)
        self.assertEqual(executed_params, ("BTC", sell_date))

    def test_get_unprocessed_sales_uses_parameterized_query_and_deterministic_tiebreaker(self):
        sales = [
            {
                "Id": 10,
                "Coin": "ETH",
                "Order_Id": "sale-later",
                "Order_Date": datetime(2023, 7, 1, 15, 0, 0),
                "Qty": Decimal("2.000000000"),
                "Processed": 0,
            },
            {
                "Id": 12,
                "Coin": "ETH",
                "Order_Id": "sale-tie-second",
                "Order_Date": datetime(2023, 6, 1, 10, 0, 0),
                "Qty": Decimal("1.000000000"),
                "Processed": 0,
            },
            {
                "Id": 11,
                "Coin": "ETH",
                "Order_Id": "sale-tie-first",
                "Order_Date": datetime(2023, 6, 1, 10, 0, 0),
                "Qty": Decimal("1.000000000"),
                "Processed": 0,
            },
        ]
        cnx = FakeConnection(sales=sales)

        rows = self.module.get_unprocessed_sales("ETH", cnx)

        self.assertEqual([r[0] for r in rows], [11, 12, 10])
        executed_sql, executed_params = cnx.executed_queries[0]
        self.assertIn("WHERE Coin = %s AND Processed = 0", executed_sql)
        self.assertIn("ORDER BY Order_Date ASC, Id ASC", executed_sql)
        self.assertEqual(executed_params, ("ETH",))


if __name__ == "__main__":
    unittest.main()
