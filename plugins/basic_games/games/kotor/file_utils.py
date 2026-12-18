import os
import shutil
import stat
from pathlib import Path


def remove_tree(path: Path) -> None:
    def _retry_writeable(function, failed_path, exc_info):
        try:
            os.chmod(failed_path, stat.S_IWRITE)
            function(failed_path)
        except Exception:
            raise exc_info[1]

    shutil.rmtree(path, onerror=_retry_writeable)
