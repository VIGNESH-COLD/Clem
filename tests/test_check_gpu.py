import pytest

from scripts.check_gpu import gpu_percentage


@pytest.mark.parametrize("processor, expected", [
    ("24%/76% CPU/GPU", 76),
    ("100% GPU", 100),
    ("100% CPU", 0),
    ("100%/0% CPU/GPU", 0),
])
def test_gpu_percentage(processor, expected):
    assert gpu_percentage(f"qwen2.5:7b  5.4 GB  {processor}  8192") == expected
