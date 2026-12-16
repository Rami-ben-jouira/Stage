import pandas as pd
import pytest

from smartbi import etl
from fixtures import sample_data
from smartbi.database import AccessDatabase, SQLiteDatabase, access_available


@pytest.fixture(autouse=True)
def own_settings(tmp_path, monkeypatch):
    """The tests never read or change the settings of the real application (language, recipients...)."""
    from smartbi import config

    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")


@pytest.fixture
def pfe_df() -> pd.DataFrame:
    return sample_data.make_pfe_example()


@pytest.fixture
def pfe_long(pfe_df) -> pd.DataFrame:
    cols = etl.detect_period_columns(pfe_df, 2025)
    cleaned, _ = etl.clean(pfe_df, etl.CleaningOptions(unpivot_periods=True, period_columns=cols,
                                                       period_year=2025, value_name="Units_Sold"))
    return cleaned


@pytest.fixture(scope="session")
def sales_df() -> pd.DataFrame:
    return sample_data.make_sales()


BACKENDS = ["sqlite"] + (["access"] if access_available() else [])


@pytest.fixture(params=BACKENDS)
def db(request, tmp_path):
    if request.param == "access":
        database = AccessDatabase(tmp_path / "test.accdb")
    else:
        database = SQLiteDatabase(tmp_path / "test.sqlite")
    database.init_schema()
    return database
