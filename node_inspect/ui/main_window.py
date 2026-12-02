"""Main Application Window for NodeInspect."""

import os
import time
from typing import Optional
from PySide6.QtCore import Qt, QRegularExpression
from PySide6.QtGui import QAction, QIcon, QKeySequence, QDragEnterEvent, QDropEvent, QCloseEvent
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter,
    QFileDialog, QMessageBox, QLineEdit, QLabel, QPushButton,
    QStatusBar, QToolBar, QSizePolicy
)

from node_inspect.core.node_model import NodeTreeModel
from node_inspect.core.loader import DataLoader, FileLoadWorker
from node_inspect.ui.tree_view import NodeTreeView, FilterProxyModel
from node_inspect.ui.detail_inspector import DetailInspectorWidget
from node_inspect.ui.spinner import LoadingIndicator
from node_inspect.ui.theme import ThemeManager, generate_stylesheet, VSCODE_STYLE_SHEET


class MainWindow(QMainWindow):
    """Main application window for NodeInspect."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("NodeInspect - Variable & Data Structure Inspector")
        self.resize(920, 580)
        self.setAcceptDrops(True)

        self.current_file_path: Optional[str] = None
        self.load_worker: Optional[FileLoadWorker] = None
        self.start_time: float = 0
        self.is_file_editable: bool = False
        self.edit_mode: bool = False
        self.is_dirty: bool = False
        self._last_selected_item = None
        self._last_selected_node = None

        self._init_ui()
        self.setStyleSheet(VSCODE_STYLE_SHEET)

    def _init_ui(self):
        # Central Widget & Main Layout
        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. Top Action & Filter Bar
        toolbar = QToolBar("Main Toolbar", self)
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        # Open File Action
        open_action = QAction("Open", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.setStatusTip("Open data file (.json, .pkl, .parquet, etc.)")
        open_action.triggered.connect(self._browse_and_open_file)
        toolbar.addAction(open_action)

        # Save / Save As Actions (enabled only for editable text formats)
        self.save_action = QAction("Save", self)
        self.save_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_action.setStatusTip("Save changes to current file (Ctrl+S)")
        self.save_action.setEnabled(False)
        self.save_action.triggered.connect(self._save_file)
        toolbar.addAction(self.save_action)

        self.save_as_action = QAction("Save As", self)
        self.save_as_action.setShortcut(QKeySequence.StandardKey.SaveAs)
        self.save_as_action.setStatusTip("Save editable file to a new path")
        self.save_as_action.setEnabled(False)
        self.save_as_action.triggered.connect(self._save_file_as)
        toolbar.addAction(self.save_as_action)

        self.edit_mode_btn = QPushButton("🔒 Edit")
        self.edit_mode_btn.setCheckable(True)
        self.edit_mode_btn.setChecked(False)
        self.edit_mode_btn.setEnabled(False)
        self.edit_mode_btn.setToolTip("Toggle restricted edit mode (JSON / YAML / text scalar values only)")
        self.edit_mode_btn.toggled.connect(self._on_edit_mode_toggled)
        toolbar.addWidget(self.edit_mode_btn)

        toolbar.addSeparator()

        # Expand / Collapse actions
        expand_all_btn = QPushButton("Expand All")
        expand_all_btn.clicked.connect(lambda: self.tree_view.expandAll())
        toolbar.addWidget(expand_all_btn)

        collapse_all_btn = QPushButton("Collapse All")
        collapse_all_btn.clicked.connect(lambda: self.tree_view.collapseAll())
        toolbar.addWidget(collapse_all_btn)

        toolbar.addSeparator()

        # Filter Box
        filter_label = QLabel(" 🔍 ")
        filter_label.setStyleSheet("color: #858585;")
        toolbar.addWidget(filter_label)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Filter key, type, value...")
        self.filter_edit.setFixedWidth(200)
        self.filter_edit.textChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self.filter_edit)

        toolbar.addSeparator()

        # Inspector toggle action
        self.toggle_inspector_btn = QPushButton("◫ Inspector")
        self.toggle_inspector_btn.setToolTip("Toggle Right Inspector Panel")
        self.toggle_inspector_btn.clicked.connect(self._toggle_inspector)
        toolbar.addWidget(self.toggle_inspector_btn)

        toolbar.addSeparator()

        # Theme toggle button (Soft Gray Light / VS Code Dark+)
        self.toggle_theme_btn = QPushButton("🌗 Theme")
        self.toggle_theme_btn.setToolTip("Toggle between Soft Gray Light and VS Code Dark+ theme")
        self.toggle_theme_btn.clicked.connect(self._toggle_theme)
        toolbar.addWidget(self.toggle_theme_btn)

        toolbar.addSeparator()

        # Loading Spinner Indicator
        self.loading_indicator = LoadingIndicator(self)
        toolbar.addWidget(self.loading_indicator)

        # 2. Main 2-Pane Splitter (Left: Tree, Right: Inspector)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setChildrenCollapsible(True)

        # Tree View with direct model by default (proxy_model attached dynamically on search)
        self.tree_model = NodeTreeModel()
        self.proxy_model = FilterProxyModel(self)
        self.proxy_model.setSourceModel(self.tree_model)

        self.tree_view = NodeTreeView(self)
        self.tree_view.setModel(self.tree_model)
        self.tree_view.header().resizeSection(0, 200)
        self.tree_view.header().resizeSection(1, 75)
        self.tree_view.header().resizeSection(2, 220)

        # Connect signals
        self.tree_view.node_item_selected.connect(self._on_node_item_selected)
        self.tree_view.node_selected.connect(self._on_node_selected)
        self.tree_view.special_node_expanded.connect(self._on_special_expanded)
        self.tree_view.action_triggered.connect(lambda msg: self.status_bar.showMessage(msg, 4000))

        self.splitter.addWidget(self.tree_view)

        # Detail Inspector
        self.detail_inspector = DetailInspectorWidget(self)
        self.detail_inspector.closed.connect(self._on_inspector_closed)
        self.detail_inspector.value_applied.connect(self._on_value_applied)
        self.splitter.addWidget(self.detail_inspector)

        # Configure splitter resize weights: tree absorbs extra width, inspector preserves user-set size
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, True)

        # Requirement: Right panel initially hidden
        self.detail_inspector.hide()

        main_layout.addWidget(self.splitter)

        # 3. Status Bar
        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready. Drop a .json, .pkl, or .parquet file to inspect.")

    def _toggle_inspector(self):
        """Toggle right pane visibility."""
        if self.detail_inspector.isVisible():
            self.detail_inspector.hide()
        else:
            self._show_inspector_fixed()

    def _on_inspector_closed(self):
        # Triggered when '✕' button inside inspector is clicked
        pass

    def _show_inspector_fixed(self):
        """Show inspector while preserving consistent width."""
        total = self.splitter.width()
        right = 360
        left = max(200, total - right)
        self.detail_inspector.show()
        self.splitter.setSizes([left, right])

    def _browse_and_open_file(self):
        from node_inspect.core.config import ConfigManager
        file_filter = ConfigManager.get_open_file_filter()
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Data File",
            "",
            file_filter
        )
        if file_path:
            self.load_file(file_path)

    def load_file(self, file_path: str):
        """Asynchronously load a data file in a background worker."""
        file_path = file_path.strip().strip('"').strip("'")
        if not os.path.exists(file_path):
            QMessageBox.critical(self, "Error", f"File not found: {file_path}")
            return

        if not self._confirm_discard_unsaved():
            return

        self.current_file_path = file_path
        self.is_dirty = False
        self.is_file_editable = False
        self._last_selected_item = None
        self._last_selected_node = None
        self.edit_mode_btn.setChecked(False)
        self.edit_mode_btn.setEnabled(False)
        self.save_action.setEnabled(False)
        self.save_as_action.setEnabled(False)
        self.detail_inspector.set_edit_mode(False)

        self.start_time = time.time()
        filename = os.path.basename(file_path)

        # Start loading animation
        self.loading_indicator.show_loading(f"Loading {filename}...")
        self.status_bar.showMessage(f"Loading {filename}...")

        # Terminate any existing worker
        if self.load_worker and self.load_worker.isRunning():
            self.load_worker.terminate()

        # Start background worker
        self.load_worker = FileLoadWorker(file_path)
        self.load_worker.finished.connect(self._on_file_loaded)
        self.load_worker.error.connect(self._on_file_load_error)
        self.load_worker.start()

    def _update_window_title(self):
        if self.current_file_path:
            filename = os.path.basename(self.current_file_path)
            dirty_marker = " *" if self.is_dirty else ""
            self.setWindowTitle(f"NodeInspect - {filename}{dirty_marker}")
        else:
            self.setWindowTitle("NodeInspect - Variable & Data Structure Inspector")

    def _on_file_loaded(self, data):
        self.loading_indicator.hide_loading()
        elapsed = (time.time() - self.start_time) * 1000

        self.tree_model.set_data(data)
        self.tree_view.expandToDepth(0)

        # Automatically expand custom_metadata for Parquet or structured metadata
        self._expand_custom_metadata_if_present()

        self.is_dirty = False
        self.is_file_editable = DataLoader.is_editable_file(self.current_file_path, data)
        self.edit_mode_btn.setChecked(False)
        self.edit_mode_btn.setEnabled(self.is_file_editable)
        self.save_action.setEnabled(False)
        self.save_as_action.setEnabled(self.is_file_editable)
        self.detail_inspector.set_edit_mode(False)

        if self.is_file_editable:
            self.edit_mode_btn.setToolTip("Toggle restricted edit mode (existing scalar values only)")
        else:
            self.edit_mode_btn.setToolTip("Read-only format (editing is limited to JSON / YAML / text files)")

        self._update_window_title()
        filename = os.path.basename(self.current_file_path)
        self.status_bar.showMessage(f"Loaded {filename} in {elapsed:.1f} ms")

    def _expand_custom_metadata_if_present(self):
        """Expand metadata and custom_metadata nodes by default if present."""
        root = self.tree_model.root_item
        for r, child in enumerate(root.children):
            if child.key == "metadata":
                idx_meta = self.tree_model.createIndex(r, 0, child)
                self.tree_view.expand(idx_meta)
                # Expand custom_metadata under metadata
                for cr, cchild in enumerate(child.children):
                    if cchild.key == "custom_metadata":
                        idx_custom = self.tree_model.createIndex(cr, 0, cchild)
                        self.tree_view.expand(idx_custom)
            elif child.key == "custom_metadata":
                idx_custom = self.tree_model.createIndex(r, 0, child)
                self.tree_view.expand(idx_custom)

    def _on_file_load_error(self, title: str, message: str):
        self.loading_indicator.hide_loading()
        self.status_bar.showMessage(f"Failed to load: {title}")
        QMessageBox.warning(self, title, message)

    def _on_filter_changed(self, text: str):
        query = text.strip()
        if not query:
            if self.tree_view.model() != self.tree_model:
                self.proxy_model.setFilterRegularExpression("")
                self.tree_view.setModel(self.tree_model)
                self.tree_view.header().resizeSection(0, 200)
                self.tree_view.header().resizeSection(1, 75)
                self.tree_view.header().resizeSection(2, 220)
        else:
            regex = QRegularExpression(query, QRegularExpression.PatternOption.CaseInsensitiveOption)
            self.proxy_model.setFilterRegularExpression(regex)
            if self.tree_view.model() != self.proxy_model:
                self.tree_view.setModel(self.proxy_model)
                self.tree_view.header().resizeSection(0, 200)
                self.tree_view.header().resizeSection(1, 75)
                self.tree_view.header().resizeSection(2, 220)
            self.tree_view.expandAll()

    def _toggle_theme(self):
        """Toggle between Soft Gray Light and VS Code Dark+ themes."""
        new_theme = "dark" if not ThemeManager.is_dark() else "light"
        ThemeManager.set_theme(new_theme)
        self.setStyleSheet(generate_stylesheet(new_theme))

        # Re-render active inspector node with new theme colors if visible
        if hasattr(self, "_last_selected_node") and self._last_selected_node:
            k, v, dt, sm = self._last_selected_node
            self.detail_inspector.display_node(k, v, dt, sm, node_item=self._last_selected_item)

        self.tree_view.viewport().update()
        theme_title = "VS Code Dark+" if new_theme == "dark" else "Soft Gray Light"
        self.status_bar.showMessage(f"Theme switched to: {theme_title}", 3000)

    def _on_edit_mode_toggled(self, checked: bool):
        if checked and not self.is_file_editable:
            self.edit_mode_btn.setChecked(False)
            return
        self.edit_mode = checked
        self.edit_mode_btn.setText("🔓 Edit" if checked else "🔒 Edit")
        self.detail_inspector.set_edit_mode(checked)
        if checked:
            self.status_bar.showMessage("Edit Mode ON: Select a scalar value to edit, then Apply and Save (Ctrl+S).", 4000)
        else:
            self.status_bar.showMessage("Edit Mode OFF (Read-Only).", 3000)

    def _on_node_item_selected(self, item):
        self._last_selected_item = item

    def _on_node_selected(self, key: str, value: object, data_type: str, summary: str):
        """Handle tree node selection: show inspector and lock panel sizes."""
        self._last_selected_node = (key, value, data_type, summary)
        if not self.detail_inspector.isVisible():
            self._show_inspector_fixed()

        # Capture current sizes so content updates cannot alter splitter dimensions
        current_sizes = self.splitter.sizes()
        self.detail_inspector.display_node(key, value, data_type, summary, node_item=self._last_selected_item)
        if len(current_sizes) == 2 and current_sizes[1] > 0:
            self.splitter.setSizes(current_sizes)

    def _on_value_applied(self, node_item, new_value):
        """Apply edited scalar value to the in-memory tree model and mark document dirty."""
        if not self.is_file_editable or not self.edit_mode:
            return
        if self.tree_model.update_item_value(node_item, new_value):
            self.is_dirty = True
            self.save_action.setEnabled(True)
            self._update_window_title()
            self._last_selected_node = (node_item.key, node_item.raw_value, node_item.data_type, node_item.summary)
            self.detail_inspector.display_node(
                node_item.key, node_item.raw_value, node_item.data_type, node_item.summary, node_item=node_item
            )
            self.tree_view.viewport().update()
            self.status_bar.showMessage(f"Updated '{node_item.key}' (unsaved - press Ctrl+S to save)", 4000)

    def _save_file(self) -> bool:
        """Save current editable data back to current_file_path."""
        if not self.is_file_editable or not self.current_file_path:
            return False
        try:
            DataLoader.save_file(self.current_file_path, self.tree_model.raw_data)
            self.is_dirty = False
            self.save_action.setEnabled(False)
            self._update_window_title()
            self.status_bar.showMessage(f"Saved: {os.path.basename(self.current_file_path)}", 4000)
            return True
        except Exception as e:
            QMessageBox.critical(self, "Save Error", f"Failed to save file:\n{type(e).__name__}: {e}")
            return False

    def _save_file_as(self) -> bool:
        """Save current editable data to a newly selected file path."""
        if not self.is_file_editable:
            return False
        default_path = self.current_file_path or ""
        file_path, _ = QFileDialog.getSaveFileName(self, "Save File As", default_path, "All Files (*.*)")
        if not file_path:
            return False
        try:
            DataLoader.save_file(file_path, self.tree_model.raw_data)
            self.current_file_path = file_path
            self.is_dirty = False
            self.save_action.setEnabled(False)
            self._update_window_title()
            self.status_bar.showMessage(f"Saved as: {os.path.basename(file_path)}", 4000)
            return True
        except Exception as e:
            QMessageBox.critical(self, "Save Error", f"Failed to save file:\n{type(e).__name__}: {e}")
            return False

    def _confirm_discard_unsaved(self) -> bool:
        """Prompt user if there are unsaved changes. Returns True to proceed, False to cancel."""
        if not self.is_dirty:
            return True
        reply = QMessageBox.question(
            self,
            "Unsaved Changes",
            "You have unsaved changes. Do you want to save before continuing?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if reply == QMessageBox.StandardButton.Save:
            return self._save_file()
        return reply == QMessageBox.StandardButton.Discard

    def closeEvent(self, event: QCloseEvent):
        if self._confirm_discard_unsaved():
            event.accept()
        else:
            event.ignore()

    def _on_special_expanded(self, msg: str):
        self.status_bar.showMessage(msg, 4000)

    # Drag and Drop support
    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent):
        urls = event.mimeData().urls()
        if urls:
            file_path = urls[0].toLocalFile()
            if os.path.isfile(file_path):
                self.load_file(file_path)
                event.acceptProposedAction()
