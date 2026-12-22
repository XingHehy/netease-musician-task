"""测试环境隔离：必须在 import app.* 之前把数据目录指向临时目录。

app.config 在 import 时就会建目录、app.db 的路径也随之固定，
所以这里先设环境变量，测试绝不碰真实 app/data。
"""

import os
import tempfile

os.environ.setdefault("APP_DATA_DIR", tempfile.mkdtemp(prefix="netease-task-test-"))

import pytest  # noqa: E402

from app.db import init_db  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _init_test_db():
    init_db()
