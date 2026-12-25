import pytest

from ecourse.platforms import managed_platform_url


def test_managed_platform_url_defaults_and_strict_host_binding():
    assert managed_platform_url("elearn") == "https://elearn.nthu.edu.tw/my/index.php"
    assert managed_platform_url("eeclass") == "https://eeclass.nthu.edu.tw/dashboard"
    assert managed_platform_url("elearn", "https://elearn.nthu.edu.tw/course/view.php?id=1")
    for value in (
        "http://elearn.nthu.edu.tw/",
        "https://elearn.nthu.edu.tw.evil.test/",
        "https://user@elearn.nthu.edu.tw/",
        "https://eeclass.nthu.edu.tw/dashboard",
    ):
        with pytest.raises(ValueError):
            managed_platform_url("elearn", value)
