"""Tests for restricted in-place scalar editing and safe file saving."""

import json
import os
import shutil
import tempfile
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication

from node_inspect.core.loader import DataLoader
from node_inspect.core.node_model import NodeTreeModel
from node_inspect.ui.main_window import MainWindow

app = QApplication.instance()
if not app:
    app = QApplication([])


class TestRestrictedEditMode(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="node_inspect_edit_")

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_is_editable_file_types(self):
        self.assertTrue(DataLoader.is_editable_file("config.json", {"a": 1}))
        self.assertTrue(DataLoader.is_editable_file("config.yaml", {"a": 1}))
        self.assertTrue(DataLoader.is_editable_file("notes.txt", "plain text"))

        self.assertFalse(DataLoader.is_editable_file("data.pkl", {"a": 1}))
        self.assertFalse(DataLoader.is_editable_file("data.parquet", {"data": []}))
        self.assertFalse(DataLoader.is_editable_file("data.csv", "a,b\n1,2"))
        self.assertFalse(DataLoader.is_editable_file("archive.zip", b"PK\x03\x04"))

    def test_model_update_and_atomic_save_json_including_chunked_list(self):
        json_path = os.path.join(self.test_dir, "sample.json")
        original = {
            "name": "old_name",
            "nested": {"count": 10, "enabled": False, "note": None},
            "big_list": list(range(150)),
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(original, f)

        loaded = DataLoader.load_file(json_path)
        model = NodeTreeModel(loaded)

        # Update top-level string
        name_item = model.root_item.children[0]
        self.assertTrue(name_item.is_editable_scalar())
        self.assertTrue(model.update_item_value(name_item, "new_name"))

        # Container node must NOT be editable
        nested_item = model.root_item.children[1]
        self.assertFalse(nested_item.is_editable_scalar())
        self.assertFalse(model.update_item_value(nested_item, "cannot_replace_dict"))

        # Update nested int and bool
        nested_item._ensure_loaded()
        count_item = nested_item.children[0]
        enabled_item = nested_item.children[1]
        self.assertTrue(model.update_item_value(count_item, 42))
        self.assertTrue(model.update_item_value(enabled_item, True))

        # Update item inside chunked list (>100 elements)
        big_list_item = model.root_item.children[2]
        big_list_item._ensure_loaded()
        second_chunk = big_list_item.children[1]  # [100 .. 149]
        self.assertTrue(second_chunk.is_chunk)
        self.assertFalse(second_chunk.is_editable_scalar())
        second_chunk._ensure_loaded()
        elem_105 = second_chunk.children[5]
        self.assertEqual(elem_105.raw_value, 105)
        self.assertTrue(model.update_item_value(elem_105, 999))

        # Save atomically and verify reloaded content
        DataLoader.save_file(json_path, model.raw_data)
        reloaded = DataLoader.load_file(json_path)
        self.assertEqual(reloaded["name"], "new_name")
        self.assertEqual(reloaded["nested"]["count"], 42)
        self.assertIs(reloaded["nested"]["enabled"], True)
        self.assertEqual(reloaded["big_list"][105], 999)

    def test_gui_edit_workflow_and_validation(self):
        json_path = os.path.join(self.test_dir, "gui_edit.json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump({"title": "before", "retries": 3}, f)

        win = MainWindow()
        win.current_file_path = json_path
        data = DataLoader.load_file(json_path)
        win._on_file_loaded(data)

        # Default is Read-Only
        self.assertTrue(win.is_file_editable)
        self.assertTrue(win.edit_mode_btn.isEnabled())
        self.assertFalse(win.edit_mode)
        self.assertFalse(win.save_action.isEnabled())

        # Enable edit mode and select 'retries' node
        win.edit_mode_btn.setChecked(True)
        self.assertTrue(win.edit_mode)

        retries_item = win.tree_model.root_item.children[1]
        win._on_node_item_selected(retries_item)
        win._on_node_selected(retries_item.key, retries_item.raw_value, retries_item.data_type, retries_item.summary)

        # Invalid int input should be rejected without marking dirty
        win.detail_inspector.text_edit.setPlainText("not_an_int")
        win.detail_inspector._on_apply_clicked()
        self.assertFalse(win.is_dirty)
        self.assertEqual(retries_item.raw_value, 3)
        self.assertIn("Invalid int", win.detail_inspector.edit_status_label.text())

        # Valid int input should update model and mark dirty
        win.detail_inspector.text_edit.setPlainText("7")
        win.detail_inspector._on_apply_clicked()
        self.assertTrue(win.is_dirty)
        self.assertTrue(win.save_action.isEnabled())
        self.assertEqual(retries_item.raw_value, 7)
        self.assertEqual(win.windowTitle(), "*gui_edit.json - NodeInspect")

        # Save to disk
        self.assertTrue(win._save_file())
        self.assertFalse(win.is_dirty)
        self.assertFalse(win.save_action.isEnabled())
        self.assertEqual(win.windowTitle(), "gui_edit.json - NodeInspect")

        reloaded = DataLoader.load_file(json_path)
        self.assertEqual(reloaded["retries"], 7)

        # Read-only format disables edit mode
        win.current_file_path = os.path.join(self.test_dir, "readonly.pkl")
        win._on_file_loaded({"a": 1})
        self.assertFalse(win.is_file_editable)
        self.assertFalse(win.edit_mode_btn.isEnabled())
        self.assertFalse(win.save_as_action.isEnabled())


if __name__ == "__main__":
    unittest.main()
