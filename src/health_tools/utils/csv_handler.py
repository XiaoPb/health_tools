"""统一CSV读写模块"""

import re
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

from health_tools.models.rules import ChipRule
from health_tools.utils.columns import expand_columns
from health_tools.utils.file import detect_file_encoding

TRAILING_ZERO_SCAN_ROWS = 500

_CSV_INJECTION_PATTERN = re.compile(r"^[=+\-@\t\r]")


def _downcast_integer_columns(df: pd.DataFrame) -> pd.DataFrame:
    """在不改变数值范围的前提下压缩整型列，降低大 CSV 的常驻内存。"""
    int32_min, int32_max = np.iinfo(np.int32).min, np.iinfo(np.int32).max
    dtypes = {}
    for column in df.select_dtypes(include=["integer"]).columns:
        series = df[column]
        if series.empty:
            continue
        if series.min() >= int32_min and series.max() <= int32_max:
            dtypes[column] = np.int32
    return df.astype(dtypes) if dtypes else df


def _sanitize_csv_cell(value: str) -> str:
    """防止CSV公式注入（给危险前缀加单引号）"""
    if value and _CSV_INJECTION_PATTERN.match(value):
        return "'" + value
    return value


@dataclass(frozen=True)
class CSVLayout:
    """CSV 头部布局，行号均为 1 基。

    ``info_lines`` 保存 header 之前的原始行，用于分割后逐段原样回填；
    ``header_row`` 为列名所在行，``data_start_row`` 为第一条数据所在行。
    """

    header_row: int = 1
    data_start_row: int = 2
    delimiter: str = ","
    encoding: str = "utf-8"
    info_lines: Tuple[str, ...] = ()

    @classmethod
    def from_rules(
        cls,
        chip_rule: Optional[ChipRule] = None,
        *,
        header_row: Optional[int] = None,
        data_start_row: Optional[int] = None,
        delimiter: Optional[str] = None,
        encoding: Optional[str] = None,
    ) -> "CSVLayout":
        """按 显式参数 > chip 规则 > 默认值 的优先级解析布局。"""
        resolved_header = header_row
        if resolved_header is None or resolved_header < 1:
            rule_header = chip_rule.header_row if chip_rule else 0
            resolved_header = rule_header if rule_header > 0 else 1

        resolved_data_start = data_start_row
        if resolved_data_start is None or resolved_data_start < 1:
            rule_data_start = chip_rule.data_start_row if chip_rule else 0
            # 显式声明表头时，数据默认从表头下一行开始
            if header_row is not None and header_row >= 1:
                resolved_data_start = resolved_header + 1
            else:
                resolved_data_start = rule_data_start or resolved_header + 1

        resolved_delimiter = delimiter or (chip_rule.delimiter if chip_rule else ",")
        resolved_encoding = encoding or (chip_rule.encoding if chip_rule else "utf-8")
        return cls(
            header_row=resolved_header,
            data_start_row=resolved_data_start,
            delimiter=resolved_delimiter,
            encoding=resolved_encoding,
        )

    def with_info_lines(self, info_lines: Sequence[str]) -> "CSVLayout":
        return replace(self, info_lines=tuple(info_lines))


