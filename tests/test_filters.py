"""The named file filters used by filter_local(additional_filters=...)."""

import os
from datetime import datetime
from pathlib import Path

import pytest

from oeleo.filters import additional_filtering, base_filter, relative_posix


@pytest.fixture
def tree(tmp_path):
    files = [
        "2024_run1.csv",
        "2024_run2.csv",
        "2023_old.csv",
        "notes.txt",
        "exp_1/data.csv",
        "exp_2/data.csv",
    ]
    for name in files:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(name)
    return tmp_path


def _names(paths, base):
    return sorted(relative_posix(p, base) for p in paths)


@pytest.mark.parametrize(
    "filters, expected",
    [
        ([("startswith", "2024")], ["2024_run1.csv", "2024_run2.csv"]),
        ([("startswith", ["2023", "2024_run2"])], ["2023_old.csv", "2024_run2.csv"]),
        ([("contains", "run")], ["2024_run1.csv", "2024_run2.csv"]),
        ([("not_contains", ["run"])], ["2023_old.csv"]),
        ([("excluded", ["2023_old.csv"])], ["2024_run1.csv", "2024_run2.csv"]),
        ([("callable", lambda n: n.endswith("1.csv"))], ["2024_run1.csv"]),
        (
            [("startswith", "2024"), ("contains", "2")],
            ["2024_run1.csv", "2024_run2.csv"],
        ),
        ([("startswith", "2024"), ("not_contains", "1")], ["2024_run2.csv"]),
    ],
)
def test_name_filters(tree, filters, expected):
    files = base_filter(tree, ".csv", additional_filters=filters)
    assert _names(files, tree) == expected


def test_date_filters(tree):
    old, new = tree / "2023_old.csv", tree / "2024_run1.csv"
    os.utime(old, (datetime(2023, 1, 1).timestamp(),) * 2)
    os.utime(new, (datetime(2024, 6, 1).timestamp(),) * 2)
    files = [old, new]

    after_2024 = additional_filtering(files, [("not_before", datetime(2024, 1, 1))])
    before_2024 = additional_filtering(files, [("not_after", datetime(2024, 1, 1))])

    assert list(after_2024) == [new]
    assert list(before_2024) == [old]


def test_several_extensions(tree):
    files = base_filter(tree, [".csv", ".txt"])
    assert "notes.txt" in _names(files, tree)
    assert "2023_old.csv" in _names(files, tree)


@pytest.mark.parametrize(
    "filters, expected",
    [
        ([("path_contains", "exp_1/")], ["exp_1/data.csv"]),
        ([("path_not_contains", "exp_1/")], ["exp_2/data.csv"]),
        ([("path_startswith", ["exp_2"])], ["exp_2/data.csv"]),
        ([("path_glob", "exp_*/data.csv")], ["exp_1/data.csv", "exp_2/data.csv"]),
    ],
)
def test_path_filters_use_the_path_below_the_source_folder(tree, filters, expected):
    files = tree.rglob("exp_*/*.csv")
    assert _names(additional_filtering(files, filters, base=tree), tree) == expected


def test_relative_posix_outside_base_gives_full_path():
    assert relative_posix(Path("/a/b/c.txt"), Path("/x")) == "/a/b/c.txt"
    assert relative_posix("/a/b/c.txt") == "/a/b/c.txt"
