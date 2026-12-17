"""read_table amb CSV re-desats per Excel."""

import pytest

from src.services.table_io import TableFormatError, read_table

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
