from pathlib import Path


def test_package_has_version():
    import despesas

    assert despesas.__version__ == "0.2.1"  # x-release-please-version


def test_gitignore_protects_private_data():
    gitignore = Path(__file__).resolve().parent.parent / ".gitignore"
    lines = gitignore.read_text(encoding="utf-8").splitlines()
    for entry in (
        "tmp/",
        "copias/",
        "*.bak",
        "*.db-journal",
        "*.db-wal",
        "*.db-shm",
        "*.sqlite3",
        "despesas.lock",
        "Despesas.xlsm",
        "~$*",
        "*.db",
        "*.sqlite",
        ".superpowers/",
        ".venv/",
        "to validate/",
        ".idea/",
    ):
        assert entry in lines
