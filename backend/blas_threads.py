"""Cap the math libraries' thread pools before numpy is first imported.

OpenBLAS sets aside a work buffer for every thread it may use, the moment
numpy loads, and by default it uses one per CPU. Measured 2026-11-26 on a
16-thread machine: `import numpy, scipy.linalg, pandas` committed 1,029 MB
with the default pool, 259 MB with 4 threads, 67 MB with 1 — resident memory
was ~100 MB in every case. The backend's matrices are small (DCC, Monte Carlo,
indicator kernels), so 16 threads bought nothing and cost ~770 MB of commit
per Python process that imports numpy.

Import this module FIRST in an entry point (before anything that imports
numpy, pandas, scipy or sklearn). Once numpy is loaded these variables are
read no more and setting them does nothing.

A value already in the environment wins, so a run can still ask for more:
    OPENBLAS_NUM_THREADS=16 python dev_server.py
"""
import os

#: Threads per pool. 4 keeps a little parallelism for the occasional large
#: covariance / eigen decomposition without paying for all 16 buffers.
DEFAULT_THREADS = "4"

for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, DEFAULT_THREADS)
