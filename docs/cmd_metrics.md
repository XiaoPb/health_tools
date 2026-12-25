# metrics 增强统计与复核

```powershell
ghealth_tool metrics --root results --out stats.xlsx --profiles full --select first_after --after 10 --out-by 15 --ref-policy auto --plot pairs.png
ghealth_tool metrics --root versions --spo2-results --out spo2.xlsx
ghealth_tool metrics --root vshb --vshb --out review.xlsx --hand-min 30 --hand-threshold 70 --comp-dir copies
```

单表传文件路径。目录递归读取所有 merged_results.csv。必需列为 version、value 和指定的 --group-by 列（默认 version）。ref 可缺，--filter-snr 需要 snr。建议提供 test_id、row_id、time（秒）、person、hand、scene、skin。缺测试号时每行独立，缺行号时按源表顺序从 1 编号，缺时间时按测试内顺序从 0 秒递增。跨文件对齐需要显式统一标识。相同版本、测试和行号的重复内容只计一次，冲突时报错。

默认 all 保留全行。first、last 取首尾行，first_out 取首个有效值，first_after 取不早于 --after 的首个有效值，steady 取连续 --steady 个有效值的首行。mean、median 聚合全部有效值，使用首个有效行的参考及平均时间。有效范围为大于零且不超过 --maximum，血氧默认 100，心率设 300。--out-by 要求首个有效输出不晚于指定秒数。--max-error（兼容 --filter-out-by）为绝对误差上限，--filter-snr 为信噪比下限。

默认参考按行匹配。auto 在缺失时回退至同测试首个有效参考，file_first 和 file_last 固定使用首个或末个有效参考。参考分箱按 85、90、95 分界，左闭右开，最大值单列。低值比例分母为有效输出数。--profiles 支持 basic、accuracy、full，可逗号组合。

原始页保留过滤前分母，概览按版本及可用维度统计总测试、出值测试、配对测试和配对行数。明细记录选中行、聚合参与行、门限、缺测和参考有效性。版本对照中空白表示该版本缺测试，零表示已有测试但无输出或配对。来源页记录失败和重复行。无输入、错误组合、部分失败或零配对返回非零。可用数据仍输出报表。

## 血氧结果目录

--spo2-results 读取各版本目录内的 *_result.csv。默认取末行，使用 auto 参考策略。按 gh3036_data 后的相对路径跨版本对齐，缺少该目录时用版本目录下的相对路径。fus_spo2 为预测值，参考依次识别 refSpO2、ref_spo2、REF_RESULT5，fwSpO2 除以 10000 后保留在明细中。人员取文件名前缀，场景和肤色缺列时使用首层采集分组。版本及人员、场景、肤色、手分组的出值率按测试并集统计，observed_tests 为实际测试数，missing_files 为缺少的测试数。

## VSHB

支持 .vshb 和 .csv。无表头副本保持 33 列，按从零起算的列号将第 29 列有效值写入 PSD 的第 3 列，无效值写 nan。原文件保持原样。带表头副本补齐 Comp 列。冻结率为相邻有效参考重复次数除以有效参考数。

--vshb 读取单文件或递归 CSV。旧版无表头 33 列使用从零起算的 0、1、2、29、30 列作为时间、离线、参考、Comp、在线。带表头识别 algo、offline、hr_off、polar、ref、gold、hw、huawei、comp、fw、online、hr_on 前缀。缺比较列时保留空值。--comp-dir 创建独立 CSV 副本，已有文件拒绝覆盖。目录按场景/可选课程/人员/左手或右手/文件解析。手级在线有效配对达到 --hand-min 且绝对误差 ≤10 的比例低于 --hand-threshold（百分数）时，复审剔除该手。原始和复审按版本、场景、人、手和文件分别统计三路。--plot 生成散点、Bland–Altman 和误差分布图，使用原始配对。
