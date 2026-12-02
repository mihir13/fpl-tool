"""FPL rules that change between seasons. 2026/27 values come from third-party guides (2 Dec 2026);
confirm on the official rules page, then adjust here (one place only)."""

MAX_BANKED_FREE_TRANSFERS = 5   # confirmed by 2026/27 guides (third-party), verify officially
HIT_COST = 4                    # points per extra transfer
MAX_PER_TEAM = 3
SQUAD_SHAPE = {1: 2, 2: 5, 3: 5, 4: 3}  # GK, DEF, MID, FWD
# Chip names as used by the API.
CHIPS = ("wildcard", "freehit", "bboost", "3xc")
# Two sets of 4 chips; set 1 expires at the GW19 deadline (2 Jan 2027) so GW19+ is half 2.
# Source: third-party guide (2 Dec 2026) - confirm on the official FPL rules page.
SECOND_HALF_STARTS_GW = 19
# {gameweek: free transfers topped up to at least N}, e.g. AFCON top-up. VERIFY, fill if announced.
FREE_TRANSFER_TOPUPS: dict[int, int] = {}
POSITIONS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
