"""冒烟测试：验证开发环境与包导入正常。

M0 阶段唯一测试，确保 `pytest` 可跑通、`app` 包可导入。
后续 M1 起在此目录补充真实测试。
"""


def test_env_ready() -> None:
    """开发环境就绪检查。"""
    assert True


def test_import_app() -> None:
    """app 包可被正常导入。"""
    import app

    assert app.__version__ == "0.1.0"
