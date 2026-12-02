"""File loaders with asynchronous background thread support."""

import json
import os
from typing import Any, Optional
from PySide6.QtCore import QObject, QThread, Signal

from node_inspect.core.safe_pickle import safe_load_pickle, PickleSecurityError
from node_inspect.core.config import ConfigManager


class DataLoader:
    """Synchronous file loaders for various formats."""

    @staticmethod
    def load_file(file_path: str, allow_pickle_numpy: bool = True, allow_pickle_pandas: bool = True) -> Any:
        file_path = file_path.strip().strip('"').strip("'")
        file_type = ConfigManager.get_file_type(file_path)

        # 1. JSON
        if file_type == "json":
            try:
                with open(file_path, "r", encoding="utf-8-sig") as f:
                    return json.load(f)
            except UnicodeDecodeError:
                with open(file_path, "r", encoding="cp932") as f:
                    return json.load(f)

        # 2. Pickle
        elif file_type == "pickle":
            with open(file_path, "rb") as f:
                data = f.read()
            return safe_load_pickle(data, allow_numpy=allow_pickle_numpy, allow_pandas=allow_pickle_pandas)

        # 3. Parquet
        elif file_type == "parquet":
            try:
                import pyarrow.parquet as pq
                import pandas as pd

                parquet_file = pq.ParquetFile(file_path)
                table = parquet_file.read()
                df = table.to_pandas()

                # Extract schema and key-value metadata
                raw_meta = table.schema.metadata or {}
                parsed_meta = {}

                for k, v in raw_meta.items():
                    k_str = k.decode("utf-8", errors="replace") if isinstance(k, bytes) else str(k)
                    v_str = v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v)
                    # Try parsing JSON if applicable (e.g. custom metadata or pandas json)
                    stripped_v = v_str.strip()
                    if (stripped_v.startswith("{") and stripped_v.endswith("}")) or (stripped_v.startswith("[") and stripped_v.endswith("]")):
                        try:
                            parsed_meta[k_str] = json.loads(stripped_v)
                            continue
                        except Exception:
                            pass
                    parsed_meta[k_str] = v_str

                file_info = {
                    "num_rows": parquet_file.metadata.num_rows,
                    "num_columns": parquet_file.metadata.num_columns,
                    "num_row_groups": parquet_file.metadata.num_row_groups,
                    "created_by": parquet_file.metadata.created_by,
                    "format_version": parquet_file.metadata.format_version,
                }

                if parsed_meta:
                    return {
                        "metadata": {
                            "custom_metadata": parsed_meta,
                            "file_info": file_info,
                        },
                        "data": df,
                    }
                else:
                    return {
                        "file_info": file_info,
                        "data": df,
                    }
            except Exception:
                import pandas as pd
                return pd.read_parquet(file_path)

        # 4. YAML
        elif file_type == "yaml":
            try:
                import ruamel.yaml as yaml
                y = yaml.YAML(typ="rt")
                with open(file_path, "r", encoding="utf-8-sig") as f:
                    return y.load(f)
            except ImportError:
                with open(file_path, "r", encoding="utf-8-sig") as f:
                    return f.read()

        # 5. CSV
        elif file_type == "csv":
            import pandas as pd
            return pd.read_csv(file_path)

        # Fallback text or binary
        else:
            try:
                with open(file_path, "r", encoding="utf-8-sig") as f:
                    return f.read()
            except UnicodeDecodeError:
                try:
                    with open(file_path, "r", encoding="cp932") as f:
                        return f.read()
                except UnicodeDecodeError:
                    with open(file_path, "rb") as f:
                        return f.read()

    @staticmethod
    def is_editable_file(file_path: Optional[str], loaded_data: Any) -> bool:
        """Return True if the file is a notepad-editable text format (JSON, YAML, or plain text)."""
        if not file_path or isinstance(loaded_data, (bytes, bytearray)):
            return False
        file_type = ConfigManager.get_file_type(file_path)
        if file_type in ("json", "yaml"):
            return True
        if file_type is None and isinstance(loaded_data, str):
            return True
        return False

    @staticmethod
    def save_file(file_path: str, data: Any) -> None:
        """Safely write JSON, YAML, or plain text back to disk using an atomic temp-file swap."""
        import tempfile

        file_path = file_path.strip().strip('"').strip("'")
        file_type = ConfigManager.get_file_type(file_path)

        if file_type not in ("json", "yaml") and not (file_type is None and isinstance(data, str)):
            raise ValueError(f"Saving is not supported for file type: {file_type or type(data).__name__}")

        target_dir = os.path.dirname(os.path.abspath(file_path)) or "."
        fd, tmp_path = tempfile.mkstemp(prefix=".node_inspect_save_", suffix=".tmp", dir=target_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                if file_type == "json":
                    json.dump(data, f, indent=2, ensure_ascii=False)
                    f.write("\n")
                elif file_type == "yaml":
                    if isinstance(data, str):
                        f.write(data)
                    else:
                        import ruamel.yaml as yaml
                        y = yaml.YAML(typ="rt")
                        y.preserve_quotes = True
                        y.dump(data, f)
                else:
                    f.write(str(data))
            os.replace(tmp_path, file_path)
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
            raise


class FileLoadWorker(QThread):
    """Background worker thread to load files without blocking the GUI."""

    finished = Signal(object)      # Loaded data
    error = Signal(str, str)       # error_type, message
    status_updated = Signal(str)   # status message

    def __init__(self, file_path: str, allow_pickle_numpy: bool = True, allow_pickle_pandas: bool = True, parent=None):
        super().__init__(parent)
        self.file_path = file_path
        self.allow_pickle_numpy = allow_pickle_numpy
        self.allow_pickle_pandas = allow_pickle_pandas

    def run(self):
        try:
            self.status_updated.emit(f"Reading {os.path.basename(self.file_path)}...")
            data = DataLoader.load_file(
                self.file_path,
                allow_pickle_numpy=self.allow_pickle_numpy,
                allow_pickle_pandas=self.allow_pickle_pandas
            )
            self.finished.emit(data)
        except PickleSecurityError as e:
            self.error.emit("Security Alert", str(e))
        except Exception as e:
            self.error.emit("Load Error", f"Failed to load file: {type(e).__name__}: {str(e)}")
