"""Detail inspector view for displaying tables (DataFrame, ndarray) and formatted raw values."""

import json
import math
from typing import Any, Optional
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal, QSize
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTabWidget,
    QTableView, QPlainTextEdit, QPushButton, QHeaderView, QApplication,
    QSizePolicy, QComboBox
)

from node_inspect.ui.theme import COLORS, get_type_color

MAX_PREVIEW_CHARS = 50_000
MAX_BYTES_HEX_PREVIEW = 1024
MAX_CELL_PREVIEW_CHARS = 500


def _format_bytes_preview(data: bytes | bytearray, max_bytes: int = MAX_BYTES_HEX_PREVIEW) -> str:
    """Format bytes/bytearray as a bounded hex + ASCII dump so huge binary blobs never freeze the UI."""
    total = len(data)
    preview = bytes(data[:max_bytes])
    lines = [f"Binary data ({total:,} bytes):"]
    for offset in range(0, len(preview), 16):
        chunk = preview[offset:offset + 16]
        hex_part = " ".join(f"{b:02x}" for b in chunk)
        ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{offset:08x}: {hex_part:<47}  |{ascii_part}|")
    if total > max_bytes:
        lines.append(f"\n... (truncated: showing first {max_bytes:,} of {total:,} bytes)")
    return "\n".join(lines)


def _sanitize_for_json_preview(
    obj: Any,
    depth: int = 0,
    max_depth: int = 8,
    max_items: int = 200,
    max_str_len: int = 2000,
) -> Any:
    """Recursively bound large structures and binary blobs before json.dumps."""
    if isinstance(obj, (bytes, bytearray)):
        return f"<{type(obj).__name__}: {len(obj):,} bytes>"
    if isinstance(obj, str):
        if len(obj) > max_str_len:
            return obj[:max_str_len] + f"... ({len(obj):,} chars total)"
        return obj
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if depth >= max_depth:
        if isinstance(obj, dict):
            return f"<dict: {len(obj)} entries>"
        if isinstance(obj, (list, tuple, set, frozenset)):
            return f"<{type(obj).__name__}: {len(obj)} items>"
        return f"<{type(obj).__name__}>"
    if isinstance(obj, dict):
        result = {}
        for idx, (k, v) in enumerate(obj.items()):
            if idx >= max_items:
                result["..."] = f"<{len(obj) - max_items} more entries omitted>"
                break
            result[str(k)] = _sanitize_for_json_preview(v, depth + 1, max_depth, max_items, max_str_len)
        return result
    if isinstance(obj, (list, tuple, set, frozenset)):
        items = list(obj)
        result_list = [
            _sanitize_for_json_preview(v, depth + 1, max_depth, max_items, max_str_len)
            for v in items[:max_items]
        ]
        if len(items) > max_items:
            result_list.append(f"<... {len(items) - max_items} more items omitted>")
        return result_list
    rep = str(obj)
    if len(rep) > max_str_len:
        return rep[:max_str_len] + f"... ({len(rep):,} chars total)"
    return rep


def _truncate_text(text: str, max_chars: int = MAX_PREVIEW_CHARS) -> str:
    """Truncate text exceeding max_chars with a clear notice."""
    if len(text) > max_chars:
        return text[:max_chars] + f"\n\n... (truncated: showing first {max_chars:,} of {len(text):,} chars)"
    return text


def _format_cell_value(val: Any) -> str:
    """Safely format a single table cell value without freezing on huge strings or bytes."""
    if val is None or (isinstance(val, float) and str(val) == "nan"):
        return "NaN"
    if isinstance(val, (bytes, bytearray)):
        return f"<{type(val).__name__}: {len(val):,} bytes>"
    s = str(val)
    if len(s) > MAX_CELL_PREVIEW_CHARS:
        return s[:MAX_CELL_PREVIEW_CHARS] + "..."
    return s


class DataFrameTableModel(QAbstractTableModel):
    """Virtual table model for Pandas DataFrame and Series with fast pagination limit."""

    def __init__(self, df: Any, parent=None, max_rows: int = 5000):
        super().__init__(parent)
        self.max_rows = max_rows
        # If it's a Series, convert to DataFrame
        if hasattr(df, "to_frame"):
            df = df.to_frame()

        self._full_rows = len(df)
        self.df = df.iloc[:max_rows] if len(df) > max_rows else df
        self.columns = [str(c) for c in self.df.columns]

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(self.df)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(self.columns)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if role == Qt.ItemDataRole.DisplayRole:
            if orientation == Qt.Orientation.Horizontal:
                if 0 <= section < len(self.columns):
                    return self.columns[section]
            elif orientation == Qt.Orientation.Vertical:
                return str(self.df.index[section])
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None

        if role == Qt.ItemDataRole.DisplayRole:
            try:
                val = self.df.iat[index.row(), index.column()]
                return _format_cell_value(val)
            except Exception:
                return ""
        elif role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

        return None


