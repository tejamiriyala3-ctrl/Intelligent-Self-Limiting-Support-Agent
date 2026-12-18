"""Creates the mock shop database and opens connections to it."""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "support.db"

SCHEMA = """
DROP TABLE IF EXISTS refunds;
DROP TABLE IF EXISTS orders;

CREATE TABLE orders (
    id        INTEGER PRIMARY KEY,
    customer  TEXT    NOT NULL,
    amount    REAL    NOT NULL CHECK (amount > 0),
    status    TEXT    NOT NULL
              CHECK (status IN ('pending', 'shipped', 'delivered', 'cancelled')),
    address   TEXT    NOT NULL
);

CREATE TABLE refunds (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id   INTEGER NOT NULL REFERENCES orders(id),
    amount     REAL    NOT NULL CHECK (amount > 0),
    created_at TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

# Fixed (not random) so every evaluation run starts from the same data.
# Each row: id, customer, amount, status, address
ORDERS = [
    (4510, "John Smith",         59.99,  "delivered", "12 Oak Street, Austin, TX 78701"),
    (4511, "Jon Smith",          120.00, "pending",   "48 Pine Avenue, Denver, CO 80202"),
    (4512, "John Smyth",         35.50,  "shipped",   "9 Birch Road, Portland, OR 97205"),
    (4513, "John Smith",         240.00, "pending",   "12 Oak Street, Austin, TX 78701"),
    (4514, "Maria Garcia",       89.95,  "delivered", "301 Cedar Lane, Miami, FL 33101"),
    (4515, "Maria Garcia-Lopez", 15.75,  "pending",   "77 Maple Court, Tampa, FL 33602"),
    (4516, "Sara Chen",          199.00, "shipped",   "5 Elm Drive, Seattle, WA 98101"),
    (4517, "Sarah Chen",         42.25,  "delivered", "650 Spruce Way, Boston, MA 02108"),
    (4518, "David Okafor",       310.40, "pending",   "18 Willow Place, Chicago, IL 60601"),
    (4519, "Priya Patel",        75.00,  "cancelled", "222 Aspen Street, San Jose, CA 95113"),
    (4520, "Ahmed Hassan",       150.00, "delivered", "14 Poplar Avenue, Columbus, OH 43215"),
    (4521, "Emily Johnson",      64.80,  "delivered", "8 Magnolia Road, Nashville, TN 37203"),
    (4522, "Lucas Martin",       27.99,  "shipped",   "93 Chestnut Lane, Phoenix, AZ 85004"),
    (4523, "Sofia Rossi",        510.00, "pending",   "41 Sycamore Court, Atlanta, GA 30303"),
    (4524, "Kenji Tanaka",       98.60,  "delivered", "6 Redwood Drive, Honolulu, HI 96813"),
    (4525, "Olivia Brown",       12.50,  "cancelled", "110 Hickory Way, Omaha, NE 68102"),
    (4526, "Daniel Kim",         133.33, "shipped",   "27 Laurel Place, Raleigh, NC 27601"),
    (4527, "Fatima Ali",         220.10, "pending",   "58 Juniper Street, Detroit, MI 48226"),
    (4528, "Maria Garcia",       47.00,  "shipped",   "301 Cedar Lane, Miami, FL 33101"),
    (4529, "Noah Williams",      86.40,  "delivered", "3 Dogwood Avenue, Reno, NV 89501"),
]


def connect(db_path=None):
    """Open a connection. Rows can be read by column name, e.g. row["status"]."""
    path = Path(db_path or DB_PATH)
    if not path.exists():
        raise FileNotFoundError(f"No database at {path}. Run: python3 database.py")
    conn = sqlite3.connect(path, isolation_level=None)  # we start transactions ourselves
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path=None):
    """Delete any old data and load the 20 fake orders again."""
    conn = sqlite3.connect(db_path or DB_PATH)
    try:
        conn.executescript(SCHEMA)
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", ORDERS)
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    print(f"Created {DB_PATH.name} with {len(ORDERS)} orders and 0 refunds.")
