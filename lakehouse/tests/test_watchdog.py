"""Garde-fou du pipeline : un tour bloqué est arrêté (avec ses sous-processus), un tour normal ne l'est pas."""
import subprocess
import sys
import time

from lake.pipeline import run_guarded


def test_un_tour_normal_renvoie_son_code():
    assert run_guarded(30, [sys.executable, "-c", "import sys; sys.exit(3)"]) == 3


def test_un_tour_bloque_est_arrete_avec_ses_enfants():
    # le « tour » lance lui-même un sous-processus bloqué (comme Python lance la JVM de Spark)
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, \"-c\", \"import time; time.sleep(60)\"]); time.sleep(60)"
    t0 = time.time()
    assert run_guarded(1, [sys.executable, "-c", code]) == -1
    assert time.time() - t0 < 10
