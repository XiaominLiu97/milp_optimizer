# TE-CCL NDv2 AllGather

This project uses the original source-derived two-chassis NDv2 topology with switch 0, 15 demand endpoints, and 210 directed nonlocal demands per chunk. Model and solution mapping are unchanged copies of the source-checked adapter. The domain requires NDv2 and chassis=2.

The original six performance cases use one chunk per endpoint and slowest-link epochs. Five additional cases vary chunk size and count at a fixed 10 ms epoch. Fixing the epoch duration allows chunk size to change effective per-epoch capacity. The three training additions include size-only and count-only contrasts. Validation and test use separate workloads. All cases use the PAPER objective. The known infeasible horizon-10 shorter case is a separate correctness regression.

The descriptive probes in `chunk-cases.json` keep automatic epoch duration. There, halving chunk size from 0.0625 to 0.03125 GB with the same count produced identical original SCIP models. Do not count these probes as independent evidence of speed across workloads.

`instances.v1.json` preserves the six inputs used by the historical v1 release tools and Studio release card. New design experiments load `instances.json`.

The source iterative scheduler chooses its own horizon. Here each call solves one fixed-horizon MILP, so its runtime must be compared to the same fixed-horizon reference. Do not use Mesh results, cached schedules or previously known objective values as evidence of NDv2 speedup. Source fingerprints and license are included.
