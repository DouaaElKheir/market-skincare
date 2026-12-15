"""
Accès à PostgreSQL (schéma inventory). Le SEUL fichier qui écrit du SQL.
Chaque fonction reçoit une connexion ouverte : la transaction est gérée par l'appelant.
"""

STOCK_COLUMNS = """product_id, warehouse_id, quantity, reserved,
                   quantity - reserved AS available, reorder_level,
                   (quantity - reserved) <= reorder_level AS low_stock"""


class NotFound(Exception):
    pass


class InsufficientStock(Exception):
    pass


class InvalidState(Exception):
    pass


class WarehouseNotFound(Exception):
    pass


def get_stock(conn, product_id):
    return conn.execute(f"SELECT {STOCK_COLUMNS} FROM inventory.stock WHERE product_id = %s",
                        (product_id,)).fetchone()


def low_stock(conn, limit):
    return conn.execute(f"""SELECT {STOCK_COLUMNS} FROM inventory.stock
                            WHERE quantity - reserved <= reorder_level
                            ORDER BY quantity - reserved, product_id LIMIT %s""", (limit,)).fetchall()


def set_quantity(conn, product_id, quantity):
    row = conn.execute("SELECT reserved FROM inventory.stock WHERE product_id = %s FOR UPDATE",
                       (product_id,)).fetchone()
    if row is None:
        raise NotFound(product_id)
    if quantity < row["reserved"]:
        raise InvalidState(f"Impossible : {row['reserved']} unités sont déjà réservées")
    conn.execute("UPDATE inventory.stock SET quantity = %s WHERE product_id = %s", (quantity, product_id))
    return get_stock(conn, product_id)


def create_stock(conn, product_id, quantity, warehouse_id, reorder_level):
    """Crée la ligne de stock d'un nouveau produit. Renvoie (stock, déjà_existant) : idempotent.
    Sans entrepôt demandé, on prend le moins rempli (stock ÷ capacité)."""
    existing = get_stock(conn, product_id)
    if existing:
        return existing, True
    if warehouse_id is None:
        row = conn.execute("""SELECT w.id FROM inventory.warehouses w
                              LEFT JOIN inventory.stock s ON s.warehouse_id = w.id
                              GROUP BY w.id ORDER BY COALESCE(SUM(s.quantity), 0)::float / w.capacity_units, w.id
                              LIMIT 1""").fetchone()
        if row is None:
            raise WarehouseNotFound("aucun entrepôt")
        warehouse_id = row["id"]
    elif conn.execute("SELECT 1 FROM inventory.warehouses WHERE id = %s", (warehouse_id,)).fetchone() is None:
        raise WarehouseNotFound(warehouse_id)
    conn.execute("""INSERT INTO inventory.stock (product_id, warehouse_id, quantity, reorder_level)
                    VALUES (%s, %s, %s, %s)""", (product_id, warehouse_id, quantity, reorder_level))
    return get_stock(conn, product_id), False


def delete_stock(conn, product_id):
    """Supprime la ligne de stock d'un produit supprimé du catalogue. Refusé s'il a des réservations."""
    if conn.execute("SELECT 1 FROM inventory.reservations WHERE product_id = %s LIMIT 1", (product_id,)).fetchone():
        raise InvalidState(f"Produit {product_id} : des réservations existent, suppression refusée")
    if conn.execute("DELETE FROM inventory.stock WHERE product_id = %s RETURNING 1", (product_id,)).fetchone() is None:
        raise NotFound(product_id)


def warehouses(conn, alert_pct):
    rows = conn.execute("""
        SELECT w.id, w.name, w.capacity_units,
               COALESCE(SUM(s.quantity), 0)::int AS stored_units,
               ROUND(COALESCE(SUM(s.quantity), 0) * 100.0 / w.capacity_units, 1)::float AS fill_rate
        FROM inventory.warehouses w
        LEFT JOIN inventory.stock s ON s.warehouse_id = w.id
        GROUP BY w.id ORDER BY w.id""").fetchall()
    for r in rows:
        r["status"] = "saturation_proche" if r["fill_rate"] > alert_pct else "normal"
    return rows


def get_reservation(conn, order_id):
    rows = conn.execute("""SELECT product_id, quantity, status FROM inventory.reservations
                           WHERE order_id = %s ORDER BY product_id""", (order_id,)).fetchall()
    if not rows:
        return None
    return {"order_id": order_id, "status": rows[0]["status"],
            "items": [{"product_id": r["product_id"], "quantity": r["quantity"]} for r in rows]}


def reserve(conn, order_id, items):
    """Réserve toutes les lignes ou aucune. Renvoie (réservation, déjà_existante)."""
    existing = get_reservation(conn, order_id)
    if existing:                                   # idempotence : requête rejouée
        return existing, True

    # Regroupe les quantités si le même produit apparaît deux fois
    wanted = {}
    for it in items:
        wanted[it["product_id"]] = wanted.get(it["product_id"], 0) + it["quantity"]

    for product_id in sorted(wanted):              # ordre fixe => pas d'interblocage entre commandes
        row = conn.execute("""SELECT quantity - reserved AS available FROM inventory.stock
                              WHERE product_id = %s FOR UPDATE""", (product_id,)).fetchone()
        if row is None:
            raise NotFound(product_id)
        if row["available"] < wanted[product_id]:
            raise InsufficientStock(f"Produit {product_id} : {row['available']} disponible(s), "
                                    f"{wanted[product_id]} demandé(s)")

    for product_id, qty in wanted.items():
        conn.execute("UPDATE inventory.stock SET reserved = reserved + %s WHERE product_id = %s",
                     (qty, product_id))
        conn.execute("""INSERT INTO inventory.reservations (order_id, product_id, quantity)
                        VALUES (%s, %s, %s)""", (order_id, product_id, qty))
    return get_reservation(conn, order_id), False


def _finish(conn, order_id, new_status, stock_sql, params):
    resa = conn.execute("""SELECT product_id, quantity, status FROM inventory.reservations
                           WHERE order_id = %s FOR UPDATE""", (order_id,)).fetchall()
    if not resa:
        raise NotFound(order_id)
    status = resa[0]["status"]
    if status == new_status:                       # idempotence : déjà fait
        return get_reservation(conn, order_id)
    if status != "RESERVED":
        raise InvalidState(f"Réservation déjà {status}")
    for r in resa:
        conn.execute(stock_sql, params(r))
    conn.execute("UPDATE inventory.reservations SET status = %s WHERE order_id = %s", (new_status, order_id))
    return get_reservation(conn, order_id)


def confirm(conn, order_id):
    # Paiement accepté : le stock sort réellement (quantity et reserved diminuent)
    return _finish(conn, order_id, "CONFIRMED",
                   "UPDATE inventory.stock SET quantity = quantity - %s, reserved = reserved - %s WHERE product_id = %s",
                   lambda r: (r["quantity"], r["quantity"], r["product_id"]))


def release(conn, order_id):
    # Paiement refusé : on rend le stock (seul reserved diminue) — compensation de la Saga
    return _finish(conn, order_id, "RELEASED",
                   "UPDATE inventory.stock SET reserved = reserved - %s WHERE product_id = %s",
                   lambda r: (r["quantity"], r["product_id"]))