class CSVHandler:
    """统一CSV读写处理器"""

    def __init__(self, chip_rule: Optional[ChipRule] = None):
        self.chip_rule = chip_rule
        self.excluded_columns: List[str] = []

    @staticmethod
    def _trailing_zero_columns(
        read_kwargs: Dict[str, Any], protected_columns: List[str]
    ) -> List[str]:
        protected = set(protected_columns)
        families: Dict[str, List[Tuple[int, str]]] = {}
        last_active: Dict[str, int] = {}
        sample = pd.read_csv(**read_kwargs, nrows=TRAILING_ZERO_SCAN_ROWS)
        for column in sample.columns:
            if column in protected:
                continue
            matched = re.match(r"^(.*?)(\d+)$", str(column))
            if matched:
                families.setdefault(matched.group(1), []).append((int(matched.group(2)), column))

        for prefix, columns in families.items():
            for index, column in columns:
                if index <= last_active.get(prefix, -1):
                    continue
                series = sample[column]
                minimum = series.min(skipna=True)
                maximum = series.max(skipna=True)
                if pd.notna(minimum) and (minimum != 0 or maximum != 0):
                    last_active[prefix] = index

        excluded: List[str] = []
        for prefix, columns in families.items():
            final_index = last_active.get(prefix, -1)
            excluded.extend(column for index, column in columns if index > final_index)
        return excluded

    def _detect_encoding(self, file_path: Path, auto_detect: bool) -> str:
        if auto_detect:
            encoding = detect_file_encoding(file_path)
            if not encoding or encoding.lower() == "ascii":
                return "utf-8"
            return encoding
        return self.chip_rule.encoding if self.chip_rule else "utf-8"

    def _read_info_line(self, file_path: Path, info_row: int, encoding: str) -> str:
        if info_row <= 0:
            return ""
        with open(file_path, "r", encoding=encoding) as f:
            for i, line in enumerate(f, 1):
                if i == info_row:
                    return line.strip()
        return ""

    def _build_skiprows(self, header_row: int, data_start_row: int) -> List[int]:
        """构建需要跳过的行号列表（0-based）"""
        skip = []
        for r in range(data_start_row - 1):
            if r != header_row - 1:
                skip.append(r)
        return skip

    def read_header_lines(self, file_path: Union[str, Path], layout: CSVLayout) -> Tuple[str, ...]:
        """读取表头之前的全部原始行（不含换行符），不做整表解析。"""
        if layout.header_row <= 1:
            return ()
        encoding = layout.encoding or "utf-8"
        with open(file_path, "r", encoding=encoding, newline="") as handle:
            return tuple(line.rstrip("\r\n") for line in islice(handle, layout.header_row - 1))

    def read_layout(
        self, file_path: Union[str, Path], layout: CSVLayout
    ) -> Tuple[Tuple[str, ...], pd.DataFrame]:
        """按指定布局读取 CSV，返回（信息区原始行, 数据区 DataFrame）。

        Raises:
            ValueError: 表头行超出文件行数，或表头之后没有数据行。
        """
        file_path = Path(file_path)
        encoding = layout.encoding or "utf-8"

        with open(file_path, "r", encoding=encoding, newline="") as handle:
            total_lines = sum(1 for _ in handle)
        if total_lines < layout.header_row:
            raise ValueError(
                f"header 行超出文件行数（header={layout.header_row}，" f"文件共 {total_lines} 行）"
            )

        info_lines = self.read_header_lines(file_path, layout)

        if layout.data_start_row <= layout.header_row:
            raise ValueError(
                f"--data-start-row 必须大于 --header-row"
                f"（data_start_row={layout.data_start_row}，header_row={layout.header_row}）"
            )
        if total_lines < layout.data_start_row:
            raise ValueError(
                f"header 之后无数据行（data_start_row={layout.data_start_row}，"
                f"文件共 {total_lines} 行）"
            )

        read_kwargs: Dict[str, Any] = {
            "filepath_or_buffer": file_path,
            "index_col": False,
            "header": 0,
            "skiprows": self._build_skiprows(layout.header_row, layout.data_start_row) or None,
            "delimiter": layout.delimiter,
            "encoding": encoding,
        }
        df = _downcast_integer_columns(pd.read_csv(**read_kwargs))
        return info_lines, df

    def read(
        self,
        file_path: Union[str, Path],
        auto_detect_encoding: bool = True,
        *,
        trim_trailing_zero: bool = False,
        protected_columns: Optional[List[str]] = None,
    ) -> Tuple[str, pd.DataFrame]:
        file_path = Path(file_path)
        encoding = self._detect_encoding(file_path, auto_detect_encoding)

        info_row = self.chip_rule.info_row if self.chip_rule else 0
        header_row = self.chip_rule.header_row if self.chip_rule else 1
        data_start_row = self.chip_rule.data_start_row if self.chip_rule else 2
        delimiter = self.chip_rule.delimiter if self.chip_rule else ","

        info = self._read_info_line(file_path, info_row, encoding)

        read_kwargs: Dict[str, Any] = {
            "filepath_or_buffer": file_path,
            "index_col": False,
            "delimiter": delimiter,
            "encoding": encoding,
        }
        if self.chip_rule and self.chip_rule.columns:
            read_kwargs["dtype"] = {
                column: np.int32 for column in expand_columns(self.chip_rule.columns)
            }
        if header_row > 0 and header_row < data_start_row:
            read_kwargs.update(
                {
                    "header": 0,
                    "skiprows": self._build_skiprows(header_row, data_start_row) or None,
                }
            )
        elif header_row > 0:
            read_kwargs["header"] = header_row - 1
        else:
            read_kwargs.update(
                {
                    "header": None,
                    "skiprows": data_start_row - 1 if data_start_row > 1 else None,
                }
            )
        self.excluded_columns = []
        if trim_trailing_zero:
            self.excluded_columns = self._trailing_zero_columns(
                read_kwargs, protected_columns or []
            )
            excluded = set(self.excluded_columns)
            read_kwargs["usecols"] = lambda column: column not in excluded
        df = _downcast_integer_columns(pd.read_csv(**read_kwargs))

        return info, df

    def write(
        self,
        file_path: Union[str, Path],
        df: pd.DataFrame,
        info: Optional[str] = None,
        *,
        info_lines: Optional[Sequence[str]] = None,
        delimiter: Optional[str] = None,
        encoding: Optional[str] = None,
    ) -> None:
        """写出 CSV。

        Args:
            info_lines: 表头之前的原始行列表，逐行原样写回（仅做公式注入转义）。
                给出时优先于 ``info``，允许 0 行及以上多行信息区。
            info: 旧版单行信息，仅在未给出 ``info_lines`` 时生效。
            delimiter: 分隔符覆盖；未给出时用芯片规则，否则逗号。
            encoding: 编码覆盖；未给出时用芯片规则，否则 utf-8。
        """
        file_path = Path(file_path)
        file_path.parent.mkdir(parents=True, exist_ok=True)

        encoding = encoding or (self.chip_rule.encoding if self.chip_rule else "utf-8")
        delimiter = delimiter or (self.chip_rule.delimiter if self.chip_rule else ",")
        info_row = self.chip_rule.info_row if self.chip_rule else 0

        with open(file_path, "w", encoding=encoding, newline="") as f:
            if info_lines is not None:
                for line in info_lines:
                    f.write(_sanitize_csv_cell(line) + "\n")
            elif info_row > 0 and info:
                f.write(_sanitize_csv_cell(info) + "\n")
            df.to_csv(f, index=False, sep=delimiter)

    def read_with_columns(
        self,
        file_path: Union[str, Path],
        columns: Optional[List] = None,
        auto_detect_encoding: bool = True,
    ) -> Tuple[str, pd.DataFrame]:
        info, df = self.read(file_path, auto_detect_encoding)

        if columns and not df.empty:
            existing_cols = [c for c in columns if c in df.columns]
            if existing_cols:
                df = df[existing_cols]

        return info, df


def read_csv(
    file_path: Union[str, Path],
    chip_rule: Optional[ChipRule] = None,
    auto_detect_encoding: bool = True,
) -> Tuple[str, pd.DataFrame]:
    handler = CSVHandler(chip_rule)
    return handler.read(file_path, auto_detect_encoding)


def write_csv(
    file_path: Union[str, Path],
    df: pd.DataFrame,
    chip_rule: Optional[ChipRule] = None,
    info: Optional[str] = None,
) -> None:
    handler = CSVHandler(chip_rule)
    handler.write(file_path, df, info)


def read_csv_df(
    file_path: Union[str, Path],
    chip_rule: Optional[ChipRule] = None,
) -> pd.DataFrame:
    """读取CSV返回DataFrame（忽略info行）"""
    _, df = read_csv(file_path, chip_rule)
    return df
