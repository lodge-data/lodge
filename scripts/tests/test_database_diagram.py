"""Exercise ER cardinality and coverage without a database connection."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import (
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Table,
    text,
)

from scripts.database_diagram import diagram, generate, main


class DiagramTests(unittest.TestCase):
    def setUp(self):
        self.metadata = MetaData()
        Table("parents", self.metadata, Column("id", Integer, primary_key=True))

    def test_nullable_and_required_foreign_keys(self):
        Table(
            "children",
            self.metadata,
            Column("id", Integer, primary_key=True),
            Column("required", Integer, ForeignKey("parents.id"), nullable=False),
            Column("optional", Integer, ForeignKey("parents.id")),
        )
        output = diagram(self.metadata, ["children"])
        self.assertIn('parents ||..o{ children : "required"', output)
        self.assertIn('parents |o..o{ children : "optional"', output)
        self.assertIn("parents {", output)

    def test_unique_and_partial_unique_cardinality(self):
        child = Table(
            "children",
            self.metadata,
            Column("id", Integer, primary_key=True),
            Column("single", Integer, ForeignKey("parents.id"), unique=True),
            Column("partial", Integer, ForeignKey("parents.id")),
        )
        Index("partial_unique", child.c.partial, unique=True, postgresql_where=text("id > 0"))
        output = diagram(self.metadata, ["children"])
        self.assertIn('parents |o..o| children : "single"', output)
        self.assertIn('parents |o..o{ children : "partial"', output)

    def test_composite_foreign_key_is_one_relationship(self):
        Table(
            "pairs",
            self.metadata,
            Column("a", Integer, primary_key=True),
            Column("b", Integer, primary_key=True),
        )
        Table(
            "children",
            self.metadata,
            Column("a", Integer, primary_key=True),
            Column("b", Integer, primary_key=True),
            ForeignKeyConstraint(["a", "b"], ["pairs.a", "pairs.b"]),
        )
        output = diagram(self.metadata, ["children"])
        self.assertEqual(output.count('pairs ||..o| children : "a, b"'), 1)

    def test_complete_dictionary_and_stable_output(self):
        Table(
            "children",
            self.metadata,
            Column("id", Integer, primary_key=True),
            Column("payload", Integer),
        )
        groups = {"example": ["children", "parents"]}
        output = generate(self.metadata, groups)
        self.assertIn("### children", output)
        self.assertIn("| payload | INTEGER | yes |", output)
        self.assertIn("### parents", output)
        self.assertEqual(output, generate(self.metadata, groups))

    def test_overview_omits_external_relations(self):
        Table(
            "children",
            self.metadata,
            Column("id", Integer, ForeignKey("parents.id"), primary_key=True),
        )
        self.assertNotIn("parents", diagram(self.metadata, ["children"], neighbors=False))

    def test_freshness_check_rejects_missing_and_stale_files(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "schema.md"
            with (
                patch("scripts.database_diagram.OUTPUT", output),
                patch("scripts.database_diagram.load_schema", return_value=(self.metadata, {})),
                patch("sys.argv", ["database_diagram.py", "--check"]),
                contextlib.redirect_stderr(io.StringIO()),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main(), 1)
                output.write_text("outdated schema")
                self.assertEqual(main(), 1)
                self.assertEqual(output.read_text(), "outdated schema")
                output.write_text(generate(self.metadata, {}))
                self.assertEqual(main(), 0)


if __name__ == "__main__":
    unittest.main()
