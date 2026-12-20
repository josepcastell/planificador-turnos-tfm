"""read_table amb CSV re-desats per Excel."""

import pandas as pd
import pytest

from src.services.table_io import TableFormatError, csv_misread, read_table

COLS = ["professional_id", "slot_id", "allowed"]


@pytest.mark.parametrize("content", [b"\xef\xbb\xbf", b"\r\n", b"\xef\xbb\xbf\r\n"])
def test_a_file_without_header_is_an_empty_table(tmp_path, content):
    # Un full buit desat amb Excel com a «CSV UTF-8» només té el BOM: abans
    # sortia una traça (EmptyDataError) a cada arrencada.
    p = tmp_path / "eligibility.csv"
    p.write_bytes(content)
    df = read_table(p, COLS)
    assert df.empty and list(df.columns) == COLS


def test_a_file_with_other_columns_is_still_an_error(tmp_path):
    p = tmp_path / "eligibility.csv"
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(TableFormatError):
        read_table(p, COLS)


def test_numeric_and_na_identifiers_are_kept_as_written(tmp_path):
    # pandas llegeix «007» com a 7 i «NA» com a buit: en tornar-ho a desar,
    # l'editor escrivia «7» i el facultatiu deixava de coincidir.
    p = tmp_path / "eligibility.csv"
    p.write_text("professional_id,slot_id,allowed\n007,NA,1\n012,TIPUS_A_1,0\n,X,1\n",
                 encoding="utf-8")
    df = read_table(p, COLS)
    assert df["professional_id"].tolist()[:2] == ["007", "012"]
    assert pd.isna(df["professional_id"].iloc[2])
    assert df["slot_id"].tolist() == ["NA", "TIPUS_A_1", "X"]
    assert df["allowed"].tolist() == [1, 0, 1]


@pytest.mark.parametrize("value, read_as", [
    ("FA", None), ("F007", None), ("TIPUS_A_1", None), ("NONE", None),
    ("007", "7"), ("12", "12"), ("1E3", "1000.0"), ("NA", "buit"), ("TRUE", "True"),
])
def test_csv_misread(value, read_as):
    assert csv_misread(value) == read_as
