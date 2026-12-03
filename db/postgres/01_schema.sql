-- =====================================================================
-- Market Skincare — PostgreSQL (volet 1)
-- Aligné sur le modèle du prof (Market.pptx, slide 4) + ajouts justifiés :
--   * partitionnement de orders par mois      (exigé : « découpez les grosses tables »)
--   * table reservations + colonne reserved   (pattern Saga)
--   * idempotency_key / UNIQUE(order_id)      (idempotence)
--   * skin_type / city sur customers          (thème skincare)
-- Règles : prix en centimes, pas de FK entre services (product_id / order_id vérifiés par le code)
-- =====================================================================

REVOKE ALL ON SCHEMA public FROM PUBLIC;

CREATE SCHEMA orders    AUTHORIZATION orders_svc;
CREATE SCHEMA inventory AUTHORIZATION inventory_svc;
CREATE SCHEMA payments  AUTHORIZATION payments_svc;
CREATE SCHEMA auth      AUTHORIZATION auth_svc;

-- =====================================================================
-- schéma orders — service Commandes
-- =====================================================================
SET ROLE orders_svc;

CREATE TABLE orders.customers (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL UNIQUE,
    skin_type   TEXT CHECK (skin_type IN ('normal','dry','oily','combination')),  -- ajout skincare
    city        TEXT,                                                              -- ajout skincare
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE orders.orders (
    id              SERIAL,
    customer_id     INTEGER NOT NULL REFERENCES orders.customers(id),
    status          TEXT NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING','PAID','PREPARING','PAYMENT_FAILED','DELIVERED','CANCELLED')),
    total_cents     INTEGER NOT NULL CHECK (total_cents >= 0),
    idempotency_key UUID NOT NULL,                       -- ajout : idempotence
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (id, created_at),                        -- la date est dans la PK car table partitionnée
    UNIQUE (idempotency_key, created_at)
) PARTITION BY RANGE (created_at);

CREATE TABLE orders.orders_2026_11 PARTITION OF orders.orders FOR VALUES FROM ('2026-11-01') TO ('2026-12-01');
CREATE TABLE orders.orders_2026_12 PARTITION OF orders.orders FOR VALUES FROM ('2026-12-01') TO ('2027-01-01');
CREATE TABLE orders.orders_2027_01 PARTITION OF orders.orders FOR VALUES FROM ('2027-01-01') TO ('2027-02-01');
CREATE TABLE orders.orders_default PARTITION OF orders.orders DEFAULT;

CREATE TABLE orders.order_items (
    id                SERIAL PRIMARY KEY,
    order_id          INTEGER NOT NULL,
    order_created_at  TIMESTAMPTZ NOT NULL,              -- nécessaire pour la FK vers la table partitionnée
    product_id        INTEGER NOT NULL,                  -- réf. applicative vers MongoDB (pas de FK)
    quantity          INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_cents  INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    FOREIGN KEY (order_id, order_created_at) REFERENCES orders.orders(id, created_at) ON DELETE CASCADE
);

CREATE INDEX idx_orders_customer ON orders.orders (customer_id);
CREATE INDEX idx_orders_status   ON orders.orders (status, created_at DESC);
CREATE INDEX idx_items_order     ON orders.order_items (order_id);
CREATE INDEX idx_items_product   ON orders.order_items (product_id);

RESET ROLE;

-- =====================================================================
-- schéma inventory — service Stock
-- =====================================================================
SET ROLE inventory_svc;

CREATE TABLE inventory.warehouses (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    capacity_units  INTEGER NOT NULL CHECK (capacity_units > 0)   -- remplissage = stock / capacité
);

CREATE TABLE inventory.stock (
    product_id    INTEGER PRIMARY KEY,                   -- réf. applicative vers MongoDB
    warehouse_id  INTEGER NOT NULL REFERENCES inventory.warehouses(id),
    quantity      INTEGER NOT NULL CHECK (quantity >= 0),
    reserved      INTEGER NOT NULL DEFAULT 0 CHECK (reserved >= 0),   -- ajout : Saga
    reorder_level INTEGER NOT NULL DEFAULT 10,                        -- ajout : seuil d'alerte rupture
    CHECK (reserved <= quantity)
);

-- Ajout : réservations pour la Saga (RESERVED -> CONFIRMED ou RELEASED)
CREATE TABLE inventory.reservations (
    id          SERIAL PRIMARY KEY,
    order_id    INTEGER NOT NULL,                        -- réf. applicative vers orders
    product_id  INTEGER NOT NULL REFERENCES inventory.stock(product_id),
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    status      TEXT NOT NULL DEFAULT 'RESERVED' CHECK (status IN ('RESERVED','CONFIRMED','RELEASED')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (order_id, product_id)                        -- idempotence
);

CREATE INDEX idx_stock_warehouse ON inventory.stock (warehouse_id);
CREATE INDEX idx_stock_low       ON inventory.stock (product_id) WHERE quantity - reserved <= reorder_level;
CREATE INDEX idx_resa_order      ON inventory.reservations (order_id);

RESET ROLE;

-- =====================================================================
-- schéma payments — service Paiement
-- =====================================================================
SET ROLE payments_svc;

CREATE TABLE payments.payments (
    id            SERIAL PRIMARY KEY,
    order_id      INTEGER NOT NULL UNIQUE,               -- réf. applicative ; UNIQUE = idempotence
    amount_cents  INTEGER NOT NULL CHECK (amount_cents > 0),
    status        TEXT NOT NULL CHECK (status IN ('ACCEPTED','REFUSED')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_payments_status ON payments.payments (status, created_at DESC);

RESET ROLE;

-- =====================================================================
-- schéma auth — service Auth (bonus). Utilisateurs = équipe Market (≠ clients)
-- =====================================================================
SET ROLE auth_svc;

CREATE TABLE auth.users (
    id             SERIAL PRIMARY KEY,
    email          TEXT NOT NULL UNIQUE,
    password_hash  TEXT NOT NULL,                        -- bcrypt, jamais en clair
    is_active      BOOLEAN NOT NULL DEFAULT true,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE auth.roles (
    id           SERIAL PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE,
    description  TEXT
);

CREATE TABLE auth.user_roles (
    user_id  INTEGER NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    role_id  INTEGER NOT NULL REFERENCES auth.roles(id),
    PRIMARY KEY (user_id, role_id)
);

INSERT INTO auth.roles (name, description) VALUES
  ('admin',           'Tout lire et tout écrire, gérer les utilisateurs'),
  ('catalog_manager', 'Créer et modifier les produits et les prix'),
  ('analyst',         'Lecture seule : commandes, catalogue, stocks, chiffres'),
  ('logistics',       'Lire les commandes, mettre à jour stocks et entrepôts'),
  ('service_account', 'Compte technique entre services');

RESET ROLE;