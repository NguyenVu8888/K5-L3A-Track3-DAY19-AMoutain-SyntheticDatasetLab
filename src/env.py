from __future__ import annotations

import random
import sqlite3
from dataclasses import dataclass
from typing import Any

SCHEMA_SQL = """
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    tier TEXT NOT NULL,
    signup_date TEXT NOT NULL
);

CREATE TABLE products (
    product_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    unit_price REAL NOT NULL,
    cost_price REAL NOT NULL
);

CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    order_date TEXT NOT NULL,
    status TEXT NOT NULL,
    shipping_fee REAL NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE order_items (
    item_id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price REAL NOT NULL,
    discount_pct REAL NOT NULL, -- percentage on 0..100 scale (e.g. 15.0 means 15% discount)
    FOREIGN KEY (order_id) REFERENCES orders(order_id),
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);
""".strip()

CITIES = ["Hanoi", "HCMC", "Danang", "Haiphong", "Cantho"]
TIERS = ["gold", "silver", "bronze"]
CATEGORIES = ["Electronics", "Books", "Home", "Sports", "Fashion"]
STATUSES = ["completed", "cancelled", "refunded", "pending"]
STATUS_WEIGHTS = [0.62, 0.14, 0.10, 0.14]

FIRST_NAMES = [
    "An", "Binh", "Chau", "Dung", "Em", "Giang", "Ha", "Hung",
    "Khanh", "Lan", "Minh", "Nam", "Oanh", "Phuc", "Quang", "Trang",
]
LAST_NAMES = ["Nguyen", "Tran", "Le", "Pham", "Hoang", "Vu", "Vo", "Dang"]


@dataclass(frozen=True)
class Task:
    seed: int
    template: str
    difficulty: str
    question: str
    schema_sql: str
    reference_sql: str
    expected_columns: tuple[str, ...]
    order_sensitive: bool = True


