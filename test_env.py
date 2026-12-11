"""Import this first in every test: it points HireTrail at a throwaway
database so tests never write into the real hiretrail.db."""

import atexit
import os
import shutil
import tempfile

_folder = tempfile.mkdtemp(prefix="hiretrail_test_")
os.environ["HIRETRAIL_DB"] = os.path.join(_folder, "test.db")
atexit.register(shutil.rmtree, _folder, ignore_errors=True)
