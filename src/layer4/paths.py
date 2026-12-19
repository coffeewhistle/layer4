from pathlib import Path


def repo_root() -> Path:
    """Return the root directory of the repository containing data/."""
    return Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    return repo_root() / "data"
