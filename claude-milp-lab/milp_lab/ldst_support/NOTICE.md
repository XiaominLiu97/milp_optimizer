# LDST attribution
Source: https://github.com/Zhengzhong-You/LDST (retrieved 2026-12-08).
Paper: https://arxiv.org/abs/2611.00621 . Copyright (c) 2026 Alibaba Group, MIT (LICENSE).
logs.py and whitelist_curated_typed.csv are upstream files. est_time.py retains the
upstream completion estimator, with its nonlinear SVB fit ported from Pyomo/SCIP CLI
to PySCIPOpt, a two-second fit budget and at most two attempts. CLI utilities omitted.
This integration is an adaptation, not a reproduction of the paper benchmarks.
