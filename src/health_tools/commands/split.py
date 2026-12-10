from pathlib import Path
from typing import Optional

import click
from rich.console import Console

console = Console()


@click.command()
@click.option("-i", "--input", "input_path", required=True, help="输入文件或目录")
@click.option("-o", "--output", "output_path", required=True, help="输出目录")
@click.option("-c", "--chip", "chip_name", help="芯片类型（决定CSV格式）")
@click.option(
    "--header-row",
    type=int,
    default=-1,
    show_default=False,
    help="表头所在行号（从1开始）；给出时其上方所有行作为信息区原样回填，"
    "且必须显式指定分割方式和分割值。不给出时沿用芯片规则（-1）",
)
@click.option(
    "--data-start-row",
    type=int,
    default=-1,
    show_default=False,
    help="数据起始行号（从1开始）；默认取表头下一行（-1）",
)
@click.option(
    "--by-column",
    "by_column",
    help="按指定列分割（不使用 --header-row 时默认: FRAME_ID）",
)
@click.option(
    "--column-value",
    "column_value",
    type=float,
    help="分割值（不使用 --header-row 时默认: 0）",
)
@click.option(
    "--column-direction",
    type=click.Choice(["increasing", "decreasing"]),
    help="列预期方向；反向变化时开始新段",
)
@click.option("--by-size", "by_size", type=int, help="按行数分割")
@click.option("--by-time", "by_time", type=float, help="按时间分割（秒）")
@click.option("--time-column", "time_column", help="时间列名")
@click.option("--delimiter", "delimiter", help="分隔符；默认沿用芯片规则或逗号")
@click.option("--encoding", "encoding", help="输入编码；默认自动探测")
@click.option("--filter", "filter_name", help="仅处理文件名包含指定字符的CSV文件（目录模式）")
@click.option("-v", "--verbose", is_flag=True, help="详细输出模式")
@click.pass_context
def split_cmd(
    ctx: click.Context,
    input_path: str,
    output_path: str,
    chip_name: Optional[str],
    header_row: int,
    data_start_row: int,
    by_column: Optional[str],
    column_value: Optional[float],
    column_direction: Optional[str],
    by_size: Optional[int],
    by_time: Optional[float],
    time_column: Optional[str],
    delimiter: Optional[str],
    encoding: Optional[str],
    filter_name: Optional[str],
    verbose: bool,
) -> None:
    """数据分割命令

    指定 --header-row 时，表头之前的行会原样保存并回填到每个输出文件头部，
    此时必须显式给出 --by-column/--by-size/--by-time 之一；按列或按时间分割还
    必须显式给出 --column-value 或 --time-column。
    """
    from health_tools.api import SplitRequest, run_split
    from health_tools.commands.api_support import CliExecution, invoke_api, print_batch
    from health_tools.core.splitter import validate_split_options

    header = None if header_row < 1 else header_row
    data_start = None if data_start_row < 1 else data_start_row

    try:
        validate_split_options(
            header,
            by_column,
            by_size,
            column_value,
            by_time,
            time_column=time_column,
            data_start_row=data_start,
        )
    except ValueError as exc:
        raise click.UsageError(str(exc)) from exc

    with CliExecution(console) as context:
        result = invoke_api(
            lambda: run_split(
                SplitRequest(
                    Path(input_path),
                    Path(output_path),
                    chip_name=chip_name,
                    by_column=by_column,
                    column_value=column_value,
                    column_direction=column_direction,
                    by_size=by_size,
                    by_time=by_time,
                    time_column=time_column,
                    filter_name=filter_name,
                    header_row=header,
                    data_start_row=data_start,
                    delimiter=delimiter,
                    encoding=encoding,
                ),
                context=context,
            )
        )
    print_batch("分割结果", result, console, verbose)
    return
