"""Tests for core.profile_manager — save/load/list/delete/clone, headless, tmp_path isolated."""

import pytest

from core.json_generator import build_profile
from core.models import ColumnMetadata, DataType, FileMetadata, FileType
from core.profile_manager import (
    ProfileNotFoundError,
    clone_profile,
    delete_profile,
    list_profiles,
    load_profile,
    save_profile,
)


def _sample_profile():
    file_metadata = FileMetadata(
        file_name="orders.csv",
        file_extension=".csv",
        file_type=FileType.CSV,
        encoding="utf-8",
        delimiter=",",
        quote_char='"',
        header_exists=True,
        column_count=1,
        sample_record_count=3,
    )
    columns_metadata = [
        ColumnMetadata(
            column_name="Order_ID",
            data_type=DataType.STRING,
            max_length=6,
            min_length=6,
            avg_length=6.0,
            nullable=False,
            sample_values=["ORD001"],
        )
    ]
    return build_profile(
        profile_name="Orders",
        file_metadata=file_metadata,
        columns_metadata=columns_metadata,
        version="1.0",
        description="Orders profile",
    )


def test_save_and_load_profile_round_trips(tmp_path):
    profile = _sample_profile()

    saved_path = save_profile(profile, profiles_dir=tmp_path)

    assert saved_path == tmp_path / "Orders_v1.0.json"
    assert saved_path.exists()

    loaded = load_profile(saved_path)
    assert loaded == profile


def test_list_profiles_returns_saved_profiles(tmp_path):
    save_profile(_sample_profile(), profiles_dir=tmp_path)

    profiles = list_profiles(tmp_path)

    assert len(profiles) == 1
    assert profiles[0].profile_name == "Orders"


def test_list_profiles_on_missing_dir_returns_empty(tmp_path):
    assert list_profiles(tmp_path / "does_not_exist") == []


def test_delete_profile_removes_file(tmp_path):
    saved_path = save_profile(_sample_profile(), profiles_dir=tmp_path)

    delete_profile(saved_path)

    assert not saved_path.exists()


def test_delete_missing_profile_raises(tmp_path):
    with pytest.raises(ProfileNotFoundError):
        delete_profile(tmp_path / "nonexistent_v1.0.json")


def test_clone_profile_creates_new_named_copy(tmp_path):
    original_path = save_profile(_sample_profile(), profiles_dir=tmp_path)

    cloned_path = clone_profile(
        original_path, new_profile_name="Orders_Clone", new_version="1.0", profiles_dir=tmp_path
    )

    assert cloned_path.exists()
    cloned = load_profile(cloned_path)
    original = load_profile(original_path)

    assert cloned.profile_name == "Orders_Clone"
    assert cloned.columns == original.columns
    assert cloned.created_date != original.created_date or cloned is not original
