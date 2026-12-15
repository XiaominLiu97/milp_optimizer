# TE-CCL V7
使用 Python 3.10+ 与 engine/requirements.txt 中的依赖。在解压目录运行

    python solve_v7.py --input example.json --output answer.json --mode auto --time-limit 30

auto 按 decision.json 的离线结论运行，未通过或超出训练形状则用 fixed。可显式指定 fixed、milp、scip、joint 比较四组。研究模式仅限纯 GPU 的 PAPER AllGather。求解不发 API 请求。status 为 timelimit 时仅报告当前界和已核验的可行解，不表示最优。
