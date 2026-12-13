"""Years the user has opened or that hold movements."""

from datetime import date

from despesas.storage.database import Database


class YearRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def ensure(self, year: int) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO years(year) VALUES (?) ON CONFLICT(year) DO NOTHING", (year,))

    def selectable(self, today: date) -> list[int]:
        rows = self._db.conn.execute(
            "SELECT year FROM years UNION SELECT CAST(substr(date, 1, 4) AS INTEGER) FROM movements"
        ).fetchall()
        return sorted({row[0] for row in rows} | {today.year}, reverse=True)
