"""Accès à PostgreSQL (schéma orders). Le SEUL fichier qui écrit du SQL."""

ORDER_COLUMNS = """o.id, o.customer_id, c.name AS customer_name, o.status, o.total_cents, o.created_at"""


def customer_exists(conn, customer_id):
    return conn.execute("SELECT 1 FROM orders.customers WHERE id = %s", (customer_id,)).fetchone() is not None


def find_by_key(conn, key):
    row = conn.execute("SELECT id FROM orders.orders WHERE idempotency_key = %s", (key,)).fetchone()
    return row["id"] if row else None


def create(conn, customer_id, lines, key):
    """Crée la commande (PENDING) et ses lignes dans UNE transaction. lines = [{product_id, quantity, unit_price_cents}]"""
    total = sum(l["quantity"] * l["unit_price_cents"] for l in lines)
    o = conn.execute("""INSERT INTO orders.orders (customer_id, status, total_cents, idempotency_key)
                        VALUES (%s, 'PENDING', %s, %s) RETURNING id, created_at""",
                     (customer_id, total, key)).fetchone()
    for l in lines:
        conn.execute("""INSERT INTO orders.order_items (order_id, order_created_at, product_id, quantity, unit_price_cents)
                        VALUES (%s, %s, %s, %s, %s)""",
                     (o["id"], o["created_at"], l["product_id"], l["quantity"], l["unit_price_cents"]))
    return o["id"]


def set_status(conn, order_id, status):
    conn.execute("UPDATE orders.orders SET status = %s WHERE id = %s", (status, order_id))


def transition(conn, order_id, current, new):
    """Change le statut SEULEMENT si la commande est encore dans l'état attendu (UPDATE conditionnel :
    deux clics simultanés ne peuvent pas passer deux fois la même étape). Renvoie la ligne, ou None."""
    return conn.execute("""UPDATE orders.orders SET status = %s WHERE id = %s AND status = %s
                           RETURNING id, customer_id""", (new, order_id, current)).fetchone()


def get(conn, order_id):
    order = conn.execute(f"""SELECT {ORDER_COLUMNS} FROM orders.orders o
                             JOIN orders.customers c ON c.id = o.customer_id
                             WHERE o.id = %s""", (order_id,)).fetchone()
    if order is None:
        return None
    order["items"] = conn.execute("""SELECT product_id, quantity, unit_price_cents FROM orders.order_items
                                     WHERE order_id = %s ORDER BY id""", (order_id,)).fetchall()
    return order


def product_order_count(conn, product_id):
    """Nombre de lignes de commande qui contiennent ce produit (index idx_items_product)."""
    return conn.execute("SELECT COUNT(*) AS n FROM orders.order_items WHERE product_id = %s",
                        (product_id,)).fetchone()["n"]


def recent(conn, status, limit):
    where, params = "", []
    if status:
        where, params = "WHERE o.status = %s", [status]
    return conn.execute(f"""SELECT o.id, c.name AS customer_name, o.status, o.total_cents, o.created_at
                            FROM orders.orders o JOIN orders.customers c ON c.id = o.customer_id
                            {where} ORDER BY o.created_at DESC LIMIT %s""", (*params, limit)).fetchall()
