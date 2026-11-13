"""Make the repo root importable for every test.

The suite mixes root modules (``run_paygo_pool_2fa_cycle``) with packages
(``emu``, ``engine``, ``core``). Without this, ``pytest tests`` only works when
the caller happens to have exported PYTHONPATH=., and collection fails with
``ModuleNotFoundError: No module named 'emu'`` — which reads like a broken test
rather than a missing path.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
