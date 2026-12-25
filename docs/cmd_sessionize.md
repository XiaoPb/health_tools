# 采集分段 sessionize

```bash
ghealth_tool sessionize -i raw.csv -o segments.json --test-id A --skiprows 1 --frame-column FRAME_ID --time-column TimeStamp --reset-column reset --step 1 --modulus 65536 --max-gap 60 --allowed-missing 1
```

输入为 UTF-8 CSV。`--skiprows` 默认 0，`--test-id` 默认文件名。时间间隔使用时间列单位。
只有明确的重启标志 1 或 true 才开始新测试。模数用于识别正常回绕，缺口、重复、倒序、异常步长、时间跳变均保留原行并断段。
容许缺帧仅设置 tolerated，复现仍要求完整。输出 start_row 包含、end_row 不包含，均从 0 起算。wrap_rows 记录正常回绕。
Python 入口为 `health_tools.api.sessionize(frame, test_id, ...)`，不提供的帧或时间列可设为 None。

输入选项为 `-i/--input`，输出选项为 `-o/--output`。
