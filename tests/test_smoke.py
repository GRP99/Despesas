from pathlib import Path


def test_package_has_version():
    import despesas

    assert despesas.__version__ == "0.1.0"


def test_gitignore_protects_private_data():
    lines = Path(".gitignore").read_text().splitlines()
    for entry in (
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
