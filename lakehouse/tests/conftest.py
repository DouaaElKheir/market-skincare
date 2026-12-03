import os
import sys
from pathlib import Path

import pytest

# Tests : un dossier local au lieu de MinIO, Parquet au lieu de Delta (pas besoin de télécharger les jars)
os.environ.setdefault("LAKE_FORMAT", "parquet")
os.environ.setdefault("LAKE_PSEUDO_KEY", "cle-de-test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="session")
def spark():
    from pyspark.sql import SparkSession
    s = (SparkSession.builder.master("local[2]").appName("tests")
         .config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "2")
         .config("spark.sql.sources.partitionOverwriteMode", "dynamic")
         .config("spark.ui.enabled", "false").getOrCreate())
    s.sparkContext.setLogLevel("ERROR")
    yield s
    s.stop()


@pytest.fixture
def lake(tmp_path, monkeypatch):
    from lake import config
    monkeypatch.setattr(config, "LAKE_ROOT", str(tmp_path / "lake"))
    return tmp_path / "lake"
