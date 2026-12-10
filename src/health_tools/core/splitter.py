"""数据分割模块"""

from dataclasses import replace
from pathlib import Path
from typing import List, Optional, Union

import numpy as np
import pandas as pd

from health_tools.models.rules import ChipRule
from health_tools.utils.csv_handler import CSVHandler, CSVLayout
from health_tools.utils.errors import (
    REASON_BAD_FORMAT,
    REASON_EMPTY_FILE,
    REASON_MISSING_COLUMN,
    REASON_PROCESS_FAILED,
    classify_exception,
)
from health_tools.utils.file import detect_file_encoding
from health_tools.utils.progress import progress_track
from health_tools.utils.reporting import STATUS_FAIL, STATUS_SKIP, FileResult, ResultCollector


def _is_split_mode_given(
    by_column: Optional[str], by_size: Optional[int], by_time: Optional[float]
) -> bool:
    return by_column is not None or by_size is not None or by_time is not None


def validate_split_options(
    header_row: Optional[int],
    by_column: Optional[str],
    by_size: Optional[int],
    column_value: Optional[float],
    by_time: Optional[float],
    time_column: Optional[str] = None,
    data_start_row: Optional[int] = None,
) -> None:
    """校验分割参数组合。

    未显式声明 header 时保持旧行为（``by_column``/``column_value`` 可缺省并回落到
    FRAME_ID/0）。显式声明 header 时，必须明确给出分割方式和分割值，不使用任何隐式默认。

    Raises:
        ValueError: 参数组合不合法，消息面向用户可直接展示。
    """
    if (
        header_row is not None
        and data_start_row is not None
        and data_start_row > 0
        and header_row > 0
        and data_start_row <= header_row
    ):
        raise ValueError(
            f"--data-start-row 必须大于 --header-row"
            f"（data_start_row={data_start_row}，header_row={header_row}）"
        )

    explicit_header = header_row is not None and header_row > 0
    modes_given = [
        name
        for name, given in (
            ("--by-column", by_column is not None),
            ("--by-size", by_size is not None),
            ("--by-time", by_time is not None),
        )
        if given
    ]
    if len(modes_given) > 1:
        raise ValueError("只能选择一种分割方式，当前同时给出了 " + "、".join(modes_given))

    if not explicit_header:
        return

    if not modes_given:
        raise ValueError(
            "使用 --header-row 时必须显式指定分割方式：--by-size、--by-time 或 --by-column"
        )
    if by_column is not None and column_value is None:
        raise ValueError(
            "使用 --header-row 且 --by-column 时必须显式指定 --column-value（不使用默认值 0）"
        )
    if column_value is not None and by_column is None:
        raise ValueError("使用 --header-row 且指定 --column-value 时必须同时显式指定 --by-column")
    if by_time is not None and not time_column:
        raise ValueError("使用 --header-row 且 --by-time 时必须显式指定 --time-column")


def split_by_column_value(
    df: pd.DataFrame,
    column: Union[str, int],
    value: Union[int, float] = 0,
    column_direction: Optional[str] = None,
) -> List[pd.DataFrame]:
    """
    按指定列值和可选的预期变化方向分割数据。

    Args:
        df: DataFrame
        column: 列名或列索引
        value: 分割值
        column_direction: 列预期方向，反向变化时开始新段

    Returns:
        分割后的DataFrame列表
    """
    if isinstance(column, int):
        col_data = df.iloc[:, column]
    else:
        col_data = df[column]

    if column_direction not in (None, "increasing", "decreasing"):
        raise ValueError(
            "column_direction 必须是 increasing、decreasing 或 None: " f"{column_direction}"
        )

    value_matches = col_data.eq(value).fillna(False).to_numpy(dtype=bool)
    positional_indices = set(np.flatnonzero(value_matches).tolist())

    if column_direction:
        numeric_data = pd.to_numeric(col_data, errors="coerce")
        differences = numeric_data.diff()
        if column_direction == "increasing":
            direction_matches = differences.lt(0)
        else:
            direction_matches = differences.gt(0)
        direction_mask = direction_matches.fillna(False).to_numpy(dtype=bool)
        positional_indices.update(np.flatnonzero(direction_mask).tolist())

    positional_indices = sorted(positional_indices)

    if not positional_indices:
        return [df]

    dfs = []
    if positional_indices[0] > 0:
        dfs.append(df.iloc[: positional_indices[0]].reset_index(drop=True))

    for i, pos in enumerate(positional_indices):
        if i < len(positional_indices) - 1:
            end_pos = positional_indices[i + 1]
            dfs.append(df.iloc[pos:end_pos].reset_index(drop=True))
        else:
            dfs.append(df.iloc[pos:].reset_index(drop=True))

    return dfs


def split_by_size(
    df: pd.DataFrame,
    size: int,
) -> List[pd.DataFrame]:
    """
    按行数分割数据

    Args:
        df: DataFrame
        size: 每段行数

    Returns:
        分割后的DataFrame列表
    """
    if size <= 0:
        return [df]

    dfs = []
    for i in range(0, len(df), size):
        dfs.append(df.iloc[i : i + size].reset_index(drop=True))

    return dfs