class TextToSQLEnv:
    """Synthetic SQLite Text-to-SQL environment (Task Suite v2 - Analytics Hard)."""

    def reset(self, seed: int) -> Task:
        rng = random.Random(seed * 997 + 13)
        builders = [
            self._t_order_net_profit_by_city,
            self._t_pareto_cumulative_products,
            self._t_customer_interorder_gaps,
            self._t_monthly_mom_calendar_growth,
            self._t_category_rank_shift_h1_h2,
            self._t_cross_category_basket_pairs,
            self._t_second_highest_spender_per_city,
            self._t_first_vs_repeat_tier_share,
        ]
        builder = builders[seed % len(builders)]
        return builder(seed, rng)

    def build_db(self, seed: int, shadow: bool = False) -> sqlite3.Connection:
        db_seed = (seed + 100_000) if shadow else seed
        rng = random.Random(db_seed * 7919 + 42)
        conn = sqlite3.connect(":memory:")
        conn.executescript(SCHEMA_SQL)
        self._populate_db(conn, rng)
        return conn

    def _populate_db(self, conn: sqlite3.Connection, rng: random.Random) -> None:
        customers: list[tuple[Any, ...]] = []
        for cid in range(1, 26):
            name = f"{rng.choice(LAST_NAMES)} {rng.choice(FIRST_NAMES)} {cid}"
            city = CITIES[(cid - 1) % len(CITIES)] if cid <= 15 else rng.choice(CITIES)
            tier = TIERS[(cid - 1) % len(TIERS)] if cid <= 15 else rng.choice(TIERS)
            month = rng.randint(1, 12)
            day = rng.randint(1, 28)
            signup = f"2024-{month:02d}-{day:02d}"
            customers.append((cid, name, city, tier, signup))
        conn.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?)", customers)

        products: list[tuple[Any, ...]] = []
        prod_prices: dict[int, float] = {}
        for pid in range(1, 21):
            cat = CATEGORIES[(pid - 1) % len(CATEGORIES)]
            pname = f"{cat}_Item_{pid}"
            unit_price = round(rng.uniform(15.0, 250.0), 2)
            cost_price = round(unit_price * rng.uniform(0.45, 0.75), 2)
            prod_prices[pid] = unit_price
            products.append((pid, pname, cat, unit_price, cost_price))
        conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?)", products)

        active_cids = list(range(1, 22))
        orders: list[tuple[Any, ...]] = []
        order_items: list[tuple[Any, ...]] = []
        item_id = 1
        for oid in range(1, 96):
            cid = rng.choice(active_cids)
            month = rng.randint(1, 12)
            day = rng.randint(1, 28)
            odate = f"2025-{month:02d}-{day:02d}"
            status = rng.choices(STATUSES, weights=STATUS_WEIGHTS, k=1)[0]
            shipping = round(rng.choice([0.0, 5.0, 10.0, 15.0, 25.0]), 2)
            orders.append((oid, cid, odate, status, shipping))

            n_items = rng.randint(1, 4)
            chosen_pids = rng.sample(range(1, 21), k=n_items)
            for pid in chosen_pids:
                qty = rng.randint(1, 5)
                hist_price = round(prod_prices[pid] * rng.choice([0.95, 1.0, 1.05]), 2)
                discount = rng.choice([0.0, 0.0, 5.0, 10.0, 15.0, 20.0])
                order_items.append((item_id, oid, pid, qty, hist_price, discount))
                item_id += 1

        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", orders)
        conn.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?, ?, ?)", order_items)
        conn.commit()

    def run_reference(self, task: Task, shadow: bool = False) -> list[tuple[Any, ...]]:
        conn = self.build_db(task.seed, shadow=shadow)
        try:
            cur = conn.execute(task.reference_sql)
            return cur.fetchall()
        finally:
            conn.close()

    # -------------------- 8 Hard Analytics SQL Templates --------------------

    def _t_order_net_profit_by_city(self, seed: int, rng: random.Random) -> Task:
        min_profit = rng.choice([20, 50, 80])
        question = (
            "For each 'completed' order, define its net order profit as: the sum of net item profits "
            "(item quantity times discounted purchase unit price minus item quantity times product cost_price) "
            "minus the order's shipping_fee (deducted once per order). "
            f"Keep only 'completed' orders whose net order profit is strictly greater than {min_profit}. "
            "Aggregate those qualifying orders by customer city and return "
            "`(city, profitable_orders, total_profit, avg_order_profit)` with `total_profit` and "
            "`avg_order_profit` rounded to 2 decimal places, ordered by `total_profit DESC, city ASC`."
        )
        ref_sql = f"""
WITH order_profits AS (
    SELECT
        o.order_id,
        c.city,
        SUM(oi.quantity * (oi.unit_price * (1.0 - oi.discount_pct / 100.0) - p.cost_price)) - o.shipping_fee AS order_profit
    FROM orders o
    JOIN customers c ON c.customer_id = o.customer_id
    JOIN order_items oi ON oi.order_id = o.order_id
    JOIN products p ON p.product_id = oi.product_id
    WHERE o.status = 'completed'
    GROUP BY o.order_id, c.city, o.shipping_fee
)
SELECT
    city,
    COUNT(*) AS profitable_orders,
    ROUND(SUM(order_profit), 2) AS total_profit,
    ROUND(AVG(order_profit), 2) AS avg_order_profit
FROM order_profits
WHERE order_profit > {min_profit}
GROUP BY city
ORDER BY total_profit DESC, city ASC;
""".strip()
        return Task(
            seed=seed,
            template="order_net_profit_by_city",
            difficulty="hard",
            question=question,
            schema_sql=SCHEMA_SQL,
            reference_sql=ref_sql,
            expected_columns=("city", "profitable_orders", "total_profit", "avg_order_profit"),
        )

    def _t_pareto_cumulative_products(self, seed: int, rng: random.Random) -> Task:
        threshold_pct = rng.choice([50, 60, 70])
        question = (
            "Compute each product's total net item revenue across 'completed' orders "
            "(using historical `order_items.unit_price` after `discount_pct`, excluding shipping). "
            "Rank products from highest to lowest net revenue (tie-break by `product_id ASC`), and compute "
            "each product's cumulative share of total completed net revenue as a percentage (`cum_pct`, 0–100). "
            f"Return the minimal top prefix of products needed to reach at least {threshold_pct}% of total revenue "
            f"(i.e., include every product up to and including the first product whose cumulative percentage reaches or exceeds {threshold_pct}%). "
            "Return `(product_id, product_name, revenue, cum_pct)` with `revenue` and `cum_pct` rounded to 2 decimal places, "
            "ordered by `revenue DESC, product_id ASC`."
        )
        ref_sql = f"""
WITH prod_rev AS (
    SELECT
        p.product_id,
        p.name AS product_name,
        SUM(oi.quantity * oi.unit_price * (1.0 - oi.discount_pct / 100.0)) AS revenue
    FROM products p
    JOIN order_items oi ON oi.product_id = p.product_id
    JOIN orders o ON o.order_id = oi.order_id
    WHERE o.status = 'completed'
    GROUP BY p.product_id, p.name
),
running AS (
    SELECT
        product_id,
        product_name,
        revenue,
        SUM(revenue) OVER (
            ORDER BY revenue DESC, product_id ASC
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS cum_rev,
        SUM(revenue) OVER () AS grand_total
    FROM prod_rev
),
with_prev AS (
    SELECT
        product_id,
        product_name,
        ROUND(revenue, 2) AS revenue,
        ROUND(100.0 * cum_rev / grand_total, 2) AS cum_pct,
        COALESCE(
            LAG(100.0 * cum_rev / grand_total) OVER (ORDER BY revenue DESC, product_id ASC),
            0.0
        ) AS prev_cum_pct
    FROM running
)
SELECT product_id, product_name, revenue, cum_pct
FROM with_prev
WHERE prev_cum_pct < {threshold_pct}
ORDER BY revenue DESC, product_id ASC;
""".strip()
        return Task(
            seed=seed,
            template="pareto_cumulative_products",
            difficulty="very_hard",
            question=question,
            schema_sql=SCHEMA_SQL,
            reference_sql=ref_sql,
            expected_columns=("product_id", "product_name", "revenue", "cum_pct"),
        )

    def _t_customer_interorder_gaps(self, seed: int, rng: random.Random) -> Task:
        min_gap = rng.choice([30, 45, 60])
        question = (
            "Consider only 'completed' orders. For each customer with at least 2 completed orders, "
            "order their completed orders chronologically (`order_date ASC, order_id ASC`) and compute "
            "the gap in whole days between each pair of consecutive completed orders. "
            f"Keep only customers whose maximum gap between consecutive completed orders is at least {min_gap} days. "
            "Return `(customer_id, name, completed_orders, max_gap_days, avg_gap_days)` where `avg_gap_days` "
            "is the average of the consecutive gaps rounded to 2 decimal places, "
            "ordered by `max_gap_days DESC, customer_id ASC`."
        )
        ref_sql = f"""
WITH ordered AS (
    SELECT
        c.customer_id,
        c.name,
        o.order_id,
        o.order_date,
        LAG(o.order_date) OVER (
            PARTITION BY c.customer_id
            ORDER BY o.order_date ASC, o.order_id ASC
        ) AS prev_date
    FROM customers c
    JOIN orders o ON o.customer_id = c.customer_id
    WHERE o.status = 'completed'
),
gaps AS (
    SELECT
        customer_id,
        name,
        CAST(julianday(order_date) - julianday(prev_date) AS INTEGER) AS gap_days
    FROM ordered
    WHERE prev_date IS NOT NULL
)
SELECT
    customer_id,
    name,
    COUNT(*) + 1 AS completed_orders,
    MAX(gap_days) AS max_gap_days,
    ROUND(AVG(gap_days), 2) AS avg_gap_days
FROM gaps
GROUP BY customer_id, name
HAVING MAX(gap_days) >= {min_gap}
ORDER BY max_gap_days DESC, customer_id ASC;
""".strip()
        return Task(
            seed=seed,
            template="customer_interorder_gaps",
            difficulty="hard",
            question=question,
            schema_sql=SCHEMA_SQL,
            reference_sql=ref_sql,
            expected_columns=("customer_id", "name", "completed_orders", "max_gap_days", "avg_gap_days"),
        )

    def _t_monthly_mom_calendar_growth(self, seed: int, rng: random.Random) -> Task:
        category = rng.choice(CATEGORIES)
        question = (
            f"Build a complete 12-month calendar series for 2025 (`2025-01` through `2025-12`) for product category '{category}'. "
            "For each calendar month, compute net item revenue from 'completed' orders in that category "
            "(using `0.0` for calendar months with no completed sales in that category). "
            "Then compare each month strictly against the immediately preceding calendar month (not skipping zero-revenue months). "
            "Return only months where the preceding calendar month had revenue strictly greater than 0. "
            "Return `(month, revenue, prev_revenue, mom_growth_pct)` where `mom_growth_pct` is "
            "percentage month-over-month change, all numbers rounded to 2 decimal places, ordered by `month ASC`."
        )
        ref_sql = f"""
WITH RECURSIVE months(m) AS (
    SELECT 1 UNION ALL SELECT m + 1 FROM months WHERE m < 12
),
month_str AS (
    SELECT printf('2025-%02d', m) AS month FROM months
),
cat_rev AS (
    SELECT
        strftime('%Y-%m', o.order_date) AS month,
        SUM(oi.quantity * oi.unit_price * (1.0 - oi.discount_pct / 100.0)) AS revenue
    FROM orders o
    JOIN order_items oi ON oi.order_id = o.order_id
    JOIN products p ON p.product_id = oi.product_id
    WHERE o.status = 'completed'
      AND p.category = '{category}'
      AND o.order_date BETWEEN '2025-01-01' AND '2025-12-31'
    GROUP BY strftime('%Y-%m', o.order_date)
),
full_series AS (
    SELECT
        ms.month,
        COALESCE(cr.revenue, 0.0) AS revenue
    FROM month_str ms
    LEFT JOIN cat_rev cr ON cr.month = ms.month
),
with_prev AS (
    SELECT
        month,
        revenue,
        LAG(revenue) OVER (ORDER BY month ASC) AS prev_revenue
    FROM full_series
)
SELECT
    month,
    ROUND(revenue, 2) AS revenue,
    ROUND(prev_revenue, 2) AS prev_revenue,
    ROUND(100.0 * (revenue - prev_revenue) / prev_revenue, 2) AS mom_growth_pct
FROM with_prev
WHERE prev_revenue IS NOT NULL AND prev_revenue > 0
ORDER BY month ASC;
""".strip()
        return Task(
            seed=seed,
            template="monthly_mom_calendar_growth",
            difficulty="very_hard",
            question=question,
            schema_sql=SCHEMA_SQL,
            reference_sql=ref_sql,
            expected_columns=("month", "revenue", "prev_revenue", "mom_growth_pct"),
        )

    def _t_category_rank_shift_h1_h2(self, seed: int, rng: random.Random) -> Task:
        question = (
            "Compare product category net item revenue (from 'completed' orders only) between "
            "H1 2025 (`2025-01-01` to `2025-06-30`) and H2 2025 (`2025-07-01` to `2025-12-31`). "
            "Include all categories present in the `products` table (use `0.0` if a category has no completed revenue in a half). "
            "Rank categories in each half from highest revenue (rank 1) to lowest using standard competition ranking (`RANK()`). "
            "Compute `rank_change = h1_rank - h2_rank` (positive means improved rank in H2). "
            "Return `(category, h1_rev, h2_rev, h1_rank, h2_rank, rank_change)` with revenues rounded to 2 decimal places, "
            "ordered by `rank_change DESC, category ASC`."
        )
        ref_sql = """
WITH cats AS (
    SELECT DISTINCT category FROM products
),
half_rev AS (
    SELECT
        c.category,
        COALESCE(SUM(CASE
            WHEN o.status = 'completed' AND o.order_date BETWEEN '2025-01-01' AND '2025-06-30'
            THEN oi.quantity * oi.unit_price * (1.0 - oi.discount_pct / 100.0)
            ELSE 0.0 END), 0.0) AS h1_rev,
        COALESCE(SUM(CASE
            WHEN o.status = 'completed' AND o.order_date BETWEEN '2025-07-01' AND '2025-12-31'
            THEN oi.quantity * oi.unit_price * (1.0 - oi.discount_pct / 100.0)
            ELSE 0.0 END), 0.0) AS h2_rev
    FROM cats c
    LEFT JOIN products p ON p.category = c.category
    LEFT JOIN order_items oi ON oi.product_id = p.product_id
    LEFT JOIN orders o ON o.order_id = oi.order_id
    GROUP BY c.category
),
ranked AS (
    SELECT
        category,
        ROUND(h1_rev, 2) AS h1_rev,
        ROUND(h2_rev, 2) AS h2_rev,
        RANK() OVER (ORDER BY h1_rev DESC) AS h1_rank,
        RANK() OVER (ORDER BY h2_rev DESC) AS h2_rank
    FROM half_rev
)
SELECT
    category,
    h1_rev,
    h2_rev,
    h1_rank,
    h2_rank,
    (h1_rank - h2_rank) AS rank_change
FROM ranked
ORDER BY rank_change DESC, category ASC;
""".strip()
        return Task(
            seed=seed,
            template="category_rank_shift_h1_h2",
            difficulty="hard",
            question=question,
            schema_sql=SCHEMA_SQL,
            reference_sql=ref_sql,
            expected_columns=("category", "h1_rev", "h2_rev", "h1_rank", "h2_rank", "rank_change"),
        )

    def _t_cross_category_basket_pairs(self, seed: int, rng: random.Random) -> Task:
        top_k = rng.choice([5, 8, 10])
        question = (
            "Find unordered pairs of distinct products `(product_id_1, product_id_2)` with `product_id_1 < product_id_2` "
            "that belong to DIFFERENT categories and were bought together in the same 'completed' order at least once. "
            "For each qualifying pair, compute `co_order_count` (number of distinct completed orders containing both) "
            "and `combined_qty` (sum of quantities of both items across those shared orders). "
            f"Return the top {top_k} pairs as `(product_id_1, product_id_2, co_order_count, combined_qty)`, "
            "ordered by `co_order_count DESC, combined_qty DESC, product_id_1 ASC, product_id_2 ASC`."
        )
        ref_sql = f"""
SELECT
    oi1.product_id AS product_id_1,
    oi2.product_id AS product_id_2,
    COUNT(DISTINCT oi1.order_id) AS co_order_count,
    SUM(oi1.quantity + oi2.quantity) AS combined_qty
FROM order_items oi1
JOIN order_items oi2
    ON oi1.order_id = oi2.order_id
   AND oi1.product_id < oi2.product_id
JOIN orders o ON o.order_id = oi1.order_id
JOIN products p1 ON p1.product_id = oi1.product_id
JOIN products p2 ON p2.product_id = oi2.product_id
WHERE o.status = 'completed'
  AND p1.category <> p2.category
GROUP BY oi1.product_id, oi2.product_id
ORDER BY co_order_count DESC, combined_qty DESC, product_id_1 ASC, product_id_2 ASC
LIMIT {top_k};
""".strip()
        return Task(
            seed=seed,
            template="cross_category_basket_pairs",
            difficulty="hard",
            question=question,
            schema_sql=SCHEMA_SQL,
            reference_sql=ref_sql,
            expected_columns=("product_id_1", "product_id_2", "co_order_count", "combined_qty"),
        )

    def _t_second_highest_spender_per_city(self, seed: int, rng: random.Random) -> Task:
        question = (
            "For each city, find the customer with the 2nd highest total net item spend on 'completed' orders "
            "(excluding shipping). Only consider customers whose total completed spend is strictly greater than 0. "
            "Use `DENSE_RANK()` on rounded (2 decimal places) total spend descending; if multiple customers in a city "
            "tie for 2nd place, return only the one with the smallest `customer_id`. "
            "Return `(city, customer_id, name, total_spend)` ordered by `city ASC`."
        )
        ref_sql = """
WITH cust_spend AS (
    SELECT
        c.city,
        c.customer_id,
        c.name,
        ROUND(SUM(oi.quantity * oi.unit_price * (1.0 - oi.discount_pct / 100.0)), 2) AS total_spend
    FROM customers c
    JOIN orders o ON o.customer_id = c.customer_id
    JOIN order_items oi ON oi.order_id = o.order_id
    WHERE o.status = 'completed'
    GROUP BY c.city, c.customer_id, c.name
    HAVING SUM(oi.quantity * oi.unit_price * (1.0 - oi.discount_pct / 100.0)) > 0
),
dense_ranked AS (
    SELECT
        city,
        customer_id,
        name,
        total_spend,
        DENSE_RANK() OVER (PARTITION BY city ORDER BY total_spend DESC) AS drk
    FROM cust_spend
),
pick_one AS (
    SELECT
        city,
        customer_id,
        name,
        total_spend,
        ROW_NUMBER() OVER (PARTITION BY city ORDER BY customer_id ASC) AS tie_rn
    FROM dense_ranked
    WHERE drk = 2
)
SELECT city, customer_id, name, total_spend
FROM pick_one
WHERE tie_rn = 1
ORDER BY city ASC;
""".strip()
        return Task(
            seed=seed,
            template="second_highest_spender_per_city",
            difficulty="hard",
            question=question,
            schema_sql=SCHEMA_SQL,
            reference_sql=ref_sql,
            expected_columns=("city", "customer_id", "name", "total_spend"),
        )

    def _t_first_vs_repeat_tier_share(self, seed: int, rng: random.Random) -> Task:
        question = (
            "For each customer, classify their 'completed' orders chronologically (`order_date ASC, order_id ASC`): "
            "their very first completed order is a 'first' order, and all subsequent completed orders are 'repeat' orders. "
            "Aggregate total net item revenue (excluding shipping) by customer `tier` into `first_order_revenue`, "
            "`repeat_order_revenue`, and `repeat_share_pct` (percentage of total completed revenue in that tier "
            "coming from repeat orders). "
            "Return `(tier, first_order_revenue, repeat_order_revenue, repeat_share_pct)` with all numeric values "
            "rounded to 2 decimal places, ordered by `repeat_share_pct DESC, tier ASC`."
        )
        ref_sql = """
WITH order_rev AS (
    SELECT
        o.order_id,
        o.customer_id,
        c.tier,
        o.order_date,
        SUM(oi.quantity * oi.unit_price * (1.0 - oi.discount_pct / 100.0)) AS net_rev
    FROM orders o
    JOIN customers c ON c.customer_id = o.customer_id
    JOIN order_items oi ON oi.order_id = o.order_id
    WHERE o.status = 'completed'
    GROUP BY o.order_id, o.customer_id, c.tier, o.order_date
),
numbered AS (
    SELECT
        tier,
        net_rev,
        ROW_NUMBER() OVER (
            PARTITION BY customer_id
            ORDER BY order_date ASC, order_id ASC
        ) AS rn
    FROM order_rev
),
agg AS (
    SELECT
        tier,
        SUM(CASE WHEN rn = 1 THEN net_rev ELSE 0.0 END) AS first_rev,
        SUM(CASE WHEN rn > 1 THEN net_rev ELSE 0.0 END) AS repeat_rev
    FROM numbered
    GROUP BY tier
)
SELECT
    tier,
    ROUND(first_rev, 2) AS first_order_revenue,
    ROUND(repeat_rev, 2) AS repeat_order_revenue,
    ROUND(100.0 * repeat_rev / (first_rev + repeat_rev), 2) AS repeat_share_pct
FROM agg
ORDER BY repeat_share_pct DESC, tier ASC;
""".strip()
        return Task(
            seed=seed,
            template="first_vs_repeat_tier_share",
            difficulty="very_hard",
            question=question,
            schema_sql=SCHEMA_SQL,
            reference_sql=ref_sql,
            expected_columns=("tier", "first_order_revenue", "repeat_order_revenue", "repeat_share_pct"),
        )


def self_check(n_seeds: int = 50) -> None:
    env = TextToSQLEnv()
    empty_primary = 0
    same_as_shadow = 0
    for s in range(n_seeds):
        task = env.reset(s)
        res_primary = env.run_reference(task, shadow=False)
        res_shadow = env.run_reference(task, shadow=True)
        assert res_primary == env.run_reference(task, shadow=False), f"Non-deterministic seed {s}"
        if not res_primary:
            empty_primary += 1
        if res_primary == res_shadow:
            same_as_shadow += 1
    print(f"Checked {n_seeds} seeds: ALL reference solutions executed cleanly & deterministically.")
    print(f"Empty primary results: {empty_primary}/{n_seeds}")
    print(f"Primary == Shadow results: {same_as_shadow}/{n_seeds}")


if __name__ == "__main__":
    self_check(50)