class NdarrayTableModel(QAbstractTableModel):
    """Virtual table model for 1D / 2D NumPy ndarrays."""

    def __init__(self, arr: Any, parent=None, max_rows: int = 5000, max_cols: int = 100):
        super().__init__(parent)
        self.arr = arr
        self.max_rows = max_rows
        self.max_cols = max_cols

        if arr.ndim == 1:
            self.rows = min(len(arr), max_rows)
            self.cols = 1
        elif arr.ndim == 2:
            self.rows = min(arr.shape[0], max_rows)
            self.cols = min(arr.shape[1], max_cols)
        else:
            self.rows = 0
            self.cols = 0

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return self.rows

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return self.cols

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if role == Qt.ItemDataRole.DisplayRole:
            if orientation == Qt.Orientation.Horizontal:
                return f"[{section}]" if self.arr.ndim == 2 else "Value"
            elif orientation == Qt.Orientation.Vertical:
                return f"[{section}]"
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None

        if role == Qt.ItemDataRole.DisplayRole:
            try:
                r, c = index.row(), index.column()
                if self.arr.ndim == 1:
                    return str(self.arr[r])
                elif self.arr.ndim == 2:
                    return str(self.arr[r, c])
            except Exception:
                return ""
        return None


class DetailInspectorWidget(QWidget):
    """Right pane widget to inspect selected node details."""

    closed = Signal()
    value_applied = Signal(object, object)  # (node_item, new_value)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_value: Any = None
        self.current_node_item: Any = None
        self.edit_mode: bool = False
        # Allow flexible shrinking so contents do not force resize on parent splitter
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._init_ui()

    def sizeHint(self) -> QSize:
        return QSize(360, 200)

    def minimumSizeHint(self) -> QSize:
        return QSize(120, 100)

    def _init_ui(self):
        self.setObjectName("detailInspector")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # Header Info Bar container
        header_container = QWidget(self)
        header_container.setObjectName("inspectorHeader")
        header_bar = QHBoxLayout(header_container)
        header_bar.setContentsMargins(4, 3, 4, 3)
        header_bar.setSpacing(4)

        self.title_label = QLabel("Details", header_container)
        self.title_label.setObjectName("inspectorTitle")
        self.title_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        self.type_badge = QLabel("", header_container)
        self.type_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.type_badge.hide()

        self.summary_label = QLabel("", header_container)
        self.summary_label.setObjectName("inspectorSummary")
        self.summary_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        self.copy_btn = QPushButton("Copy", header_container)
        self.copy_btn.setFixedSize(45, 20)
        self.copy_btn.clicked.connect(self._copy_content)

        self.close_btn = QPushButton("✕", header_container)
        self.close_btn.setFixedSize(20, 20)
        self.close_btn.setToolTip("Close Panel")
        self.close_btn.setStyleSheet(
            "background-color: transparent; border: none; font-size: 11px; font-weight: bold;"
        )
        self.close_btn.clicked.connect(self._on_close_clicked)

        header_bar.addWidget(self.title_label)
        header_bar.addWidget(self.type_badge)
        header_bar.addWidget(self.summary_label)
        header_bar.addWidget(self.copy_btn)
        header_bar.addWidget(self.close_btn)

        layout.addWidget(header_container)

        # Tab Widget for Table and Raw / Text view
        self.tab_widget = QTabWidget(self)
        self.tab_widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.tab_widget.currentChanged.connect(self._on_tab_changed)

        # 1. Table View Tab
        self.table_view = QTableView(self)
        self.table_view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table_view.horizontalHeader().setDefaultSectionSize(80)
        self.table_view.verticalHeader().setDefaultSectionSize(19)
        self.tab_widget.addTab(self.table_view, "Table")

        # 2. Raw Text / JSON Tab (with optional restricted scalar edit bar)
        raw_tab = QWidget(self)
        raw_layout = QVBoxLayout(raw_tab)
        raw_layout.setContentsMargins(0, 0, 0, 0)
        raw_layout.setSpacing(4)

        self.edit_bar = QWidget(raw_tab)
        self.edit_bar.setObjectName("inspectorEditBar")
        edit_bar_layout = QHBoxLayout(self.edit_bar)
        edit_bar_layout.setContentsMargins(4, 4, 4, 2)
        edit_bar_layout.setSpacing(6)

        edit_type_label = QLabel("Type:", self.edit_bar)
        self.edit_type_combo = QComboBox(self.edit_bar)
        self.edit_type_combo.addItems(["str", "int", "float", "bool", "None"])
        self.edit_type_combo.setFixedWidth(68)
        self.edit_type_combo.currentTextChanged.connect(self._on_edit_type_changed)

        self.edit_bool_combo = QComboBox(self.edit_bar)
        self.edit_bool_combo.addItems(["True", "False"])
        self.edit_bool_combo.setFixedWidth(72)
        self.edit_bool_combo.hide()

        self.apply_btn = QPushButton("Apply", self.edit_bar)
        self.apply_btn.setFixedHeight(22)
        self.apply_btn.clicked.connect(self._on_apply_clicked)

        self.revert_btn = QPushButton("Revert", self.edit_bar)
        self.revert_btn.setFixedHeight(22)
        self.revert_btn.clicked.connect(self._on_revert_clicked)

        self.edit_status_label = QLabel("", self.edit_bar)
        self.edit_status_label.setStyleSheet("color: #d9534f; font-size: 11px;")

        edit_bar_layout.addWidget(edit_type_label)
        edit_bar_layout.addWidget(self.edit_type_combo)
        edit_bar_layout.addWidget(self.edit_bool_combo)
        edit_bar_layout.addWidget(self.apply_btn)
        edit_bar_layout.addWidget(self.revert_btn)
        edit_bar_layout.addWidget(self.edit_status_label, 1)
        self.edit_bar.hide()

        self.text_edit = QPlainTextEdit(raw_tab)
        self.text_edit.setReadOnly(True)

        raw_layout.addWidget(self.edit_bar)
        raw_layout.addWidget(self.text_edit)
        self.tab_widget.addTab(raw_tab, "Raw / JSON")

        self._text_dirty = True
        self._current_data_type = ""

        layout.addWidget(self.tab_widget)

    def _on_close_clicked(self):
        self.hide()
        self.closed.emit()

    def _on_tab_changed(self, index: int):
        """Render text view lazily only when Raw / JSON tab is activated."""
        if index == 1 and self._text_dirty:
            self._update_text_content()

    def _update_text_content(self):
        """Build preview string for Raw / JSON tab."""
        value = self.current_value
        data_type = self._current_data_type
        text_content = ""
        try:
            if isinstance(value, (bytes, bytearray)):
                text_content = _format_bytes_preview(value)
            elif isinstance(value, str):
                text_content = _truncate_text(value)
            elif isinstance(value, (dict, list, tuple, set, frozenset)):
                sanitized = _sanitize_for_json_preview(value)
                text_content = _truncate_text(json.dumps(sanitized, indent=2, ensure_ascii=False, default=str))
            elif data_type == "DataFrame":
                col_preview = list(value.columns)
                if len(col_preview) > 50:
                    col_preview_str = str(col_preview[:50]) + f"\n... ({len(col_preview) - 50} more columns omitted)"
                else:
                    col_preview_str = str(col_preview)

                dtype_preview = str(value.dtypes.head(50))
                if len(value.columns) > 50:
                    dtype_preview += f"\n... ({len(value.columns) - 50} more dtypes omitted)"

                head_preview = str(value.head(10))
                text_content = _truncate_text(
                    f"Shape: {value.shape[0]} rows × {value.shape[1]} cols\n\n"
                    f"Columns:\n{col_preview_str}\n\n"
                    f"Data Types:\n{dtype_preview}\n\n"
                    f"Head (10 rows):\n{head_preview}"
                )
            elif data_type == "Series":
                head_preview = str(value.head(10))
                text_content = _truncate_text(
                    f"Length: {len(value)}, Dtype: {value.dtype}\n\n"
                    f"Head (10 items):\n{head_preview}"
                )
            elif data_type == "ndarray":
                text_content = _truncate_text(
                    f"ndarray details:\n"
                    f"Shape: {value.shape}\n"
                    f"Dtype: {value.dtype}\n"
                    f"Size: {value.size}\n"
                    f"Nbytes: {value.nbytes} bytes\n\n"
                    f"Array representation:\n{str(value)}"
                )
            else:
                text_content = _truncate_text(str(value))
        except Exception as e:
            text_content = _truncate_text(f"<Error inspecting value: {e}>")

        self.text_edit.setPlainText(text_content)
        self._text_dirty = False

    def set_edit_mode(self, enabled: bool):
        """Enable or disable restricted scalar editing UI."""
        self.edit_mode = bool(enabled)
        self._refresh_edit_controls()

    def _can_edit_current_node(self) -> bool:
        if not self.edit_mode or self.current_node_item is None:
            return False
        if not hasattr(self.current_node_item, "is_editable_scalar") or not self.current_node_item.is_editable_scalar():
            return False
        # Do not allow editing truncated strings to avoid accidental data loss
        if isinstance(self.current_value, str) and len(self.current_value) > MAX_PREVIEW_CHARS:
            return False
        return True

    def _refresh_edit_controls(self):
        self.edit_status_label.setText("")
        if not self._can_edit_current_node():
            self.edit_bar.hide()
            self.text_edit.setReadOnly(True)
            return

        val = self.current_value
        if val is None:
            t_name = "None"
        elif isinstance(val, bool):
            t_name = "bool"
        elif isinstance(val, int):
            t_name = "int"
        elif isinstance(val, float):
            t_name = "float"
        else:
            t_name = "str"

        self.edit_type_combo.blockSignals(True)
        self.edit_type_combo.setCurrentText(t_name)
        self.edit_type_combo.blockSignals(False)

        if t_name == "bool":
            self.edit_bool_combo.setCurrentText("True" if val else "False")

        self.edit_bar.show()
        self._on_edit_type_changed(t_name)

    def _on_edit_type_changed(self, type_name: str):
        self.edit_status_label.setText("")
        if type_name == "bool":
            self.edit_bool_combo.show()
            self.text_edit.setReadOnly(True)
        elif type_name == "None":
            self.edit_bool_combo.hide()
            self.text_edit.setReadOnly(True)
        else:
            self.edit_bool_combo.hide()
            self.text_edit.setReadOnly(False)

    def _on_revert_clicked(self):
        self._update_text_content()
        self._refresh_edit_controls()

    def _on_apply_clicked(self):
        if not self._can_edit_current_node():
            return

        target_type = self.edit_type_combo.currentText()
        raw_text = self.text_edit.toPlainText()

        try:
            if target_type == "None":
                new_val: Any = None
            elif target_type == "bool":
                new_val = self.edit_bool_combo.currentText() == "True"
            elif target_type == "int":
                new_val = int(raw_text.strip())
            elif target_type == "float":
                parsed_f = float(raw_text.strip())
                if not math.isfinite(parsed_f):
                    raise ValueError("NaN / Infinity is not allowed")
                new_val = parsed_f
            else:
                new_val = raw_text
        except ValueError as e:
            self.edit_status_label.setText(f"Invalid {target_type}: {e}")
            return

        self.edit_status_label.setText("")
        self.value_applied.emit(self.current_node_item, new_val)

    def display_node(self, key: str, value: Any, data_type: str, summary: str, node_item: Any = None):
        """Update inspector with node information."""
        from node_inspect.ui.theme import ThemeManager
        colors = ThemeManager.get_colors()
        fg, bg, bd = ThemeManager.get_type_palette(data_type)

        self.current_value = value
        self.current_node_item = node_item
        self._current_data_type = data_type
        self._text_dirty = True

        self.title_label.setText(f"{key}")
        self.title_label.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {colors['text_heading']};")

        self.type_badge.setText(data_type)
        self.type_badge.setStyleSheet(
            f"background-color: {bg.name()}; color: {fg.name()}; border: 1px solid {bd.name()}; padding: 1px 5px; border-radius: 3px; font-weight: 600; font-size: 10px;"
        )
        self.type_badge.show()

        self.summary_label.setText(summary)
        self.summary_label.setToolTip(summary)

        # Check if table representation is applicable
        is_table = False

        if data_type in ("DataFrame", "Series") or (hasattr(value, "__class__") and value.__class__.__name__ in ("DataFrame", "Series")):
            try:
                model = DataFrameTableModel(value, self)
                self.table_view.setModel(model)
                is_table = True
            except Exception:
                pass

        elif data_type == "ndarray" or (hasattr(value, "__class__") and value.__class__.__name__ == "ndarray"):
            try:
                if value.ndim in (1, 2):
                    model = NdarrayTableModel(value, self)
                    self.table_view.setModel(model)
                    is_table = True
            except Exception:
                pass

        # Update Tab selection
        if is_table:
            self.tab_widget.setTabVisible(0, True)
            self.tab_widget.setCurrentIndex(0)
        else:
            self.tab_widget.setTabVisible(0, False)
            self.tab_widget.setCurrentIndex(1)
            self._update_text_content()

        self._refresh_edit_controls()

    def _copy_content(self):
        """Copy current inspector content to clipboard."""
        clipboard = QApplication.clipboard()
        if self.tab_widget.currentIndex() == 0 and hasattr(self.current_value, "to_csv"):
            try:
                clipboard.setText(self.current_value.head(1000).to_csv(index=True))
                return
            except Exception:
                pass
        clipboard.setText(self.text_edit.toPlainText())
