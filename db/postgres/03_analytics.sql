-- =====================================================================
-- Schéma analytics (volet 4) : résultats calculés en temps réel par Spark Streaming,
-- lus par le service Analytics pour l'onglet « Vue d'ensemble ».
-- Spark est le seul à écrire ; les écritures sont des UPSERT idempotentes (exactly-once côté résultat).
-- =====================================================================
CREATE SCHEMA analytics AUTHORIZATION analytics_svc;
SET ROLE analytics_svc;

-- Chiffres des commandes par fenêtre de 30 secondes
CREATE TABLE analytics.kpi_window (
    window_start      TIMESTAMPTZ PRIMARY KEY,
    window_end        TIMESTAMPTZ NOT NULL,
    orders_total      INTEGER NOT NULL DEFAULT 0,
    orders_paid       INTEGER NOT NULL DEFAULT 0,
    orders_failed     INTEGER NOT NULL DEFAULT 0,
    orders_cancelled  INTEGER NOT NULL DEFAULT 0,
    revenue_cents     BIGINT  NOT NULL DEFAULT 0,      -- somme des commandes PAID
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Navigation par fenêtre de 30 secondes
CREATE TABLE analytics.clicks_window (
    window_start  TIMESTAMPTZ PRIMARY KEY,
    window_end    TIMESTAMPTZ NOT NULL,
    views         INTEGER NOT NULL DEFAULT 0,
    add_to_cart   INTEGER NOT NULL DEFAULT 0,
    checkouts     INTEGER NOT NULL DEFAULT 0,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Paniers abandonnés (session terminée avec un panier mais sans paiement)
CREATE TABLE analytics.abandoned_carts (
    session_id        TEXT PRIMARY KEY,
    customer_id       INTEGER NOT NULL,
    cart_value_cents  INTEGER NOT NULL,
    session_start     TIMESTAMPTZ NOT NULL,
    session_end       TIMESTAMPTZ NOT NULL
);

-- Alertes temps réel. alert_key unique : la même alerte n'est jamais enregistrée deux fois.
CREATE TABLE analytics.alerts (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert_key   TEXT NOT NULL UNIQUE,
    type        TEXT NOT NULL CHECK (type IN ('STOCK_LOW', 'ORDER_PEAK', 'PAYMENT_FAILURE_SPIKE', 'ABANDONED_CART')),
    severity    TEXT NOT NULL CHECK (severity IN ('critical', 'warning', 'info')),
    message     TEXT NOT NULL,
    details     JSONB NOT NULL DEFAULT '{}',
    event_time  TIMESTAMPTZ NOT NULL,                  -- quand le fait s'est produit
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()     -- quand Spark l'a détecté (latence = différence)
);
CREATE INDEX idx_alerts_recent ON analytics.alerts (created_at DESC);
CREATE INDEX idx_kpi_recent ON analytics.kpi_window (window_start DESC);

RESET ROLE;
