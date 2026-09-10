"""Tests for core.models — construction and JSON round-trip, no Gradio/pandas involved."""

from core.models import (
    AllowedValuesRule,
    ColumnMetadata,
    ColumnProfile,
    ColumnValidationRules,
    DataType,
    FileType,
    LengthRule,
    UniqueConstraint,
    ValidationProfile,
)


def _build_sample_profile() -> ValidationProfile:
    customer_id = ColumnProfile(
        metadata=ColumnMetadata(
            column_name="Customer_ID",
            data_type=DataType.STRING,
            max_length=10,
            min_length=10,
            avg_length=10.0,
            nullable=False,
            sample_values=["0001234567"],
            has_leading_zero=True,
            is_numeric=False,
        ),
        rules=ColumnValidationRules(
            mandatory=True,
            length=LengthRule(exact_length=10),
        ),
    )
    status = ColumnProfile(
        metadata=ColumnMetadata(
            column_name="Status",
            data_type=DataType.STRING,
            nullable=False,
            sample_values=["Open"],
        ),
        rules=ColumnValidationRules(
            mandatory=True,
            allowed_values=AllowedValuesRule(values=["Open", "Closed", "Pending"]),
        ),
    )
    return ValidationProfile(
        profile_name="Customer",
        version="1.0",
        description="Sample customer file profile",
        file_type=FileType.CSV,
        delimiter=",",
        header_exists=True,
        columns=[customer_id, status],
        unique_constraints=[UniqueConstraint(columns=["Customer_ID"])],
    )


def test_profile_constructs_with_expected_values():
    profile = _build_sample_profile()

    assert profile.profile_name == "Customer"
    assert profile.file_type == FileType.CSV
    assert len(profile.columns) == 2
    assert profile.columns[0].metadata.column_name == "Customer_ID"
    assert profile.columns[0].rules.mandatory is True
    assert profile.unique_constraints[0].columns == ["Customer_ID"]


def test_profile_round_trips_through_json():
    profile = _build_sample_profile()

    json_text = profile.model_dump_json()
    restored = ValidationProfile.model_validate_json(json_text)

    assert restored == profile