def split_by_time(
    df: pd.DataFrame,
    time_column: Union[str, int],
    seconds: float,
    format: str = "%Y-%m-%d %H:%M:%S.%f",
) -> List[pd.DataFrame]:
    """
    按时间分割数据

    Args:
        df: DataFrame
        time_column: 时间列名或列索引
        seconds: 每段时间（秒）
        format: 时间格式

    Returns:
        分割后的DataFrame列表
    """
    if isinstance(time_column, int):
        time_data = df.iloc[:, time_column]
    else:
        time_data = df[time_column]

    try:
        times = pd.to_datetime(time_data, format=format)
    except Exception:
        return [df]

    if times.isna().all():
        return [df]

    elapsed = (times - times.iloc[0]).dt.total_seconds().to_numpy()
    group_ids = np.floor(elapsed / seconds).astype(np.int64)
    split_starts = np.flatnonzero(group_ids[1:] != group_ids[:-1]) + 1
    boundaries = [0] + split_starts.tolist() + [len(df)]

    return [
        df.iloc[start:end].reset_index(drop=True)
        for start, end in zip(boundaries[:-1], boundaries[1:])
        if start < end
    ]


class DataSplitter:
    """数据分割器"""

    def __init__(self, chip_rule: Optional[ChipRule] = None):
        self.chip_rule = chip_rule
        self.csv_handler = CSVHandler(chip_rule)
        self.last_collector = ResultCollector()

    def split_file(
        self,
        input_file: Union[str, Path],
        output_dir: Union[str, Path],
        by_column: Optional[str] = None,
        column_value: Optional[Union[int, float]] = 0,
        by_size: Optional[int] = None,
        by_time: Optional[float] = None,
        time_column: Optional[str] = None,
        verbose: bool = False,
        column_direction: Optional[str] = None,
        header_row: Optional[int] = None,
        data_start_row: Optional[int] = None,
        delimiter: Optional[str] = None,
        encoding: Optional[str] = None,
    ) -> List[Path]:
        """
        分割文件

        Args:
            input_file: 输入文件
            output_dir: 输出目录
            by_column: 按列分割的列名
            column_value: 分割值
            by_size: 按行数分割
            by_time: 按时间分割（秒）
            time_column: 时间列名
            column_direction: 列预期方向，反向变化时开始新段
            header_row: 表头行号（1 基）
            data_start_row: 数据起始行号
            delimiter: 分隔符
            encoding: 编码
            verbose: 详细输出

        Returns:
            输出文件路径列表
        """
        result = self.split_file_result(
            input_file,
            output_dir,
            by_column=by_column,
            column_value=column_value,
            by_size=by_size,
            by_time=by_time,
            time_column=time_column,
            verbose=verbose,
            column_direction=column_direction,
            header_row=header_row,
            data_start_row=data_start_row,
            delimiter=delimiter,
            encoding=encoding,
        )
        if result.status != "OK":
            return []
        return [Path(p) for p in result.output.split(";") if p]

    def _error_result(
        self,
        input_file: Path,
        output_dir: Path,
        exc: Exception,
        *,
        reason: Optional[str] = None,
    ) -> FileResult:
        reason = reason or classify_exception(exc, default=REASON_PROCESS_FAILED)
        if reason in {REASON_EMPTY_FILE, REASON_BAD_FORMAT, REASON_MISSING_COLUMN}:
            return FileResult(
                status=STATUS_SKIP,
                input=str(input_file),
                output=str(output_dir),
                reason=reason,
                detail=str(exc),
            )
        return FileResult(
            status=STATUS_FAIL,
            input=str(input_file),
            output=str(output_dir),
            reason=reason,
            detail=str(exc),
        )

    def split_file_result(
        self,
        input_file: Union[str, Path],
        output_dir: Union[str, Path],
        by_column: Optional[str] = None,
        column_value: Optional[Union[int, float]] = 0,
        by_size: Optional[int] = None,
        by_time: Optional[float] = None,
        time_column: Optional[str] = None,
        verbose: bool = False,
        column_direction: Optional[str] = None,
        *,
        header_row: Optional[int] = None,
        data_start_row: Optional[int] = None,
        delimiter: Optional[str] = None,
        encoding: Optional[str] = None,
    ) -> FileResult:
        """分割单个文件并返回结构化结果。

        Args:
            header_row: 表头行号（1 基）；给出时以它为准，否则沿用 chip 规则。
            data_start_row: 数据起始行号；给出时以它为准，否则默认 header+1。
            delimiter: 分隔符覆盖。
            encoding: 编码覆盖。

        表头之前的行会原样保存，并回填到每个输出文件头部。
        """
        input_file = Path(input_file)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        layout = CSVLayout.from_rules(
            self.chip_rule,
            header_row=header_row,
            data_start_row=data_start_row,
            delimiter=delimiter,
            encoding=encoding,
        )
        # 未显式指定编码且无芯片规则时自动探测；显式编码或规则编码始终优先
        if encoding is None and self.chip_rule is None:
            layout = replace(layout, encoding=detect_file_encoding(input_file))

        if input_file.stat().st_size == 0:
            return FileResult(
                status=STATUS_SKIP,
                input=str(input_file),
                output=str(output_dir),
                reason=REASON_EMPTY_FILE,
                detail="CSV没有数据行",
            )

        try:
            info_lines, df = self.csv_handler.read_layout(input_file, layout)
        except Exception as e:
            reason = classify_exception(e, default=REASON_PROCESS_FAILED)
            if "header 行超出文件行数" in str(e):
                reason = REASON_BAD_FORMAT
            elif "header 之后无数据行" in str(e):
                reason = REASON_EMPTY_FILE
            return self._error_result(input_file, output_dir, e, reason=reason)

        if df.empty:
            return FileResult(
                status=STATUS_SKIP,
                input=str(input_file),
                output=str(output_dir),
                reason=REASON_EMPTY_FILE,
                detail="CSV没有数据行",
            )

        try:
            if by_size:
                dfs = split_by_size(df, by_size)
            elif by_time and time_column:
                dfs = split_by_time(df, time_column, by_time)
            elif by_column:
                dfs = split_by_column_value(
                    df,
                    by_column,
                    column_value,
                    column_direction=column_direction,
                )
            else:
                dfs = [df]

            output_files = []
            base_name = input_file.stem

            for i, split_df in enumerate(dfs):
                if split_df.empty:
                    continue

                output_file = output_dir / f"{base_name}_{i + 1:04d}.csv"
                self.csv_handler.write(
                    output_file,
                    split_df,
                    info_lines=info_lines,
                    delimiter=layout.delimiter,
                    encoding=layout.encoding,
                )
                output_files.append(output_file)

                if verbose:
                    pass

            if not output_files:
                return FileResult(
                    status=STATUS_SKIP,
                    input=str(input_file),
                    output=str(output_dir),
                    reason=REASON_EMPTY_FILE,
                    detail="分割后没有可写入的数据",
                )
        except Exception as e:
            return self._error_result(input_file, output_dir, e)

        detail = f"信息区 {len(info_lines)} 行已回填" if info_lines else ""
        return FileResult(
            status="OK",
            input=str(input_file),
            output=";".join(str(p) for p in output_files),
            detail=detail,
            rows=len(df),
        )

    def split_directory(
        self,
        input_dir: Union[str, Path],
        output_dir: Union[str, Path],
        by_column: Optional[str] = None,
        column_value: Optional[Union[int, float]] = 0,
        by_size: Optional[int] = None,
        by_time: Optional[float] = None,
        time_column: Optional[str] = None,
        filter_name: Optional[str] = None,
        verbose: bool = False,
        show_progress: bool = False,
        column_direction: Optional[str] = None,
        header_row: Optional[int] = None,
        data_start_row: Optional[int] = None,
        delimiter: Optional[str] = None,
        encoding: Optional[str] = None,
    ) -> List[Path]:
        """
        分割目录下所有文件

        Args:
            input_dir: 输入目录
            output_dir: 输出目录
            by_column: 按列分割的列名
            column_value: 分割值
            by_size: 按行数分割
            by_time: 按时间分割（秒）
            time_column: 时间列名
            filter_name: 文件名过滤（仅处理包含此字符串的文件）
            column_direction: 列预期方向，反向变化时开始新段
            header_row: 表头行号（1 基），按文件单独解析
            data_start_row: 数据起始行号
            delimiter: 分隔符
            encoding: 编码
            verbose: 详细输出
            show_progress: 是否显示进度条

        Returns:
            输出文件路径列表
        """
        input_dir = Path(input_dir)
        output_dir = Path(output_dir)

        files = list(input_dir.rglob("*.csv"))
        if filter_name:
            files = [f for f in files if filter_name in f.name]
        all_output_files = []
        self.last_collector = ResultCollector()

        for file in progress_track(files, "分割CSV...", enabled=show_progress):
            relative = file.relative_to(input_dir)
            file_output_dir = output_dir / relative.parent
            try:
                result = self.split_file_result(
                    file,
                    file_output_dir,
                    by_column=by_column,
                    column_value=column_value,
                    by_size=by_size,
                    by_time=by_time,
                    time_column=time_column,
                    verbose=verbose,
                    column_direction=column_direction,
                    header_row=header_row,
                    data_start_row=data_start_row,
                    delimiter=delimiter,
                    encoding=encoding,
                )
            except Exception as exc:
                result = self._error_result(file, file_output_dir, exc)
            if result.status == "OK":
                all_output_files.extend(Path(p) for p in result.output.split(";") if p)
            self.last_collector.add(result)

        return all_output_files
