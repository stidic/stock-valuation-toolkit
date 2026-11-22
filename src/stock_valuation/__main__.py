"""Allow ``python -m stock_valuation``."""

import sys

from .cli import main

sys.exit(main())
