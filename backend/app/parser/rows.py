"""What an extract function can return beyond the transactions themselves"""

from typing import Dict, List, Optional

from ..balance import Summary


class Rows(list):
    """The transactions, plus what was found while reading them; readers.py uses whatever is set"""

    def __init__(self, transactions=()):
        super().__init__(transactions)
        self.check: Dict = {}                      # for the import screen: rows that may be missing
        self.accounts: List[str] = []              # every account with a table in the file
        self.period: Optional[tuple] = None        # (start, end), YYYY-MM-DD
        self.summary: Optional[Summary] = None     # printed opening and closing balance
