"""Tests for core.schema_readers — dispatch + delimited/fixed-width readers, headless."""

from pathlib import Path

import pytest

from core.models import DataType
from core.schema_readers import (
    DelimitedSchemaReader,
    FixedWidthSchemaReader,
    HeaderNotFoundError,
    LowConfidenceHeaderError,
    SasSchemaReader,
    SchemaReadError,
    SchemaReader,
    read_partner_schema,
)

DELIMITED_SAMPLE = Path(__file__).resolve().parent.parent / "sample_files" / "customers_sample.csv"
FIXED_WIDTH_SAMPLE = (
    Path(__file__).resolve().parent.parent / "sample_files" / "customers_fixed_width_sample.txt"
)


def test_read_partner_schema_delimited():
    snapshot, detection = read_partner_schema(
        DELIMITED_SAMPLE,
        market="US",
        partner_code="k031",
        et="UNP",
        captured_yymm="2610",
        file_format="delimited",
    )

    assert snapshot.market == "US"
    assert snapshot.partner_code == "k031"
    assert snapshot.et == "UNP"
    assert snapshot.captured_yymm == "2610"
    assert snapshot.file_format == "delimited"
    assert snapshot.preamble_line_count == 0  # header on line 0, cold-start fallback
    assert detection.outcome.value == "OK"
    assert [c.name for c in snapshot.columns] == [
        "Customer_ID",
        "Name",
        "DOB",
        "Status",
        "Amount",
        "Active",
    ]
    assert [c.order for c in snapshot.columns] == [0, 1, 2, 3, 4, 5]
    customer_id_column = snapshot.columns[0]
    assert customer_id_column.data_type == DataType.STRING  # leading-zero ID stays a string


def test_read_partner_schema_fixed_width():
    snapshot, detection = read_partner_schema(
        FIXED_WIDTH_SAMPLE,
        market="US",
        partner_code="k031",
        et="UNP",
        captured_yymm="2610",
        file_format="fixed_width",
    )

    assert [c.name for c in snapshot.columns] == ["ID", "NAME", "STATUS"]
    assert snapshot.file_format == "fixed_width"
    assert detection.outcome.value == "OK"


def test_read_partner_schema_sas_not_implemented():
    with pytest.raises(NotImplementedError):
        read_partner_schema(
            Path("irrelevant.sas7bdat"),
            market="US",
            partner_code="k031",
            et="UNP",
            captured_yymm="2610",
            file_format="sas7bdat",
        )


def test_read_partner_schema_unknown_format_raises():
    with pytest.raises(SchemaReadError):
        read_partner_schema(
            DELIMITED_SAMPLE,
            market="US",
            partner_code="k031",
            et="UNP",
            captured_yymm="2610",
            file_format="xml",
        )


def test_read_partner_schema_unreadable_file_raises_schema_read_error(tmp_path):
    missing = tmp_path / "does_not_exist.csv"
    with pytest.raises(SchemaReadError):
        read_partner_schema(
            missing,
            market="US",
            partner_code="k031",
            et="UNP",
            captured_yymm="2610",
            file_format="delimited",
        )


@pytest.mark.parametrize(
    "reader_cls", [DelimitedSchemaReader, FixedWidthSchemaReader, SasSchemaReader]
)
def test_every_concrete_reader_implements_the_schema_reader_interface(reader_cls):
    assert issubclass(reader_cls, SchemaReader)
    assert isinstance(reader_cls(), SchemaReader)


def test_schema_reader_cannot_be_instantiated_directly():
    with pytest.raises(TypeError):
        SchemaReader()  # abstract — a format must implement .read()


def test_delimited_schema_reader_used_directly():
    columns = DelimitedSchemaReader().read(DELIMITED_SAMPLE)
    assert [c.name for c in columns][:2] == ["Customer_ID", "Name"]


def test_read_partner_schema_raises_header_not_found_on_genuine_column_change(tmp_path):
    unrelated = tmp_path / "unrelated.csv"
    unrelated.write_text("Foo,Bar,Baz,Qux\nzz,yy,xx,ww\n", encoding="utf-8")

    with pytest.raises(HeaderNotFoundError) as exc_info:
        read_partner_schema(
            unrelated,
            market="US",
            partner_code="k031",
            et="UNP",
            captured_yymm="2610",
            file_format="delimited",
            baseline_tokens=["Order_ID", "Customer_Name", "Amount"],
            baseline_header_line_index=0,
        )
    assert exc_info.value.result.outcome.value == "SCHEMA_MISMATCH"


def test_read_partner_schema_raises_low_confidence_on_ambiguous_cold_start(tmp_path):
    ambiguous = tmp_path / "ambiguous.csv"
    ambiguous.write_text(
        "Region,Report,Note\n"
        "Order,Customer,Amount\n"
        "Order_ID,Customer_ID,Amount\n"
        "Alpha,Beta,Gamma\n"
        "Delta,Epsilon,Zeta\n",
        encoding="utf-8",
    )

    with pytest.raises(LowConfidenceHeaderError) as exc_info:
        read_partner_schema(
            ambiguous,
            market="US",
            partner_code="k031",
            et="UNP",
            captured_yymm="2610",
            file_format="delimited",
        )
    assert exc_info.value.result.outcome.value == "LOW_CONFIDENCE_STOP"
    assert len(exc_info.value.result.candidate_lines) >= 2
