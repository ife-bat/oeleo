import fnmatch
import logging
from datetime import datetime
from functools import partial
import os
from pathlib import Path
from typing import Any, Generator, Iterable, Union, Callable, List

log = logging.getLogger("oeleo")


def filter_on_startswith(path: Union[Path, str], value: Union[str, List[str]]):
    n = os.path.basename(path)
    v = value if isinstance(value, list) else [value]
    return any(n.startswith(vv) for vv in v)


def filter_on_contains(path: Union[Path, str], value: Union[str, List[str]]):
    n = os.path.basename(path)
    v = value if isinstance(value, list) else [value]
    return any(vv in n for vv in v)


def filter_on_not_contains(path: Union[Path, str], value: Union[str, List[str]]):
    n = os.path.basename(path)
    v = value if isinstance(value, list) else [value]
    return not any(vv in n for vv in v)


def filter_on_excluded(path: Union[Path, str], value: List[str]):
    n = os.path.basename(path)
    return not any(v == n for v in value)


def filter_on_callable(path: Union[Path, str], f: Callable):
    return f(os.path.basename(path))


def filter_on_not_before(path: Union[Path, str], value: datetime):
    st = os.stat(path)
    sdt = datetime.fromtimestamp(st.st_mtime)
    if sdt >= value:
        return True
    else:
        return False


def filter_on_not_after(path: Union[Path, str], value: datetime):
    st = os.stat(path)
    sdt = datetime.fromtimestamp(st.st_mtime)
    if sdt <= value:
        return True
    else:
        return False


def relative_posix(path: Union[Path, str], base: Union[Path, str, None] = None) -> str:
    """Path relative to ``base`` in POSIX form, or the full POSIX path if not below it."""
    path = Path(path)
    if base is not None:
        try:
            return path.relative_to(base).as_posix()
        except ValueError:
            pass
    return path.as_posix()


def filter_on_path_contains(path, value, base=None):
    """Keep files whose relative path contains any of the values (e.g. 'exp_12/')."""
    rel = relative_posix(path, base)
    v = value if isinstance(value, list) else [value]
    return any(vv in rel for vv in v)


def filter_on_path_not_contains(path, value, base=None):
    rel = relative_posix(path, base)
    v = value if isinstance(value, list) else [value]
    return not any(vv in rel for vv in v)


def filter_on_path_startswith(path, value, base=None):
    """Keep files whose relative path starts with any of the values (e.g. '2024/')."""
    rel = relative_posix(path, base)
    v = value if isinstance(value, list) else [value]
    return any(rel.startswith(vv) for vv in v)


def filter_on_path_glob(path, value, base=None):
    """Keep files whose relative path matches any glob pattern (e.g. 'exp_*/data.csv')."""
    rel = relative_posix(path, base)
    v = value if isinstance(value, list) else [value]
    return any(fnmatch.fnmatchcase(rel, vv) for vv in v)


# Filters that look at the path relative to the source folder (need ``base``).
PATH_FILTERS = {
    "path_contains": filter_on_path_contains,
    "path_not_contains": filter_on_path_not_contains,
    "path_startswith": filter_on_path_startswith,
    "path_glob": filter_on_path_glob,
}

FILTERS = {
    "startswith": filter_on_startswith,
    "contains": filter_on_contains,
    "not_contains": filter_on_not_contains,
    "excluded": filter_on_excluded,
    "callable": filter_on_callable,
    "not_before": filter_on_not_before,
    "not_after": filter_on_not_after,
    **PATH_FILTERS,
}

FilterFunction = Any
FilterTuple = Any  # tuple[str, FilterFunction] for py3.10


def base_filter(
    path: Path,
    extension: str = None,
    additional_filters: Iterable[FilterTuple] = None,
    base_filter_func: Any = None,
) -> Union[Generator[Path, None, None], Iterable[Path]]:
    """Simple directory content filter - cannot be used for ssh"""

    if base_filter_func is None:
        base_filter_func = path.glob
    if isinstance(extension, list):
        file_list = []
        for ext in extension:
            file_list.extend(list(base_filter_func(f"*{ext}")))
    else:
        file_list = base_filter_func(f"*{extension}")

    if additional_filters is not None:
        file_list = additional_filtering(file_list, additional_filters)

    return file_list


def additional_filtering(
    file_list: Iterable[Union[Path, str]],
    additional_filters: Iterable[FilterTuple] = None,
    base: Union[Path, str, None] = None,
) -> Iterable:
    """Apply named filters. ``base`` is the source folder, used by the path_* filters."""
    for filter_name, filter_val in additional_filters:
        filter_func = FILTERS[filter_name]
        if filter_name in PATH_FILTERS:
            func = partial(filter_func, value=filter_val, base=base)
        else:
            func = partial(filter_func, value=filter_val)
        file_list = filter(func, file_list)
    return file_list


def main():
    directory = Path("../check/from").resolve()
    not_before = datetime(year=2022, month=5, day=1, hour=1, minute=0, second=0)
    not_after = datetime(year=2023, month=8, day=4, hour=1, minute=0, second=0)
    not_contains = ["2", "3"]
    excluded = ["file_number_5.xyz", "file_number_6.xyz"]
    print(f"not_before: {not_before}")
    print(f"not_after: {not_after}")
    print(f"not_contains: {not_contains}")
    print(f"excluded: {excluded}")

    for f in directory.glob("*"):
        print(f"file: {f}: {datetime.fromtimestamp(f.stat().st_mtime)}")
    extension = ".xyz"

    print("Starting...")

    my_filters = [
        ("not_before", not_before),
        ("not_after", not_after),
        ("not_contains", not_contains),
        ("excluded", excluded),
    ]

    g = base_filter(directory, extension, additional_filters=my_filters)
    print("This is what I got after filtering:")
    for n, f in enumerate(g):
        st_mtime = datetime.fromtimestamp(f.stat().st_mtime)
        print(f"{n+1}: {f} {st_mtime}")


if __name__ == "__main__":
    main()
