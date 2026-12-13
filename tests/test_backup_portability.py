"""Restore the same migrated records across MariaDB and native MySQL JSON storage."""
import json
import unittest

from sqlalchemy import Column, JSON, MetaData, Table, Text

from app import create_app
from app.backup import comparable_schema, restore_row_values


class BackupPortabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://"})

    def signature(self, kind, nullable=True):
        return {"setting": [{"name": "value", "type": kind, "nullable": nullable, "primary_key": False}]}

    def test_known_json_alias_and_inherited_collation_match(self):
        self.assertEqual(comparable_schema(self.signature("LONGTEXT")),
                         comparable_schema(self.signature("JSON")))
        source = {"employee": [{"name": "name", "type": "VARCHAR(120)", "nullable": False, "primary_key": False}]}
        target = {"employee": [{"name": "name", "type": "VARCHAR(120) COLLATE utf8mb4_unicode_ci", "nullable": False, "primary_key": False}]}
        self.assertEqual(comparable_schema(source), comparable_schema(target))
        target["employee"][0]["type"] = "VARCHAR(60) COLLATE utf8mb4_unicode_ci"
        self.assertNotEqual(comparable_schema(source), comparable_schema(target))

    def test_nullability_and_unrelated_text_types_still_must_match(self):
        self.assertNotEqual(comparable_schema(self.signature("JSON")),
                            comparable_schema(self.signature("JSON", nullable=False)))
        source = {"employee": [{"name": "photo", "type": "LONGTEXT"}]}
        target = {"employee": [{"name": "photo", "type": "JSON"}]}
        self.assertNotEqual(comparable_schema(source), comparable_schema(target))

    def test_malformed_signatures_cannot_match_a_valid_schema(self):
        for invalid in (None, [], {"setting": "invalid"}, {"setting": [{}]}):
            self.assertIsNone(comparable_schema(invalid))

    def test_mariadb_to_native_json_preserves_objects_arrays_and_scalars(self):
        table = Table("setting", MetaData(), Column("value", JSON))
        for value in ({"grace_minutes": 5}, [1, 2], "policy", True, 25):
            with self.subTest(value=value):
                row = restore_row_values(table, {"value": json.dumps(value)}, self.signature("LONGTEXT")["setting"])
                self.assertEqual(row["value"], value)
        with self.assertRaisesRegex(ValueError, "invalid JSON"):
            restore_row_values(table, {"value": "{invalid"}, self.signature("LONGTEXT")["setting"])

    def test_native_json_to_mariadb_and_native_roundtrip(self):
        source = self.signature("JSON")["setting"]
        for value in ({"deduct_late": False}, "text", [3, 4]):
            table = Table("setting", MetaData(), Column("value", Text))
            self.assertEqual(json.loads(restore_row_values(table, {"value": value}, source)["value"]), value)
            table = Table("setting", MetaData(), Column("value", JSON))
            self.assertEqual(restore_row_values(table, {"value": value}, source)["value"], value)


if __name__ == "__main__":
    unittest.main()
