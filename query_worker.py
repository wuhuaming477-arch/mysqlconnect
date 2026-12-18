import csv
import json
import time
from typing import Dict, List, Optional, Tuple
from PyQt6.QtCore import QThread, pyqtSignal
from db_manager import DBManager


class QueryWorker(QThread):
    finished_signal = pyqtSignal(dict, float)
    error_signal = pyqtSignal(str)

    def __init__(self, config: Dict, database: Optional[str], sql: str):
        super().__init__()
        self.config = config
        self.database = database
        self.sql = sql

    def run(self):
        start_time = time.perf_counter()
        try:
            result = DBManager.execute_query(self.config, self.database, self.sql)
            elapsed = time.perf_counter() - start_time
            self.finished_signal.emit(result, elapsed)
        except Exception as e:
            self.error_signal.emit(str(e))


class DumpWorker(QThread):
    progress_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(str)
    error_signal = pyqtSignal(str)

    def __init__(
        self,
        config: Dict,
        database: str,
        filepath: str,
        tables: Optional[List[str]] = None,
        include_data: bool = True,
    ):
        super().__init__()
        self.config = config
        self.database = database
        self.filepath = filepath
        self.tables = tables  # None 表示匯出整個資料庫
        self.include_data = include_data

    def run(self):
        conn = None
        try:
            conn = DBManager._new_connection(self.config, database=self.database)
            target_tables = self.tables
            if target_tables is None:
                with conn.cursor() as cursor:
                    cursor.execute("SHOW TABLES")
                    target_tables = [row[0] for row in cursor.fetchall()]

            with open(self.filepath, "w", encoding="utf-8") as f:
                f.write("-- PyMySQL Studio Dump\n")
                f.write(f"-- Database: `{self.database}`\n\n")
                f.write("SET FOREIGN_KEY_CHECKS = 0;\n\n")

                for idx, tbl in enumerate(target_tables, 1):
                    self.progress_signal.emit(f"正在匯出 ({idx}/{len(target_tables)})：{tbl} ...")
                    with conn.cursor() as cursor:
                        cursor.execute(f"SHOW CREATE TABLE `{tbl}`")
                        row = cursor.fetchone()
                        create_sql = row[1] if row and len(row) > 1 else ""
                        f.write("-- ----------------------------\n")
                        f.write(f"-- Table structure for `{tbl}`\n")
                        f.write("-- ----------------------------\n")
                        f.write(f"DROP TABLE IF EXISTS `{tbl}`;\n")
                        f.write(f"{create_sql};\n\n")

                        if self.include_data:
                            cursor.execute(f"SELECT * FROM `{tbl}`")
                            if cursor.description:
                                cols = [desc[0] for desc in cursor.description]
                                col_str = ", ".join(f"`{c}`" for c in cols)
                                while True:
                                    rows = cursor.fetchmany(500)
                                    if not rows:
                                        break
                                    for r in rows:
                                        vals = []
                                        for v in r:
                                            if v is None:
                                                vals.append("NULL")
                                            elif isinstance(v, (int, float)):
                                                vals.append(str(v))
                                            elif isinstance(v, (bytes, bytearray)):
                                                vals.append(f"0x{v.hex()}")
                                            else:
                                                escaped = (
                                                    str(v)
                                                    .replace("\\", "\\\\")
                                                    .replace("'", "\\'")
                                                    .replace("\r", "\\r")
                                                    .replace("\n", "\\n")
                                                )
                                                vals.append(f"'{escaped}'")
                                        f.write(f"INSERT INTO `{tbl}` ({col_str}) VALUES ({', '.join(vals)});\n")
                                f.write("\n")

                f.write("SET FOREIGN_KEY_CHECKS = 1;\n")

            self.finished_signal.emit(self.filepath)
        except Exception as e:
            self.error_signal.emit(str(e))
        finally:
            if conn:
                conn.close()


class ImportSQLWorker(QThread):
    """在背景逐句解析並導入 .sql 檔案"""
    progress_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(int, float)  # (執行語句數, 耗時)
    error_signal = pyqtSignal(str)

    def __init__(self, config: Dict, database: str, filepath: str):
        super().__init__()
        self.config = config
        self.database = database
        self.filepath = filepath

    def _split_sql_statements(self, sql_file_path: str):
        """逐行讀取並依分號切分 SQL（忽略註解與引號內的分號）"""
        buffer = []
        in_single = False
        in_double = False
        in_backtick = False
        escape = False

        with open(sql_file_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                stripped = line.lstrip()
                if not in_single and not in_double and not in_backtick:
                    if not stripped or stripped.startswith("--") or stripped.startswith("#"):
                        continue

                for ch in line:
                    if escape:
                        buffer.append(ch)
                        escape = False
                        continue
                    if ch == "\\" and (in_single or in_double):
                        buffer.append(ch)
                        escape = True
                        continue
                    if ch == "'" and not in_double and not in_backtick:
                        in_single = not in_single
                    elif ch == '"' and not in_single and not in_backtick:
                        in_double = not in_double
                    elif ch == "`" and not in_single and not in_double:
                        in_backtick = not in_backtick
                    elif ch == ";" and not in_single and not in_double and not in_backtick:
                        stmt = "".join(buffer).strip()
                        buffer.clear()
                        if stmt:
                            yield stmt
                        continue
                    buffer.append(ch)

        tail = "".join(buffer).strip()
        if tail:
            yield tail

    def run(self):
        start_time = time.perf_counter()
        conn = None
        count = 0
        try:
            conn = DBManager._new_connection(self.config, database=self.database)
            with conn.cursor() as cursor:
                for stmt in self._split_sql_statements(self.filepath):
                    cursor.execute(stmt)
                    count += 1
                    if count % 50 == 0:
                        self.progress_signal.emit(f"正在導入 SQL... 已執行 {count} 條語句")
            conn.commit()
            elapsed = time.perf_counter() - start_time
            self.finished_signal.emit(count, elapsed)
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            self.error_signal.emit(f"在第 {count + 1} 條語句附近發生錯誤：\n{str(e)}")
        finally:
            if conn:
                conn.close()


def export_rows_to_csv(filepath: str, columns: List[str], rows: List[Tuple]) -> None:
    with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        for row in rows:
            writer.writerow(["" if val is None else str(val) for val in row])


def export_rows_to_json(filepath: str, columns: List[str], rows: List[Tuple]) -> None:
    data = [
        {col: (None if val is None else str(val)) for col, val in zip(columns, row)}
        for row in rows
    ]
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def export_rows_to_sql(filepath: str, table_name: str, columns: List[str], rows: List[Tuple]) -> None:
    col_str = ", ".join(f"`{c}`" for c in columns)
    with open(filepath, "w", encoding="utf-8") as f:
        for row in rows:
            vals = []
            for v in row:
                if v is None:
                    vals.append("NULL")
                elif isinstance(v, (int, float)):
                    vals.append(str(v))
                else:
                    escaped = str(v).replace("\\", "\\\\").replace("'", "\\'")
                    vals.append(f"'{escaped}'")
            f.write(f"INSERT INTO `{table_name}` ({col_str}) VALUES ({', '.join(vals)});\n")