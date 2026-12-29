from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase

from checks.check_phase7 import main


class Phase7Tests(TestCase):
    def test_integrated_lifecycle(self):
        with redirect_stdout(StringIO()):
            main()
