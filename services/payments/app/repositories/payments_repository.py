"""Accès à PostgreSQL (schéma payments). Le SEUL fichier qui écrit du SQL."""


class AmountMismatch(Exception):
    pass


def _with_reason(row, max_cents):
    """Ajoute le motif du refus. Il n'est pas stocké : il se déduit de la règle du plafond."""
    if row is None:
        return None
    if row["status"] == "ACCEPTED":
        row["reason"] = None
    elif row["amount_cents"] > max_cents:
        row["reason"] = "AMOUNT_OVER_LIMIT"          # refusé car au-dessus de 200 €
    else:
        row["reason"] = "PAYMENT_DECLINED"           # refusé pour une autre raison (ex. données historiques)
    return row


def get(conn, order_id, max_cents):
    row = conn.execute("""SELECT id, order_id, amount_cents, status, created_at
                          FROM payments.payments WHERE order_id = %s""", (order_id,)).fetchone()
    return _with_reason(row, max_cents)


def pay(conn, order_id, amount_cents, max_cents):
    """Traite le paiement. Renvoie (paiement, déjà_existant)."""
    status = "REFUSED" if amount_cents > max_cents else "ACCEPTED"

    # ON CONFLICT DO NOTHING : si un paiement existe déjà pour cette commande (UNIQUE order_id),
    # l'INSERT ne fait rien au lieu de planter -> idempotence, même si deux requêtes arrivent en même temps
    inserted = conn.execute("""INSERT INTO payments.payments (order_id, amount_cents, status)
                               VALUES (%s, %s, %s)
                               ON CONFLICT (order_id) DO NOTHING
                               RETURNING id""", (order_id, amount_cents, status)).fetchone()

    existing = get(conn, order_id, max_cents)
    if inserted is None and existing["amount_cents"] != amount_cents:
        raise AmountMismatch(f"La commande {order_id} a déjà un paiement de {existing['amount_cents']} centimes")
    return existing, inserted is None


def summary(conn):
    row = conn.execute("""
        SELECT COUNT(*) FILTER (WHERE status = 'ACCEPTED')                         AS accepted,
               COUNT(*) FILTER (WHERE status = 'REFUSED')                          AS refused,
               COALESCE(SUM(amount_cents) FILTER (WHERE status = 'ACCEPTED'), 0)::bigint AS revenue_cents
        FROM payments.payments""").fetchone()
    total = row["accepted"] + row["refused"]
    row["failure_rate_pct"] = round(row["refused"] * 100 / total, 1) if total else 0.0
    return row
