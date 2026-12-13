import os
import sys

import pytest

from memory_core.platform_metrics import process_memory_bytes, total_system_ram_mib


@pytest.mark.skipif(not (sys.platform.startswith("linux") or os.name == "nt"), reason="metrics are implemented for Linux and Windows")
def test_current_process_memory_is_available() -> None:
    assert process_memory_bytes(os.getpid()) > 0
    assert process_memory_bytes(os.getpid(), peak=True) > 0


@pytest.mark.skipif(not (sys.platform.startswith("linux") or os.name == "nt"), reason="metrics are implemented for Linux and Windows")
def test_total_system_ram_is_available() -> None:
    assert (total_system_ram_mib() or 0) > 0
