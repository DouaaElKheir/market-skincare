"""Prévision de rupture de stock : rythme de vente lissé, jours restants, niveau de risque."""
import math
from datetime import date, timedelta

from lake import config, consumption

D = date(2026, 12, 4)      # dernière commande connue : la fenêtre de 28 jours est ancrée là
FACT = "product_id int, order_date date, quantity int, is_paid boolean"
STOCK = "product_id int, warehouse_id int, quantity int, reserved int"


def expected_rate(sales):
    """Le même calcul que le lac, écrit à la main : somme(ventes x 0,5^(âge/7)) ÷ somme des poids des 28 jours."""
    half, window = config.FORECAST_HALF_LIFE_DAYS, config.FORECAST_WINDOW_DAYS
    total = sum(0.5 ** (a / half) for a in range(window))
    return sum(q * 0.5 ** (age / half) for age, q in sales) / total


def test_prevision_de_rupture(spark):
    fact = spark.createDataFrame([
        (1, D, 6, True), (1, D - timedelta(days=7), 7, True),        # produit 1 : 6 ventes aujourd'hui, 7 il y a 7 jours
        (2, D, 1, True),                                              # produit 2 : vend, mais n'a plus de stock
        (3, D, 50, False),                                            # produit 3 : commande non payée -> ignorée
        (4, D - timedelta(days=40), 9, True),                         # produit 4 : vente hors fenêtre -> ignorée
        (5, D, 1, True)], FACT)                                       # produit 5 : vend très peu, gros stock
    stock = spark.createDataFrame([(1, 1, 8, 3), (2, 2, 0, 0), (3, 1, 20, 0), (4, 1, 20, 0), (5, 3, 10000, 0)], STOCK)

    rows = {r.product_id: r for r in consumption.stockout_forecast(fact, stock).collect()}

    rate1 = expected_rate([(0, 6), (7, 7)])
    assert abs(rows[1].daily_rate - rate1) < 1e-3
    assert rows[1].available == 5                                     # 8 en stock - 3 réservés
    assert rows[1].days_left == round(5 / rate1, 1)
    assert rows[1].stockout_date == D + timedelta(days=math.ceil(rows[1].days_left))
    assert rows[1].as_of == D

    assert (rows[2].days_left, rows[2].risk) == (0.0, "CRITIQUE")      # déjà vide et ça se vend
    assert (rows[3].daily_rate, rows[3].days_left, rows[3].risk) == (0.0, None, "SANS_VENTE")
    assert (rows[4].days_left, rows[4].risk) == (None, "SANS_VENTE")
    assert rows[5].risk == "OK" and rows[5].days_left > config.RISK_MEDIUM_DAYS


def test_niveaux_de_risque(spark):
    # 1 vente par jour pendant 28 jours : rythme proche de 1 par jour, donc jours restants ~ stock disponible
    fact = spark.createDataFrame([(1, D - timedelta(days=a), 1, True) for a in range(28)], FACT)
    stock = spark.createDataFrame([(1, 1, 2, 0), (2, 1, 6, 0), (3, 1, 12, 0), (4, 1, 500, 0)], STOCK)
    sales_2 = [(a, 1) for a in range(28)]
    assert abs(expected_rate(sales_2) - 1.0) < 1e-9                    # 1 par jour exactement
    risk = {r.product_id: r.risk for r in consumption.stockout_forecast(fact.union(
        spark.createDataFrame([(p, D - timedelta(days=a), 1, True) for p in (2, 3, 4) for a in range(28)], FACT)), stock).collect()}
    assert risk == {1: "CRITIQUE", 2: "ELEVE", 3: "MOYEN", 4: "OK"}    # 2 j, 6 j, 12 j, 500 j


def test_sans_aucune_vente_ne_plante_pas(spark):
    fact = spark.createDataFrame([], FACT)
    stock = spark.createDataFrame([(1, 1, 10, 0)], STOCK)
    r = consumption.stockout_forecast(fact, stock).first()
    assert r.risk == "SANS_VENTE" and r.days_left is None
